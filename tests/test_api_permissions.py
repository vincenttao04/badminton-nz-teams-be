"""Each endpoint is recorded here as official only, team only, or public.

A team signs in with access details and may only build, check, submit and
read its own lineups. A Technical Official signs in with an account and runs
the tournament. Neither may use the other's endpoints, even on records that
exist, so a refusal here is a 403 and never a 404. An account without the
official role is refused the officials' endpoints, and a signed-out caller
gets 401 from anything that is not public.

A new endpoint fails test_every_endpoint_is_recorded until it is added to one
of the three tables below, and a public one must give its reason.
"""

import uuid
from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from app.main import create_app
from app.models import LineupWindow, Team
from tests.factories import (
    add_lineup,
    login_official,
    login_plain,
    login_team,
    make_standard_team,
    make_window,
    seed_approved_list,
)


@dataclass
class _Records:
    team: Team
    tournament_id: uuid.UUID
    lineup_window_id: uuid.UUID
    lineup_id: uuid.UUID


def _records(db_session: Session) -> _Records:
    """A team with an approved list, an open window and a lineup in it."""
    team = make_standard_team(db_session)
    assert team.id is not None
    seed_approved_list(db_session, team.id)
    lineup_window_id = make_window(db_session, team.tournament_id)
    lineup_id = add_lineup(db_session, lineup_window_id, team.id)
    return _Records(team, team.tournament_id, lineup_window_id, lineup_id)


# (method, path) as the app declares it, with placeholders filled from _Records.
OFFICIAL_ONLY = [
    ("GET", "/v1/tournaments"),
    ("POST", "/v1/tournaments"),
    ("GET", "/v1/tournaments/{tournament_id}"),
    ("PATCH", "/v1/tournaments/{tournament_id}"),
    ("GET", "/v1/tournaments/{tournament_id}/dashboard"),
    ("GET", "/v1/tournaments/{tournament_id}/windows"),
    ("POST", "/v1/tournaments/{tournament_id}/windows"),
    ("GET", "/v1/windows/{lineup_window_id}"),
    ("PATCH", "/v1/windows/{lineup_window_id}"),
    ("DELETE", "/v1/windows/{lineup_window_id}"),
    ("GET", "/v1/windows/{lineup_window_id}/teams"),
    ("GET", "/v1/windows/{lineup_window_id}/submissions"),
    ("GET", "/v1/lineups/{lineup_id}"),
    ("GET", "/v1/lineups/{lineup_id}/versions"),
    ("POST", "/v1/lineups/{lineup_id}/approve"),
    ("POST", "/v1/lineups/{lineup_id}/flag"),
    ("POST", "/v1/lineups/{lineup_id}/copied"),
    ("POST", "/v1/teams/{team_id}/access-details"),
    ("POST", "/v1/teams/{team_id}/approved-list"),
]

TEAM_ONLY = [
    ("GET", "/v1/lineup/context"),
    ("POST", "/v1/lineup/check"),
    ("POST", "/v1/lineup/submit"),
    ("GET", "/v1/lineup/windows"),
    ("GET", "/v1/lineup/windows/{lineup_window_id}"),
    ("GET", "/v1/lineup/teams"),
    ("GET", "/v1/lineup/teams/{team_id}/approved-list"),
]

# Reachable without the official role or a team session, and why.
PUBLIC = {
    ("POST", "/v1/auth/login"): "An official must be able to sign in.",
    ("POST", "/v1/auth/team-login"): "A team must be able to sign in.",
    ("POST", "/v1/auth/logout"): "Signing out needs no role.",
    ("GET", "/v1/auth/me"): (
        "Any session may ask who it is; signed out, it gets 401 and nothing else."
    ),
    ("GET", "/v1/tournaments/active"): (
        "Team sign in lists the running tournaments, by id and name only."
    ),
    ("GET", "/v1/tournaments/{tournament_id}/teams"): (
        "Team sign in lists a running tournament's teams, by id and name only; "
        "anyone but an official gets 404 outside the tournament's dates."
    ),
    ("GET", "/health"): "Liveness check for the host; returns no data.",
    ("GET", "/health/ready"): "Readiness check for the host; returns no data.",
}


