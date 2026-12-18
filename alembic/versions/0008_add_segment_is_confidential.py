"""add meeting_transcript_segments.is_confidential ("off the record" parts)

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-18

Additive: a flag on transcript pieces said off the record / marked confidential
(see pipeline.confidential). Existing rows default to false.
Dialect-agnostic (PostgreSQL + SQLite).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: Union[str, None] = "0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "meeting_transcript_segments",
        sa.Column("is_confidential", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("meeting_transcript_segments", "is_confidential")
