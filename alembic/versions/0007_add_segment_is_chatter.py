"""add meeting_transcript_segments.is_chatter (tea/coffee side talk)

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-18

Additive: a flag on statements the pipeline tagged as tea/coffee side talk
(see pipeline.refreshments). Existing rows default to false (meeting talk).
Dialect-agnostic (PostgreSQL + SQLite).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: Union[str, None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "meeting_transcript_segments",
        sa.Column("is_chatter", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("meeting_transcript_segments", "is_chatter")
