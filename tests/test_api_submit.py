import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.models import (
    Player,
    TieLineup,
)
from app.services import lineups as lineup_service
from tests.factories import (
    context_units,
    login_team,
    make_standard_team,
    make_team,
    make_window,
    seed_approved_list,
    submit_lineup,
    valid_entries,
)


def test_submit_records_a_valid_lineup(client: TestClient, db_session: Session) -> None:
    team = make_standard_team(db_session)
    assert team.id is not None
    seed_approved_list(db_session, team.id)
    lineup_window_id = make_window(db_session, team.tournament_id)
    login_team(client, team)
    response = submit_lineup(client, lineup_window_id)
    assert response.status_code == 201
    body = response.json()
    assert body["version"] == 1
    assert body["status"] == "submitted"
    assert body["submitted_at"] is not None
    assert body["result"]["ok"] is True


def test_submit_flags_a_lineup_that_fails_the_check(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    assert team.id is not None
    seed_approved_list(db_session, team.id)
    lineup_window_id = make_window(db_session, team.tournament_id)
    stranger = Player(member_id="X9", full_name="Stranger")
    db_session.add(stranger)
    db_session.commit()
    assert stranger.id is not None
    login_team(client, team)
    entries = valid_entries(context_units(client))
    entries[1]["player_id"] = str(stranger.id)  # a real player, off the list
    response = submit_lineup(client, lineup_window_id, entries)
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "flagged"
    assert body["result"]["ok"] is False


def test_submit_with_an_unknown_player_is_422(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    assert team.id is not None
    seed_approved_list(db_session, team.id)
    lineup_window_id = make_window(db_session, team.tournament_id)
    login_team(client, team)
    entries = valid_entries(context_units(client))
    entries[1]["player_id"] = str(uuid.uuid4())  # not a real player
    response = submit_lineup(client, lineup_window_id, entries)
    assert response.status_code == 422


def test_resubmit_supersedes_the_previous_version(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    assert team.id is not None
    seed_approved_list(db_session, team.id)
    lineup_window_id = make_window(db_session, team.tournament_id)
    login_team(client, team)
    entries = valid_entries(context_units(client))
    submit_lineup(client, lineup_window_id, entries)
    # Swap the singles: a real change (it breaks the list order, so it is flagged).
    changed = [
        {**entries[0], "player_id": entries[1]["player_id"]},
        {**entries[1], "player_id": entries[0]["player_id"]},
        entries[2],
    ]
    second = submit_lineup(client, lineup_window_id, changed)
    assert second.status_code == 201
    assert second.json()["version"] == 2

    rows = db_session.exec(
        select(TieLineup).where(
            TieLineup.lineup_window_id == lineup_window_id,
            TieLineup.team_id == team.id,
        )
    ).all()
    by_version = {row.version: row.status.value for row in rows}
    assert by_version[1] == "superseded"
    assert by_version[2] == "flagged"


def test_an_unchanged_resubmit_keeps_the_current_version(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    assert team.id is not None
    seed_approved_list(db_session, team.id)
    lineup_window_id = make_window(db_session, team.tournament_id)
    login_team(client, team)
    entries = valid_entries(context_units(client))
    first = submit_lineup(client, lineup_window_id, entries)
    # The same matches in a different order, with the pair listed the other way.
    pair = entries[2]
    same = [
        {**pair, "player_id": pair["partner_id"], "partner_id": pair["player_id"]},
        entries[1],
        entries[0],
    ]
    again = submit_lineup(client, lineup_window_id, same)
    assert again.status_code == 200
    assert again.json()["id"] == first.json()["id"]
    assert again.json()["version"] == 1

    rows = db_session.exec(
        select(TieLineup).where(TieLineup.lineup_window_id == lineup_window_id)
    ).all()
    assert len(rows) == 1


def test_a_submit_that_loses_a_race_retries_against_the_winner(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    team = make_standard_team(db_session)
    assert team.id is not None
    seed_approved_list(db_session, team.id)
    lineup_window_id = make_window(db_session, team.tournament_id)
    login_team(client, team)
    entries = valid_entries(context_units(client))
    submit_lineup(client, lineup_window_id, entries)

    # The first save reuses version 1, as if another submit had just saved it.
    real = lineup_service._next_version
    calls: list[int] = []

    def clashing(existing: Any) -> int:
        calls.append(1)
        return 1 if len(calls) == 1 else real(existing)

    monkeypatch.setattr(lineup_service, "_next_version", clashing)
    changed = [
        {**entries[0], "player_id": entries[1]["player_id"]},
        {**entries[1], "player_id": entries[0]["player_id"]},
        entries[2],
    ]
    response = submit_lineup(client, lineup_window_id, changed)
    assert response.status_code == 201
    assert response.json()["version"] == 2
    assert len(calls) == 2


def test_submit_to_a_closed_window_is_409(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    assert team.id is not None
    seed_approved_list(db_session, team.id)
    now = datetime.now(UTC)
    lineup_window_id = make_window(
        db_session,
        team.tournament_id,
        opens_at=now - timedelta(hours=2),
        closes_at=now - timedelta(hours=1),
    )
    login_team(client, team)
    response = submit_lineup(client, lineup_window_id)
    assert response.status_code == 409
    assert response.json()["detail"] == "The Lineup Window is closed."


def test_submit_before_the_window_opens_is_409(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    assert team.id is not None
    seed_approved_list(db_session, team.id)
    opens_at = datetime.now(UTC) + timedelta(hours=1)
    lineup_window_id = make_window(db_session, team.tournament_id, opens_at=opens_at)
    login_team(client, team)
    response = submit_lineup(client, lineup_window_id)
    assert response.status_code == 409
    assert response.json()["detail"] == "The Lineup Window is not open yet."


def test_submit_when_not_admitted_is_403(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    assert team.id is not None
    seed_approved_list(db_session, team.id)
    other = make_team(db_session, team.tournament_id, name="Team B")
    assert other.id is not None
    # A window that admits another team excludes ours.
    lineup_window_id = make_window(db_session, team.tournament_id, admit=[other.id])
    login_team(client, team)
    response = submit_lineup(client, lineup_window_id)
    assert response.status_code == 403


def test_a_team_added_after_a_window_opens_is_not_admitted(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    lineup_window_id = make_window(db_session, team.tournament_id)
    late = make_team(db_session, team.tournament_id, name="Latecomer")
    assert late.id is not None
    seed_approved_list(db_session, late.id)
    login_team(client, late)
    assert client.get("/v1/lineup/windows").json()["windows"] == []
    response = submit_lineup(client, lineup_window_id)
    assert response.status_code == 403


def test_submit_with_a_wrong_shaped_entry_is_422(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    assert team.id is not None
    seed_approved_list(db_session, team.id)
    lineup_window_id = make_window(db_session, team.tournament_id)
    login_team(client, team)
    entries = valid_entries(context_units(client))
    entries[0]["partner_id"] = str(uuid.uuid4())  # a singles entry with a partner
    response = submit_lineup(client, lineup_window_id, entries)
    assert response.status_code == 422


def test_submit_without_an_approved_list_is_422(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    lineup_window_id = make_window(db_session, team.tournament_id)
    login_team(client, team)
    response = submit_lineup(client, lineup_window_id, [])
    assert response.status_code == 422


def test_submit_into_another_tournaments_window_is_404(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    assert team.id is not None
    seed_approved_list(db_session, team.id)
    other = make_standard_team(db_session, name="Team B")
    other_lineup_window_id = make_window(db_session, other.tournament_id)
    login_team(client, team)
    response = submit_lineup(client, other_lineup_window_id)
    assert response.status_code == 404


def test_submit_requires_a_team_session(client: TestClient) -> None:
    response = client.post(
        "/v1/lineup/submit",
        json={"lineup_window_id": str(uuid.uuid4()), "entries": []},
    )
    assert response.status_code == 401
