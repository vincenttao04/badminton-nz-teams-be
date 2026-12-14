"""A signed-in team can read any team's Approved Team List in its own
tournament, to study an opponent. Lists only: never another team's lineups or
check results, and nothing from another tournament."""

import uuid

from fastapi.testclient import TestClient
from sqlmodel import Session

from app.models.enums import Event
from app.services.approved_lists import ApprovedListEntryInput, PlayerInput
from tests.factories import (
    STANDARD_LIST,
    login_team,
    make_association,
    make_standard_team,
    make_team,
    make_tournament,
    make_window,
    seed_approved_list,
    submit_lineup,
)

# Entered out of order, so the response's ordering is what is tested.
_RIVAL_LIST = [
    ApprovedListEntryInput(
        Event.MIXED_DOUBLES, 1, PlayerInput("R1", "Rua"), PlayerInput("R2", "Sam")
    ),
    ApprovedListEntryInput(Event.MENS_SINGLES, 2, PlayerInput("R3", "Tia"), None),
    ApprovedListEntryInput(Event.WOMENS_SINGLES, 1, PlayerInput("R4", "Uma"), None),
    ApprovedListEntryInput(Event.MENS_SINGLES, 1, PlayerInput("R5", "Vic"), None),
]


def _list_url(team_id: uuid.UUID | None) -> str:
    return f"/v1/lineup/teams/{team_id}/approved-list"


def test_teams_lists_every_team_in_my_tournament_only(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session, name="Team B")
    association = make_association(db_session, "Otago")
    assert association.id is not None
    make_team(
        db_session, team.tournament_id, name="Team A", association_id=association.id
    )
    elsewhere = make_tournament(db_session, name="Regionals")
    make_team(db_session, elsewhere, name="Team C")
    login_team(client, team)

    response = client.get("/v1/lineup/teams")

    assert response.status_code == 200
    assert [(item["name"], item["association"]) for item in response.json()] == [
        ("Team A", "Otago"),
        ("Team B", "Assoc Team B"),
    ]


def test_a_teams_list_is_grouped_by_event_in_tie_order_without_ranks(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    rival = make_team(db_session, team.tournament_id, name="Team B")
    assert rival.id is not None
    seed_approved_list(db_session, rival.id, _RIVAL_LIST)
    login_team(client, team)

    response = client.get(_list_url(rival.id))

    assert response.status_code == 200
    body = response.json()
    assert body["team"] == {
        "id": str(rival.id),
        "name": "Team B",
        "association": "Assoc Team B",
    }
    assert body["events"] == [
        {
            "event": "mens_singles",
            "units": [
                {"player": {"full_name": "Vic"}, "partner": None},
                {"player": {"full_name": "Tia"}, "partner": None},
            ],
        },
        {
            "event": "womens_singles",
            "units": [{"player": {"full_name": "Uma"}, "partner": None}],
        },
        {
            "event": "mixed_doubles",
            "units": [
                {"player": {"full_name": "Rua"}, "partner": {"full_name": "Sam"}}
            ],
        },
    ]


def test_a_team_can_read_its_own_list(client: TestClient, db_session: Session) -> None:
    team = make_standard_team(db_session)
    assert team.id is not None
    seed_approved_list(db_session, team.id, STANDARD_LIST)
    login_team(client, team)

    response = client.get(_list_url(team.id))

    assert response.status_code == 200
    assert [item["event"] for item in response.json()["events"]] == [
        "mens_singles",
        "mens_doubles",
    ]


def test_a_team_without_an_approved_list_has_none(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    rival = make_team(db_session, team.tournament_id, name="Team B")
    login_team(client, team)

    response = client.get(_list_url(rival.id))

    assert response.status_code == 200
    assert response.json()["events"] is None


def test_a_replaced_list_shows_the_latest_version(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    rival = make_team(db_session, team.tournament_id, name="Team B")
    assert rival.id is not None
    seed_approved_list(db_session, rival.id, STANDARD_LIST)
    seed_approved_list(db_session, rival.id, _RIVAL_LIST)
    login_team(client, team)

    events = client.get(_list_url(rival.id)).json()["events"]

    names = [unit["player"]["full_name"] for item in events for unit in item["units"]]
    assert names == ["Vic", "Tia", "Uma", "Rua"]


def test_a_team_in_another_tournament_is_not_found(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    elsewhere = make_team(db_session, make_tournament(db_session), name="Team C")
    assert elsewhere.id is not None
    seed_approved_list(db_session, elsewhere.id, STANDARD_LIST)
    login_team(client, team)

    for team_id in (elsewhere.id, uuid.uuid4()):
        response = client.get(_list_url(team_id))
        assert response.status_code == 404
        assert response.json() == {"detail": "Team not found"}


def test_another_teams_list_carries_no_lineup_or_result(
    client: TestClient, db_session: Session
) -> None:
    team = make_standard_team(db_session)
    rival = make_team(db_session, team.tournament_id, name="Team B")
    assert team.id is not None and rival.id is not None
    seed_approved_list(db_session, team.id, STANDARD_LIST)
    seed_approved_list(db_session, rival.id, _RIVAL_LIST)
    lineup_window_id = make_window(db_session, team.tournament_id)
    login_team(client, team)
    assert submit_lineup(client, lineup_window_id).status_code == 201

    # Team A has submitted; Team B reads Team A's list and gets the list only.
    login_team(client, rival)
    body = client.get(_list_url(team.id)).json()

    assert set(body) == {"team", "events"}
    assert all(set(item) == {"event", "units"} for item in body["events"])
