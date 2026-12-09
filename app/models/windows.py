import uuid
from datetime import datetime

from sqlalchemy import DateTime, UniqueConstraint
from sqlmodel import Field

from app.models.base import Base


class LineupWindow(Base, table=True):
    """A submission window an official opens for a wave of ties."""

    ## A window admits exactly the teams in its LineupWindowTeam rows, at least
    ## one; a team added to the tournament later is not admitted.

    tournament_id: uuid.UUID = Field(foreign_key="tournament.id", index=True)
    description: str | None = Field(default=None, max_length=100)
    opens_at: datetime = Field(sa_type=DateTime(timezone=True))
    closes_at: datetime = Field(sa_type=DateTime(timezone=True))


class LineupWindowTeam(Base, table=True):
    """A team admitted to a Lineup Window (US-41 selective gating). Only teams
    with a row can submit to the window."""

    __table_args__ = (
        UniqueConstraint("lineup_window_id", "team_id", name="uq_team_per_window"),
    )

    lineup_window_id: uuid.UUID = Field(foreign_key="lineupwindow.id", index=True)
    team_id: uuid.UUID = Field(foreign_key="team.id", index=True)
