import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlmodel import Session

from app.models import LineupWindow, Team, TieLineup
from app.services.review import LineupDetail, latest_lineup, lineup_detail
from app.services.windows import list_windows, team_is_admitted


class TeamLineupNotFoundError(Exception):
    """Raised when a team has no lineup in a Lineup Window of its tournament."""


@dataclass(frozen=True)
class TeamLineupWindow:
    """A Lineup Window a team can see, with the team's latest lineup in it."""

    window: LineupWindow
    number: int  # opening order among all the tournament's windows, from 1
    admitted: bool
    lineup: TieLineup | None


def team_windows(db: Session, team: Team) -> list[TeamLineupWindow]:
    """The Lineup Windows a team can see: every window that has opened and
    either admits the team or holds a lineup from it, open or closed. Each is
    numbered as officials see it and carries the team's latest lineup, if any.
    Windows not open yet are not shown to teams."""
    assert team.id is not None
    now = datetime.now(UTC)
    visible: list[TeamLineupWindow] = []
    for number, window in enumerate(list_windows(db, team.tournament_id), start=1):
        assert window.id is not None
        if now < window.opens_at:
            continue
        admitted = team_is_admitted(db, window.id, team.id)
        lineup = latest_lineup(db, window.id, team.id)
        if admitted or lineup is not None:
            visible.append(
                TeamLineupWindow(
                    window=window, number=number, admitted=admitted, lineup=lineup
                )
            )
    return visible


def current_team_lineup(
    db: Session, team: Team, lineup_window_id: uuid.UUID
) -> LineupDetail:
    """The team's latest lineup in a Lineup Window of its tournament, open or
    closed, in full with a fresh check. The builder starts from it while the
    window is open; once it closes it is the team's record. Earlier versions
    are never returned to a team.

    Raises TeamLineupNotFoundError for a window outside the team's tournament,
    or one the team has no lineup in."""
    assert team.id is not None
    window = db.get(LineupWindow, lineup_window_id)
    if window is None or window.tournament_id != team.tournament_id:
        raise TeamLineupNotFoundError
    lineup = latest_lineup(db, lineup_window_id, team.id)
    if lineup is None:
        raise TeamLineupNotFoundError
    assert lineup.id is not None
    return lineup_detail(db, lineup.id)
