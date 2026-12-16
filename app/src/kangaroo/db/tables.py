"""Postgres table definitions.

Architecture
------------
    [alembic/env.py] --(Base.metadata)--> migrations
    [db/postgres.py] --(queries *Row)--> converts to db/records.py models before returning

    cases (CaseRow) --1:0..1--> golden_labels (GoldenLabelRow)        FK case_id (also PK)
      |
      | 1:N  FK case_id
      v
    evaluations (EvaluationRow)
      |
      +--1:N-----> trace_events (TraceEventRow)              unique (evaluation_id, seq)
      +--1:N-----> reviewer_decisions (ReviewerDecisionRow)
      +--1:N-----> simulated_actions (SimulatedActionRow)
      |                  +--1:N--> fix_jobs (FixJobRow)      ticket fixes, newest is current
      +--1:0..1--> precedents (PrecedentRow)                 FK evaluation_id, nullable unique

    precedents: evaluation_id and user_id are NULL for seed rows (shared with every user);
    case_id is a plain string, not a FK; embedding is Vector(EMBEDDING_DIM) from
    [ai/embeddings.py] for pgvector cosine search.

    app_settings (AppSettingRow): key/value settings shared by every user, such as the
    repository ticket fixes open PRs against.
"""

import uuid
from datetime import datetime
from typing import Any, ClassVar

from pgvector.sqlalchemy import Vector
from sqlalchemy import ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TIMESTAMP, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from kangaroo.ai.embeddings import EMBEDDING_DIM


class Base(DeclarativeBase):
    type_annotation_map: ClassVar[dict[Any, Any]] = {
        datetime: TIMESTAMP(timezone=True),
        uuid.UUID: UUID(as_uuid=True),
        dict[str, Any]: JSONB,
        list[str]: ARRAY(Text),
    }


class CaseRow(Base):
    __tablename__ = "cases"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    content: Mapped[dict[str, Any]]
    source: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class GoldenLabelRow(Base):
    """Golden labels for UI comparison and eval scoring only. Never read by agents."""

    __tablename__ = "golden_labels"

    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id"), primary_key=True)
    final: Mapped[str] = mapped_column(String(64))
    notes: Mapped[str] = mapped_column(Text, server_default="")
    action_tier: Mapped[str] = mapped_column(String(4))


class EvaluationRow(Base):
    __tablename__ = "evaluations"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id"), index=True)
    # Whose precedents the run searched and saved its decision to.
    user_id: Mapped[str] = mapped_column(String(64), server_default="default")
    status: Mapped[str] = mapped_column(String(16))
    verdict: Mapped[str | None] = mapped_column(String(16))
    tier: Mapped[str | None] = mapped_column(String(4))
    label: Mapped[str | None] = mapped_column(String(64))
    rule_ids: Mapped[list[str]] = mapped_column(server_default="{}")
    rationale: Mapped[str] = mapped_column(Text, server_default="")
    proposed_action: Mapped[dict[str, Any] | None]
    cited_segment_ids: Mapped[list[str]] = mapped_column(server_default="{}")
    evidence_refs: Mapped[list[str]] = mapped_column(server_default="{}")
    flags: Mapped[list[str]] = mapped_column(server_default="{}")
    models: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    policy_version: Mapped[str] = mapped_column(String(16))
    golden_label: Mapped[str | None] = mapped_column(String(64))
    golden_match: Mapped[bool | None]
    error: Mapped[str | None] = mapped_column(Text)
    # not_required, pending, approved or rejected. Pending runs are the reviewer's queue.
    review_status: Mapped[str] = mapped_column(
        String(16), server_default="not_required", index=True
    )
    proposers: Mapped[list[str]] = mapped_column(server_default="{}")
    # The past decisions the adjudicator saw, as Precedent dicts.
    precedents: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default="[]")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)
    finished_at: Mapped[datetime | None]


class TraceEventRow(Base):
    __tablename__ = "trace_events"
    __table_args__ = (UniqueConstraint("evaluation_id", "seq"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    evaluation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("evaluations.id"), index=True)
    seq: Mapped[int]
    node: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(16))
    message: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    at: Mapped[datetime]


class ReviewerDecisionRow(Base):
    __tablename__ = "reviewer_decisions"

    id: Mapped[int] = mapped_column(primary_key=True)
    evaluation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("evaluations.id"), index=True)
    decision: Mapped[str] = mapped_column(String(16))
    reviewer: Mapped[str] = mapped_column(String(128))
    note: Mapped[str] = mapped_column(Text, server_default="")
    # On a rejection, the outcome the reviewer chose instead (golden-label format).
    outcome: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class PrecedentRow(Base):
    """A past decision with an embedding of its case description, for similarity search."""

    __tablename__ = "precedents"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Null for seed precedents; one precedent per run otherwise.
    evaluation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("evaluations.id"), unique=True
    )
    case_id: Mapped[str] = mapped_column(String(32), index=True)
    # The user whose runs made it; null for seed precedents, which every user sees.
    user_id: Mapped[str | None] = mapped_column(String(64), index=True)
    description: Mapped[str] = mapped_column(Text)
    outcome: Mapped[str] = mapped_column(String(64))
    rule_ids: Mapped[list[str]] = mapped_column(server_default="{}")
    reason: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(16))
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())


class SimulatedActionRow(Base):
    """Writes to Kangaroo's simulated team systems (notes, tickets, holds, PRs)."""

    __tablename__ = "simulated_actions"

    id: Mapped[int] = mapped_column(primary_key=True)
    evaluation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("evaluations.id"), index=True)
    operation: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    # The approving reviewer, or "automatic" for T1 notes and refusal logs.
    authorized_by: Mapped[str] = mapped_column(String(128))
    # The real record it created, if any (a Google Calendar event); blank when simulated.
    external_id: Mapped[str] = mapped_column(Text, server_default="")
    external_url: Mapped[str] = mapped_column(Text, server_default="")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class GoogleConnectionRow(Base):
    """The meeting host's Google account: one row, keyed "host"."""

    __tablename__ = "google_connections"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    email: Mapped[str] = mapped_column(Text)
    # Fernet-encrypted with KANGAROO_SECRET_KEY.
    refresh_token: Mapped[str] = mapped_column(Text)
    scopes: Mapped[str] = mapped_column(Text)
    connected_at: Mapped[datetime] = mapped_column(server_default=func.now())


class FixJobRow(Base):
    """The fixer agent's attempts at filed tickets (kangaroo.fixes)."""

    __tablename__ = "fix_jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    action_id: Mapped[int] = mapped_column(ForeignKey("simulated_actions.id"), index=True)
    status: Mapped[str] = mapped_column(String(24))
    message: Mapped[str] = mapped_column(Text, server_default="")
    repo: Mapped[str] = mapped_column(String(256), server_default="")
    goal: Mapped[str] = mapped_column(Text, server_default="")
    branch: Mapped[str | None] = mapped_column(String(256))
    pr_url: Mapped[str | None] = mapped_column(Text)
    pr_number: Mapped[int | None]
    test_command: Mapped[str | None] = mapped_column(Text)
    test_exit_code: Mapped[int | None]
    test_output: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())


class AppSettingRow(Base):
    """Settings shared by every user, one JSON value per key."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    updated_by: Mapped[str] = mapped_column(String(128), server_default="")
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())
