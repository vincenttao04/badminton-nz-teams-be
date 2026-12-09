import uuid
from datetime import UTC, datetime

from sqlmodel import Session, col, select

from app.models import LineupWindow, LineupWindowTeam, Team
from app.models.enums import LineupWindowStatus


class LineupWindowNotFoundError(Exception):
    """Raised when no Lineup Window exists for the given id."""


class LineupWindowCutOffError(Exception):
    """Raised when a window's cut-off is not after it opens, or not in the future."""


class LineupWindowNotOpenError(Exception):
    """Raised when closing a window that has not opened yet."""


class LineupWindowOpenedError(Exception):
    """Raised when deleting a window that has already opened."""


class LineupWindowClosedError(Exception):
    """Raised when changing a closed window other than by reopening it."""


class LineupWindowTeamError(Exception):
    """Raised when an admitted team does not belong to the window's tournament."""


def ensure_cut_off(
    opens_at: datetime, closes_at: datetime | None, now: datetime
) -> None:
    """Reject a cut-off that is not after the opening time or not in the future."""
    if closes_at is None:
        return
    if closes_at <= opens_at:
        raise LineupWindowCutOffError(
            "A Lineup Window's cut-off must fall after it opens."
        )
    if closes_at <= now:
        raise LineupWindowCutOffError(
            "A Lineup Window's cut-off must be in the future."
        )


def is_closed(window: LineupWindow, now: datetime) -> bool:
    """Whether a window has closed: its cut-off has passed (R-23). Closing a
    window early sets its cut-off to that moment, so the cut-off alone decides."""
    return window.closes_at is not None and now >= window.closes_at


def window_status(window: LineupWindow, now: datetime) -> LineupWindowStatus:
    if is_closed(window, now):
        return LineupWindowStatus.CLOSED
    return LineupWindowStatus.OPEN


def _replace_admitted_teams(
    db: Session, window: LineupWindow, team_ids: list[uuid.UUID]
) -> None:
    """Make the window's allowlist exactly ``team_ids`` (deduped, order kept).

    An empty list clears the allowlist, which admits every team in the
    tournament. Does not commit, so it composes into one transaction.
    """
    assert window.id is not None  # persisted by the caller before admitting teams
    unique_ids = list(dict.fromkeys(team_ids))
    for team_id in unique_ids:
        team = db.get(Team, team_id)
        if team is None or team.tournament_id != window.tournament_id:
            raise LineupWindowTeamError(
                "Every admitted team must belong to the Lineup Window's tournament."
            )
    existing = db.exec(
        select(LineupWindowTeam).where(LineupWindowTeam.lineup_window_id == window.id)
    ).all()
    for row in existing:
        db.delete(row)
    for team_id in unique_ids:
        db.add(LineupWindowTeam(lineup_window_id=window.id, team_id=team_id))


def open_window(
    db: Session,
    *,
    tournament_id: uuid.UUID,
    description: str | None = None,
    opens_at: datetime | None = None,
    closes_at: datetime | None = None,
    team_ids: list[uuid.UUID] | None = None,
) -> LineupWindow:
    """Open a Lineup Window so its tournament's teams can submit lineups.

    An empty description is stored as none. Opens now unless a time is given; an
    optional cut-off can be set here or added later by extending the window.
    Without one, the window stays open until an official closes it. Passing
    ``team_ids`` admits only those teams; omitting it admits every team in the
    tournament.
    """
    now = datetime.now(UTC)
    opened_at = opens_at or now
    ensure_cut_off(opened_at, closes_at, now)
    window = LineupWindow(
        tournament_id=tournament_id,
        description=description or None,
        opens_at=opened_at,
        closes_at=closes_at,
    )
    db.add(window)
    if team_ids is not None:
        db.flush()  # assign window.id before admitting teams
        _replace_admitted_teams(db, window, team_ids)
    db.commit()
    db.refresh(window)
    return window


