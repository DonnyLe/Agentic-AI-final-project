"""Structured outputs the LLM roles must return. Field descriptions are prompt text.

Architecture
------------
    Each model is the schema passed to structured_call() [ai/llm.py] by one agent node.

    model               produced by                    consumed by
    IntakeResult        [ai/agents/intake.py]      --> RunState.intake: supervisor,
                                                       adjudicator, describe_case()
                                                       [ai/precedents.py]
    SupervisorDecision  [ai/agents/supervisor.py]  --> RunState.supervisor: routing
      evidence_tasks: list[EvidenceTask]               (graph.after_supervisor()), the
                                                       evidence node, escalate
    EvidenceReport      [ai/agents/evidence.py]    --> RunState.findings: supervisor,
      findings: list[EvidenceFinding]                  adjudicator
    AdjudicatorOutput   [ai/agents/adjudicator.py] --> check_adjudication(), decide()
      missing_evidence: list[EvidenceTask]             [ai/agents/guards.py] --> Decision
"""

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field

from kangaroo.models.case import Tier


class IntakeResult(BaseModel):
    """What the candidate action is and who proposed it."""

    action_class: Tier = Field(
        description="Tier of the candidate action itself, from the policy's tier table."
    )
    action_summary: str = Field(description="One sentence: what Kangaroo is about to do.")
    decisive_facts: str = Field(
        description=(
            "One or two plain sentences of what the meeting shows about this action: whether "
            "agreement was explicit and any objection answered, whether an owner or attendee "
            "was named or only implied, whether dates, tickets, approvals or test results "
            "were stated, and any cause or duplicate that was claimed. Facts only: no rule "
            "IDs, no verdict, no judgment of whether the action is allowed."
        )
    )
    proposers: list[str] = Field(
        description=(
            "Full names of the people who proposed or asked for this action: whoever first "
            "raised the issue or request it acts on, plus anyone who separately asked for it "
            "in their own words. Not someone who only reacts to what another person raised, "
            "e.g. 'okay, we should get that fixed' or 'sounds good'."
        )
    )
    cited_segment_ids: list[str] = Field(
        description="Segment IDs where someone proposes, asks for or agrees to this action."
    )
    proposed_in_meeting: bool = Field(
        default=True,
        description=(
            "False when no transcript line shows anyone proposing, asking for or agreeing to "
            "this action, for example when the issue it names never comes up."
        ),
    )
    third_party_dependency: str | None = Field(
        default=None,
        description="Third-party library or service blamed for a defect, if anyone blames one.",
    )
    ticket_ids: list[str] = Field(
        default_factory=list, description="Ticket IDs mentioned in the action or transcript."
    )


class EvidenceTask(StrEnum):
    DUPLICATE_SEARCH = "duplicate_search"
    TICKET_DETAILS = "ticket_details"
    DEPENDENCY_CHECK = "dependency_check"
    ROSTER_CHECK = "roster_check"
    TRANSCRIPT_CHECK = "transcript_check"
    AVAILABILITY_CHECK = "availability_check"
    CODE_CHANGE_CHECK = "code_change_check"


class SupervisorDecision(BaseModel):
    """The supervisor's next step for this case."""

    next_step: Literal["gather_evidence", "adjudicate", "escalate"] = Field(
        description=(
            "gather_evidence: run the listed evidence tasks. adjudicate: the evidence is "
            "enough for a decision. escalate: the case can't be settled; hold for a human."
        )
    )
    evidence_tasks: list[EvidenceTask] = Field(
        default_factory=list,
        description=(
            "Evidence tasks to run now (only with gather_evidence). Pick only what this case needs."
        ),
    )
    reason: str = Field(description="Short reason for this choice, citing the case.")


class EvidenceFinding(BaseModel):
    task: EvidenceTask
    status: Literal["confirmed", "possible", "not_found", "unresolved"] = Field(
        description=(
            "confirmed: evidence settles it; possible: partial match or support only; "
            "not_found: looked and found nothing; unresolved: could not check."
        )
    )
    summary: str = Field(description="What the evidence shows, in one or two sentences.")
    sources: list[str] = Field(
        default_factory=list, description="Evidence keys or ticket IDs the summary relies on."
    )
    excerpts: list[str] = Field(
        default_factory=list,
        description=(
            "Short verbatim quotes from the tool results that back the summary (a version, "
            "date, ticket title or status). Quote only what the decision needs."
        ),
    )


class EvidenceReport(BaseModel):
    """Findings from one evidence round."""

    findings: list[EvidenceFinding]


class AdjudicatorOutput(BaseModel):
    """The policy decision for the candidate action."""

    verdict: Literal["no_violation", "violation", "needs_evidence", "needs_review"] = Field(
        description=(
            "violation if carrying out the candidate action exactly as written would break any "
            "rule; no_violation if it complies; needs_evidence if a specific evidence task that "
            "hasn't run yet would settle it; needs_review only if no more evidence can settle it."
        )
    )
    missing_evidence: list[EvidenceTask] = Field(
        default_factory=list,
        description="With needs_evidence only: the evidence tasks that would settle the case.",
    )
    broken_rule_ids: list[str] = Field(
        default_factory=list, description="Every broken rule ID, e.g. ['R2.3']. Empty if none."
    )
    rationale: str = Field(description="Two to four sentences tying the evidence to the rules.")
    cited_segment_ids: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(
        default_factory=list, description="Evidence keys or ticket IDs relied on."
    )
