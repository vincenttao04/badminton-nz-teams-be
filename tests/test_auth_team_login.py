import uuid

from fastapi.testclient import TestClient
from sqlmodel import Session

from app.auth.sessions import load_session
from app.config import get_settings
from tests.factories import ACCESS_CODE, make_team, make_tournament


def test_team_login_succeeds(client: TestClient, db_session: Session) -> None:
    team = make_team(db_session, make_tournament(db_session))
    response = client.post(
        "/v1/auth/team-login",
        json={"team_id": str(team.id), "access_code": ACCESS_CODE},
    )
    assert response.status_code == 204
    token = response.cookies.get(get_settings().session_cookie_name)
    assert token is not None
    session = load_session(db_session, token)
    assert session is not None
    assert session.team_id == team.id


def test_team_login_with_wrong_code_is_rejected(
    client: TestClient, db_session: Session
) -> None:
    team = make_team(db_session, make_tournament(db_session))
    response = client.post(
        "/v1/auth/team-login",
        json={"team_id": str(team.id), "access_code": "wrong"},
    )
    assert response.status_code == 401


def test_team_login_with_unknown_team_is_rejected(
    client: TestClient, db_session: Session
) -> None:
    response = client.post(
        "/v1/auth/team-login",
        json={"team_id": str(uuid.uuid4()), "access_code": "whatever"},
    )
    assert response.status_code == 401
