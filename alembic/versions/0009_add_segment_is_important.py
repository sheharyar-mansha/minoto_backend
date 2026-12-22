"""add meeting_transcript_segments.is_important ("mark that as important")

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-22

Additive: a flag on transcript statements marked important by a spoken command
(see pipeline.important) or by the owner. Existing rows default to false.
Dialect-agnostic (PostgreSQL + SQLite).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: Union[str, None] = "0008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "meeting_transcript_segments",
        sa.Column("is_important", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("meeting_transcript_segments", "is_important")
