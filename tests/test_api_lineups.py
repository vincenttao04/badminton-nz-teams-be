import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import Session

from app.models import (
    LineupWindow,
)
from app.models.enums import Event
from app.rules.lineup import (
    RULE_FROM_APPROVED_LIST,
    RULE_MATCH_COUNTS,
    RULE_ONE_MATCH_PER_EVENT,
    RULE_RELATIVE_ORDER,
)
from app.services.approved_lists import (
    ApprovedListEntryInput,
    PlayerInput,
)
from app.services.windows import update_window
from tests.factories import (
    STANDARD_LIST,
    add_lineup,
    context_units,
    login_team,
    make_standard_team,
    make_team,
    make_window,
    seed_approved_list,
    submit_lineup,
    unit_player_id,
    valid_entries,
)

# The standard list plus a third Men's Singles player, Cat, who is approved
# but not needed for the tie.
_APPROVED_LIST = [
    *STANDARD_LIST[:2],
    ApprovedListEntryInput(Event.MENS_SINGLES, 3, PlayerInput("M3", "Cat"), None),
    ApprovedListEntryInput(
        Event.MENS_DOUBLES, 1, PlayerInput("M4", "Dan"), PlayerInput("M5", "Eve")
    ),
]


# Team B's own players, none of them on Team A's list.
_RIVAL_LIST = [
    ApprovedListEntryInput(Event.MENS_SINGLES, 1, PlayerInput("R1", "Rua"), None),
    ApprovedListEntryInput(Event.MENS_SINGLES, 2, PlayerInput("R2", "Sam"), None),
    ApprovedListEntryInput(
        Event.MENS_DOUBLES, 1, PlayerInput("R3", "Tia"), PlayerInput("R4", "Uri")
    ),
]


def _check(client: TestClient, entries: list[dict[str, object]]) -> dict[str, Any]:
    response = client.post("/v1/lineup/check", json={"entries": entries})
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


def _rules(result: dict[str, Any]) -> set[str]:
    return {finding["rule"] for finding in result["findings"]}


