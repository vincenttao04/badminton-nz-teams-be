import uuid
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlmodel import Session

from tests.factories import (
    login_official,
    login_plain,
    login_team,
    make_team,
    make_tournament,
)


def _payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "name": "Nationals",
        "starts_at": datetime.now(UTC).isoformat(),
        "ends_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
        "mens_singles_matches": 1,
        "womens_singles_matches": 1,
        "mens_doubles_matches": 1,
        "womens_doubles_matches": 1,
        "mixed_doubles_matches": 1,
    }
    payload.update(overrides)
    return payload


def _finished(db_session: Session) -> uuid.UUID:
    now = datetime.now(UTC)
    return make_tournament(
        db_session,
        name="Finished",
        starts_at=now - timedelta(days=3),
        ends_at=now - timedelta(days=1),
    )


def test_active_lists_only_running_tournaments_without_signing_in(
    client: TestClient, db_session: Session
) -> None:
    now = datetime.now(UTC)
    day = timedelta(days=1)
    running_id = make_tournament(
        db_session, name="Running", starts_at=now - day, ends_at=now + day
    )
    make_tournament(
        db_session, name="Finished", starts_at=now - 3 * day, ends_at=now - day
    )
    make_tournament(
        db_session, name="Upcoming", starts_at=now + day, ends_at=now + 3 * day
    )

    response = client.get("/v1/tournaments/active")
    assert response.status_code == 200
    assert response.json() == [{"id": str(running_id), "name": "Running"}]


def test_create_requires_authentication(client: TestClient) -> None:
    response = client.post("/v1/tournaments", json=_payload())
    assert response.status_code == 401


def test_create_without_the_official_role_is_forbidden(
    client: TestClient, db_session: Session
) -> None:
    login_plain(client, db_session)
    response = client.post("/v1/tournaments", json=_payload())
    assert response.status_code == 403


def test_create_and_read_a_tournament(client: TestClient, db_session: Session) -> None:
    login_official(client, db_session)
    created = client.post("/v1/tournaments", json=_payload(max_male=2, max_female=2))
    assert created.status_code == 201
    tournament_id = created.json()["id"]

    fetched = client.get(f"/v1/tournaments/{tournament_id}")
    assert fetched.status_code == 200
    assert fetched.json()["name"] == "Nationals"


