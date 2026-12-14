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
    """Raised when a window would admit no teams, or a team outside its
    tournament."""


def ensure_cut_off(opens_at: datetime, closes_at: datetime, now: datetime) -> None:
    """Reject a cut-off that is not after the opening time or not in the future."""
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
    return now >= window.closes_at


def window_status(window: LineupWindow, now: datetime) -> LineupWindowStatus:
    if is_closed(window, now):
        return LineupWindowStatus.CLOSED
    return LineupWindowStatus.OPEN


def _replace_admitted_teams(
    db: Session, window: LineupWindow, team_ids: list[uuid.UUID]
) -> None:
    """Make the window's admitted teams exactly ``team_ids`` (deduped, order kept).

    A window admits at least one team (R-25). Does not commit, so it composes
    into one transaction.
    """
    assert window.id is not None  # persisted by the caller before admitting teams
    unique_ids = list(dict.fromkeys(team_ids))
    if not unique_ids:
        raise LineupWindowTeamError("Admit at least one team.")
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
    db.flush()  # delete before inserting, so a team kept on the list never clashes
    for team_id in unique_ids:
        db.add(LineupWindowTeam(lineup_window_id=window.id, team_id=team_id))


def open_window(
    db: Session,
    *,
    tournament_id: uuid.UUID,
    opens_at: datetime,
    closes_at: datetime,
    team_ids: list[uuid.UUID],
    description: str | None = None,
) -> LineupWindow:
    """Open a Lineup Window so the teams it admits can submit lineups.

    Every window has an opening time and a cut-off after it, which can be
    extended later, and admits exactly ``team_ids``, at least one. An empty
    description is stored as none.
    """
    ensure_cut_off(opens_at, closes_at, datetime.now(UTC))
    window = LineupWindow(
        tournament_id=tournament_id,
        description=description or None,
        opens_at=opens_at,
        closes_at=closes_at,
    )
    db.add(window)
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
    """The teams a window admits, by name."""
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
    cannot otherwise be changed. ``team_ids`` replaces the admitted teams and
    cannot be empty. ``description`` replaces the current one; an empty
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
    for row in db.exec(
        select(LineupWindowTeam).where(LineupWindowTeam.lineup_window_id == window.id)
    ).all():
        db.delete(row)
    db.flush()  # remove the admitted teams before the window they point to
    db.delete(window)
    db.commit()


def team_is_admitted(
    db: Session, lineup_window_id: uuid.UUID, team_id: uuid.UUID
) -> bool:
    """Whether a team may submit to a window: only the teams it admits can."""
    row = db.exec(
        select(LineupWindowTeam).where(
            LineupWindowTeam.lineup_window_id == lineup_window_id,
            LineupWindowTeam.team_id == team_id,
        )
    ).first()
    return row is not None


def admitted_window_ids(db: Session, team_id: uuid.UUID) -> set[uuid.UUID]:
    """The ids of every Lineup Window that admits the team."""
    statement = select(LineupWindowTeam.lineup_window_id).where(
        LineupWindowTeam.team_id == team_id
    )
    return set(db.exec(statement).all())


def closed_reason(window: LineupWindow, now: datetime) -> str | None:
    """Why a window is not taking submissions at ``now``, or None when it is.

    A window takes submissions from its opening time until it closes (R-23)."""
    if is_closed(window, now):
        return "The Lineup Window is closed."
    if now < window.opens_at:
        return "The Lineup Window is not open yet."
    return None
