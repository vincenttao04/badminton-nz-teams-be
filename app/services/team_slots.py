from dataclasses import dataclass
from datetime import UTC, datetime

from sqlmodel import Session

from app.models import RoundSlot, RoundSlotStatus, Team, TieLineup
from app.services.review import latest_lineup
from app.services.slots import list_slots, team_is_admitted


@dataclass(frozen=True)
class TeamSlot:
    """A round slot a team can submit to now, with the team's latest lineup."""

    slot: RoundSlot
    number: int  # opening order among all the tournament's slots, from 1
    lineup: TieLineup | None


def _is_open_now(slot: RoundSlot, now: datetime) -> bool:
    return (
        slot.status is RoundSlotStatus.OPEN
        and slot.opens_at <= now
        and (slot.closes_at is None or now < slot.closes_at)
    )


def open_team_slots(db: Session, team: Team) -> list[TeamSlot]:
    """The slots a team can submit to right now: open, past their opening
    time, before their cut-off, and admitting the team. Each is numbered as
    officials see it and carries the team's latest lineup, if any. Closed and
    upcoming slots are not shown to teams."""
    assert team.id is not None
    now = datetime.now(UTC)
    available: list[TeamSlot] = []
    for number, slot in enumerate(list_slots(db, team.tournament_id), start=1):
        assert slot.id is not None
        if _is_open_now(slot, now) and team_is_admitted(db, slot.id, team.id):
            lineup = latest_lineup(db, slot.id, team.id)
            available.append(TeamSlot(slot=slot, number=number, lineup=lineup))
    return available
