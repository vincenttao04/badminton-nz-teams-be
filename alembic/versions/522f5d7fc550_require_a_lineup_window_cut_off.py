"""require a lineup window cut-off

Revision ID: 522f5d7fc550
Revises: 6aeb0186dc98
Create Date: 2026-12-10 02:01:12.147266

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import sqlmodel


# revision identifiers, used by Alembic.
revision: str = '522f5d7fc550'
down_revision: Union[str, Sequence[str], None] = '6aeb0186dc98'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Every window now has a cut-off. A window without one cannot have been
    # closed (closing sets the cut-off), so each gets its opening time plus
    # two hours. Windows that already have a cut-off are left as they are.
    op.execute(
        "UPDATE lineupwindow SET closes_at = opens_at + interval '2 hours' "
        "WHERE closes_at IS NULL"
    )
    op.alter_column(
        'lineupwindow',
        'closes_at',
        existing_type=sa.DateTime(timezone=True),
        nullable=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    # Allows a missing cut-off again. The backfilled cut-offs are kept: which
    # windows had none is not recorded, so no value is changed or lost.
    op.alter_column(
        'lineupwindow',
        'closes_at',
        existing_type=sa.DateTime(timezone=True),
        nullable=True,
    )