def test_context_returns_tie_format_and_approved_list(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    assert team.id is not None
    seed_approved_list(db_session, team.id, _APPROVED_LIST)
    login_team(client, team)
    response = client.get("/v1/lineup/context")
    assert response.status_code == 200
    body = response.json()
    assert body["tie_format"]["mens_singles"] == 2
    assert body["tie_format"]["mens_doubles"] == 1
    assert len(body["approved_list"]) == 4


def test_check_passes_a_valid_lineup(client: TestClient, db_session: Session) -> None:
    team = make_standard_team(db_session)
    assert team.id is not None
    seed_approved_list(db_session, team.id, _APPROVED_LIST)
    login_team(client, team)
    result = _check(client, valid_entries(context_units(client)))
    assert result["ok"] is True
    assert result["findings"] == []


def test_check_flags_an_off_list_player(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    assert team.id is not None
    seed_approved_list(db_session, team.id, _APPROVED_LIST)
    login_team(client, team)
    entries = valid_entries(context_units(client))
    entries[1]["player_id"] = str(uuid.uuid4())
    result = _check(client, entries)
    assert result["ok"] is False
    assert RULE_FROM_APPROVED_LIST in _rules(result)


def test_check_flags_a_player_twice_in_one_event(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    assert team.id is not None
    seed_approved_list(db_session, team.id, _APPROVED_LIST)
    login_team(client, team)
    entries = valid_entries(context_units(client))
    entries[1]["player_id"] = entries[0]["player_id"]
    result = _check(client, entries)
    assert result["ok"] is False
    assert RULE_ONE_MATCH_PER_EVENT in _rules(result)


def test_check_flags_an_out_of_order_lineup(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    assert team.id is not None
    seed_approved_list(db_session, team.id, _APPROVED_LIST)
    login_team(client, team)
    entries = valid_entries(context_units(client))
    entries[0]["player_id"], entries[1]["player_id"] = (
        entries[1]["player_id"],
        entries[0]["player_id"],
    )
    result = _check(client, entries)
    assert result["ok"] is False
    assert RULE_RELATIVE_ORDER in _rules(result)


def test_check_flags_wrong_match_counts(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    assert team.id is not None
    seed_approved_list(db_session, team.id, _APPROVED_LIST)
    login_team(client, team)
    entries = valid_entries(context_units(client))[:2]  # drops the doubles match
    result = _check(client, entries)
    assert result["ok"] is False
    assert RULE_MATCH_COUNTS in _rules(result)


def test_context_without_an_approved_list_is_422(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    login_team(client, team)
    response = client.get("/v1/lineup/context")
    assert response.status_code == 422


def test_check_without_an_approved_list_is_422(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    login_team(client, team)
    response = client.post("/v1/lineup/check", json={"entries": []})
    assert response.status_code == 422


def test_context_requires_a_team_session(client: TestClient) -> None:
    response = client.get("/v1/lineup/context")
    assert response.status_code == 401


def test_a_teams_window_numbers_follow_opening_order(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    now = datetime.now(UTC)
    tournament_id = team.tournament_id
    # Set up out of opening order; teams must see the numbers officials see.
    later = make_window(db_session, tournament_id, opens_at=now - timedelta(hours=1))
    earlier = make_window(db_session, tournament_id, opens_at=now - timedelta(hours=2))
    login_team(client, team)

    windows = client.get("/v1/lineup/windows").json()["windows"]
    assert [(w["id"], w["number"]) for w in windows] == [
        (str(earlier), 1),
        (str(later), 2),
    ]


def test_windows_list_the_windows_the_team_can_see(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    other = make_team(db_session, team.tournament_id, name="Team B")
    assert other.id is not None
    now = datetime.now(UTC)
    hour = timedelta(hours=1)
    tournament_id = team.tournament_id
    closed = make_window(
        db_session, tournament_id, opens_at=now - 5 * hour, closes_at=now - 4 * hour
    )
    make_window(
        db_session,
        tournament_id,
        opens_at=now - 4 * hour,
        closes_at=now - 3 * hour,
        admit=[other.id],
    )
    open_now = make_window(
        db_session, tournament_id, opens_at=now - hour, closes_at=now + hour
    )
    make_window(db_session, tournament_id, opens_at=now + hour)
    login_team(client, team)

    body = client.get("/v1/lineup/windows").json()
    assert body["tournament_name"] == "Nationals"
    # Closed windows remain visible; other teams' and future windows are hidden.
    # Window numbers retain the official's numbering.
    assert [
        (w["id"], w["number"], w["status"], w["admitted"]) for w in body["windows"]
    ] == [
        (str(closed), 1, "closed", True),
        (str(open_now), 3, "open", True),
    ]
    # A team sees its own window, never which other teams it admits.
    assert set(body["windows"][0]) == {
        "id",
        "description",
        "number",
        "status",
        "admitted",
        "opens_at",
        "closes_at",
        "lineup",
    }


def test_windows_carry_the_latest_lineup(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    assert team.id is not None
    seed_approved_list(db_session, team.id, _APPROVED_LIST)
    opened = datetime.now(UTC) - timedelta(hours=1)
    lineup_window_id = make_window(db_session, team.tournament_id, opens_at=opened)
    login_team(client, team)
    assert client.get("/v1/lineup/windows").json()["windows"][0]["lineup"] is None

    assert submit_lineup(client, lineup_window_id).status_code == 201
    units = context_units(client)
    changed = valid_entries(units)
    changed[1]["player_id"] = unit_player_id(units, "mens_singles", 3)  # Cat for Bea
    assert submit_lineup(client, lineup_window_id, changed).status_code == 201
    lineup = client.get("/v1/lineup/windows").json()["windows"][0]["lineup"]
    assert lineup["version"] == 2
    assert lineup["status"] == "submitted"


def test_windows_carry_the_description(client: TestClient, db_session: Session) -> None:
    team = make_standard_team(db_session)
    opened = datetime.now(UTC) - timedelta(hours=1)
    window = db_session.get(
        LineupWindow, make_window(db_session, team.tournament_id, opens_at=opened)
    )
    assert window is not None
    window.description = "Semi-finals"
    db_session.add(window)
    db_session.commit()
    login_team(client, team)
    windows = client.get("/v1/lineup/windows").json()["windows"]
    assert windows[0]["description"] == "Semi-finals"


def test_windows_require_a_team_session(client: TestClient) -> None:
    assert client.get("/v1/lineup/windows").status_code == 401


def test_current_lineup_returns_the_entries_and_the_check(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    assert team.id is not None
    seed_approved_list(db_session, team.id, _APPROVED_LIST)
    opened = datetime.now(UTC) - timedelta(hours=1)
    lineup_window_id = make_window(db_session, team.tournament_id, opens_at=opened)
    login_team(client, team)
    entries = valid_entries(context_units(client))
    assert submit_lineup(client, lineup_window_id).status_code == 201

    response = client.get(f"/v1/lineup/windows/{lineup_window_id}")
    assert response.status_code == 200
    body = response.json()
    assert body["version"] == 1
    assert body["result"]["ok"] is True
    by_slot = {(e["event"], e["position"]): e for e in body["entries"]}
    pair = by_slot[("mens_doubles", 1)]
    assert {pair["player"]["id"], pair["partner"]["id"]} == {
        entries[2]["player_id"],
        entries[2]["partner_id"],
    }
    assert by_slot[("mens_singles", 1)]["player"]["full_name"] == "Ana"


def test_a_team_never_sees_another_teams_lineup(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    assert team.id is not None
    seed_approved_list(db_session, team.id, _APPROVED_LIST)
    rival = make_team(db_session, team.tournament_id, name="Team B")
    opened = datetime.now(UTC) - timedelta(hours=1)
    lineup_window_id = make_window(db_session, team.tournament_id, opens_at=opened)
    login_team(client, team)
    assert submit_lineup(client, lineup_window_id).status_code == 201

    # Team B shares the window but has not submitted: it sees no lineup at
    # all, rather than Team A's.
    login_team(client, rival)
    assert client.get(f"/v1/lineup/windows/{lineup_window_id}").status_code == 404
    windows = client.get("/v1/lineup/windows").json()["windows"]
    assert [(w["id"], w["lineup"]) for w in windows] == [(str(lineup_window_id), None)]


def test_teams_sharing_a_window_each_see_only_their_own_list_and_lineup(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    assert team.id is not None
    seed_approved_list(db_session, team.id)
    rival = make_team(db_session, team.tournament_id, name="Team B")
    assert rival.id is not None
    players = seed_approved_list(db_session, rival.id, _RIVAL_LIST)
    rival_players = {str(players[m]) for m in ("R1", "R2", "R3", "R4")}
    opened = datetime.now(UTC) - timedelta(hours=1)
    lineup_window_id = make_window(db_session, team.tournament_id, opens_at=opened)

    login_team(client, team)
    assert submit_lineup(client, lineup_window_id).status_code == 201

    login_team(client, rival)
    assert {u["player"]["member_id"] for u in context_units(client)} == {
        "R1",
        "R2",
        "R3",
    }
    assert submit_lineup(client, lineup_window_id).status_code == 201
    lineup = client.get(f"/v1/lineup/windows/{lineup_window_id}").json()
    assert lineup["version"] == 1
    shown = {e["player"]["id"] for e in lineup["entries"]}
    shown |= {e["partner"]["id"] for e in lineup["entries"] if e["partner"]}
    assert shown == rival_players
    (window,) = client.get("/v1/lineup/windows").json()["windows"]
    assert window["lineup"]["version"] == 1


def test_current_lineup_without_a_submission_is_404(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    opened = datetime.now(UTC) - timedelta(hours=1)
    lineup_window_id = make_window(db_session, team.tournament_id, opens_at=opened)
    login_team(client, team)
    assert client.get(f"/v1/lineup/windows/{lineup_window_id}").status_code == 404


def test_current_lineup_stays_visible_after_the_cut_off(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    assert team.id is not None
    seed_approved_list(db_session, team.id, _APPROVED_LIST)
    now = datetime.now(UTC)
    lineup_window_id = make_window(
        db_session, team.tournament_id, opens_at=now - timedelta(hours=1)
    )
    login_team(client, team)
    assert submit_lineup(client, lineup_window_id).status_code == 201
    units = context_units(client)
    changed = valid_entries(units)
    changed[1]["player_id"] = unit_player_id(units, "mens_singles", 3)
    assert submit_lineup(client, lineup_window_id, changed).status_code == 201

    window = db_session.get(LineupWindow, lineup_window_id)
    assert window is not None
    window.closes_at = now - timedelta(minutes=1)
    db_session.add(window)
    db_session.commit()
    # Past the cut-off the team still sees its latest version, and only that.
    response = client.get(f"/v1/lineup/windows/{lineup_window_id}")
    assert response.status_code == 200
    assert response.json()["version"] == 2


def test_a_team_taken_off_a_window_still_sees_its_lineup(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    assert team.id is not None
    seed_approved_list(db_session, team.id, _APPROVED_LIST)
    other = make_team(db_session, team.tournament_id, name="Team B")
    assert other.id is not None
    opened = datetime.now(UTC) - timedelta(hours=1)
    lineup_window_id = make_window(
        db_session, team.tournament_id, opens_at=opened, admit=[team.id]
    )
    login_team(client, team)
    assert submit_lineup(client, lineup_window_id).status_code == 201
    update_window(db_session, lineup_window_id, team_ids=[other.id])

    (window,) = client.get("/v1/lineup/windows").json()["windows"]
    assert window["admitted"] is False
    assert window["lineup"]["version"] == 1
    assert client.get(f"/v1/lineup/windows/{lineup_window_id}").status_code == 200


def test_current_lineup_in_another_tournament_is_404(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    other = make_standard_team(db_session, name="Team B")
    assert other.id is not None
    lineup_window_id = make_window(db_session, other.tournament_id)
    add_lineup(db_session, lineup_window_id, other.id)
    login_team(client, team)
    assert client.get(f"/v1/lineup/windows/{lineup_window_id}").status_code == 404
