import uuid
from datetime import datetime

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import CurrentTeam, DbSession
from app.models import Team, Tournament
from app.models.enums import Event, LineupStatus, LineupWindowStatus
from app.rules import Entry, Lineup
from app.rules.results import ValidationResult
from app.services.lineups import (
    LineupShapeError,
    LineupWindowNotAcceptingError,
    NoApprovedListError,
    TeamNotAdmittedError,
    UnknownPlayerError,
    check_team_lineup,
    list_approved_units,
    submit_lineup,
    tie_format_for_team,
)
from app.services.team_windows import (
    TeamLineupNotFoundError,
    current_team_lineup,
    team_windows,
)
from app.services.teams import list_teams
from app.services.windows import LineupWindowNotFoundError

router = APIRouter(prefix="/lineup", tags=["tie lineup"])


class PlayerRef(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    member_id: str
    full_name: str


class EntryResponse(BaseModel):
    """A player, or a pair, at an event position: on an approved list or in a
    lineup."""

    model_config = ConfigDict(from_attributes=True)

    event: Event
    position: int
    player: PlayerRef
    partner: PlayerRef | None


class LineupContextResponse(BaseModel):
    tie_format: dict[Event, int]
    approved_list: list[EntryResponse]


class LineupEntryInput(BaseModel):
    event: Event
    position: int
    player_id: uuid.UUID
    partner_id: uuid.UUID | None = None


class LineupCheckRequest(BaseModel):
    entries: list[LineupEntryInput] = Field(default_factory=list)


class LineupSubmitRequest(BaseModel):
    lineup_window_id: uuid.UUID
    entries: list[LineupEntryInput] = Field(default_factory=list)


class LineupSubmitResponse(BaseModel):
    id: uuid.UUID
    lineup_window_id: uuid.UUID
    team_id: uuid.UUID
    version: int
    status: LineupStatus
    submitted_at: datetime
    result: ValidationResult


class TeamLineupSummary(BaseModel):
    id: uuid.UUID
    version: int
    status: LineupStatus
    submitted_at: datetime


class TeamLineupWindowResponse(BaseModel):
    id: uuid.UUID
    description: str | None
    # Opening order among all the tournament's Lineup Windows, as officials
    # number them.
    number: int
    status: LineupWindowStatus
    # Whether the window admits the team. Only an open window that admits it
    # takes a lineup from it.
    admitted: bool
    opens_at: datetime
    closes_at: datetime
    lineup: TeamLineupSummary | None


class TeamLineupResponse(BaseModel):
    id: uuid.UUID
    version: int
    status: LineupStatus
    submitted_at: datetime
    entries: list[EntryResponse]
    result: ValidationResult


class TeamLineupWindowsResponse(BaseModel):
    tournament_name: str
    windows: list[TeamLineupWindowResponse]


class TournamentTeamResponse(BaseModel):
    id: uuid.UUID
    name: str
    association: str


class ListedPlayer(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    full_name: str


class ListedUnit(BaseModel):
    """A player, or a pair, on a team's Approved Team List."""

    player: ListedPlayer
    partner: ListedPlayer | None


class ListedEvent(BaseModel):
    event: Event
    # In approved order.
    units: list[ListedUnit]


class TeamApprovedListResponse(BaseModel):
    team: TournamentTeamResponse
    # Events in tie order. None when the team has no Approved Team List yet.
    events: list[ListedEvent] | None


def _to_lineup(entries: list[LineupEntryInput]) -> Lineup:
    return Lineup(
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


def _no_approved_list() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail="This team has no approved list to build from.",
    )


@router.get("/context")
def read_lineup_context(team: CurrentTeam, db: DbSession) -> LineupContextResponse:
    assert team.id is not None
    tie_format = tie_format_for_team(db, team)
    try:
        units = list_approved_units(db, team.id)
    except NoApprovedListError as exc:
        raise _no_approved_list() from exc
    return LineupContextResponse(
        tie_format=tie_format.matches_per_event,
        approved_list=[EntryResponse.model_validate(unit) for unit in units],
    )


@router.post("/check")
def check_lineup(
    body: LineupCheckRequest, team: CurrentTeam, db: DbSession
) -> ValidationResult:
    try:
        return check_team_lineup(db, team, _to_lineup(body.entries))
    except NoApprovedListError as exc:
        raise _no_approved_list() from exc


@router.post(
    "/submit",
    status_code=status.HTTP_201_CREATED,
    responses={
        status.HTTP_200_OK: {
            "model": LineupSubmitResponse,
            "description": "Unchanged: the current version, with no new one",
        }
    },
)
def submit_lineup_endpoint(
    body: LineupSubmitRequest, team: CurrentTeam, db: DbSession, response: Response
) -> LineupSubmitResponse:
    """Record a new version of the team's lineup in a Lineup Window (201). A
    lineup with the same matches as the current one creates no version (200)."""
    try:
        outcome = submit_lineup(
            db, team, body.lineup_window_id, _to_lineup(body.entries)
        )
    except LineupWindowNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Lineup Window not found"
        ) from exc
    except LineupWindowNotAcceptingError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except TeamNotAdmittedError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This team is not admitted to the Lineup Window.",
        ) from exc
    except (LineupShapeError, UnknownPlayerError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    except NoApprovedListError as exc:
        raise _no_approved_list() from exc
    if not outcome.created:
        response.status_code = status.HTTP_200_OK
    submission = outcome.lineup
    assert submission.id is not None
    assert submission.created_at is not None
    return LineupSubmitResponse(
        id=submission.id,
        lineup_window_id=submission.lineup_window_id,
        team_id=submission.team_id,
        version=submission.version,
        status=submission.status,
        submitted_at=submission.created_at,
        result=outcome.result,
    )


@router.get("/windows")
def read_team_windows(team: CurrentTeam, db: DbSession) -> TeamLineupWindowsResponse:
    """The Lineup Windows the signed-in team can see: those that have opened and
    admit it or hold its lineup, open or closed."""
    tournament = db.get(Tournament, team.tournament_id)
    assert tournament is not None
    windows: list[TeamLineupWindowResponse] = []
    for item in team_windows(db, team):
        assert item.window.id is not None
        lineup = item.lineup
        summary: TeamLineupSummary | None = None
        if lineup is not None:
            assert lineup.id is not None
            assert lineup.created_at is not None
            summary = TeamLineupSummary(
                id=lineup.id,
                version=lineup.version,
                status=lineup.status,
                submitted_at=lineup.created_at,
            )
        windows.append(
            TeamLineupWindowResponse(
                id=item.window.id,
                description=item.window.description,
                number=item.number,
                status=item.status,
                admitted=item.admitted,
                opens_at=item.window.opens_at,
                closes_at=item.window.closes_at,
                lineup=summary,
            )
        )
    return TeamLineupWindowsResponse(tournament_name=tournament.name, windows=windows)


@router.get("/windows/{lineup_window_id}")
def read_team_lineup(
    lineup_window_id: uuid.UUID, team: CurrentTeam, db: DbSession
) -> TeamLineupResponse:
    """The signed-in team's latest lineup in a Lineup Window, open or closed."""
    try:
        detail = current_team_lineup(db, team, lineup_window_id)
    except TeamLineupNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No lineup in this Lineup Window",
        ) from exc
    except NoApprovedListError as exc:
        raise _no_approved_list() from exc
    lineup = detail.lineup
    assert lineup.id is not None
    assert lineup.created_at is not None
    return TeamLineupResponse(
        id=lineup.id,
        version=lineup.version,
        status=lineup.status,
        submitted_at=lineup.created_at,
        entries=[EntryResponse.model_validate(entry) for entry in detail.entries],
        result=detail.result,
    )


