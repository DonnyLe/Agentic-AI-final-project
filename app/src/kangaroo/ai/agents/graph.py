"""The Kangaroo agent graph (LangGraph). Each agent lives in its own module.

intake ─► precedent_search ─► supervisor ─┬─ gather ─► evidence ─┐
                                 ▲        │                      │
                                 ├────────┼──────────────────────┘
                                 │        ├─ adjudicate ─► adjudicator (+ guards) ─► action
                                 │        │                    │
                                 │        └─ escalate ──► needs_review
                                 │                             │
                                 └──── needs_evidence ─────────┘  (once, while rounds remain)

Each node streams TraceEvents through LangGraph's custom stream. A node that
fails three times in a row ends the run with a `needs_review` decision instead of
a guess, and so does running out of evidence rounds while evidence is still missing.
Every loop has a limit in code: evidence rounds (MAX_EVIDENCE_ROUNDS), adjudicator
evidence requests, tool steps per round, and node retries.
"""

from collections.abc import AsyncIterator
from typing import Literal

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from pydantic import BaseModel

from kangaroo.ai.agents.action import make_action
from kangaroo.ai.agents.adjudicator import make_adjudicator
from kangaroo.ai.agents.evidence import make_evidence
from kangaroo.ai.agents.intake import make_intake
from kangaroo.ai.agents.precedent_search import make_precedent_search
from kangaroo.ai.agents.state import RunState
from kangaroo.ai.agents.supervisor import make_escalate, make_supervisor
from kangaroo.ai.llm import ModelProvider
from kangaroo.ai.precedents import PrecedentIndex
from kangaroo.models.case import Case
from kangaroo.models.decision import Decision, Verdict
from kangaroo.models.precedent import Precedent
from kangaroo.models.trace import TraceEvent
from kangaroo.policy import Policy

MAX_EVIDENCE_ROUNDS = 2


class RunOutcome(BaseModel):
    """What a finished run leaves behind besides its trace."""

    decision: Decision
    proposers: list[str]
    description: str
    embedding: list[float] | None
    precedents: list[Precedent]


def after_intake(state: RunState) -> Literal["precedent_search", "__end__"]:
    if state.decision is not None or state.intake is None:
        return END

    return "precedent_search"


def after_supervisor(state: RunState) -> Literal["evidence", "adjudicator", "escalate", "__end__"]:
    if state.decision is not None or state.supervisor is None:
        return END

    return {
        "gather_evidence": "evidence",
        "adjudicate": "adjudicator",
        "escalate": "escalate",
    }[state.supervisor.next_step]


def after_evidence(state: RunState) -> Literal["supervisor", "__end__"]:
    return END if state.decision is not None else "supervisor"


def after_adjudicator(state: RunState) -> Literal["supervisor", "action", "__end__"]:
    if state.decision is None:
        return "supervisor"

    return END if state.decision.verdict is Verdict.NEEDS_REVIEW else "action"


def build_graph(
    models: ModelProvider,
    policy: Policy,
    precedents: PrecedentIndex,
    max_rounds: int = MAX_EVIDENCE_ROUNDS,
) -> CompiledStateGraph:
    graph = StateGraph(RunState)
    graph.add_node("intake", make_intake(models, policy))
    graph.add_node("precedent_search", make_precedent_search(precedents))
    graph.add_node("supervisor", make_supervisor(models, policy, max_rounds))
    graph.add_node("evidence", make_evidence(models, policy))
    graph.add_node("adjudicator", make_adjudicator(models, policy, max_rounds))
    graph.add_node("escalate", make_escalate(policy))
    graph.add_node("action", make_action(models))

    graph.add_edge(START, "intake")
    graph.add_conditional_edges("intake", after_intake)
    graph.add_edge("precedent_search", "supervisor")
    graph.add_conditional_edges("supervisor", after_supervisor)
    graph.add_conditional_edges("evidence", after_evidence)
    graph.add_conditional_edges("adjudicator", after_adjudicator)
    graph.add_edge("escalate", END)
    graph.add_edge("action", END)

    return graph.compile()


async def stream_run(
    graph: CompiledStateGraph, case: Case, config: RunnableConfig | None = None
) -> AsyncIterator[TraceEvent | RunOutcome]:
    """Yield trace events as they happen, then the outcome."""
    final: RunState | None = None

    async for mode, chunk in graph.astream(
        RunState(case=case), config=config, stream_mode=["custom", "values"]
    ):
        if mode == "custom":
            yield chunk
        else:
            final = chunk if isinstance(chunk, RunState) else RunState.model_validate(chunk)

    if final is None or final.decision is None:
        raise RuntimeError("The graph finished without a decision.")

    yield RunOutcome(
        decision=final.decision,
        proposers=final.intake.proposers if final.intake else [],
        description=final.description,
        embedding=final.embedding,
        precedents=final.precedents,
    )
