import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import AwareDatetime, BaseModel, ConfigDict, StringConstraints

from app.api.deps import DbSession, get_current_session, require_roles
from app.models import LineupWindow, Role
from app.models.enums import RoundSlotStatus
from app.services.tournaments import TournamentNotFoundError, get_tournament
from app.services.windows import (
    LineupWindowClosedError,
    LineupWindowCutOffError,
    LineupWindowNotFoundError,
    LineupWindowNotOpenError,
    LineupWindowOpenedError,
    LineupWindowTeamError,
    delete_window,
    get_window,
    list_admitted_teams,
    list_windows,
    open_window,
    update_window,
    window_status,
)

router = APIRouter(tags=["round slots"])

_require_official = Depends(require_roles(Role.TECHNICAL_OFFICIAL))
_require_session = Depends(get_current_session)

# One line on what a slot is for. Officials and teams both see it.
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]


class SlotOpen(BaseModel):
    description: Description | None = None
    opens_at: AwareDatetime | None = None
    closes_at: AwareDatetime | None = None
    team_ids: list[uuid.UUID] | None = None


class SlotUpdate(BaseModel):
    # "closed" closes the slot now. A new closes_at extends an open slot or
    # reopens a closed one. A description replaces the current one; an empty
    # one (or null) removes it, and leaving it out keeps it.
    description: Description | None = None
    status: Literal[RoundSlotStatus.CLOSED] | None = None
    closes_at: AwareDatetime | None = None
    team_ids: list[uuid.UUID] | None = None


class SlotResponse(BaseModel):
    id: uuid.UUID
    tournament_id: uuid.UUID
    description: str | None
    status: RoundSlotStatus
    opens_at: datetime
    closes_at: datetime | None
    created_at: datetime
    updated_at: datetime


class SlotTeamMember(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str


class SlotTeamsResponse(BaseModel):
    # admits_all is true when no teams are listed: the slot admits every team
    # in its tournament.
    admits_all: bool
    teams: list[SlotTeamMember]


def _slot_response(slot: LineupWindow) -> SlotResponse:
    """A slot with its status worked out from its cut-off."""
    return SlotResponse.model_validate(
        {**slot.model_dump(), "status": window_status(slot, datetime.now(UTC))}
    )


def _slot_not_found() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND, detail="Round slot not found"
    )


def _tournament_not_found() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND, detail="Tournament not found"
    )


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail
    )


@router.post(
    "/tournaments/{tournament_id}/slots",
    status_code=status.HTTP_201_CREATED,
    dependencies=[_require_official],
)
def open_round_slot(
    tournament_id: uuid.UUID, body: SlotOpen, db: DbSession
) -> SlotResponse:
    try:
        get_tournament(db, tournament_id)
    except TournamentNotFoundError as exc:
        raise _tournament_not_found() from exc
    try:
        slot = open_window(
            db,
            tournament_id=tournament_id,
            description=body.description,
            opens_at=body.opens_at,
            closes_at=body.closes_at,
            team_ids=body.team_ids,
        )
    except (LineupWindowCutOffError, LineupWindowTeamError) as exc:
        raise _unprocessable(str(exc)) from exc
    return _slot_response(slot)


@router.get("/tournaments/{tournament_id}/slots", dependencies=[_require_session])
def list_round_slots(tournament_id: uuid.UUID, db: DbSession) -> list[SlotResponse]:
    try:
        get_tournament(db, tournament_id)
    except TournamentNotFoundError as exc:
        raise _tournament_not_found() from exc
    return [_slot_response(slot) for slot in list_windows(db, tournament_id)]


@router.get("/slots/{slot_id}", dependencies=[_require_session])
def read_round_slot(slot_id: uuid.UUID, db: DbSession) -> SlotResponse:
    try:
        slot = get_window(db, slot_id)
    except LineupWindowNotFoundError as exc:
        raise _slot_not_found() from exc
    return _slot_response(slot)


@router.get("/slots/{slot_id}/teams", dependencies=[_require_session])
def list_round_slot_teams(slot_id: uuid.UUID, db: DbSession) -> SlotTeamsResponse:
    try:
        teams = list_admitted_teams(db, slot_id)
    except LineupWindowNotFoundError as exc:
        raise _slot_not_found() from exc
    return SlotTeamsResponse(
        admits_all=not teams,
        teams=[SlotTeamMember.model_validate(team) for team in teams],
    )


@router.patch("/slots/{slot_id}", dependencies=[_require_official])
def update_round_slot(
    slot_id: uuid.UUID, body: SlotUpdate, db: DbSession
) -> SlotResponse:
    if body.status is not None and body.closes_at is not None:
        raise _unprocessable("Close the slot or set a new cut-off, not both.")
    if not body.model_fields_set:
        raise _unprocessable(
            "Close the slot, set a new cut-off, choose teams, "
            "or change the description."
        )
    if body.status is not None and body.closes_at is not None:
        raise _unprocessable("Close the slot or set a new cut-off, not both.")
    try:
        slot = update_window(
            db,
            slot_id,
            close=body.status is not None,
            closes_at=body.closes_at,
            team_ids=body.team_ids,
            # Sent but empty clears it; left out keeps it.
            description=(
                (body.description or "")
                if "description" in body.model_fields_set
                else None
            ),
        )
    except LineupWindowNotFoundError as exc:
        raise _slot_not_found() from exc
    except (LineupWindowNotOpenError, LineupWindowClosedError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except (LineupWindowCutOffError, LineupWindowTeamError) as exc:
        raise _unprocessable(str(exc)) from exc
    return _slot_response(slot)


@router.delete(
    "/slots/{slot_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[_require_official],
)
def delete_round_slot(slot_id: uuid.UUID, db: DbSession) -> None:
    """Delete a slot that has not opened yet."""
    try:
        delete_window(db, slot_id)
    except LineupWindowNotFoundError as exc:
        raise _slot_not_found() from exc
    except LineupWindowOpenedError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
