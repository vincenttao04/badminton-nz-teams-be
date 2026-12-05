import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlmodel import Session

from app.models import RoundSlot, Team, TieLineup
from app.services.review import LineupDetail, latest_lineup, lineup_detail
from app.services.slots import closed_reason, list_slots, team_is_admitted


class TeamLineupNotFoundError(Exception):
    """Raised when a team has no lineup in a slot it can submit to now."""


@dataclass(frozen=True)
class TeamSlot:
    """A round slot a team can submit to now, with the team's latest lineup."""

    slot: RoundSlot
    number: int  # opening order among all the tournament's slots, from 1
    lineup: TieLineup | None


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
        if closed_reason(slot, now) is None and team_is_admitted(db, slot.id, team.id):
            lineup = latest_lineup(db, slot.id, team.id)
            available.append(TeamSlot(slot=slot, number=number, lineup=lineup))
    return available


def current_team_lineup(db: Session, team: Team, slot_id: uuid.UUID) -> LineupDetail:
    """The team's latest lineup in a slot it can submit to now, in full with a
    fresh check, so the builder can show and start from it.

    Raises TeamLineupNotFoundError for a slot outside the team's tournament, one
    not taking submissions or not admitting the team, or one it has not
    submitted to."""
    assert team.id is not None
    slot = db.get(RoundSlot, slot_id)
    if (
        slot is None
        or slot.tournament_id != team.tournament_id
        or closed_reason(slot, datetime.now(UTC)) is not None
        or not team_is_admitted(db, slot_id, team.id)
    ):
        raise TeamLineupNotFoundError
    lineup = latest_lineup(db, slot_id, team.id)
    if lineup is None:
        raise TeamLineupNotFoundError
    assert lineup.id is not None
    return lineup_detail(db, lineup.id)
