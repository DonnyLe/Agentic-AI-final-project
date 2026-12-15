"""State and helpers shared by every node in the agent graph.

Architecture
------------
    RunState       the graph's shared state; every node reads it and returns an Update
    Node, Update   node signature: RunState --> dict of the fields to change

    [every agent node] --> emit() --> get_stream_writer() --(TraceEvent)--> graph.stream_run()

    [intake, supervisor, evidence, adjudicator]
            |
            v
    guarded(name, policy) --> wrap(node) --> run(state)
                                               |
                                               +--> node(state)       up to MAX_ATTEMPTS times
                                               +--> emit(ERROR)       after each failure
                                               +--> _failure_update() after the last failure
                                                      +--> guards.add_flag(FLAG_AGENT_ERROR)
                                                      +--> guards.needs_review()

    EvidenceRequest: set by adjudicator.py, read by supervisor.py, cleared by evidence.py
"""

import logging
from collections.abc import Awaitable, Callable
from functools import wraps
from typing import Any

from langgraph.config import get_stream_writer
from pydantic import BaseModel, Field, JsonValue

from kangaroo.ai.agents import guards
from kangaroo.models.agent_io import (
    EvidenceFinding,
    EvidenceTask,
    IntakeResult,
    SupervisorDecision,
)
from kangaroo.models.case import Case
from kangaroo.models.decision import Decision
from kangaroo.models.precedent import Precedent
from kangaroo.models.trace import TraceEvent, TraceKind
from kangaroo.policy import Policy

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3


class EvidenceRequest(BaseModel):
    """Evidence the adjudicator asked for before it could rule."""

    tasks: list[EvidenceTask]
    reason: str


class RunState(BaseModel):
    case: Case
    # Whose precedents the run searches; its own decision is saved under the same user.
    user_id: str
    # Cases whose precedents the search skips: this case, and the stored case a meeting
    # cut it from, so a run never reads its own answer back.
    exclude_case_ids: list[str] = Field(default_factory=list)
    intake: IntakeResult | None = None
    supervisor: SupervisorDecision | None = None
    findings: list[EvidenceFinding] = Field(default_factory=list)
    rounds: int = 0
    # Set by the adjudicator, cleared once an evidence round has run.
    evidence_request: EvidenceRequest | None = None
    evidence_requests: int = 0
    flags: list[str] = Field(default_factory=list)
    # Short case description and its embedding, kept so the runner can save the decision
    # as a precedent without embedding it again.
    description: str = ""
    embedding: list[float] | None = None
    precedents: list[Precedent] = Field(default_factory=list)
    decision: Decision | None = None


type Update = dict[str, Any]
type Node = Callable[[RunState], Awaitable[Update]]


def emit(node: str, kind: TraceKind, message: str, **payload: JsonValue) -> None:
    get_stream_writer()(TraceEvent(node=node, kind=kind, message=message, payload=payload))


def _failure_update(state: RunState, policy: Policy, reason: str) -> Update:
    tier = state.intake.action_class if state.intake else None
    flags = guards.add_flag(state.flags, guards.FLAG_AGENT_ERROR)

    return {"decision": guards.needs_review(reason, policy, tier=tier, flags=flags)}


def guarded(name: str, policy: Policy) -> Callable[[Node], Node]:
    """Retry a failing node, then turn the last failure into a needs_review decision.

    The retry lives here rather than in a LangGraph RetryPolicy: a node error that
    escapes the graph fails the whole evaluation instead of ending in needs_review.
    """

    def wrap(node: Node) -> Node:
        @wraps(node)
        async def run(state: RunState) -> Update:
            reason = ""

            for attempt in range(1, MAX_ATTEMPTS + 1):
                try:
                    return await node(state)
                except Exception as error:
                    logger.warning(
                        "%s failed on case %s (attempt %d of %d)",
                        name,
                        state.case.id,
                        attempt,
                        MAX_ATTEMPTS,
                        exc_info=True,
                    )
                    reason = f"{name} failed: {type(error).__name__}: {error}"
                    emit(name, TraceKind.ERROR, f"{reason} (attempt {attempt} of {MAX_ATTEMPTS})")

            return _failure_update(state, policy, f"{reason} ({MAX_ATTEMPTS} attempts)")

        return run

    return wrap
