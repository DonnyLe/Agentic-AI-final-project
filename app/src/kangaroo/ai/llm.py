"""Chat models per role, and structured output that tolerates sloppy models.

Architecture
------------
    [app.py, evaluation/*] --(Settings)--> OpenAICompatibleModels()
                                           (one ChatOpenAI per Role, one shared rate limiter)

    [ai/agents/*, live/detector.py, evaluation/run.py]
            |
            v
    OpenAICompatibleModels.for_role(role) --> [ChatOpenAI] --> [LLM endpoint]

    [ai/agents/*, live/detector.py, evaluation/baseline.py]
            |
            v
    structured_call(model, schema, messages)
            |
            +--> with_retries(model.with_structured_output(...)).ainvoke()
            +--> _parsed(): tool-call result, else parse_json_reply() --> _json_candidates()
            +--> nothing valid: nudge once, ainvoke() again, _parsed() again
            +--> still nothing: raise StructuredOutputError  (graph -> needs_review)

    [ai/agents/evidence.py] --> with_retries(model.bind_tools(...))
"""

import json
import logging
import re
from typing import Protocol

import openai
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.rate_limiters import InMemoryRateLimiter
from langchain_core.runnables import Runnable
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, ValidationError

from kangaroo.config import RUN_ROLES, Role, Settings

logger = logging.getLogger(__name__)


class StructuredOutputError(RuntimeError):
    """A role couldn't produce valid structured output."""


class ModelProvider(Protocol):
    def for_role(self, role: Role) -> BaseChatModel: ...

    def model_names(self) -> dict[str, str]: ...


class OpenAICompatibleModels:
    """ChatOpenAI clients for any OpenAI-compatible endpoint.

    Provider is auto-detected from the available API key (OpenRouter, xAI/Grok, or
    OpenAI) unless LLM_BASE_URL is set explicitly. All roles share one rate limiter,
    because free tiers limit requests per key. The OpenAI client itself retries 429s
    and 5xx with backoff.
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        base_url = settings.effective_llm_base_url
        api_key = settings.llm_api_key
        if not api_key.get_secret_value().strip():
            logger.warning(
                "No LLM API key set (OPENROUTER_API_KEY, XAI_API_KEY/GROK_API_KEY, "
                "or OPENAI_API_KEY); chat calls will fail"
            )
        else:
            logger.info(
                "LLM provider=%s base_url=%s default_model=%s",
                settings.llm_provider,
                base_url,
                settings.model_for(Role.INTAKE),
            )
        limiter = InMemoryRateLimiter(
            requests_per_second=settings.llm_requests_per_minute / 60,
            check_every_n_seconds=0.1,
            max_bucket_size=2,
        )
        self._clients = {
            role: ChatOpenAI(
                model=settings.model_for(role),
                base_url=base_url,
                api_key=api_key,
                temperature=0,
                reasoning_effort=settings.llm_reasoning_effort.strip() or None,
                timeout=90,
                max_retries=6,
                rate_limiter=limiter,
            )
            for role in Role
        }

    def model_names(self) -> dict[str, str]:
        """The models a case run uses (the fixer isn't one of them)."""
        return {role.value: self.settings.model_for(role) for role in RUN_ROLES}

    def for_role(self, role: Role) -> BaseChatModel:
        return self._clients[role]


def with_retries[I, O](runnable: Runnable[I, O]) -> Runnable[I, O]:
    """Retry provider errors the OpenAI client doesn't (e.g. OpenRouter's upstream 400s)."""
    return runnable.with_retry(
        retry_if_exception_type=(openai.APIStatusError, openai.APIConnectionError),
        wait_exponential_jitter=True,
        stop_after_attempt=3,
    )


_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)


def _json_candidates(text: str) -> list[str]:
    candidates = [m.group(1) for m in _FENCE_RE.finditer(text)]
    start, end = text.find("{"), text.rfind("}")

    if start != -1 and end > start:
        candidates.append(text[start : end + 1])

    return candidates


def parse_json_reply[T: BaseModel](text: str, schema: type[T]) -> T | None:
    """Pull a JSON object out of free text and validate it, or return None."""
    for candidate in _json_candidates(text):
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue

        # Some models wrap the arguments, e.g. {"name": ..., "arguments": {...}}.
        for payload in (data, data.get("arguments"), data.get("parameters")):
            if not isinstance(payload, dict):
                continue

            try:
                return schema.model_validate(payload)
            except ValidationError:
                continue

    return None


def _parsed[T: BaseModel](result: dict, schema: type[T], text: str) -> T | None:
    if isinstance(result["parsed"], schema):
        return result["parsed"]

    if parsed := parse_json_reply(text, schema):
        logger.debug("%s: no tool call, used JSON from the reply text", schema.__name__)

    return parsed


async def structured_call[T: BaseModel](
    model: BaseChatModel, schema: type[T], messages: list[BaseMessage]
) -> T:
    """Structured output from the tool call, else JSON in the reply text, else after one nudge.

    Raises `StructuredOutputError` if all fail; the graph turns that into needs_review.
    """
    runnable = with_retries(
        model.with_structured_output(schema, method="function_calling", include_raw=True)
    )
    result = await runnable.ainvoke(messages)
    raw: AIMessage = result["raw"]

    if parsed := _parsed(
        result, schema, raw.text if isinstance(raw.text, str) else str(raw.content)
    ):
        return parsed

    logger.info("%s: no valid tool call or JSON, nudging once", schema.__name__)
    nudge = HumanMessage(
        f"Your last reply was not a valid `{schema.__name__}` tool call "
        f"({result['parsing_error'] or 'no tool call'}). "
        f"Reply only by calling `{schema.__name__}` with valid arguments."
    )
    retry = await runnable.ainvoke([*messages, raw, nudge])

    if parsed := _parsed(retry, schema, str(retry["raw"].content)):
        return parsed

    logger.warning("%s: no valid output after the nudge", schema.__name__)
    raise StructuredOutputError(f"No valid {schema.__name__} after a retry.")
