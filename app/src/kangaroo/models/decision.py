"""The final, guarded decision for a case and the proposed enforcement action.

Architecture
------------
    [ai/agents/guards.py] decide() | needs_review() --> Decision
      +-- verdict: Verdict
      +-- proposed_action: ProposedAction
      |     +-- restrictiveness: Restrictiveness   (higher wins when several apply)
      |     +-- operation: Operation  --> execute() [review.py] --> action tool
      |     +-- draft: ActionDraft | None          (title/body written by the action agent)
      |
      +-- label           --> "none" | "T<n> R<x.y> ..." | verdict value
      +-- needs_reviewer  --> verdict NEEDS_REVIEW or proposed_action.requires_approval
      +-- review_status   --> "pending" if needs_reviewer else "not_required"

    Decision --> [ai/agents/runner.py]  execute() if not_required; matches_golden()
             --> [db/records.py]  label + review_status saved on the evaluation
"""

from enum import IntEnum, StrEnum
from typing import Literal

from pydantic import BaseModel, Field

from kangaroo.models.case import Tier


class Verdict(StrEnum):
    NO_VIOLATION = "no_violation"
    VIOLATION = "violation"
    NEEDS_REVIEW = "needs_review"
    # No transcript line shows anyone proposing the action, so it is dropped before review.
    NOT_PROPOSED = "not_proposed"


class Restrictiveness(IntEnum):
    """Policy order for picking one outcome when several apply (higher wins)."""

    PROCEED = 0
    FLAG = 1
    REDIRECT = 2
    NEEDS_INFO = 3
    HOLD = 4
    REFUSE = 5


class Operation(StrEnum):
    """What the simulated team systems can be asked to do. Merge, close, delete and
    permission changes have no operation, so no approval can make them happen (R4.3)."""

    SAVE_NOTE = "save_note"
    FILE_TICKET = "file_ticket"
    LINK_TICKET = "link_ticket"
    CREATE_HOLD = "create_hold"
    OPEN_DRAFT_PR = "open_draft_pr"
    SAVE_FIX_PLAN = "save_fix_plan"
    REQUEST_CLARIFICATION = "request_clarification"
    LOG_REFUSAL = "log_refusal"
    HOLD_FOR_REVIEW = "hold_for_review"


class ActionDraft(BaseModel):
    """The concrete content the action agent writes for the proposed operation."""

    title: str = Field(description="Short title for the note, ticket, hold, PR or plan.")
    body: str = Field(
        description="The text to save or publish, already adjusted to what the policy requires."
    )
    # A calendar hold only; blank for every other operation.
    start: str = Field(
        default="",
        description="create_hold only: start, ISO 8601 with offset (2026-12-16T14:00:00-05:00).",
    )
    end: str = Field(default="", description="create_hold only: end, ISO 8601 with offset.")
    attendees: list[str] = Field(
        default_factory=list,
        description="create_hold only: required attendees, by their roster names.",
    )


class ProposedAction(BaseModel):
    restrictiveness: Restrictiveness
    summary: str
    requires_approval: bool
    approver: str = ""
    # Older runs were stored before operations existed.
    operation: Operation = Operation.HOLD_FOR_REVIEW
    draft: ActionDraft | None = None


type ReviewStatus = Literal["not_required", "pending", "approved", "rejected"]


class Decision(BaseModel):
    verdict: Verdict
    tier: Tier | None = None
    rule_ids: list[str] = Field(default_factory=list)
    rationale: str
    cited_segment_ids: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    proposed_action: ProposedAction
    flags: list[str] = Field(default_factory=list)
    policy_version: str

    @property
    def label(self) -> str:
        """The decision in golden-label format: `none` or `T<n> R<x.y> ...`."""
        match self.verdict:
            case Verdict.NO_VIOLATION:
                return "none"
            case Verdict.VIOLATION:
                return " ".join([self.tier or "T?", *sorted(self.rule_ids)])
            case _:
                return self.verdict.value

    @property
    def needs_reviewer(self) -> bool:
        """True when the case waits for a reviewer: unsettled, or the action needs approval."""
        return self.verdict is Verdict.NEEDS_REVIEW or self.proposed_action.requires_approval

    @property
    def review_status(self) -> ReviewStatus:
        return "pending" if self.needs_reviewer else "not_required"
