"""Shared test data builders and sign-in helpers for the backend tests.

Builders write straight to the database and return what they made. Sign-in
helpers go through the real login endpoints, so a test runs as that principal.
"""

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.auth.hashing import hash_secret
from app.models import (
    Association,
    LineupStatus,
    LineupWindow,
    LineupWindowTeam,
    Player,
    Role,
    RoleAssignment,
    Team,
    TieLineup,
    Tournament,
    User,
)
from app.models.enums import Event
from app.services.approved_lists import (
    ApprovedListEntryInput,
    PlayerInput,
    create_approved_list,
)

PASSWORD = "pw"
ACCESS_CODE = "team-access-code"
OFFICIAL_EMAIL = "official@example.com"
PLAIN_EMAIL = "plain@example.com"

# Two Men's Singles players and one Men's Doubles pair, in approved order.
STANDARD_LIST = [
    ApprovedListEntryInput(Event.MENS_SINGLES, 1, PlayerInput("M1", "Ana"), None),
    ApprovedListEntryInput(Event.MENS_SINGLES, 2, PlayerInput("M2", "Bea"), None),
    ApprovedListEntryInput(
        Event.MENS_DOUBLES, 1, PlayerInput("M3", "Dan"), PlayerInput("M4", "Eve")
    ),
]


# Data builders


def make_tournament(
    db: Session,
    *,
    name: str = "Nationals",
    starts_at: datetime | None = None,
    ends_at: datetime | None = None,
    mens_singles: int = 1,
    womens_singles: int = 1,
    mens_doubles: int = 1,
    womens_doubles: int = 1,
    mixed_doubles: int = 1,
) -> uuid.UUID:
    """A tournament, running from now for a year unless dates are given."""
    now = datetime.now(UTC)
    tournament = Tournament(
        name=name,
        starts_at=starts_at or now,
        ends_at=ends_at or now + timedelta(days=365),
        mens_singles_matches=mens_singles,
        womens_singles_matches=womens_singles,
        mens_doubles_matches=mens_doubles,
        womens_doubles_matches=womens_doubles,
        mixed_doubles_matches=mixed_doubles,
    )
    db.add(tournament)
    db.commit()
    assert tournament.id is not None
    return tournament.id


def make_association(db: Session, name: str = "Waikato") -> Association:
    association = Association(name=name)
    db.add(association)
    db.commit()
    assert association.id is not None
    return association


def make_team(
    db: Session,
    tournament_id: uuid.UUID,
    *,
    name: str = "Team A",
    association_id: uuid.UUID | None = None,
    access_code: str | None = ACCESS_CODE,
) -> Team:
    """A team in the tournament, under its own association unless one is given.
    It can sign in with ``access_code``; pass None for a team with no access."""
    if association_id is None:
        association_id = make_association(db, f"Assoc {name}").id
        assert association_id is not None
    team = Team(
        name=name,
        association_id=association_id,
        tournament_id=tournament_id,
        access_details=hash_secret(access_code) if access_code else None,
    )
    db.add(team)
    db.commit()
    db.refresh(team)
    assert team.id is not None
    return team


def make_standard_team(db: Session, *, name: str = "Team A") -> Team:
    """A team that can sign in, in its own tournament whose tie is two Men's
    Singles matches and one Men's Doubles match: the shape STANDARD_LIST fills."""
    tournament_id = make_tournament(
        db, womens_singles=0, mens_singles=2, womens_doubles=0, mixed_doubles=0
    )
    return make_team(db, tournament_id, name=name)


def make_user(
    db: Session,
    *,
    email: str = OFFICIAL_EMAIL,
    full_name: str = "Official",
    password: str = PASSWORD,
    active: bool = True,
    official: bool = False,
) -> User:
    """An account, with the Technical Official role when ``official`` is set."""
    user = User(
        email=email,
        full_name=full_name,
        hashed_password=hash_secret(password),
        is_active=active,
    )
    db.add(user)
    db.commit()
    assert user.id is not None
    if official:
        db.add(RoleAssignment(user_id=user.id, role=Role.TECHNICAL_OFFICIAL))
        db.commit()
    return user


