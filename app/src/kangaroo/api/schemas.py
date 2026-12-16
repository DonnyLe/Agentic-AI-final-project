"""Request and response bodies for the HTTP API."""

import uuid
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, StringConstraints, field_validator

from kangaroo.db.records import (
    ActionRecord,
    EvaluationRecord,
    ReviewChoice,
    ReviewRecord,
    TraceRecord,
)
from kangaroo.live.board import Participant
from kangaroo.models.case import CaseContent
from kangaroo.policy import Rule, TierInfo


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
    tiers: list[TierInfo]
    markdown: str
    # Model ID per agent role the server is running with now (not a past run's).
    models: dict[str, str]


class VoiceSessionRequest(BaseModel):
    evaluation_id: uuid.UUID
    # Only those the policy lets decide this run end up in the session.
    approvers: list[Annotated[str, StringConstraints(max_length=128)]] = Field(
        default_factory=list, max_length=20
    )


class VoiceSession(BaseModel):
    signed_url: str
    # Start the ElevenLabs conversation with these as its dynamic variables.
    dynamic_variables: dict[str, str]


class StartMeeting(BaseModel):
    case_id: str
    delay_seconds: float = Field(default=2.0, ge=0, le=30)


class MeetingStarted(BaseModel):
    meeting_id: str


class StartLiveMeeting(BaseModel):
    # A stored case whose roster and tickets stand in for the team's systems. None starts a
    # blank board, whose roster is the participants.
    evidence_case_id: str | None = None
    participants: list[Participant] = Field(default_factory=list, max_length=20)
    # The host's IANA time zone (the browser's), so "tomorrow at 2" means their 2pm.
    timezone: str | None = Field(default=None, max_length=64)

    @field_validator("timezone")
    @classmethod
    def known_zone(cls, value: str | None) -> str | None:
        if value is None:
            return None

        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise ValueError(f"Unknown time zone {value!r}.") from error

        return value


class NewSegment(BaseModel):
    speaker: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class RepoSettingsView(BaseModel):
    # owner/name, or None when no repository is set.
    repo: str | None
    base_branch: str | None
    updated_by: str
    # Server settings ticket fixes still need (e.g. GITHUB_APP_ID); empty when ready.
    missing: list[str]
    # Where to install Kangaroo's GitHub App on a repo; None without GITHUB_APP_SLUG.
    install_url: str | None


class RepoSettingsUpdate(BaseModel):
    # owner/name or a github.com URL.
    repo: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    # Blank: the repository's default branch.
    base_branch: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ""
