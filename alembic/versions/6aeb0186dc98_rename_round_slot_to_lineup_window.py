"""rename round slot to lineup window

Revision ID: 6aeb0186dc98
Revises: 69fdab7505dc
Create Date: 2026-12-09 02:37:36.244961

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = '6aeb0186dc98'
down_revision: Union[str, Sequence[str], None] = '69fdab7505dc'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Every step is a rename in the catalog: no rows are copied, rewritten or
# dropped, so ids, foreign keys and data stay exactly as they were. Names are
# the ones Postgres gives a freshly created table, so a migrated database
# matches one built from the models.

# (old table, new table)
TABLES = [
    ('roundslot', 'lineupwindow'),
    ('slotteam', 'lineupwindowteam'),
]

# (table, after the table rename; old column, new column)
COLUMNS = [
    ('lineupwindowteam', 'round_slot_id', 'lineup_window_id'),
    ('tielineup', 'round_slot_id', 'lineup_window_id'),
]

# (table, after the table rename; old constraint, new constraint). Renaming a
# primary key or unique constraint also renames its index.
CONSTRAINTS = [
    ('lineupwindow', 'roundslot_pkey', 'lineupwindow_pkey'),
    ('lineupwindow', 'roundslot_tournament_id_fkey', 'lineupwindow_tournament_id_fkey'),
    ('lineupwindow', 'roundslot_id_not_null', 'lineupwindow_id_not_null'),
    ('lineupwindow', 'roundslot_created_at_not_null', 'lineupwindow_created_at_not_null'),
    ('lineupwindow', 'roundslot_updated_at_not_null', 'lineupwindow_updated_at_not_null'),
    ('lineupwindow', 'roundslot_tournament_id_not_null', 'lineupwindow_tournament_id_not_null'),
    ('lineupwindow', 'roundslot_opens_at_not_null', 'lineupwindow_opens_at_not_null'),
    ('lineupwindowteam', 'slotteam_pkey', 'lineupwindowteam_pkey'),
    ('lineupwindowteam', 'uq_team_per_slot', 'uq_team_per_window'),
    ('lineupwindowteam', 'slotteam_round_slot_id_fkey', 'lineupwindowteam_lineup_window_id_fkey'),
    ('lineupwindowteam', 'slotteam_team_id_fkey', 'lineupwindowteam_team_id_fkey'),
    ('lineupwindowteam', 'slotteam_id_not_null', 'lineupwindowteam_id_not_null'),
    ('lineupwindowteam', 'slotteam_created_at_not_null', 'lineupwindowteam_created_at_not_null'),
    ('lineupwindowteam', 'slotteam_updated_at_not_null', 'lineupwindowteam_updated_at_not_null'),
    ('lineupwindowteam', 'slotteam_round_slot_id_not_null', 'lineupwindowteam_lineup_window_id_not_null'),
    ('lineupwindowteam', 'slotteam_team_id_not_null', 'lineupwindowteam_team_id_not_null'),
    ('tielineup', 'uq_lineup_version_per_team_per_slot', 'uq_lineup_version_per_team_per_window'),
    ('tielineup', 'tielineup_round_slot_id_fkey', 'tielineup_lineup_window_id_fkey'),
    ('tielineup', 'tielineup_round_slot_id_not_null', 'tielineup_lineup_window_id_not_null'),
]

# (old index, new index): the indexes that do not back a constraint.
INDEXES = [
    ('ix_roundslot_tournament_id', 'ix_lineupwindow_tournament_id'),
    ('ix_slotteam_round_slot_id', 'ix_lineupwindowteam_lineup_window_id'),
    ('ix_slotteam_team_id', 'ix_lineupwindowteam_team_id'),
    ('ix_tielineup_round_slot_id', 'ix_tielineup_lineup_window_id'),
]


def upgrade() -> None:
    """Upgrade schema."""
    for old, new in TABLES:
        op.rename_table(old, new)
    for table, old, new in COLUMNS:
        op.alter_column(table, old, new_column_name=new)
    for table, old, new in CONSTRAINTS:
        op.execute(f'ALTER TABLE {table} RENAME CONSTRAINT {old} TO {new}')
    for old, new in INDEXES:
        op.execute(f'ALTER INDEX {old} RENAME TO {new}')


def downgrade() -> None:
    """Downgrade schema."""
    for old, new in INDEXES:
        op.execute(f'ALTER INDEX {new} RENAME TO {old}')
    for table, old, new in CONSTRAINTS:
        op.execute(f'ALTER TABLE {table} RENAME CONSTRAINT {new} TO {old}')
    for table, old, new in COLUMNS:
        op.alter_column(table, new, new_column_name=old)
    for old, new in TABLES:
        op.rename_table(new, old)
