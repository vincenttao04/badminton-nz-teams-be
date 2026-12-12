"""Each kind of session is kept to its own endpoints.

A team signs in with access details and may only build, check and submit its
own lineups. A Technical Official signs in with an account and runs the
tournament. Neither may use the other's endpoints, even on records that
exist, so a refusal here is a 403 and never a 404.
"""

import uuid
from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from app.models import LineupWindow, Team
from tests.factories import (
    add_lineup,
    login_official,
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


# (method, path) with placeholders filled from _Records.
OFFICIAL_ONLY = [
    ("POST", "/v1/tournaments"),
    ("PATCH", "/v1/tournaments/{tournament_id}"),
    ("POST", "/v1/tournaments/{tournament_id}/windows"),
    ("PATCH", "/v1/windows/{lineup_window_id}"),
    ("DELETE", "/v1/windows/{lineup_window_id}"),
    ("GET", "/v1/windows/{lineup_window_id}/submissions"),
    ("GET", "/v1/tournaments/{tournament_id}/dashboard"),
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
]


def _path(template: str, records: _Records) -> str:
    return template.format(
        tournament_id=records.tournament_id,
        lineup_window_id=records.lineup_window_id,
        lineup_id=records.lineup_id,
        team_id=records.team.id,
    )


@pytest.mark.parametrize(("method", "template"), OFFICIAL_ONLY)
def test_a_team_cannot_use_an_official_endpoint(
    client: TestClient, db_session: Session, method: str, template: str
) -> None:
    records = _records(db_session)
    login_team(client, records.team)
    response = client.request(method, _path(template, records), json={})
    assert response.status_code == 403
    assert response.json()["detail"] == "Account access required"


@pytest.mark.parametrize(("method", "template"), TEAM_ONLY)
def test_an_official_cannot_use_a_team_endpoint(
    client: TestClient, db_session: Session, method: str, template: str
) -> None:
    records = _records(db_session)
    login_official(client, db_session)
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