def list_windows(db: Session, tournament_id: uuid.UUID) -> list[LineupWindow]:
    """Every Lineup Window for a tournament, earliest opened first."""
    statement = (
        select(LineupWindow)
        .where(LineupWindow.tournament_id == tournament_id)
        # Windows that open together keep the order they were set up in
        # (ids are time-ordered), so their numbers never swap.
        .order_by(col(LineupWindow.opens_at), col(LineupWindow.id))
    )
    return list(db.exec(statement).all())


def get_window(db: Session, lineup_window_id: uuid.UUID) -> LineupWindow:
    """One Lineup Window, or raise LineupWindowNotFoundError."""
    window = db.get(LineupWindow, lineup_window_id)
    if window is None:
        raise LineupWindowNotFoundError
    return window


def list_admitted_teams(db: Session, lineup_window_id: uuid.UUID) -> list[Team]:
    """The teams a window admits, by name. Empty means it admits all of them."""
    get_window(db, lineup_window_id)
    statement = (
        select(Team)
        .join(LineupWindowTeam, onclause=col(LineupWindowTeam.team_id) == col(Team.id))
        .where(LineupWindowTeam.lineup_window_id == lineup_window_id)
        .order_by(col(Team.name))
    )
    return list(db.exec(statement).all())


def update_window(
    db: Session,
    lineup_window_id: uuid.UUID,
    *,
    description: str | None = None,
    close: bool = False,
    closes_at: datetime | None = None,
    team_ids: list[uuid.UUID] | None = None,
) -> LineupWindow:
    """Close a window now, set a new cut-off, update admitted teams, or change
    the description.

    Closing sets the cut-off to now. A new cut-off must be in the future, so it
    can extend an open window or reopen a closed one (R-24). A closed window
    cannot otherwise be changed. ``team_ids`` replaces the allowlist; an empty
    list admits all teams. ``description`` replaces the current one; an empty
    value removes it. All changes are applied in a single transaction.
    """
    window = get_window(db, lineup_window_id)
    now = datetime.now(UTC)
    # A closed window is a record: only a reopen (a new cut-off) changes it.
    if is_closed(window, now) and closes_at is None and not close:
        raise LineupWindowClosedError(
            "This Lineup Window is closed. Reopen it to change it."
        )
    if close:
        if now < window.opens_at:
            raise LineupWindowNotOpenError("This Lineup Window has not opened yet.")
        if not is_closed(window, now):
            window.closes_at = now
    if closes_at is not None:
        ensure_cut_off(window.opens_at, closes_at, now)
        window.closes_at = closes_at
    if team_ids is not None:
        _replace_admitted_teams(db, window, team_ids)
    if description is not None:
        window.description = description or None
    db.add(window)
    db.commit()
    db.refresh(window)
    return window


def delete_window(db: Session, lineup_window_id: uuid.UUID) -> None:
    """Delete a window that has not opened yet, with its admitted teams.

    A window takes no submissions before it opens, so nothing else refers to it.
    Once it has opened it can only be closed.
    """
    window = get_window(db, lineup_window_id)
    if datetime.now(UTC) >= window.opens_at:
        raise LineupWindowOpenedError("This Lineup Window has already opened.")
    _replace_admitted_teams(db, window, [])
    db.flush()  # remove the admitted teams before the window they point to
    db.delete(window)
    db.commit()


def team_is_admitted(
    db: Session, lineup_window_id: uuid.UUID, team_id: uuid.UUID
) -> bool:
    """Whether a team may submit to a window. A window with no admitted-team rows
    admits every team; otherwise only the teams on its allowlist."""
    rows = db.exec(
        select(LineupWindowTeam).where(
            LineupWindowTeam.lineup_window_id == lineup_window_id
        )
    ).all()
    if not rows:
        return True
    return any(row.team_id == team_id for row in rows)


def closed_reason(window: LineupWindow, now: datetime) -> str | None:
    """Why a window is not taking submissions at ``now``, or None when it is.

    A window takes submissions from its opening time until it closes (R-23)."""
    if is_closed(window, now):
        return "The Lineup Window is closed."
    if now < window.opens_at:
        return "The Lineup Window is not open yet."
    return None
