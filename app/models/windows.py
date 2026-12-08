import uuid
from datetime import datetime

from sqlalchemy import DateTime, UniqueConstraint
from sqlmodel import Field

from app.models.base import Base


class LineupWindow(Base, table=True):
    """A submission window an official opens for a wave of ties."""

    ## A window with no LineupWindowTeam rows admits every team in its tournament;
    ## adding rows narrows it to exactly those teams.

    tournament_id: uuid.UUID = Field(foreign_key="tournament.id", index=True)
    description: str | None = Field(default=None, max_length=100)
    opens_at: datetime = Field(sa_type=DateTime(timezone=True))
    closes_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))


class LineupWindowTeam(Base, table=True):
    """A team admitted to a Lineup Window (US-41 selective gating).

    Its absence is meaningful: a window with no rows admits all of its
    tournament's teams, so rows act as an allowlist, not a blocklist.
    """

    __table_args__ = (
        UniqueConstraint("lineup_window_id", "team_id", name="uq_team_per_window"),
    )

    lineup_window_id: uuid.UUID = Field(foreign_key="lineupwindow.id", index=True)
    team_id: uuid.UUID = Field(foreign_key="team.id", index=True)
