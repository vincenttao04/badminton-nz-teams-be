import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict

from app.api.deps import DbSession, require_roles
from app.models import Role, TieLineup
from app.models.enums import Event, LineupStatus, LineupWindowStatus
from app.rules.results import ValidationResult
from app.services.lineups import NoApprovedListError
from app.services.review import (
    LineupActionError,
    LineupDetail,
    LineupNotFoundError,
    TeamSubmission,
    approve_lineup,
    flag_lineup,
    lineup_detail,
    lineup_versions,
    mark_copied,
    tournament_windows,
    window_submissions,
)
from app.services.tournaments import TournamentNotFoundError
from app.services.windows import LineupWindowNotFoundError, get_window, window_status

router = APIRouter(tags=["official review"])

_require_official = Depends(require_roles(Role.TECHNICAL_OFFICIAL))


class PlayerRef(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    member_id: str
    full_name: str


class SubmissionSummary(BaseModel):
    team_id: uuid.UUID
    team_name: str
    admitted: bool
    submitted: bool
    lineup_id: uuid.UUID | None
    version: int | None
    lineup_status: LineupStatus | None
    submitted_at: datetime | None


class LineupWindowSubmissionsResponse(BaseModel):
    lineup_window_id: uuid.UUID
    status: LineupWindowStatus
    submissions: list[SubmissionSummary]


class DashboardLineupWindow(BaseModel):
    id: uuid.UUID
    description: str | None
    status: LineupWindowStatus
    opens_at: datetime
    closes_at: datetime
    submissions: list[SubmissionSummary]


class DashboardResponse(BaseModel):
    tournament_id: uuid.UUID
    windows: list[DashboardLineupWindow]


class LineupEntryDetailResponse(BaseModel):
    event: Event
    position: int
    player: PlayerRef
    partner: PlayerRef | None


class LineupDetailResponse(BaseModel):
    id: uuid.UUID
    lineup_window_id: uuid.UUID
    team_id: uuid.UUID
    team_name: str
    version: int
    status: LineupStatus
    copied_at: datetime | None
    submitted_at: datetime
    entries: list[LineupEntryDetailResponse]
    result: ValidationResult


class LineupStateResponse(BaseModel):
    id: uuid.UUID
    version: int
    status: LineupStatus
    copied_at: datetime | None


class LineupVersion(BaseModel):
    id: uuid.UUID
    version: int
    status: LineupStatus
    submitted_at: datetime


def _summaries(items: list[TeamSubmission]) -> list[SubmissionSummary]:
    summaries: list[SubmissionSummary] = []
    for item in items:
        assert item.team.id is not None
        lineup = item.lineup
        summaries.append(
            SubmissionSummary(
                team_id=item.team.id,
                team_name=item.team.name,
                admitted=item.admitted,
                submitted=lineup is not None,
                lineup_id=lineup.id if lineup is not None else None,
                version=lineup.version if lineup is not None else None,
                lineup_status=lineup.status if lineup is not None else None,
                submitted_at=lineup.created_at if lineup is not None else None,
            )
        )
    return summaries


def _detail_response(detail: LineupDetail) -> LineupDetailResponse:
    lineup = detail.lineup
    assert lineup.id is not None
    assert lineup.created_at is not None
    assert detail.team.id is not None
    return LineupDetailResponse(
        id=lineup.id,
        lineup_window_id=lineup.lineup_window_id,
        team_id=detail.team.id,
        team_name=detail.team.name,
        version=lineup.version,
        status=lineup.status,
        copied_at=lineup.copied_at,
        submitted_at=lineup.created_at,
        entries=[
            LineupEntryDetailResponse(
                event=entry.event,
                position=entry.position,
                player=PlayerRef.model_validate(entry.player),
                partner=(
                    PlayerRef.model_validate(entry.partner)
                    if entry.partner is not None
                    else None
                ),
            )
            for entry in detail.entries
        ],
        result=detail.result,
    )


def _state_response(lineup: TieLineup) -> LineupStateResponse:
    assert lineup.id is not None
    return LineupStateResponse(
        id=lineup.id,
        version=lineup.version,
        status=lineup.status,
        copied_at=lineup.copied_at,
    )


def _version(lineup: TieLineup) -> LineupVersion:
    assert lineup.id is not None
    assert lineup.created_at is not None
    return LineupVersion(
        id=lineup.id,
        version=lineup.version,
        status=lineup.status,
        submitted_at=lineup.created_at,
    )


def _lineup_not_found() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND, detail="Tie lineup not found"
    )


