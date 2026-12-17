"""add meeting_reminders (the meeting "time capsule")

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-17

New table only (additive): lines from a meeting the owner is reminded of later,
from a spoken "remind us of this on 23rd Dec" or set by hand in the app.
Dialect-agnostic (PostgreSQL + SQLite).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: Union[str, None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "meeting_reminders",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "meeting_id", sa.String(length=36),
            sa.ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("source", sa.String(length=16), nullable=False, server_default="voice"),
        sa.Column(
            "command_segment_id", sa.String(length=36),
            sa.ForeignKey("meeting_transcript_segments.id", ondelete="SET NULL"), nullable=True,
        ),
        sa.Column("command_text", sa.Text(), nullable=True),
        sa.Column("when_text", sa.String(length=255), nullable=True),
        sa.Column("said_at", sa.DateTime(), nullable=True),
        sa.Column(
            "target_segment_id", sa.String(length=36),
            sa.ForeignKey("meeting_transcript_segments.id", ondelete="SET NULL"), nullable=True,
        ),
        sa.Column("target_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("target_speaker", sa.String(length=255), nullable=True),
        sa.Column("target_start_sec", sa.Float(), nullable=True),
        sa.Column("fire_at", sa.DateTime(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="scheduled"),
        sa.Column("edited", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_meeting_reminders_meeting_id", "meeting_reminders", ["meeting_id"])
    op.create_index("ix_meeting_reminders_fire_at", "meeting_reminders", ["fire_at"])


def downgrade() -> None:
    op.drop_index("ix_meeting_reminders_fire_at", table_name="meeting_reminders")
    op.drop_index("ix_meeting_reminders_meeting_id", table_name="meeting_reminders")
    op.drop_table("meeting_reminders")
