"""add contact_voice_samples (keep the last N voice intros per member)

Revision ID: 0010
Revises: 0009
Create Date: 2027-01-01

Additive: a table of recorded voice intros per contact plus
contacts.active_voice_sample_id. Every contact that already has a voice sample
gets it copied in as its first (active) sample, so nothing changes for the
pipeline, which keeps reading the contact row. Dialect-agnostic.
"""

import uuid
from datetime import datetime
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: Union[str, None] = "0009"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "contact_voice_samples",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "contact_id",
            sa.String(36),
            sa.ForeignKey("contacts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("file_path", sa.String(1024), nullable=False),
        sa.Column("duration_seconds", sa.Integer(), nullable=True),
        sa.Column("embedding_json", sa.Text(), nullable=True),
        sa.Column("spoken_name", sa.String(255), nullable=True),
        sa.Column("spoken_name_source", sa.String(32), nullable=True),
        sa.Column("recorded_at", sa.DateTime(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_contact_voice_samples_contact_id", "contact_voice_samples", ["contact_id"])
    op.add_column("contacts", sa.Column("active_voice_sample_id", sa.String(36), nullable=True))

    conn = op.get_bind()
    contacts = sa.table(
        "contacts",
        sa.column("id", sa.String), sa.column("has_voice_sample", sa.Boolean),
        sa.column("voice_file_path", sa.String), sa.column("voice_duration_seconds", sa.Integer),
        sa.column("voice_embedding_json", sa.Text), sa.column("voice_recorded_at", sa.DateTime),
        sa.column("spoken_name", sa.String), sa.column("spoken_name_source", sa.String),
        sa.column("created_at", sa.DateTime), sa.column("active_voice_sample_id", sa.String),
    )
    samples = sa.table(
        "contact_voice_samples",
        sa.column("id", sa.String), sa.column("contact_id", sa.String),
        sa.column("file_path", sa.String), sa.column("duration_seconds", sa.Integer),
        sa.column("embedding_json", sa.Text), sa.column("spoken_name", sa.String),
        sa.column("spoken_name_source", sa.String), sa.column("recorded_at", sa.DateTime),
    )
    rows = conn.execute(
        sa.select(contacts).where(contacts.c.has_voice_sample.is_(True), contacts.c.voice_file_path.isnot(None))
    ).mappings().all()
    for r in rows:
        sid = str(uuid.uuid4())
        conn.execute(samples.insert().values(
            id=sid, contact_id=r["id"], file_path=r["voice_file_path"],
            duration_seconds=r["voice_duration_seconds"], embedding_json=r["voice_embedding_json"],
            spoken_name=r["spoken_name"], spoken_name_source=r["spoken_name_source"],
            recorded_at=r["voice_recorded_at"] or r["created_at"] or datetime.now(),
        ))
        conn.execute(contacts.update().where(contacts.c.id == r["id"]).values(active_voice_sample_id=sid))


def downgrade() -> None:
    op.drop_column("contacts", "active_voice_sample_id")
    op.drop_index("ix_contact_voice_samples_contact_id", table_name="contact_voice_samples")
    op.drop_table("contact_voice_samples")
