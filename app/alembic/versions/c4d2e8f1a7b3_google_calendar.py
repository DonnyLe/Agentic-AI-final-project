"""google calendar: host connection, external ids on actions

Revision ID: c4d2e8f1a7b3
Revises: b3e8d5a1c9f2
Create Date: 2026-12-15 22:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c4d2e8f1a7b3"
down_revision: str | None = "b3e8d5a1c9f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "google_connections",
        sa.Column("id", sa.String(length=16), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("refresh_token", sa.Text(), nullable=False),
        sa.Column("scopes", sa.Text(), nullable=False),
        sa.Column(
            "connected_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.add_column(
        "simulated_actions",
        sa.Column("external_id", sa.Text(), server_default="", nullable=False),
    )
    op.add_column(
        "simulated_actions",
        sa.Column("external_url", sa.Text(), server_default="", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("simulated_actions", "external_url")
    op.drop_column("simulated_actions", "external_id")
    op.drop_table("google_connections")
