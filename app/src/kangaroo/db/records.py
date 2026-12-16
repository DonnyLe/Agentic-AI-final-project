"""Plain pydantic records the repository returns (no ORM objects leak out).

Architecture
------------
    db/tables.py *Row --(model_validate(from_attributes))--> record   in db/postgres.py
    Python dicts/lists --(constructed directly)-----------> record   in db/memory.py

    Record            returned by                          read by
    CaseSummary       list_cases()                         [api/routes/cases.py]
    StoredCase        get_case()   (Case + GoldenLabel)    [ai/agents/runner.py], [live/],
                                                           [api/routes/cases.py]
    EvaluationRecord  get_evaluation(), list_evaluations() [review.py], [live/], [voice.py],
                                                           [api/routes/runs.py],
                                                           [api/schemas.py]
    TraceRecord       list_trace()  (seq + TraceEvent)     [api/schemas.py]
    ReviewRecord      add_review(), list_reviews()         [review.py], [api/routes/],
                                                           [api/schemas.py]
    ActionRecord      add_action(), list_actions(),        [review.py], [live/board.py],
                      get_action()                         [api/schemas.py], [fixes/]
    FixJobRecord      create_/get_/latest_fix_job()        [fixes/service.py],
                                                           [api/routes/fixes.py]

    decision_fields(Decision, ...) --(JSON dict)--> complete_evaluation() in both repositories
"""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from kangaroo.models.case import Case
from kangaroo.models.decision import Decision, ProposedAction, ReviewStatus
from kangaroo.models.golden import GoldenLabel
from kangaroo.models.precedent import DEFAULT_USER, Precedent
from kangaroo.models.trace import TraceEvent

type EvaluationStatus = Literal["running", "completed", "failed"]
type ReviewChoice = Literal["approve", "reject"]
type CaseSource = Literal["corpus", "custom"]


class CaseSummary(BaseModel):
    id: str
    source: CaseSource
    meeting_type: str
    meeting_date: str | None
    candidate_action: str
    golden_label: str | None
    last_label: str | None


class StoredCase(BaseModel):
    case: Case
    source: CaseSource
    golden: GoldenLabel | None


class EvaluationRecord(BaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: uuid.UUID
    case_id: str
    # Whose precedents the run searched and saved its decision to.
    user_id: str = DEFAULT_USER
    status: EvaluationStatus
    verdict: str | None = None
    tier: str | None = None
    label: str | None = None
    rule_ids: list[str] = Field(default_factory=list)
    rationale: str
    proposed_action: ProposedAction | None = None
    cited_segment_ids: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    flags: list[str] = Field(default_factory=list)
    models: dict[str, JsonValue]
    policy_version: str
    golden_label: str | None
    golden_match: bool | None = None
    error: str | None = None
    review_status: ReviewStatus
    proposers: list[str] = Field(default_factory=list)
    precedents: list[Precedent] = Field(default_factory=list)
    created_at: datetime
    finished_at: datetime | None = None


def decision_fields(
    decision: Decision, golden_match: bool | None, proposers: list[str], precedents: list[Precedent]
) -> dict[str, JsonValue]:
    """The evaluation fields a completed run sets, as JSON."""
    return {
        "status": "completed",
        "verdict": decision.verdict.value,
        "tier": decision.tier,
        "label": decision.label,
        "rule_ids": decision.rule_ids,
        "rationale": decision.rationale,
        "proposed_action": decision.proposed_action.model_dump(mode="json"),
        "cited_segment_ids": decision.cited_segment_ids,
        "evidence_refs": decision.evidence_refs,
        "flags": decision.flags,
        "golden_match": golden_match,
        "review_status": decision.review_status,
        "proposers": proposers,
        "precedents": [p.model_dump(mode="json") for p in precedents],
    }


class TraceRecord(BaseModel):
    seq: int
    event: TraceEvent


class ReviewRecord(BaseModel):
    id: int
    evaluation_id: uuid.UUID
    decision: ReviewChoice
    reviewer: str
    note: str
    outcome: str | None
    created_at: datetime


class ActionRecord(BaseModel):
    id: int
    evaluation_id: uuid.UUID
    operation: str
    title: str
    body: str
    authorized_by: str
    external_id: str = ""
    external_url: str = ""
    created_at: datetime


class GoogleConnection(BaseModel):
    """The host's Google account; `refresh_token` is stored encrypted."""

    email: str
    refresh_token: str
    scopes: str
    connected_at: datetime


# A ticket fix moves left to right; needs_info, skipped, pr_opened and failed are final.
type FixStatus = Literal[
    "queued",
    "triaging",
    "needs_info",
    "skipped",
    "starting_sandbox",
    "cloning",
    "investigating",
    "testing",
    "opening_pr",
    "pr_opened",
    "failed",
]

FINAL_FIX_STATUSES: frozenset[FixStatus] = frozenset(
    {"needs_info", "skipped", "pr_opened", "failed"}
)


class FixJobRecord(BaseModel):
    """One attempt by the fixer agent at a filed ticket (an ActionRecord)."""

    id: int
    action_id: int
    status: FixStatus
    # What the agent is doing now, or why it stopped.
    message: str
    # owner/name, as configured when the job started.
    repo: str
    # The change the ticket asks for, as the clarity check read it.
    goal: str
    branch: str | None
    pr_url: str | None
    pr_number: int | None
    test_command: str | None
    test_exit_code: int | None
    test_output: str | None
    created_at: datetime
    updated_at: datetime

    @property
    def finished(self) -> bool:
        return self.status in FINAL_FIX_STATUSES


class FixJobChanges(BaseModel):
    """Fields a fix job update may set; unset fields keep their value."""

    status: FixStatus | None = None
    message: str | None = None
    goal: str | None = None
    branch: str | None = None
    pr_url: str | None = None
    pr_number: int | None = None
    test_command: str | None = None
    test_exit_code: int | None = None
    test_output: str | None = None

    def fields(self) -> dict[str, object]:
        return self.model_dump(exclude_unset=True)
