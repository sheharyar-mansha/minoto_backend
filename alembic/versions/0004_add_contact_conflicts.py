"""add contact_conflicts ("don't put me in a meeting with X")

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-17

New table only (additive). Rows come from a spoken command in a meeting or
are added by the owner; the app warns when both people are picked for one
meeting. Dialect-agnostic (PostgreSQL + SQLite).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: Union[str, None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "contact_conflicts",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "said_by_contact_id", sa.String(length=36),
            sa.ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column(
            "about_contact_id", sa.String(length=36),
            sa.ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("source", sa.String(length=16), nullable=False, server_default="voice"),
        sa.Column(
            "meeting_id", sa.String(length=36),
            sa.ForeignKey("meetings.id", ondelete="SET NULL"), nullable=True,
        ),
        sa.Column(
            "segment_id", sa.String(length=36),
            sa.ForeignKey("meeting_transcript_segments.id", ondelete="SET NULL"), nullable=True,
        ),
        sa.Column("quote", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.Column("resolved_source", sa.String(length=16), nullable=True),
        sa.Column(
            "resolved_meeting_id", sa.String(length=36),
            sa.ForeignKey("meetings.id", ondelete="SET NULL"), nullable=True,
        ),
    )
    op.create_index("ix_contact_conflicts_said_by_contact_id", "contact_conflicts", ["said_by_contact_id"])
    op.create_index("ix_contact_conflicts_about_contact_id", "contact_conflicts", ["about_contact_id"])
    op.create_index("ix_contact_conflicts_meeting_id", "contact_conflicts", ["meeting_id"])
    op.create_index("ix_contact_conflicts_resolved_meeting_id", "contact_conflicts", ["resolved_meeting_id"])


def downgrade() -> None:
    op.drop_index("ix_contact_conflicts_resolved_meeting_id", table_name="contact_conflicts")
    op.drop_index("ix_contact_conflicts_meeting_id", table_name="contact_conflicts")
    op.drop_index("ix_contact_conflicts_about_contact_id", table_name="contact_conflicts")
    op.drop_index("ix_contact_conflicts_said_by_contact_id", table_name="contact_conflicts")
    op.drop_table("contact_conflicts")
