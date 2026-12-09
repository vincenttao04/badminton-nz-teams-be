"""admit lineup window teams explicitly

Revision ID: 815f3a714048
Revises: 522f5d7fc550
Create Date: 2026-12-10 03:10:04.874432

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import sqlmodel


# revision identifiers, used by Alembic.
revision: str = '815f3a714048'
down_revision: Union[str, Sequence[str], None] = '522f5d7fc550'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # A window with no admitted teams used to admit every team in its
    # tournament. Every window now lists its teams, so each such window admits
    # its tournament's teams as they are now. Windows that already list teams
    # are left as they are; no row is changed or removed.
    op.execute(
        "INSERT INTO lineupwindowteam (lineup_window_id, team_id) "
        "SELECT w.id, t.id FROM lineupwindow w "
        "JOIN team t ON t.tournament_id = w.tournament_id "
        "WHERE NOT EXISTS ("
        "SELECT 1 FROM lineupwindowteam x WHERE x.lineup_window_id = w.id"
        ")"
    )


def downgrade() -> None:
    """Downgrade schema."""
    # The added rows are kept: once added they cannot be told apart from teams
    # an official chose, so removing them could lose real choices. A window
    # listing every team admits the same teams as before.
    pass
