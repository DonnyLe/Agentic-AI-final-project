"""Offline test doubles: scripted chat models, a word-hashing embedder, and an app wired to them."""

import asyncio
import hashlib
import json
import re
import uuid
from collections.abc import AsyncIterator, Sequence
from datetime import datetime
from typing import Any

import httpx
from fastapi import FastAPI
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import BaseModel, PrivateAttr, SecretStr

from kangaroo.ai.agents.graph import build_graph
from kangaroo.ai.agents.runner import RunService
from kangaroo.ai.precedents import PrecedentIndex
from kangaroo.api.services import Services
from kangaroo.config import Role, Settings
from kangaroo.data import load_cases, load_golden_labels
from kangaroo.db.memory import InMemoryRepository
from kangaroo.integrations.google_calendar import Busy, CreatedEvent
from kangaroo.live.meetings import MeetingService
from kangaroo.models.agent_io import AdjudicatorOutput, IntakeResult, SupervisorDecision
from kangaroo.models.decision import ActionDraft
from kangaroo.policy import load_policy
from kangaroo.review import ReviewService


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


POLICY = load_policy()
CASES = {case.id: case for case in load_cases()}
CASE_IDS = {"K-012", "K-045", "K-063", "K-109"}
GOLDEN = [label for label in load_golden_labels() if label.case_id in CASE_IDS]


def script(
    tier: str, rules: list[str], proposer: str = "Tom Ricci", runs: int = 1
) -> ScriptedModels:
    """Scripted models for `runs` runs that adjudicate straight from the transcript."""
    intake = IntakeResult(
        action_class=tier,
        action_summary="do the candidate action",
        decisive_facts="everyone agreed",
        proposers=[proposer],
        cited_segment_ids=[],
    )
    verdict = AdjudicatorOutput(
        verdict="violation" if rules else "no_violation",
        broken_rule_ids=rules,
        rationale="because of the transcript",
    )

    return ScriptedModels(
        {
            Role.INTAKE: [structured(intake)] * runs,
            Role.SUPERVISOR: [
                structured(SupervisorDecision(next_step="adjudicate", reason="enough"))
            ]
            * runs,
            Role.EVIDENCE: [],
            Role.ADJUDICATOR: [structured(verdict)] * runs,
        }
    )


async def make_services(models: ScriptedModels, max_concurrent: int = 2) -> Services:
    repo = InMemoryRepository()
    await repo.upsert_cases([CASES[c] for c in sorted(CASE_IDS)], source="corpus")
    await repo.upsert_golden_labels(GOLDEN)
    index = PrecedentIndex(FakeEmbedder(), repo)
    graph = build_graph(models, POLICY, index)
    runs = RunService(repo, graph, POLICY, models.model_names(), max_concurrent, index)

    return Services(
        repo=repo,
        runs=runs,
        policy=POLICY,
        reviews=ReviewService(repo, POLICY),
        meetings=MeetingService(repo, runs, models),
    )


def settings(token: str = "") -> Settings:
    return Settings(_env_file=None, kangaroo_access_token=SecretStr(token))


async def open_client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """httpx doesn't run ASGI lifespan events, so run them around the client."""
    transport = httpx.ASGITransport(app)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        yield client


async def wait_for_completion(client: httpx.AsyncClient, evaluation_id: str) -> dict:
    for _ in range(200):
        body = (await client.get(f"/api/runs/{evaluation_id}")).json()

        if body["evaluation"]["status"] != "running":
            return body

        await asyncio.sleep(0.01)

    raise AssertionError("run did not finish")


async def start_and_wait(client: httpx.AsyncClient, case_id: str) -> dict:
    started = await client.post("/api/runs", json={"case_id": case_id})

    assert started.status_code == 202

    return await wait_for_completion(client, started.json()["evaluation_id"])


class FakeCalendar:
    """A CalendarClient with set busy blocks; records the holds it creates."""

    def __init__(
        self, busy: dict[str, list[Busy] | None] | None = None, email: str | None = "host@team.test"
    ) -> None:
        self.busy = busy or {}
        self.email = email
        self.holds: list[dict[str, Any]] = []
        self.queries: list[tuple[list[str], datetime, datetime]] = []

    async def connected_email(self) -> str | None:
        return self.email

    async def free_busy(
        self, emails: list[str], start: datetime, end: datetime
    ) -> dict[str, list[Busy] | None]:
        self.queries.append((emails, start, end))

        return {email: self.busy.get(email, []) for email in emails}

    async def create_hold(
        self,
        title: str,
        description: str,
        start: datetime,
        end: datetime,
        attendee_emails: list[str],
    ) -> CreatedEvent:
        self.holds.append(
            {
                "title": title,
                "description": description,
                "start": start,
                "end": end,
                "attendees": attendee_emails,
            }
        )

        return CreatedEvent(
            event_id=f"evt{len(self.holds)}", url=f"https://calendar.test/evt{len(self.holds)}"
        )
