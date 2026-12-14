import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlmodel import Session, col, select

from app.models import (
    LineupEntry,
    LineupStatus,
    LineupWindow,
    Player,
    Team,
    TieLineup,
)
from app.models.enums import Event
from app.rules import Entry, Lineup
from app.rules.results import ValidationResult
from app.services.lineups import check_team_lineup
from app.services.tournaments import get_tournament
from app.services.windows import list_admitted_teams

# Canonical event order (as a tie is laid out), not the stored string order.
_EVENT_ORDER = {event: index for index, event in enumerate(Event)}


class LineupNotFoundError(Exception):
    """Raised when no tie lineup exists for the given id."""


class LineupActionError(Exception):
    """Raised when an action does not apply to a lineup's current state."""


@dataclass(frozen=True)
class TeamSubmission:
    """Team in a window: whether the window admits it, and its latest submission,
    if any."""

    team: Team
    admitted: bool
    lineup: TieLineup | None


@dataclass(frozen=True)
class LineupEntryDetail:
    event: Event
    position: int
    player: Player
    partner: Player | None


@dataclass(frozen=True)
class LineupDetail:
    lineup: TieLineup
    team: Team
    entries: list[LineupEntryDetail]
    result: ValidationResult


def latest_lineup(
    db: Session, lineup_window_id: uuid.UUID, team_id: uuid.UUID
) -> TieLineup | None:
    """The team's current (non-superseded) lineup in a window, if any."""
    statement = (
        select(TieLineup)
        .where(
            TieLineup.lineup_window_id == lineup_window_id,
            TieLineup.team_id == team_id,
            TieLineup.status != LineupStatus.SUPERSEDED,
        )
        .order_by(col(TieLineup.version).desc())
    )
    return db.exec(statement).first()


def _entries(db: Session, lineup: TieLineup) -> list[LineupEntry]:
    assert lineup.id is not None
    rows = db.exec(
        select(LineupEntry).where(LineupEntry.tie_lineup_id == lineup.id)
    ).all()
    return sorted(rows, key=lambda entry: (_EVENT_ORDER[entry.event], entry.position))


def _recheck(db: Session, team: Team, entries: list[LineupEntry]) -> ValidationResult:
    """Run the rules engine over a stored lineup's entries."""
    lineup = Lineup(
        entries=[
            Entry(
                event=entry.event,
                position=entry.position,
                player_id=entry.player_id,
                partner_id=entry.partner_id,
            )
            for entry in entries
        ]
    )
    return check_team_lineup(db, team, lineup)


def window_submissions(db: Session, window: LineupWindow) -> list[TeamSubmission]:
    """Every team in a window, by name, with whether the window admits it and its
    latest submission. A team taken off the window keeps its submission, so no
    lineup is hidden."""
    assert window.id is not None
    allowlist = {team.id for team in list_admitted_teams(db, window.id)}
    teams = db.exec(
        select(Team)
        .where(Team.tournament_id == window.tournament_id)
        .order_by(col(Team.name))
    ).all()
    submissions: list[TeamSubmission] = []
    for team in teams:
        assert team.id is not None
        submissions.append(
            TeamSubmission(
                team=team,
                admitted=team.id in allowlist,
                lineup=latest_lineup(db, window.id, team.id),
            )
        )
    return submissions


def tournament_windows(db: Session, tournament_id: uuid.UUID) -> list[LineupWindow]:
    """Every window in a tournament, earliest opened first. Validates the id."""
    get_tournament(db, tournament_id)
    statement = (
        select(LineupWindow)
        .where(LineupWindow.tournament_id == tournament_id)
        # Windows that open together keep the order they were set up in
        # (ids are time-ordered), so their numbers never swap.
        .order_by(col(LineupWindow.opens_at), col(LineupWindow.id))
    )
    return list(db.exec(statement).all())


def latest_lineups(db: Session, team_id: uuid.UUID) -> dict[uuid.UUID, TieLineup]:
    """The team's current (non-superseded) lineup in each window it has one in,
    keyed by window id. The same choice as latest_lineup, for every window at
    once."""
    statement = (
        select(TieLineup)
        .where(
            TieLineup.team_id == team_id,
            TieLineup.status != LineupStatus.SUPERSEDED,
        )
        .order_by(col(TieLineup.version).desc())
    )
    latest: dict[uuid.UUID, TieLineup] = {}
    for lineup in db.exec(statement).all():
        latest.setdefault(lineup.lineup_window_id, lineup)
    return latest


def get_lineup(db: Session, lineup_id: uuid.UUID) -> TieLineup:
    """One tie lineup, or raise LineupNotFoundError."""
    lineup = db.get(TieLineup, lineup_id)
    if lineup is None:
        raise LineupNotFoundError
    return lineup


def lineup_versions(db: Session, lineup_id: uuid.UUID) -> list[TieLineup]:
    """Every version the lineup's team submitted in its Lineup Window, newest
    first. Raises LineupNotFoundError for an unknown id."""
    lineup = get_lineup(db, lineup_id)
    statement = (
        select(TieLineup)
        .where(
            TieLineup.lineup_window_id == lineup.lineup_window_id,
            TieLineup.team_id == lineup.team_id,
        )
        .order_by(col(TieLineup.version).desc())
    )
    return list(db.exec(statement).all())


def lineup_detail(db: Session, lineup_id: uuid.UUID) -> LineupDetail:
    """A lineup in full: its entries with players, and a fresh check result."""
    lineup = get_lineup(db, lineup_id)
    team = db.get(Team, lineup.team_id)
    assert team is not None
    entries = _entries(db, lineup)
    details = [
        LineupEntryDetail(
            event=entry.event,
            position=entry.position,
            player=_player(db, entry.player_id),
            partner=_player(db, entry.partner_id) if entry.partner_id else None,
        )
        for entry in entries
    ]
    return LineupDetail(
        lineup=lineup, team=team, entries=details, result=_recheck(db, team, entries)
    )


def _player(db: Session, player_id: uuid.UUID) -> Player:
    player = db.get(Player, player_id)
    assert player is not None
    return player


def approve_lineup(db: Session, lineup_id: uuid.UUID) -> TieLineup:
    """Approve a lineup for copying into Tournament Software."""
    return _set_status(db, lineup_id, LineupStatus.APPROVED)


def flag_lineup(db: Session, lineup_id: uuid.UUID) -> TieLineup:
    """Flag a lineup for the Referee to resolve."""
    return _set_status(db, lineup_id, LineupStatus.FLAGGED)


def _set_status(db: Session, lineup_id: uuid.UUID, status: LineupStatus) -> TieLineup:
    lineup = get_lineup(db, lineup_id)
    if lineup.status is LineupStatus.SUPERSEDED:
        raise LineupActionError("A superseded lineup cannot be reviewed.")
    lineup.status = status
    db.add(lineup)
    db.commit()
    db.refresh(lineup)
    return lineup


def mark_copied(db: Session, lineup_id: uuid.UUID) -> TieLineup:
    """Record that an approved lineup was copied into Tournament Software."""
    lineup = get_lineup(db, lineup_id)
    if lineup.status is not LineupStatus.APPROVED:
        raise LineupActionError("Only an approved lineup can be marked copied.")
    lineup.copied_at = datetime.now(UTC)
    db.add(lineup)
    db.commit()
    db.refresh(lineup)
    return lineup