def test_create_rejects_inconsistent_roster_limits(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    # A 1/1/1/1/1 tie needs two males; a maximum of one cannot field it (R-31).
    response = client.post("/v1/tournaments", json=_payload(max_male=1))
    assert response.status_code == 422
    assert response.json()["detail"]["ok"] is False


def test_create_rejects_an_empty_tie_format(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    empty = _payload(
        mens_singles_matches=0,
        womens_singles_matches=0,
        mens_doubles_matches=0,
        womens_doubles_matches=0,
        mixed_doubles_matches=0,
    )
    response = client.post("/v1/tournaments", json=empty)
    assert response.status_code == 422


def test_list_returns_created_tournaments(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    client.post("/v1/tournaments", json=_payload())
    response = client.get("/v1/tournaments")
    assert response.status_code == 200
    assert len(response.json()) == 1


def test_patch_updates_the_tie_format(client: TestClient, db_session: Session) -> None:
    login_official(client, db_session)
    created = client.post("/v1/tournaments", json=_payload())
    tournament_id = created.json()["id"]

    updated = client.patch(
        f"/v1/tournaments/{tournament_id}",
        json={"mens_singles_matches": 3},
    )
    assert updated.status_code == 200
    assert updated.json()["mens_singles_matches"] == 3


def test_patch_rejects_an_inconsistent_change(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    created = client.post("/v1/tournaments", json=_payload(max_male=2))
    tournament_id = created.json()["id"]
    # Raising singles to three needs three males, above the max of two.
    response = client.patch(
        f"/v1/tournaments/{tournament_id}",
        json={"mens_singles_matches": 3},
    )
    assert response.status_code == 422


def test_read_missing_tournament_is_404(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    response = client.get(f"/v1/tournaments/{uuid.uuid4()}")
    assert response.status_code == 404


def test_create_requires_an_end_date(client: TestClient, db_session: Session) -> None:
    login_official(client, db_session)
    payload = _payload()
    del payload["ends_at"]
    response = client.post("/v1/tournaments", json=payload)
    assert response.status_code == 422


def test_create_rejects_an_end_before_the_start(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    starts = datetime.now(UTC)
    ends = starts - timedelta(days=1)
    response = client.post(
        "/v1/tournaments",
        json=_payload(starts_at=starts.isoformat(), ends_at=ends.isoformat()),
    )
    assert response.status_code == 422


def test_patch_rejects_an_end_before_the_start(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    created = client.post("/v1/tournaments", json=_payload())
    tournament_id = created.json()["id"]
    starts = datetime.fromisoformat(created.json()["starts_at"])
    response = client.patch(
        f"/v1/tournaments/{tournament_id}",
        json={"ends_at": (starts - timedelta(days=1)).isoformat()},
    )
    assert response.status_code == 422


def test_create_rejects_a_time_without_a_zone(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    # Without a zone the time is ambiguous, so it is refused, not read as UTC.
    response = client.post(
        "/v1/tournaments", json=_payload(starts_at="2026-12-20T00:00:00")
    )
    assert response.status_code == 422


def test_patch_rejects_a_time_without_a_zone(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    created = client.post("/v1/tournaments", json=_payload())
    tournament_id = created.json()["id"]
    response = client.patch(
        f"/v1/tournaments/{tournament_id}", json={"ends_at": "2026-12-20T00:00:00"}
    )
    assert response.status_code == 422


def test_teams_of_a_running_tournament_are_public_and_by_name(
    client: TestClient, db_session: Session
) -> None:
    now = datetime.now(UTC)
    tournament_id = make_tournament(
        db_session,
        name="Running",
        starts_at=now - timedelta(days=1),
        ends_at=now + timedelta(days=1),
    )
    make_team(db_session, tournament_id, name="Waikato B")
    make_team(db_session, tournament_id, name="Waikato A")

    response = client.get(f"/v1/tournaments/{tournament_id}/teams")
    assert response.status_code == 200
    assert [team["name"] for team in response.json()] == ["Waikato A", "Waikato B"]
    # Signed out, each team shows only its id and name.
    assert all(set(team) == {"id", "name"} for team in response.json())


def test_teams_of_an_upcoming_tournament_are_hidden_from_all_but_officials(
    client: TestClient, db_session: Session
) -> None:
    now = datetime.now(UTC)
    tournament_id = make_tournament(
        db_session,
        name="Upcoming",
        starts_at=now + timedelta(days=1),
        ends_at=now + timedelta(days=2),
    )
    make_team(db_session, tournament_id, name="Waikato A")
    path = f"/v1/tournaments/{tournament_id}/teams"
    assert client.get(path).status_code == 404

    login_plain(client, db_session)
    assert client.get(path).status_code == 404


def test_teams_of_a_finished_tournament_are_hidden_when_signed_out(
    client: TestClient, db_session: Session
) -> None:
    tournament_id = _finished(db_session)
    make_team(db_session, tournament_id, name="Waikato A")
    response = client.get(f"/v1/tournaments/{tournament_id}/teams")
    assert response.status_code == 404


def test_teams_of_a_finished_tournament_are_hidden_from_a_team(
    client: TestClient, db_session: Session
) -> None:
    tournament_id = _finished(db_session)
    team = make_team(db_session, tournament_id, name="Waikato A")
    login_team(client, team)
    response = client.get(f"/v1/tournaments/{tournament_id}/teams")
    assert response.status_code == 404


def test_teams_of_a_finished_tournament_are_shown_to_an_official(
    client: TestClient, db_session: Session
) -> None:
    tournament_id = _finished(db_session)
    make_team(db_session, tournament_id, name="Waikato A")
    login_official(client, db_session)
    response = client.get(f"/v1/tournaments/{tournament_id}/teams")
    assert response.status_code == 200
    assert len(response.json()) == 1


def test_teams_of_a_missing_tournament_is_404(client: TestClient) -> None:
    response = client.get(f"/v1/tournaments/{uuid.uuid4()}/teams")
    assert response.status_code == 404
