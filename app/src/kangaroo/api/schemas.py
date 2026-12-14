"""Request and response bodies for the HTTP API."""

import uuid
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from kangaroo.db.records import (
    ActionRecord,
    EvaluationRecord,
    ReviewChoice,
    ReviewRecord,
    TraceRecord,
)
from kangaroo.live.board import Participant
from kangaroo.models.case import CaseContent
from kangaroo.policy import Rule


class Health(BaseModel):
    ok: bool


class NewCase(BaseModel):
    content: CaseContent


class StartRun(BaseModel):
    case_id: str


class RunStarted(BaseModel):
    evaluation_id: uuid.UUID


class StartBatch(BaseModel):
    case_ids: list[str] = Field(min_length=1, max_length=50)


class BatchStarted(BaseModel):
    evaluation_ids: list[uuid.UUID]


class RunDetail(BaseModel):
    evaluation: EvaluationRecord
    trace: list[TraceRecord]
    reviews: list[ReviewRecord]
    actions: list[ActionRecord]


class NewReview(BaseModel):
    decision: ReviewChoice
    reviewer: str = Field(min_length=1, max_length=128)
    # With reject: the reason for the outcome the reviewer chose (required).
    note: str = Field(default="", max_length=2000)
    # With reject: the correct outcome, `none` or a tier and its rules, e.g. `T2 R2.2`.
    outcome: str | None = Field(default=None, max_length=64)


class PolicyView(BaseModel):
    version: str
    rules: list[Rule]
    markdown: str


class VoiceSessionRequest(BaseModel):
    evaluation_id: uuid.UUID
    # Who might answer: one approver, or (auto-ask) everyone at the laptop. Only those the
    # policy lets decide this run end up in the session.
    approver: str = Field(default="", max_length=128)
    approvers: list[Annotated[str, StringConstraints(max_length=128)]] = Field(
        default_factory=list, max_length=20
    )


class VoiceSession(BaseModel):
    signed_url: str
    # Start the ElevenLabs conversation with these as its dynamic variables.
    dynamic_variables: dict[str, str]


class VoiceDecision(BaseModel):
    """The webhook tool's body. The token, not the model, says which run this decides."""

    session_token: str
    decision: ReviewChoice
    reason: str = Field(default="", max_length=2000)
    # Who is deciding, when the session named several people.
    approver: str = Field(default="", max_length=128)


class VoiceDecisionResult(BaseModel):
    recorded: bool
    decision: ReviewChoice
    message: str


class StartMeeting(BaseModel):
    # A stored case whose transcript is replayed as a live meeting.
    case_id: str
    delay_seconds: float = Field(default=2.0, ge=0, le=30)


class MeetingStarted(BaseModel):
    meeting_id: str


class StartLiveMeeting(BaseModel):
    # A stored case whose roster and tickets stand in for the team's systems. None starts
    # from a blank ticket board.
    evidence_case_id: str | None = None
    # Who is at the laptop, with their roles; a blank board's roster comes from them.
    participants: list[Participant] = Field(default_factory=list, max_length=20)


class NewSegment(BaseModel):
    speaker: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
