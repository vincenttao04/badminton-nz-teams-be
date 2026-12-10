import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from app.models import (
    LineupEntry,
    LineupStatus,
    ListEntry,
    ListStatus,
    Player,
    RankedTeamList,
    Team,
    TieLineup,
)
from app.models.enums import Event
from app.rules import ApprovedList, Entry, Lineup, TieFormat, check_lineup
from app.rules.results import ValidationResult
from app.services.tournaments import get_tournament, tie_format_of
from app.services.windows import (
    LineupWindowNotFoundError,
    closed_reason,
    get_window,
    team_is_admitted,
)

_SINGLES = {Event.MENS_SINGLES, Event.WOMENS_SINGLES}


class NoApprovedListError(Exception):
    """Raised when a team has no approved Ranked Team List to check against."""


class LineupWindowNotAcceptingError(Exception):
    """Raised when a lineup is submitted while its window is not taking
    submissions: not open yet, or closed. The message says which."""


class TeamNotAdmittedError(Exception):
    """Raised when a team is not admitted to the window it submits into."""


class LineupShapeError(Exception):
    """Raised when an entry has the wrong shape for its event (pairing)."""


class UnknownPlayerError(Exception):
    """Raised when a lineup entry references a player that does not exist."""


@dataclass(frozen=True)
class Submission:
    """The outcome of a submit: the team's current lineup in the window, its
    check, and whether this submit created it (False when nothing changed)."""

    lineup: TieLineup
    result: ValidationResult
    created: bool


@dataclass(frozen=True)
class ApprovedUnit:
    """One approved (event, position) slot with its player details resolved."""

    event: Event
    position: int
    player: Player
    partner: Player | None


def _current_approved_list(db: Session, team_id: uuid.UUID) -> RankedTeamList:
    """The team's latest approved list, or raise NoApprovedListError."""
    statement = (
        select(RankedTeamList)
        .where(
            RankedTeamList.team_id == team_id,
            RankedTeamList.approval_status == ListStatus.APPROVED,
        )
        .order_by(col(RankedTeamList.version).desc())
    )
    ranked_list = db.exec(statement).first()
    if ranked_list is None:
        raise NoApprovedListError
    return ranked_list


def _list_entries(db: Session, ranked_list_id: uuid.UUID) -> list[ListEntry]:
    statement = (
        select(ListEntry)
        .where(ListEntry.ranked_team_list_id == ranked_list_id)
        .order_by(col(ListEntry.event), col(ListEntry.position))
    )
    return list(db.exec(statement).all())


def approved_list_input(db: Session, team_id: uuid.UUID) -> ApprovedList:
    """The team's current Approved Team List as the engine's reference input."""
    ranked_list = _current_approved_list(db, team_id)
    assert ranked_list.id is not None
    return ApprovedList(
        entries=[
            Entry(
                event=entry.event,
                position=entry.position,
                player_id=entry.player_id,
                partner_id=entry.partner_id,
            )
            for entry in _list_entries(db, ranked_list.id)
        ]
    )


def list_approved_units(db: Session, team_id: uuid.UUID) -> list[ApprovedUnit]:
    """The team's approved units with player details, for building a lineup."""
    ranked_list = _current_approved_list(db, team_id)
    assert ranked_list.id is not None
    units: list[ApprovedUnit] = []
    for entry in _list_entries(db, ranked_list.id):
        player = db.get(Player, entry.player_id)
        assert player is not None
        partner = db.get(Player, entry.partner_id) if entry.partner_id else None
        units.append(
            ApprovedUnit(
                event=entry.event,
                position=entry.position,
                player=player,
                partner=partner,
            )
        )
    return units


def tie_format_for_team(db: Session, team: Team) -> TieFormat:
    """The tie format of the team's tournament."""
    return tie_format_of(get_tournament(db, team.tournament_id))


def check_team_lineup(db: Session, team: Team, lineup: Lineup) -> ValidationResult:
    """Check a proposed lineup against the team's Approved Team List and tie
    format. A pure read: it saves nothing."""
    assert team.id is not None
    approved = approved_list_input(db, team.id)
    tie_format = tie_format_for_team(db, team)
    return check_lineup(lineup, approved, tie_format)


def _enforce_shape(lineup: Lineup) -> None:
    """Each doubles/mixed entry needs a pair; each singles entry needs none."""
    for entry in lineup.entries:
        needs_partner = entry.event not in _SINGLES
        if needs_partner and entry.partner_id is None:
            raise LineupShapeError(f"{entry.event.value} needs a pair.")
        if not needs_partner and entry.partner_id is not None:
            raise LineupShapeError(
                f"{entry.event.value} is a singles match and takes one player."
            )


