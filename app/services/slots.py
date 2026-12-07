import uuid
from datetime import UTC, datetime

from sqlmodel import Session, col, select

from app.models import RoundSlot, SlotTeam, Team
from app.models.enums import RoundSlotStatus


class RoundSlotNotFoundError(Exception):
    """Raised when no round slot exists for the given id."""


class RoundSlotWindowError(Exception):
    """Raised when a slot's cut-off is not after it opens, or not in the future."""


class RoundSlotNotOpenError(Exception):
    """Raised when closing a slot that has not opened yet."""


class RoundSlotOpenedError(Exception):
    """Raised when deleting a slot that has already opened."""


class RoundSlotClosedError(Exception):
    """Raised when changing a closed slot other than by reopening it."""


class RoundSlotTeamError(Exception):
    """Raised when an admitted team does not belong to the slot's tournament."""


def _ensure_window(
    opens_at: datetime, closes_at: datetime | None, now: datetime
) -> None:
    if closes_at is None:
        return
    if closes_at <= opens_at:
        raise RoundSlotWindowError("A slot's cut-off must fall after it opens.")
    if closes_at <= now:
        raise RoundSlotWindowError("A slot's cut-off must be in the future.")


def is_closed(slot: RoundSlot, now: datetime) -> bool:
    """Whether a slot has closed: its cut-off has passed (R-23). Closing a slot
    early sets its cut-off to that moment, so the cut-off alone decides."""
    return slot.closes_at is not None and now >= slot.closes_at


def slot_status(slot: RoundSlot, now: datetime) -> RoundSlotStatus:
    return RoundSlotStatus.CLOSED if is_closed(slot, now) else RoundSlotStatus.OPEN


def _replace_admitted_teams(
    db: Session, slot: RoundSlot, team_ids: list[uuid.UUID]
) -> None:
    """Make the slot's allowlist exactly ``team_ids`` (deduped, order kept).

    An empty list clears the allowlist, which admits every team in the
    tournament. Does not commit, so it composes into one transaction.
    """
    assert slot.id is not None  # persisted by the caller before admitting teams
    unique_ids = list(dict.fromkeys(team_ids))
    for team_id in unique_ids:
        team = db.get(Team, team_id)
        if team is None or team.tournament_id != slot.tournament_id:
            raise RoundSlotTeamError(
                "Every admitted team must belong to the slot's tournament."
            )
    existing = db.exec(select(SlotTeam).where(SlotTeam.round_slot_id == slot.id)).all()
    for row in existing:
        db.delete(row)
    for team_id in unique_ids:
        db.add(SlotTeam(round_slot_id=slot.id, team_id=team_id))


def open_slot(
    db: Session,
    *,
    tournament_id: uuid.UUID,
    description: str | None = None,
    opens_at: datetime | None = None,
    closes_at: datetime | None = None,
    team_ids: list[uuid.UUID] | None = None,
) -> RoundSlot:
    """Open a round slot so its tournament's teams can submit lineups.

    An empty description is stored as none. Opens now unless a time is given; an
    optional cut-off can be set here or added later by extending the slot. Without one,
    the slot stays open until an official closes it. Passing ``team_ids`` admits only
    those teams; omitting it admits every team in the tournament.
    """
    now = datetime.now(UTC)
    opened_at = opens_at or now
    _ensure_window(opened_at, closes_at, now)
    slot = RoundSlot(
        tournament_id=tournament_id,
        description=description or None,
        opens_at=opened_at,
        closes_at=closes_at,
    )
    db.add(slot)
    if team_ids is not None:
        db.flush()  # assign slot.id before admitting teams
        _replace_admitted_teams(db, slot, team_ids)
    db.commit()
    db.refresh(slot)
    return slot


def list_slots(db: Session, tournament_id: uuid.UUID) -> list[RoundSlot]:
    """Every round slot for a tournament, earliest opened first."""
    statement = (
        select(RoundSlot)
        .where(RoundSlot.tournament_id == tournament_id)
        .order_by(col(RoundSlot.opens_at))
    )
    return list(db.exec(statement).all())


def get_slot(db: Session, slot_id: uuid.UUID) -> RoundSlot:
    """One round slot, or raise RoundSlotNotFoundError."""
    slot = db.get(RoundSlot, slot_id)
    if slot is None:
        raise RoundSlotNotFoundError
    return slot


def list_admitted_teams(db: Session, slot_id: uuid.UUID) -> list[Team]:
    """The teams a slot admits, by name. Empty means it admits all of them."""
    get_slot(db, slot_id)
    statement = (
        select(Team)
        .join(SlotTeam, onclause=col(SlotTeam.team_id) == col(Team.id))
        .where(SlotTeam.round_slot_id == slot_id)
        .order_by(col(Team.name))
    )
    return list(db.exec(statement).all())


def update_slot(
    db: Session,
    slot_id: uuid.UUID,
    *,
    description: str | None = None,
    close: bool = False,
    closes_at: datetime | None = None,
    team_ids: list[uuid.UUID] | None = None,
) -> RoundSlot:
    """Close a slot now, set a new cut-off, update admitted teams, or change
    the description.

    Closing sets the cut-off to now. A new cut-off must be in the future, so it
    can extend an open slot or reopen a closed one (R-24). A closed slot cannot
    otherwise be changed. ``team_ids`` replaces the allowlist; an empty list
    admits all teams. ``description`` replaces the current one; an empty value
    removes it. All changes are applied in a single transaction.
    """
    slot = get_slot(db, slot_id)
    now = datetime.now(UTC)
    # A closed slot is a record: only a reopen (a new cut-off) changes it.
    if is_closed(slot, now) and closes_at is None and not close:
        raise RoundSlotClosedError("This round slot is closed. Reopen it to change it.")
    if close:
        if now < slot.opens_at:
            raise RoundSlotNotOpenError("This round slot has not opened yet.")
        if not is_closed(slot, now):
            slot.closes_at = now
    if closes_at is not None:
        _ensure_window(slot.opens_at, closes_at, now)
        slot.closes_at = closes_at
    if team_ids is not None:
        _replace_admitted_teams(db, slot, team_ids)
    if description is not None:
        slot.description = description or None
    db.add(slot)
    db.commit()
    db.refresh(slot)
    return slot


def delete_slot(db: Session, slot_id: uuid.UUID) -> None:
    """Delete a slot that has not opened yet, with its admitted teams.

    A slot takes no submissions before it opens, so nothing else refers to it.
    Once it has opened it can only be closed.
    """
    slot = get_slot(db, slot_id)
    if datetime.now(UTC) >= slot.opens_at:
        raise RoundSlotOpenedError("This round slot has already opened.")
    _replace_admitted_teams(db, slot, [])
    db.flush()  # remove the admitted teams before the slot they point to
    db.delete(slot)
    db.commit()


def team_is_admitted(db: Session, slot_id: uuid.UUID, team_id: uuid.UUID) -> bool:
    """Whether a team may submit to a slot. A slot with no admitted-team rows
    admits every team; otherwise only the teams on its allowlist."""
    rows = db.exec(select(SlotTeam).where(SlotTeam.round_slot_id == slot_id)).all()
    if not rows:
        return True
    return any(row.team_id == team_id for row in rows)


def closed_reason(slot: RoundSlot, now: datetime) -> str | None:
    """Why a slot is not taking submissions at ``now``, or None when it is.

    A slot takes submissions from its opening time until it closes (R-23)."""
    if is_closed(slot, now):
        return "The round slot is closed."
    if now < slot.opens_at:
        return "The round slot is not open yet."
    return None