def _conflict(exc: LineupActionError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))


@router.get("/windows/{lineup_window_id}/submissions", dependencies=[_require_official])
def read_window_submissions(
    lineup_window_id: uuid.UUID, db: DbSession
) -> LineupWindowSubmissionsResponse:
    try:
        window = get_window(db, lineup_window_id)
    except LineupWindowNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Lineup Window not found"
        ) from exc
    return LineupWindowSubmissionsResponse(
        lineup_window_id=lineup_window_id,
        status=window_status(window, datetime.now(UTC)),
        submissions=_summaries(window_submissions(db, window)),
    )


@router.get("/tournaments/{tournament_id}/dashboard", dependencies=[_require_official])
def read_tournament_dashboard(
    tournament_id: uuid.UUID, db: DbSession
) -> DashboardResponse:
    try:
        windows = tournament_windows(db, tournament_id)
    except TournamentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Tournament not found"
        ) from exc
    dashboard_windows: list[DashboardLineupWindow] = []
    now = datetime.now(UTC)
    for window in windows:
        assert window.id is not None
        dashboard_windows.append(
            DashboardLineupWindow(
                id=window.id,
                description=window.description,
                status=window_status(window, now),
                opens_at=window.opens_at,
                closes_at=window.closes_at,
                submissions=_summaries(window_submissions(db, window)),
            )
        )
    return DashboardResponse(tournament_id=tournament_id, windows=dashboard_windows)


@router.get("/lineups/{lineup_id}", dependencies=[_require_official])
def read_lineup(lineup_id: uuid.UUID, db: DbSession) -> LineupDetailResponse:
    try:
        detail = lineup_detail(db, lineup_id)
    except LineupNotFoundError as exc:
        raise _lineup_not_found() from exc
    except NoApprovedListError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="This team has no approved list to check against.",
        ) from exc
    return _detail_response(detail)


@router.get("/lineups/{lineup_id}/versions", dependencies=[_require_official])
def read_lineup_versions(lineup_id: uuid.UUID, db: DbSession) -> list[LineupVersion]:
    """Every version of the lineup's team in its Lineup Window, newest first."""
    try:
        versions = lineup_versions(db, lineup_id)
    except LineupNotFoundError as exc:
        raise _lineup_not_found() from exc
    return [_version(lineup) for lineup in versions]


@router.post("/lineups/{lineup_id}/approve", dependencies=[_require_official])
def approve(lineup_id: uuid.UUID, db: DbSession) -> LineupStateResponse:
    try:
        return _state_response(approve_lineup(db, lineup_id))
    except LineupNotFoundError as exc:
        raise _lineup_not_found() from exc
    except LineupActionError as exc:
        raise _conflict(exc) from exc


@router.post("/lineups/{lineup_id}/flag", dependencies=[_require_official])
def flag(lineup_id: uuid.UUID, db: DbSession) -> LineupStateResponse:
    try:
        return _state_response(flag_lineup(db, lineup_id))
    except LineupNotFoundError as exc:
        raise _lineup_not_found() from exc
    except LineupActionError as exc:
        raise _conflict(exc) from exc


@router.post("/lineups/{lineup_id}/copied", dependencies=[_require_official])
def copied(lineup_id: uuid.UUID, db: DbSession) -> LineupStateResponse:
    try:
        return _state_response(mark_copied(db, lineup_id))
    except LineupNotFoundError as exc:
        raise _lineup_not_found() from exc
    except LineupActionError as exc:
        raise _conflict(exc) from exc
