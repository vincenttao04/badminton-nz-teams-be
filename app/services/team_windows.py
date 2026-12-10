import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlmodel import Session

from app.models import LineupWindow, Team, TieLineup
from app.services.review import LineupDetail, latest_lineup, lineup_detail
from app.services.windows import closed_reason, list_windows, team_is_admitted


class TeamLineupNotFoundError(Exception):
    """Raised when a team has no lineup in a window it can submit to now."""


@dataclass(frozen=True)
class TeamLineupWindow:
    """A Lineup Window a team can submit to now, with the team's latest lineup."""

    window: LineupWindow
    number: int  # opening order among all the tournament's windows, from 1
    lineup: TieLineup | None


def open_team_windows(db: Session, team: Team) -> list[TeamLineupWindow]:
    """The windows a team can submit to right now: open, past their opening
    time, before their cut-off, and admitting the team. Each is numbered as
    officials see it and carries the team's latest lineup, if any. Closed and
    upcoming windows are not shown to teams."""
    assert team.id is not None
    now = datetime.now(UTC)
    available: list[TeamLineupWindow] = []
    for number, window in enumerate(list_windows(db, team.tournament_id), start=1):
        assert window.id is not None
        if closed_reason(window, now) is None and team_is_admitted(
            db, window.id, team.id
        ):
            lineup = latest_lineup(db, window.id, team.id)
            available.append(
                TeamLineupWindow(window=window, number=number, lineup=lineup)
            )
    return available


def current_team_lineup(
    db: Session, team: Team, lineup_window_id: uuid.UUID
) -> LineupDetail:
    """The team's latest lineup in a window it can submit to now, in full with a
    fresh check, so the builder can show and start from it.

    Raises TeamLineupNotFoundError for a window outside the team's tournament,
    one not taking submissions or not admitting the team, or one it has not
    submitted to."""
    assert team.id is not None
    window = db.get(LineupWindow, lineup_window_id)
    if (
        window is None
        or window.tournament_id != team.tournament_id
        or closed_reason(window, datetime.now(UTC)) is not None
        or not team_is_admitted(db, lineup_window_id, team.id)
    ):
        raise TeamLineupNotFoundError
    lineup = latest_lineup(db, lineup_window_id, team.id)
    if lineup is None:
        raise TeamLineupNotFoundError
    assert lineup.id is not None
    return lineup_detail(db, lineup.id)