def make_window(
    db: Session,
    tournament_id: uuid.UUID,
    *,
    opens_at: datetime | None = None,
    closes_at: datetime | None = None,
    admit: Iterable[uuid.UUID] | None = None,
) -> uuid.UUID:
    """A Lineup Window, open from now unless ``opens_at`` is given, with a
    cut-off a day after it opens unless ``closes_at`` is given. With ``admit``
    it admits only those teams; without, every team the tournament has now."""
    opened_at = opens_at or datetime.now(UTC)
    window = LineupWindow(
        tournament_id=tournament_id,
        opens_at=opened_at,
        closes_at=closes_at or opened_at + timedelta(days=1),
    )
    db.add(window)
    db.commit()
    assert window.id is not None
    if admit is None:
        teams = db.exec(select(Team).where(Team.tournament_id == tournament_id))
        admit = [team.id for team in teams if team.id is not None]
    for team_id in admit:
        db.add(LineupWindowTeam(lineup_window_id=window.id, team_id=team_id))
    db.commit()
    return window.id


def seed_approved_list(
    db: Session,
    team_id: uuid.UUID,
    entries: list[ApprovedListEntryInput] = STANDARD_LIST,
) -> dict[str, uuid.UUID]:
    """Record an approved list for the team. Returns player ids by member id."""
    create_approved_list(db, team_id, entries)
    players: dict[str, uuid.UUID] = {}
    for player in db.exec(select(Player)).all():
        assert player.id is not None
        players[player.member_id] = player.id
    return players


def add_lineup(
    db: Session,
    lineup_window_id: uuid.UUID,
    team_id: uuid.UUID,
    *,
    status: LineupStatus = LineupStatus.SUBMITTED,
    version: int = 1,
) -> uuid.UUID:
    """A lineup row written straight to the database, with no entries."""
    lineup = TieLineup(
        lineup_window_id=lineup_window_id,
        team_id=team_id,
        version=version,
        status=status,
    )
    db.add(lineup)
    db.commit()
    assert lineup.id is not None
    return lineup.id


# Sign-in


def login_official(client: TestClient, db: Session) -> User:
    """Sign in as a new Technical Official."""
    user = make_user(db, official=True)
    _login(client, OFFICIAL_EMAIL)
    return user


def login_plain(client: TestClient, db: Session) -> User:
    """Sign in as a new account with no role."""
    user = make_user(db, email=PLAIN_EMAIL, full_name="Plain")
    _login(client, PLAIN_EMAIL)
    return user


def login_team(client: TestClient, team: Team, access_code: str = ACCESS_CODE) -> None:
    """Sign in as the team with its access code."""
    response = client.post(
        "/v1/auth/team-login",
        json={"team_id": str(team.id), "access_code": access_code},
    )
    assert response.status_code == 204, response.text


def _login(client: TestClient, email: str) -> None:
    response = client.post(
        "/v1/auth/login", json={"email": email, "password": PASSWORD}
    )
    assert response.status_code == 204, response.text


# Lineups through the team endpoints


def context_units(client: TestClient) -> list[dict[str, Any]]:
    """The signed-in team's approved units, as the builder receives them."""
    response = client.get("/v1/lineup/context")
    assert response.status_code == 200, response.text
    units: list[dict[str, Any]] = response.json()["approved_list"]
    return units


def unit_player_id(units: list[dict[str, Any]], event: str, position: int) -> str:
    player_id: str = _unit(units, event, position)["player"]["id"]
    return player_id


def unit_partner_id(units: list[dict[str, Any]], event: str, position: int) -> str:
    partner_id: str = _unit(units, event, position)["partner"]["id"]
    return partner_id


def _unit(units: list[dict[str, Any]], event: str, position: int) -> dict[str, Any]:
    for unit in units:
        if unit["event"] == event and unit["position"] == position:
            return unit
    raise AssertionError(f"no {event} unit at position {position}")


def valid_entries(units: list[dict[str, Any]]) -> list[dict[str, object]]:
    """A lineup that passes for two Men's Singles and one Men's Doubles match."""
    return [
        {
            "event": "mens_singles",
            "position": 1,
            "player_id": unit_player_id(units, "mens_singles", 1),
        },
        {
            "event": "mens_singles",
            "position": 2,
            "player_id": unit_player_id(units, "mens_singles", 2),
        },
        {
            "event": "mens_doubles",
            "position": 1,
            "player_id": unit_player_id(units, "mens_doubles", 1),
            "partner_id": unit_partner_id(units, "mens_doubles", 1),
        },
    ]


def submit_lineup(
    client: TestClient,
    lineup_window_id: uuid.UUID,
    entries: list[dict[str, object]] | None = None,
) -> Any:
    """Submit as the signed-in team; a valid lineup unless entries are given."""
    if entries is None:
        entries = valid_entries(context_units(client))
    return client.post(
        "/v1/lineup/submit",
        json={"lineup_window_id": str(lineup_window_id), "entries": entries},
    )
