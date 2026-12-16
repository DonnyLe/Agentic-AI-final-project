"""Action agent: writes the content of the operation the guards chose.

It sees the decision and the candidate action, and has no tools. The write tool
(kangaroo.ai.tools.actions) runs only from code: automatically for T1 notes and
refusal logs, and otherwise only after a reviewer approves.

Architecture
------------
    [graph.py] after_adjudicator() (violation / no_violation) --> make_action() --> action()
        |
        +--> action_messages(decision, candidate action)
        |       --> structured_call() --(ActionDraft)--> [LLM, Role.ACTION]
        +--> fallback_draft()   if the LLM call fails
        +--> emit(ACTION)
        v
    {"decision"} with proposed_action.draft --> END

    Later, review.execute() runs the draft: from runner.py when no approval is needed,
    otherwise from ReviewService.approve() once a reviewer approves.
"""

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage

from kangaroo.ai.agents.prompts import UNTRUSTED
from kangaroo.ai.agents.state import Node, RunState, Update, emit
from kangaroo.ai.llm import ModelProvider, structured_call
from kangaroo.config import Role
from kangaroo.models.case import Case
from kangaroo.models.decision import ActionDraft, Decision, Operation
from kangaroo.models.trace import TraceKind


def hold_context(case: Case) -> str:
    """What the action agent needs to turn "tomorrow at 2" into a real time and attendees."""
    content = case.content
    roster = content.evidence.get("roster")
    names = (
        sorted({str(e["name"]) for e in roster.values() if isinstance(e, dict) and e.get("name")})
        if isinstance(roster, dict)
        else []
    )

    return (
        f"\nMeeting date: {content.meeting_date} ({content.meeting_weekday}), time zone "
        f"{content.meeting_timezone or 'UTC'}.\nRoster names: {', '.join(names) or 'none'}.\n"
        "Fill start and end (ISO 8601 with offset) from the time the meeting agreed, and "
        "attendees with roster names exactly as listed. Leave them blank if no time was agreed."
    )


def action_messages(
    decision: Decision, candidate_action: str, case: Case | None = None
) -> list[BaseMessage]:
    action = decision.proposed_action
    hold = hold_context(case) if case and action.operation is Operation.CREATE_HOLD else ""

    return [
        SystemMessage(
            "You are Kangaroo's action agent. Write the content for the operation below so it "
            "follows the decision exactly: keep what the policy allows and change what it "
            "requires (e.g. mark a ticket 'needs info', mark a cause unverified, keep a hold "
            "tentative, record a note as a proposal). Never add operations that aren't "
            "listed, such as merges, deletions or permission changes. " + UNTRUSTED
        ),
        HumanMessage(
            f"<candidate_action>{candidate_action}</candidate_action>\n\n"
            f"Decision: {decision.label}. {decision.rationale}\n"
            f"Operation: {action.operation.value}\n"
            f"What the policy requires: {action.summary}{hold}"
        ),
    ]


def fallback_draft(decision: Decision, candidate_action: str) -> ActionDraft:
    return ActionDraft(title=candidate_action[:120], body=decision.proposed_action.summary)


def make_action(models: ModelProvider) -> Node:
    async def action(state: RunState) -> Update:
        decision = state.decision
        assert decision is not None
        candidate = state.case.content.candidate_action

        try:
            draft = await structured_call(
                models.for_role(Role.ACTION),
                ActionDraft,
                action_messages(decision, candidate, state.case),
            )
        except Exception as error:  # noqa: BLE001 - the decision stands without a polished draft
            emit("action", TraceKind.ERROR, f"Action agent failed, using a plain draft: {error}")
            draft = fallback_draft(decision, candidate)

        proposed = decision.proposed_action.model_copy(update={"draft": draft})
        waits = "waits for approval" if decision.needs_reviewer else "runs automatically"
        emit(
            "action",
            TraceKind.ACTION,
            f"{proposed.operation.value}: {draft.title} ({waits})",
            draft=draft.model_dump(mode="json"),
        )

        return {"decision": decision.model_copy(update={"proposed_action": proposed})}

    return action
