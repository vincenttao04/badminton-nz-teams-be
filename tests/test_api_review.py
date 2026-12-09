import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import Session

from app.services.windows import update_window
from tests.factories import (
    add_lineup,
    login_official,
    login_plain,
    make_team,
    make_tournament,
    make_window,
)


def _find(submissions: list[dict[str, Any]], team_id: uuid.UUID) -> dict[str, Any]:
    for submission in submissions:
        if submission["team_id"] == str(team_id):
            return submission
    raise AssertionError(f"no submission for team {team_id}")


def test_window_submissions_shows_submitted_and_outstanding(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = make_tournament(db_session)
    team_a = make_team(db_session, tournament_id, name="Alpha").id
    team_b = make_team(db_session, tournament_id, name="Bravo").id
    assert team_a is not None and team_b is not None
    lineup_window_id = make_window(db_session, tournament_id)
    add_lineup(db_session, lineup_window_id, team_a)

    response = client.get(f"/v1/windows/{lineup_window_id}/submissions")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "open"
    assert len(body["submissions"]) == 2

    submitted = _find(body["submissions"], team_a)
    assert submitted["submitted"] is True
    assert submitted["version"] == 1
    assert submitted["lineup_status"] == "submitted"
    assert submitted["submitted_at"] is not None

    outstanding = _find(body["submissions"], team_b)
    assert outstanding["submitted"] is False
    assert outstanding["lineup_id"] is None


def test_window_submissions_marks_the_teams_a_window_does_not_admit(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = make_tournament(db_session)
    team_a = make_team(db_session, tournament_id, name="Alpha").id
    team_b = make_team(db_session, tournament_id, name="Bravo").id
    assert team_a is not None and team_b is not None
    lineup_window_id = make_window(db_session, tournament_id, admit=[team_a])

    response = client.get(f"/v1/windows/{lineup_window_id}/submissions")
    assert response.status_code == 200
    submissions = response.json()["submissions"]
    assert _find(submissions, team_a)["admitted"] is True
    assert _find(submissions, team_b)["admitted"] is False


def test_a_team_added_after_a_window_opens_is_not_admitted(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = make_tournament(db_session)
    team_a = make_team(db_session, tournament_id, name="Alpha").id
    lineup_window_id = make_window(db_session, tournament_id)
    late = make_team(db_session, tournament_id, name="Bravo").id
    assert team_a is not None and late is not None

    response = client.get(f"/v1/windows/{lineup_window_id}/submissions")
    submissions = response.json()["submissions"]
    assert _find(submissions, team_a)["admitted"] is True
    assert _find(submissions, late)["admitted"] is False


def test_a_team_taken_off_a_window_keeps_its_lineup(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = make_tournament(db_session)
    team_a = make_team(db_session, tournament_id, name="Alpha").id
    team_b = make_team(db_session, tournament_id, name="Bravo").id
    assert team_a is not None and team_b is not None
    lineup_window_id = make_window(db_session, tournament_id, admit=[team_a])
    add_lineup(db_session, lineup_window_id, team_a)
    # Narrow the window to Bravo after Alpha has submitted.
    update_window(db_session, lineup_window_id, team_ids=[team_b])

    response = client.get(f"/v1/windows/{lineup_window_id}/submissions")
    alpha = _find(response.json()["submissions"], team_a)
    assert alpha["admitted"] is False
    assert alpha["submitted"] is True
    assert alpha["lineup_status"] == "submitted"


def test_dashboard_lists_windows_with_submissions(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = make_tournament(db_session)
    team_a = make_team(db_session, tournament_id, name="Alpha").id
    assert team_a is not None
    now = datetime.now(UTC)
    # Set up out of opening order: the dashboard, and so each window's
    # number, follows when a window opens, not when it was set up.
    window_two = make_window(
        db_session, tournament_id, opens_at=now - timedelta(hours=1)
    )
    window_one = make_window(
        db_session,
        tournament_id,
        opens_at=now - timedelta(hours=2),
        closes_at=now + timedelta(hours=1),
    )
    lineup_id = add_lineup(db_session, window_one, team_a)

    response = client.get(f"/v1/tournaments/{tournament_id}/dashboard")
    assert response.status_code == 200
    body = response.json()
    assert body["tournament_id"] == str(tournament_id)
    first, second = body["windows"]
    assert first["id"] == str(window_one)
    assert second["id"] == str(window_two)
    assert first["status"] == "open"
    assert first["description"] is None
    assert datetime.fromisoformat(first["opens_at"]) == now - timedelta(hours=2)
    assert datetime.fromisoformat(first["closes_at"]) == now + timedelta(hours=1)

    (submitted,) = first["submissions"]
    assert submitted["team_id"] == str(team_a)
    assert submitted["team_name"] == "Alpha"
    assert submitted["admitted"] is True
    assert submitted["submitted"] is True
    assert submitted["lineup_id"] == str(lineup_id)
    assert submitted["version"] == 1
    assert submitted["lineup_status"] == "submitted"
    assert submitted["submitted_at"] is not None

    (outstanding,) = second["submissions"]
    assert outstanding["submitted"] is False
    assert outstanding["lineup_id"] is None
    assert outstanding["version"] is None
    assert outstanding["lineup_status"] is None
    assert outstanding["submitted_at"] is None


def test_window_submissions_requires_authentication(client: TestClient) -> None:
    response = client.get(f"/v1/windows/{uuid.uuid4()}/submissions")
    assert response.status_code == 401


def test_window_submissions_requires_the_official_role(
    client: TestClient, db_session: Session
) -> None:
    login_plain(client, db_session)
    response = client.get(f"/v1/windows/{uuid.uuid4()}/submissions")
    assert response.status_code == 403


def test_window_submissions_missing_window_is_404(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    response = client.get(f"/v1/windows/{uuid.uuid4()}/submissions")
    assert response.status_code == 404


def test_dashboard_missing_tournament_is_404(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    response = client.get(f"/v1/tournaments/{uuid.uuid4()}/dashboard")
    assert response.status_code == 404
