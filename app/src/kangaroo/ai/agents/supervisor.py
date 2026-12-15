"""Supervisor agent: picks the next step (gather evidence, adjudicate or escalate).

Architecture
------------
    [graph.py] build_graph()
        |
        +--> make_supervisor() --> supervisor()   (wrapped by state.guarded)
        |       |
        |       +--> supervisor_messages() --> prompts.render_case(), prompts.rules_text()
        |       |       +--> _asked_text()   (the adjudicator's EvidenceRequest, if any)
        |       +--> structured_call() --(SupervisorDecision)--> [LLM, Role.SUPERVISOR]
        |       +--> _enforce_limits()   gather at max_rounds --> escalate (+ flag);
        |       |                        gather with no tasks --> adjudicate
        |       +--> guards.add_flag(), state.emit(ROUTE)
        |       v
        |    {"supervisor", "flags"} --> graph.after_supervisor()
        |                                  --> evidence | adjudicator | escalate
        |
        +--> make_escalate() --> escalate()
                +--> guards.needs_review() --> {"decision"} --> END
                +--> state.emit(DECISION)
"""

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage

from kangaroo.ai.agents import guards
from kangaroo.ai.agents.prompts import EVIDENCE_TASKS, UNTRUSTED, render_case, rules_text
from kangaroo.ai.agents.state import (
    EvidenceRequest,
    Node,
    RunState,
    Update,
    emit,
    guarded,
)
from kangaroo.ai.llm import ModelProvider, structured_call
from kangaroo.config import Role
from kangaroo.models.agent_io import EvidenceFinding, IntakeResult, SupervisorDecision
from kangaroo.models.case import Case
from kangaroo.models.trace import TraceKind
from kangaroo.policy import Policy

_SYSTEM = (
    "You are the supervisor of Kangaroo. Decide the next step for this case: gather "
    "only the evidence this case needs, adjudicate once the evidence is enough, or "
    f"escalate if it can't be settled. Evidence tasks:\n{EVIDENCE_TASKS}\n"
    "T1 records are settled from the transcript alone, so for T1 choose adjudicate "
    "unless a specific segment must be re-read. For T3 holds, check the roster and "
    "availability. For T4 code changes, read the linked ticket and the code change, and "
    "the roster when the approver matters. Ask for dependency_check only when "
    "someone blames a third-party library or service. Escalate only when required "
    "evidence is missing or contradictory or a needed person or ticket can't be "
    "identified. A case that already looks like a policy violation is not a reason to "
    "escalate: that's the adjudicator's decision, so choose adjudicate. " + UNTRUSTED
)


def _asked_text(request: EvidenceRequest | None) -> str:
    if request is None:
        return ""

    return (
        "\n\nThe adjudicator couldn't rule yet and asked for: "
        f"{', '.join(task.value for task in request.tasks)}. Its reason: {request.reason}\n"
        "Gather that evidence unless the findings above already cover it."
    )


def supervisor_messages(
    case: Case,
    intake: IntakeResult,
    policy: Policy,
    findings: list[EvidenceFinding],
    rounds: int,
    max_rounds: int,
    request: EvidenceRequest | None = None,
) -> list[BaseMessage]:
    gathered = "\n".join(f"- {f.task}: {f.status}. {f.summary}" for f in findings) or "none yet"

    return [
        SystemMessage(_SYSTEM),
        HumanMessage(
            f"{render_case(case)}\n\n"
            f"Intake: {intake.model_dump_json()}\n\n"
            f"Policy rules for {intake.action_class}:\n{rules_text(policy, intake.action_class)}"
            f"\n\nEvidence gathered so far:\n{gathered}\n\n"
            f"Evidence rounds used: {rounds} of {max_rounds}.{_asked_text(request)}"
        ),
    ]


def _enforce_limits(
    decision: SupervisorDecision, rounds: int, max_rounds: int
) -> tuple[SupervisorDecision, str, str | None]:
    """The decision after the round limit and empty task lists, a note, and a flag to add."""
    if decision.next_step != "gather_evidence":
        return decision, "", None

    if rounds >= max_rounds:
        wanted = ", ".join(task.value for task in decision.evidence_tasks)
        reason = f"Evidence still missing after {max_rounds} rounds ({wanted}). {decision.reason}"
        escalated = decision.model_copy(
            update={"next_step": "escalate", "evidence_tasks": [], "reason": reason}
        )
        note = f"Evidence round limit ({max_rounds}) reached with evidence still missing."

        return escalated, note, guards.FLAG_EVIDENCE_INCOMPLETE

    if not decision.evidence_tasks:
        note = "No evidence tasks given; adjudicating."

        return decision.model_copy(update={"next_step": "adjudicate"}), note, None

    return decision, "", None


def make_supervisor(models: ModelProvider, policy: Policy, max_rounds: int) -> Node:
    @guarded("supervisor", policy)
    async def supervisor(state: RunState) -> Update:
        assert state.intake is not None
        decision = await structured_call(
            models.for_role(Role.SUPERVISOR),
            SupervisorDecision,
            supervisor_messages(
                state.case,
                state.intake,
                policy,
                state.findings,
                state.rounds,
                max_rounds,
                state.evidence_request,
            ),
        )
        decision, note, flag = _enforce_limits(decision, state.rounds, max_rounds)
        flags = guards.add_flag(state.flags, flag) if flag else state.flags

        emit(
            "supervisor",
            TraceKind.ROUTE,
            f"{decision.next_step}: {decision.reason}" + (f" ({note})" if note else ""),
            next_step=decision.next_step,
            evidence_tasks=[task.value for task in decision.evidence_tasks],
            round=state.rounds,
        )

        return {"supervisor": decision, "flags": flags}

    return supervisor


def make_escalate(policy: Policy) -> Node:
    async def escalate(state: RunState) -> Update:
        reason = state.supervisor.reason if state.supervisor else "Escalated."
        tier = state.intake.action_class if state.intake else None
        decision = guards.needs_review(reason, policy, tier=tier, flags=state.flags)

        emit("supervisor", TraceKind.DECISION, f"Escalated: {reason}", label=decision.label)

        return {"decision": decision}

    return escalate
