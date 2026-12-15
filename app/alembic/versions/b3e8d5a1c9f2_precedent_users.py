"""precedent users

Each run and precedent records whose memory it belongs to. Seed precedents keep a
null user_id: every user sees them. Precedents saved by earlier runs go to the
default user, which is who those runs ran as.

Revision ID: b3e8d5a1c9f2
Revises: 7c1f3a9d2b64
Create Date: 2026-12-14 17:20:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b3e8d5a1c9f2"
down_revision: str | None = "7c1f3a9d2b64"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "evaluations",
        sa.Column("user_id", sa.String(length=64), server_default="default", nullable=False),
    )
    op.add_column("precedents", sa.Column("user_id", sa.String(length=64), nullable=True))
    op.execute("UPDATE precedents SET user_id = 'default' WHERE evaluation_id IS NOT NULL")
    op.create_index(op.f("ix_precedents_user_id"), "precedents", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_precedents_user_id"), table_name="precedents")
    op.drop_column("precedents", "user_id")
    op.drop_column("evaluations", "user_id")
