"""precedents, simulated actions and review status

Revision ID: 7c1f3a9d2b64
Revises: e424cf9f1351
Create Date: 2026-12-05 12:00:00.000000
"""

from collections.abc import Sequence

import pgvector.sqlalchemy
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "7c1f3a9d2b64"
down_revision: str | None = "e424cf9f1351"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.add_column(
        "evaluations",
        sa.Column(
            "review_status", sa.String(length=16), server_default="not_required", nullable=False
        ),
    )
    op.add_column(
        "evaluations",
        sa.Column("proposers", postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False),
    )
    op.add_column(
        "evaluations",
        sa.Column(
            "precedents",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
    )
    op.create_index(
        op.f("ix_evaluations_review_status"), "evaluations", ["review_status"], unique=False
    )
    # Completed runs from the alpha were never reviewed through this queue.
    op.execute(
        "UPDATE evaluations SET review_status = 'pending' "
        "WHERE status = 'completed' AND (proposed_action->>'requires_approval')::boolean "
        "AND NOT EXISTS (SELECT 1 FROM reviewer_decisions r WHERE r.evaluation_id = evaluations.id)"
    )

    op.add_column("reviewer_decisions", sa.Column("outcome", sa.String(length=64), nullable=True))

    op.create_table(
        "precedents",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("evaluation_id", sa.UUID(), nullable=True),
        sa.Column("case_id", sa.String(length=32), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("outcome", sa.String(length=64), nullable=False),
        sa.Column("rule_ids", postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("embedding", pgvector.sqlalchemy.Vector(dim=768), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["evaluation_id"], ["evaluations.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("evaluation_id"),
    )
    op.create_index(op.f("ix_precedents_case_id"), "precedents", ["case_id"], unique=False)

    op.create_table(
        "simulated_actions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("evaluation_id", sa.UUID(), nullable=False),
        sa.Column("operation", sa.String(length=32), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("authorized_by", sa.String(length=128), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["evaluation_id"], ["evaluations.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_simulated_actions_evaluation_id"),
        "simulated_actions",
        ["evaluation_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_simulated_actions_evaluation_id"), table_name="simulated_actions")
    op.drop_table("simulated_actions")
    op.drop_index(op.f("ix_precedents_case_id"), table_name="precedents")
    op.drop_table("precedents")
    op.drop_column("reviewer_decisions", "outcome")
    op.drop_index(op.f("ix_evaluations_review_status"), table_name="evaluations")
    op.drop_column("evaluations", "precedents")
    op.drop_column("evaluations", "proposers")
    op.drop_column("evaluations", "review_status")
