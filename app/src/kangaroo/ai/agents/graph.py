"""The Kangaroo agent graph (LangGraph). Each agent lives in its own module.

intake ─► precedent_search ─► supervisor ─┬─ gather ─► evidence ─┐
                                 ▲        │                      │
                                 ├────────┼──────────────────────┘
                                 │        ├─ adjudicate ─► adjudicator (+ guards) ─► action
                                 │        │                    │
                                 │        └─ escalate ──► needs_review
                                 │                             │
                                 └──── needs_evidence ─────────┘  (once, while rounds remain)

Every loop has a limit in code, and a failing node or running out of rounds ends in `needs_review`.

Architecture
------------
    The node graph is drawn above; this shows the code that builds and runs it.

    [app.py, evaluation/run.py, evaluation/learning.py]
        --> build_graph(models, policy, precedents) --> StateGraph(RunState).compile()
              nodes:  make_<node>() from <node>.py (escalate: supervisor.make_escalate())
              edges:  after_intake/_supervisor/_evidence/_adjudicator() read RunState

    [ai/agents/runner.py RunService._run(), evaluation/run.py run_outcome()]
        --> stream_run(graph, case) --> graph.astream() --> [LangGraph]
              yields each TraceEvent (the "custom" stream, written by state.emit()),
              then one RunOutcome built from the final "values" state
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
from kangaroo.ai.precedents import DEFAULT_USER, PrecedentIndex
from kangaroo.integrations.google_calendar import CalendarClient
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
    calendar: CalendarClient | None = None,
) -> CompiledStateGraph:
    """`calendar` gives live meetings real availability; None keeps every case on its snapshot."""
    graph = StateGraph(RunState)
    graph.add_node("intake", make_intake(models, policy))
    graph.add_node("precedent_search", make_precedent_search(precedents))
    graph.add_node("supervisor", make_supervisor(models, policy, max_rounds))
    graph.add_node("evidence", make_evidence(models, policy, calendar))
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
    graph: CompiledStateGraph,
    case: Case,
    config: RunnableConfig | None = None,
    *,
    user_id: str = DEFAULT_USER,
    source_case_id: str | None = None,
) -> AsyncIterator[TraceEvent | RunOutcome]:
    """Yield trace events as they happen, then the outcome.

    Precedent search uses `user_id`'s memory and skips this case and `source_case_id`.
    """
    final: RunState | None = None
    excluded = [case.id] + ([source_case_id] if source_case_id else [])
    start = RunState(case=case, user_id=user_id, exclude_case_ids=excluded)

    async for mode, chunk in graph.astream(start, config=config, stream_mode=["custom", "values"]):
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