def _path(template: str, records: _Records) -> str:
    return template.format(
        tournament_id=records.tournament_id,
        lineup_window_id=records.lineup_window_id,
        lineup_id=records.lineup_id,
        team_id=records.team.id,
    )


def test_every_endpoint_is_recorded() -> None:
    # Every endpoint the app serves, as its OpenAPI schema lists them.
    declared = {
        (method.upper(), path)
        for path, operations in create_app().openapi()["paths"].items()
        for method in operations
    }
    recorded = [*OFFICIAL_ONLY, *TEAM_ONLY, *PUBLIC]
    assert len(recorded) == len(set(recorded)), "an endpoint is recorded twice"
    assert set(recorded) == declared


@pytest.mark.parametrize("endpoint", list(PUBLIC))
def test_every_public_endpoint_gives_a_reason(endpoint: tuple[str, str]) -> None:
    assert PUBLIC[endpoint].strip()


@pytest.mark.parametrize(("method", "template"), OFFICIAL_ONLY)
def test_a_team_cannot_use_an_official_endpoint(
    client: TestClient, db_session: Session, method: str, template: str
) -> None:
    records = _records(db_session)
    login_team(client, records.team)
    response = client.request(method, _path(template, records), json={})
    assert response.status_code == 403
    assert response.json()["detail"] == "Account access required"


@pytest.mark.parametrize(("method", "template"), OFFICIAL_ONLY)
def test_an_account_without_the_official_role_cannot_use_an_official_endpoint(
    client: TestClient, db_session: Session, method: str, template: str
) -> None:
    records = _records(db_session)
    login_plain(client, db_session)
    response = client.request(method, _path(template, records), json={})
    assert response.status_code == 403
    assert response.json()["detail"] == "Insufficient role"


@pytest.mark.parametrize(("method", "template"), [*OFFICIAL_ONLY, *TEAM_ONLY])
def test_signed_out_cannot_use_a_protected_endpoint(
    client: TestClient, db_session: Session, method: str, template: str
) -> None:
    records = _records(db_session)
    response = client.request(method, _path(template, records), json={})
    assert response.status_code == 401


@pytest.mark.parametrize(("method", "template"), TEAM_ONLY)
def test_an_official_cannot_use_a_team_endpoint(
    client: TestClient, db_session: Session, method: str, template: str
) -> None:
    records = _records(db_session)
    login_official(client, db_session)
    response = client.request(method, _path(template, records), json={})
    assert response.status_code == 403
    assert response.json()["detail"] == "Team access required"


@pytest.mark.parametrize(("method", "template"), TEAM_ONLY)
def test_an_account_without_the_official_role_cannot_use_a_team_endpoint(
    client: TestClient, db_session: Session, method: str, template: str
) -> None:
    records = _records(db_session)
    login_plain(client, db_session)
    response = client.request(method, _path(template, records), json={})
    assert response.status_code == 403
    assert response.json()["detail"] == "Team access required"


def test_a_team_cannot_close_its_own_window(
    client: TestClient, db_session: Session
) -> None:
    records = _records(db_session)
    window = db_session.get(LineupWindow, records.lineup_window_id)
    assert window is not None
    cut_off = window.closes_at
    login_team(client, records.team)
    response = client.patch(
        f"/v1/windows/{records.lineup_window_id}", json={"status": "closed"}
    )
    assert response.status_code == 403
    db_session.refresh(window)
    assert window.closes_at == cut_off


def test_a_team_cannot_approve_its_own_lineup(
    client: TestClient, db_session: Session
) -> None:
    records = _records(db_session)
    login_team(client, records.team)
    assert client.post(f"/v1/lineups/{records.lineup_id}/approve").status_code == 403

    login_official(client, db_session)
    lineup = client.get(f"/v1/lineups/{records.lineup_id}").json()
    assert lineup["status"] == "submitted"
