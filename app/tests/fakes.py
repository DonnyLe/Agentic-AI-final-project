"""Scripted chat models and a word-hashing embedder for offline tests (no network)."""

import hashlib
import json
import re
import uuid
from collections.abc import Sequence
from typing import Any

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import BaseModel, PrivateAttr

from kangaroo.config import Role
from kangaroo.models.decision import ActionDraft


def tool_reply(name: str, args: dict[str, Any]) -> AIMessage:
    """An AI message that calls one tool."""
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": uuid.uuid4().hex}])


def structured(model: BaseModel) -> AIMessage:
    """An AI message that returns `model` the way with_structured_output expects."""
    return tool_reply(type(model).__name__, json.loads(model.model_dump_json()))


class ScriptedChatModel(BaseChatModel):
    """Replies with the scripted messages in order and records what it was sent."""

    script: list[AIMessage]
    # Sent whenever the script is used up (instead of failing the test).
    default: AIMessage | None = None
    _calls: list[list[BaseMessage]] = PrivateAttr(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    @property
    def calls(self) -> list[list[BaseMessage]]:
        return self._calls

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> "ScriptedChatModel":
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self._calls.append(list(messages))

        if self.script:
            return ChatResult(generations=[ChatGeneration(message=self.script.pop(0))])

        if self.default is None:
            raise AssertionError("ScriptedChatModel ran out of scripted replies")

        return ChatResult(generations=[ChatGeneration(message=self.default)])

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        return self._generate(messages, stop)


DRAFT = ActionDraft(title="Draft title", body="Draft body")


class ScriptedModels:
    """ModelProvider that hands out one scripted model per role.

    The action agent answers with `DRAFT` unless a test scripts it.
    """

    def __init__(self, scripts: dict[Role, list[AIMessage]]) -> None:
        self.models = {role: ScriptedChatModel(script=list(msgs)) for role, msgs in scripts.items()}
        self.models.setdefault(Role.ACTION, ScriptedChatModel(script=[], default=structured(DRAFT)))

    def for_role(self, role: Role) -> BaseChatModel:
        return self.models[role]

    def model_names(self) -> dict[str, str]:
        return {role.value: "scripted" for role in Role}


class FakeEmbedder:
    """Hashes words into a small vector, so texts that share words come out similar."""

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.calls = 0

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1

        if self.fail:
            raise RuntimeError("embedding service down")

        return [self._vector(text) for text in texts]

    @staticmethod
    def _vector(text: str) -> list[float]:
        vector = [0.0] * 64

        for word in re.findall(r"[a-z0-9]+", text.lower()):
            vector[int(hashlib.md5(word.encode()).hexdigest(), 16) % 64] += 1.0

        return vector
