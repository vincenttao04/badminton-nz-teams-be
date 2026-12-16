import uuid

from fastapi.testclient import TestClient
from sqlmodel import Session

from app.models import (
    LineupEntry,
    LineupStatus,
)
from app.models.enums import Event
from tests.factories import (
    add_lineup,
    login_official,
    login_plain,
    make_standard_team,
    make_team,
    make_window,
    seed_approved_list,
)


def _lineup(
    db_session: Session,
    lineup_window_id: uuid.UUID,
    team_id: uuid.UUID,
    players: dict[str, uuid.UUID],
    *,
    valid: bool = True,
    status: LineupStatus = LineupStatus.SUBMITTED,
    version: int = 1,
) -> uuid.UUID:
    lineup_id = add_lineup(
        db_session, lineup_window_id, team_id, status=status, version=version
    )
    entries = [
        LineupEntry(
            tie_lineup_id=lineup_id,
            event=Event.MENS_SINGLES,
            position=1,
            player_id=players["M1"],
        ),
        LineupEntry(
            tie_lineup_id=lineup_id,
            event=Event.MENS_SINGLES,
            position=2,
            player_id=players["M2"],
        ),
    ]
    if valid:
        entries.append(
            LineupEntry(
                tie_lineup_id=lineup_id,
                event=Event.MENS_DOUBLES,
                position=1,
                player_id=players["M3"],
                partner_id=players["M4"],
            )
        )
    for entry in entries:
        db_session.add(entry)
    db_session.commit()
    return lineup_id


def test_lineup_detail_shows_entries_and_passes(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    team = make_standard_team(db_session)
    assert team.id is not None
    players = seed_approved_list(db_session, team.id)
    lineup_window_id = make_window(db_session, team.tournament_id)
    lineup_id = _lineup(db_session, lineup_window_id, team.id, players)

    response = client.get(f"/v1/lineups/{lineup_id}")
    assert response.status_code == 200
    body = response.json()
    assert body["team_name"] == "Team A"
    assert body["status"] == "submitted"
    assert len(body["entries"]) == 3
    assert body["entries"][0]["player"]["full_name"] == "Ana"
    assert body["result"]["ok"] is True


def test_lineup_detail_shows_flags(client: TestClient, db_session: Session) -> None:
    login_official(client, db_session)
    team = make_standard_team(db_session)
    assert team.id is not None
    players = seed_approved_list(db_session, team.id)
    lineup_window_id = make_window(db_session, team.tournament_id)
    lineup_id = _lineup(
        db_session,
        lineup_window_id,
        team.id,
        players,
        valid=False,
        status=LineupStatus.FLAGGED,
    )

    response = client.get(f"/v1/lineups/{lineup_id}")
    assert response.status_code == 200
    body = response.json()
    assert body["result"]["ok"] is False
    assert len(body["result"]["findings"]) >= 1


def test_lineup_detail_missing_is_404(client: TestClient, db_session: Session) -> None:
    login_official(client, db_session)
    response = client.get(f"/v1/lineups/{uuid.uuid4()}")
    assert response.status_code == 404


def test_approve_a_lineup(client: TestClient, db_session: Session) -> None:
    login_official(client, db_session)
    team = make_standard_team(db_session)
    assert team.id is not None
    players = seed_approved_list(db_session, team.id)
    lineup_window_id = make_window(db_session, team.tournament_id)
    lineup_id = _lineup(db_session, lineup_window_id, team.id, players)

    response = client.post(f"/v1/lineups/{lineup_id}/approve")
    assert response.status_code == 200
    assert response.json()["status"] == "approved"


def test_flag_a_lineup(client: TestClient, db_session: Session) -> None:
    login_official(client, db_session)
    team = make_standard_team(db_session)
    assert team.id is not None
    players = seed_approved_list(db_session, team.id)
    lineup_window_id = make_window(db_session, team.tournament_id)
    lineup_id = _lineup(db_session, lineup_window_id, team.id, players)

    response = client.post(f"/v1/lineups/{lineup_id}/flag")
    assert response.status_code == 200
    assert response.json()["status"] == "flagged"


def test_approve_a_superseded_lineup_is_409(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    team = make_standard_team(db_session)
    assert team.id is not None
    players = seed_approved_list(db_session, team.id)
    lineup_window_id = make_window(db_session, team.tournament_id)
    lineup_id = _lineup(
        db_session, lineup_window_id, team.id, players, status=LineupStatus.SUPERSEDED
    )

    response = client.post(f"/v1/lineups/{lineup_id}/approve")
    assert response.status_code == 409


def test_mark_copied_requires_approval(client: TestClient, db_session: Session) -> None:
    login_official(client, db_session)
    team = make_standard_team(db_session)
    assert team.id is not None
    players = seed_approved_list(db_session, team.id)
    lineup_window_id = make_window(db_session, team.tournament_id)
    lineup_id = _lineup(db_session, lineup_window_id, team.id, players)

    response = client.post(f"/v1/lineups/{lineup_id}/copied")
    assert response.status_code == 409


def test_mark_copied_after_approval(client: TestClient, db_session: Session) -> None:
    login_official(client, db_session)
    team = make_standard_team(db_session)
    assert team.id is not None
    players = seed_approved_list(db_session, team.id)
    lineup_window_id = make_window(db_session, team.tournament_id)
    lineup_id = _lineup(db_session, lineup_window_id, team.id, players)

    client.post(f"/v1/lineups/{lineup_id}/approve")
    response = client.post(f"/v1/lineups/{lineup_id}/copied")
    assert response.status_code == 200
    assert response.json()["copied_at"] is not None


def test_review_requires_the_official_role(
    client: TestClient, db_session: Session
) -> None:
    login_plain(client, db_session)
    response = client.get(f"/v1/lineups/{uuid.uuid4()}")
    assert response.status_code == 403


def test_versions_list_every_version_newest_first(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    team = make_standard_team(db_session)
    assert team.id is not None
    lineup_window_id = make_window(db_session, team.tournament_id)
    first = add_lineup(
        db_session,
        lineup_window_id,
        team.id,
        status=LineupStatus.SUPERSEDED,
        version=1,
    )
    second = add_lineup(db_session, lineup_window_id, team.id, version=2)

    # The same history whichever version the official is looking at.
    for lineup_id in (first, second):
        response = client.get(f"/v1/lineups/{lineup_id}/versions")
        assert response.status_code == 200
        body = response.json()
        assert [(v["id"], v["version"], v["status"]) for v in body] == [
            (str(second), 2, "submitted"),
            (str(first), 1, "superseded"),
        ]
        assert all(v["submitted_at"] is not None for v in body)


def test_versions_leave_out_other_teams_and_windows(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    team = make_standard_team(db_session)
    assert team.id is not None
    other = make_team(db_session, team.tournament_id, name="Team B")
    assert other.id is not None
    lineup_window_id = make_window(db_session, team.tournament_id)
    other_window_id = make_window(db_session, team.tournament_id)
    lineup_id = add_lineup(db_session, lineup_window_id, team.id)
    add_lineup(db_session, lineup_window_id, other.id)
    add_lineup(db_session, other_window_id, team.id)

    response = client.get(f"/v1/lineups/{lineup_id}/versions")
    assert [v["id"] for v in response.json()] == [str(lineup_id)]


def test_versions_of_a_missing_lineup_is_404(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    response = client.get(f"/v1/lineups/{uuid.uuid4()}/versions")
    assert response.status_code == 404
