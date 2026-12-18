"""relabel unknown speakers "Speaker N" / "Unknown speaker" as "OutSider N" / "OutSider"

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-18

Data only, no schema change. New transcripts already use the OutSider label;
this brings meetings processed earlier in line: statement labels, the stored
merged transcript text and the generated minutes JSON. Reversible.
PostgreSQL only (regexp_replace); a no-op on other databases.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0006"
down_revision: Union[str, None] = "0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _relabel(numbered_from: str, numbered_to: str, single_from: str, single_to: str) -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    # Statement labels: only on statements with no matched member.
    op.execute(
        f"""
        UPDATE meeting_transcript_segments
           SET label_name = regexp_replace(label_name, '^{numbered_from} ([0-9]+)$', '{numbered_to} \\1')
         WHERE matched_contact_id IS NULL AND label_name ~ '^{numbered_from} [0-9]+$'
        """
    )
    op.execute(
        f"""
        UPDATE meeting_transcript_segments SET label_name = '{single_to}'
         WHERE matched_contact_id IS NULL AND label_name = '{single_from}'
        """
    )
    # Stored transcript text ("[0:53] Speaker 2: …") and the minutes JSON (stored as text).
    for column in ("merged_text", "minutes_json"):
        op.execute(
            f"""
            UPDATE meeting_transcripts
               SET {column} = regexp_replace({column}, '\\m{numbered_from} ([0-9]+)\\M', '{numbered_to} \\1', 'g')
             WHERE {column} ~ '\\m{numbered_from} [0-9]+\\M'
            """
        )
    # A line marked "said by nobody" in the merged text: "] Unknown speaker: …".
    op.execute(
        f"""
        UPDATE meeting_transcripts
           SET merged_text = replace(merged_text, '] {single_from}: ', '] {single_to}: ')
         WHERE merged_text LIKE '%] {single_from}: %'
        """
    )


def upgrade() -> None:
    _relabel("Speaker", "OutSider", "Unknown speaker", "OutSider")


def downgrade() -> None:
    _relabel("OutSider", "Speaker", "OutSider", "Unknown speaker")
