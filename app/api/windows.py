import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import AwareDatetime, BaseModel, ConfigDict, StringConstraints

from app.api.deps import DbSession, get_current_session, require_roles
from app.models import LineupWindow, Role
from app.models.enums import LineupWindowStatus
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

router = APIRouter(tags=["lineup windows"])

_require_official = Depends(require_roles(Role.TECHNICAL_OFFICIAL))
_require_session = Depends(get_current_session)

# One line on what a window is for. Officials and teams both see it.
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]


class LineupWindowOpen(BaseModel):
    description: Description | None = None
    opens_at: AwareDatetime | None = None
    closes_at: AwareDatetime | None = None
    team_ids: list[uuid.UUID] | None = None


class LineupWindowUpdate(BaseModel):
    # "closed" closes the window now. A new closes_at extends an open window or
    # reopens a closed one. A description replaces the current one; an empty
    # one (or null) removes it, and leaving it out keeps it.
    description: Description | None = None
    status: Literal[LineupWindowStatus.CLOSED] | None = None
    closes_at: AwareDatetime | None = None
    team_ids: list[uuid.UUID] | None = None


class LineupWindowResponse(BaseModel):
    id: uuid.UUID
    tournament_id: uuid.UUID
    description: str | None
    status: LineupWindowStatus
    opens_at: datetime
    closes_at: datetime | None
    created_at: datetime
    updated_at: datetime


class LineupWindowTeamMember(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str


class LineupWindowTeamsResponse(BaseModel):
    # admits_all is true when no teams are listed: the window admits every team
    # in its tournament.
    admits_all: bool
    teams: list[LineupWindowTeamMember]


def _window_response(window: LineupWindow) -> LineupWindowResponse:
    """A window with its status worked out from its cut-off."""
    return LineupWindowResponse.model_validate(
        {**window.model_dump(), "status": window_status(window, datetime.now(UTC))}
    )


def _window_not_found() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND, detail="Lineup Window not found"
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
    "/tournaments/{tournament_id}/windows",
    status_code=status.HTTP_201_CREATED,
    dependencies=[_require_official],
)
def open_lineup_window(
    tournament_id: uuid.UUID, body: LineupWindowOpen, db: DbSession
) -> LineupWindowResponse:
    try:
        get_tournament(db, tournament_id)
    except TournamentNotFoundError as exc:
        raise _tournament_not_found() from exc
    try:
        window = open_window(
            db,
            tournament_id=tournament_id,
            description=body.description,
            opens_at=body.opens_at,
            closes_at=body.closes_at,
            team_ids=body.team_ids,
        )
    except (LineupWindowCutOffError, LineupWindowTeamError) as exc:
        raise _unprocessable(str(exc)) from exc
    return _window_response(window)


@router.get("/tournaments/{tournament_id}/windows", dependencies=[_require_session])
def list_lineup_windows(
    tournament_id: uuid.UUID, db: DbSession
) -> list[LineupWindowResponse]:
    try:
        get_tournament(db, tournament_id)
    except TournamentNotFoundError as exc:
        raise _tournament_not_found() from exc
    return [_window_response(window) for window in list_windows(db, tournament_id)]


@router.get("/windows/{lineup_window_id}", dependencies=[_require_session])
def read_lineup_window(
    lineup_window_id: uuid.UUID, db: DbSession
) -> LineupWindowResponse:
    try:
        window = get_window(db, lineup_window_id)
    except LineupWindowNotFoundError as exc:
        raise _window_not_found() from exc
    return _window_response(window)


@router.get("/windows/{lineup_window_id}/teams", dependencies=[_require_session])
def list_lineup_window_teams(
    lineup_window_id: uuid.UUID, db: DbSession
) -> LineupWindowTeamsResponse:
    try:
        teams = list_admitted_teams(db, lineup_window_id)
    except LineupWindowNotFoundError as exc:
        raise _window_not_found() from exc
    return LineupWindowTeamsResponse(
        admits_all=not teams,
        teams=[LineupWindowTeamMember.model_validate(team) for team in teams],
    )


@router.patch("/windows/{lineup_window_id}", dependencies=[_require_official])
def update_lineup_window(
    lineup_window_id: uuid.UUID, body: LineupWindowUpdate, db: DbSession
) -> LineupWindowResponse:
    if body.status is not None and body.closes_at is not None:
        raise _unprocessable("Close the Lineup Window or set a new cut-off, not both.")
    if not body.model_fields_set:
        raise _unprocessable(
            "Close the Lineup Window, set a new cut-off, choose teams, "
            "or change the description."
        )
    if body.status is not None and body.closes_at is not None:
        raise _unprocessable("Close the Lineup Window or set a new cut-off, not both.")
    try:
        window = update_window(
            db,
            lineup_window_id,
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
        raise _window_not_found() from exc
    except (LineupWindowNotOpenError, LineupWindowClosedError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except (LineupWindowCutOffError, LineupWindowTeamError) as exc:
        raise _unprocessable(str(exc)) from exc
    return _window_response(window)


@router.delete(
    "/windows/{lineup_window_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[_require_official],
)
def delete_lineup_window(lineup_window_id: uuid.UUID, db: DbSession) -> None:
    """Delete a window that has not opened yet."""
    try:
        delete_window(db, lineup_window_id)
    except LineupWindowNotFoundError as exc:
        raise _window_not_found() from exc
    except LineupWindowOpenedError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