def _tournament_team(team: Team) -> TournamentTeamResponse:
    assert team.id is not None
    return TournamentTeamResponse(
        id=team.id, name=team.name, association=team.association.name
    )


@router.get("/teams")
def read_tournament_teams(
    team: CurrentTeam, db: DbSession
) -> list[TournamentTeamResponse]:
    """Every team in the signed-in team's tournament, its own included."""
    return [_tournament_team(item) for item in list_teams(db, team.tournament_id)]


@router.get("/teams/{team_id}/approved-list")
def read_team_approved_list(
    team_id: uuid.UUID, team: CurrentTeam, db: DbSession
) -> TeamApprovedListResponse:
    """A team's current Approved Team List, read only, for any team in the
    signed-in team's tournament. Names only: no ranks, lineups or results."""
    listed = db.get(Team, team_id)
    if listed is None or listed.tournament_id != team.tournament_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Team not found"
        )
    try:
        units = list_approved_units(db, team_id)
    except NoApprovedListError:
        return TeamApprovedListResponse(team=_tournament_team(listed), events=None)
    events = [
        ListedEvent(
            event=event,
            units=[
                ListedUnit.model_validate(unit, from_attributes=True)
                for unit in sorted(units, key=lambda unit: unit.position)
                if unit.event == event
            ],
        )
        for event in Event
    ]
    return TeamApprovedListResponse(
        team=_tournament_team(listed),
        events=[item for item in events if item.units],
    )