def _enforce_known_players(db: Session, lineup: Lineup) -> None:
    """Every referenced player and partner must exist."""
    for entry in lineup.entries:
        ids = [entry.player_id]
        if entry.partner_id is not None:
            ids.append(entry.partner_id)
        for player_id in ids:
            if db.get(Player, player_id) is None:
                raise UnknownPlayerError("A lineup entry references an unknown player.")


def _matches(entries: list[Entry]) -> Counter[tuple[Event, int, frozenset[uuid.UUID]]]:
    """Each match as its event, position, and players, whichever player of a
    pair is listed first."""
    return Counter((entry.event, entry.position, entry.players()) for entry in entries)


def _unchanged(db: Session, current: TieLineup, lineup: Lineup) -> bool:
    """Whether a lineup has exactly the same matches as the current one."""
    assert current.id is not None
    rows = db.exec(
        select(LineupEntry).where(LineupEntry.tie_lineup_id == current.id)
    ).all()
    stored = [
        Entry(
            event=row.event,
            position=row.position,
            player_id=row.player_id,
            partner_id=row.partner_id,
        )
        for row in rows
    ]
    return _matches(stored) == _matches(lineup.entries)


def _next_version(existing: Sequence[TieLineup]) -> int:
    return max((row.version for row in existing), default=0) + 1


def _record(
    db: Session,
    team_id: uuid.UUID,
    lineup_window_id: uuid.UUID,
    lineup: Lineup,
    result: ValidationResult,
) -> Submission:
    """Save a checked lineup as the team's new version in the window, superseding
    the current one, or return the current one when nothing changed."""
    status = LineupStatus.SUBMITTED if result.ok else LineupStatus.FLAGGED

    existing = db.exec(
        select(TieLineup).where(
            TieLineup.lineup_window_id == lineup_window_id,
            TieLineup.team_id == team_id,
        )
    ).all()
    current = next(
        (row for row in existing if row.status is not LineupStatus.SUPERSEDED), None
    )
    if current is not None and _unchanged(db, current, lineup):
        return Submission(lineup=current, result=result, created=False)

    next_version = _next_version(existing)
    for row in existing:
        if row.status is not LineupStatus.SUPERSEDED:
            row.status = LineupStatus.SUPERSEDED
            db.add(row)

    submission = TieLineup(
        lineup_window_id=lineup_window_id,
        team_id=team_id,
        version=next_version,
        status=status,
    )
    db.add(submission)
    db.flush()
    assert submission.id is not None
    for entry in lineup.entries:
        db.add(
            LineupEntry(
                tie_lineup_id=submission.id,
                event=entry.event,
                position=entry.position,
                player_id=entry.player_id,
                partner_id=entry.partner_id,
            )
        )
    db.commit()
    db.refresh(submission)
    return Submission(lineup=submission, result=result, created=True)


def submit_lineup(
    db: Session, team: Team, lineup_window_id: uuid.UUID, lineup: Lineup
) -> Submission:
    """Record a team's lineup submission into an open window.

    Each submission is a new immutable version that supersedes the team's
    previous one in that window. The lineup is recorded whatever the check says:
    a passing lineup is ``submitted``, a blocking one is ``flagged`` for the
    official to review. A lineup with the same matches as the current one
    creates no version: the current one is returned. Rejects a window outside its
    open period, a team not admitted, a lineup of the wrong shape, or a team with
    no approved list.
    """
    assert team.id is not None
    window = get_window(db, lineup_window_id)
    if window.tournament_id != team.tournament_id:
        raise LineupWindowNotFoundError  # not this team's window to see
    reason = closed_reason(window, datetime.now(UTC))
    if reason is not None:
        raise LineupWindowNotAcceptingError(reason)
    if not team_is_admitted(db, lineup_window_id, team.id):
        raise TeamNotAdmittedError
    _enforce_shape(lineup)
    _enforce_known_players(db, lineup)

    result = check_team_lineup(db, team, lineup)
    try:
        return _record(db, team.id, lineup_window_id, lineup, result)
    except IntegrityError:
        # Another submit for this team and window was saved first. Try once more
        # against it: the same lineup comes back unchanged, and a different one
        # becomes the next version.
        db.rollback()
        return _record(db, team.id, lineup_window_id, lineup, result)
