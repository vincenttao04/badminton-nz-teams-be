import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.models import LineupWindow, LineupWindowTeam, Team
from tests.factories import login_official, login_plain, make_team

# Tomorrow, so a cut-off set from these is always in the future.
_OPENS_AT = datetime.now(UTC).replace(microsecond=0) + timedelta(days=1)
_CLOSES_AT = _OPENS_AT + timedelta(hours=2)


def _create_tournament(client: TestClient) -> str:
    response = client.post(
        "/v1/tournaments",
        json={
            "name": "Nationals",
            "starts_at": _OPENS_AT.isoformat(),
            "ends_at": _CLOSES_AT.isoformat(),
            "mens_singles_matches": 1,
            "womens_singles_matches": 1,
            "mens_doubles_matches": 1,
            "womens_doubles_matches": 1,
            "mixed_doubles_matches": 1,
        },
    )
    assert response.status_code == 201
    return str(response.json()["id"])


def _team_ids(db_session: Session, tournament_id: str) -> list[str]:
    """The ids of the tournament's teams, adding one if it has none."""
    teams = db_session.exec(
        select(Team).where(Team.tournament_id == uuid.UUID(tournament_id))
    ).all()
    if not teams:
        teams = [make_team(db_session, uuid.UUID(tournament_id), name="Admitted")]
    return [str(team.id) for team in teams]


def _open_window(
    client: TestClient, db_session: Session, tournament_id: str, **body: object
) -> dict[str, object]:
    """Open a window, from now unless ``opens_at`` is given, with a cut-off a
    day after it opens unless ``closes_at`` is given, admitting every team in
    the tournament unless ``team_ids`` is given."""
    body.setdefault("team_ids", _team_ids(db_session, tournament_id))
    opens_at = str(body.setdefault("opens_at", datetime.now(UTC).isoformat()))
    body.setdefault(
        "closes_at", (datetime.fromisoformat(opens_at) + timedelta(days=1)).isoformat()
    )
    response = client.post(f"/v1/tournaments/{tournament_id}/windows", json=body)
    assert response.status_code == 201, response.text
    window: dict[str, object] = response.json()
    return window


def test_open_requires_authentication(client: TestClient) -> None:
    response = client.post(f"/v1/tournaments/{uuid.uuid4()}/windows", json={})
    assert response.status_code == 401


def test_open_without_the_official_role_is_forbidden(
    client: TestClient, db_session: Session
) -> None:
    login_plain(client, db_session)
    response = client.post(f"/v1/tournaments/{uuid.uuid4()}/windows", json={})
    assert response.status_code == 403


def test_open_a_window(client: TestClient, db_session: Session) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    window = _open_window(
        client,
        db_session,
        tournament_id,
        opens_at=_OPENS_AT.isoformat(),
        closes_at=_CLOSES_AT.isoformat(),
    )
    assert window["status"] == "open"
    assert window["description"] is None
    assert window["tournament_id"] == tournament_id
    assert datetime.fromisoformat(str(window["opens_at"])) == _OPENS_AT
    assert datetime.fromisoformat(str(window["closes_at"])) == _CLOSES_AT


@pytest.mark.parametrize(
    ("field", "body"),
    [
        ("opens_at", {"closes_at": _CLOSES_AT.isoformat()}),
        ("closes_at", {"opens_at": _OPENS_AT.isoformat()}),
        ("opens_at", {"opens_at": None, "closes_at": _CLOSES_AT.isoformat()}),
        ("closes_at", {"opens_at": _OPENS_AT.isoformat(), "closes_at": None}),
    ],
    ids=[
        "missing opening time",
        "missing cut-off",
        "empty opening time",
        "empty cut-off",
    ],
)
def test_open_requires_an_opening_time_and_a_cut_off(
    client: TestClient, db_session: Session, field: str, body: dict[str, object]
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    response = client.post(
        f"/v1/tournaments/{tournament_id}/windows",
        json={**body, "team_ids": _team_ids(db_session, tournament_id)},
    )
    assert response.status_code == 422
    assert [error["loc"] for error in response.json()["detail"]] == [["body", field]]
    assert client.get(f"/v1/tournaments/{tournament_id}/windows").json() == []


def test_open_rejects_a_cut_off_before_it_opens(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    response = client.post(
        f"/v1/tournaments/{tournament_id}/windows",
        json={
            "opens_at": _OPENS_AT.isoformat(),
            "closes_at": (_OPENS_AT - timedelta(minutes=1)).isoformat(),
            "team_ids": _team_ids(db_session, tournament_id),
        },
    )
    assert response.status_code == 422
    assert (
        response.json()["detail"]
        == "A Lineup Window's cut-off must fall after it opens."
    )


def test_open_rejects_a_cut_off_at_the_opening_time(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    response = client.post(
        f"/v1/tournaments/{tournament_id}/windows",
        json={
            "opens_at": _OPENS_AT.isoformat(),
            "closes_at": _OPENS_AT.isoformat(),
            "team_ids": _team_ids(db_session, tournament_id),
        },
    )
    # A window that closes as it opens could never take a lineup.
    assert response.status_code == 422
    assert (
        response.json()["detail"]
        == "A Lineup Window's cut-off must fall after it opens."
    )


def test_open_on_a_missing_tournament_is_404(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    response = client.post(
        f"/v1/tournaments/{uuid.uuid4()}/windows",
        json={
            "opens_at": _OPENS_AT.isoformat(),
            "closes_at": _CLOSES_AT.isoformat(),
            "team_ids": [str(uuid.uuid4())],
        },
    )
    assert response.status_code == 404


def test_list_returns_a_tournaments_windows(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    _open_window(client, db_session, tournament_id)
    _open_window(client, db_session, tournament_id)
    response = client.get(f"/v1/tournaments/{tournament_id}/windows")
    assert response.status_code == 200
    assert len(response.json()) == 2


def test_list_returns_windows_in_opening_order(
    client: TestClient, db_session: Session
) -> None:
    # Lineup Windows are numbered in this order, so one set up last but
    # opening first must come first.
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    hour = timedelta(hours=1)
    third = _open_window(
        client, db_session, tournament_id, opens_at=(_OPENS_AT + 2 * hour).isoformat()
    )
    first = _open_window(
        client, db_session, tournament_id, opens_at=_OPENS_AT.isoformat()
    )
    second = _open_window(
        client, db_session, tournament_id, opens_at=(_OPENS_AT + hour).isoformat()
    )
    response = client.get(f"/v1/tournaments/{tournament_id}/windows")
    assert [window["id"] for window in response.json()] == [
        first["id"],
        second["id"],
        third["id"],
    ]


def test_windows_that_open_together_are_numbered_in_the_order_they_were_set_up(
    client: TestClient, db_session: Session
) -> None:
    # Ids are time-ordered, so the lower id was set up first. Storing the
    # later one first makes the database's own row order disagree, so only an
    # explicit tie-break gives the right order, on every page that numbers them.
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    set_up_first = uuid.UUID("01900000-0000-7000-8000-000000000001")
    set_up_second = uuid.UUID("01900000-0000-7000-8000-000000000002")
    for lineup_window_id in (set_up_second, set_up_first):
        db_session.add(
            LineupWindow(
                id=lineup_window_id,
                tournament_id=uuid.UUID(tournament_id),
                opens_at=_OPENS_AT,
                closes_at=_CLOSES_AT,
            )
        )
        db_session.commit()
    expected = [str(set_up_first), str(set_up_second)]

    windows = client.get(f"/v1/tournaments/{tournament_id}/windows").json()
    assert [window["id"] for window in windows] == expected
    dashboard = client.get(f"/v1/tournaments/{tournament_id}/dashboard").json()
    assert [window["id"] for window in dashboard["windows"]] == expected


def test_list_on_a_missing_tournament_is_404(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    response = client.get(f"/v1/tournaments/{uuid.uuid4()}/windows")
    assert response.status_code == 404


def test_read_a_window(client: TestClient, db_session: Session) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    window = _open_window(client, db_session, tournament_id)
    response = client.get(f"/v1/windows/{window['id']}")
    assert response.status_code == 200
    assert response.json()["id"] == window["id"]


def test_read_a_missing_window_is_404(client: TestClient, db_session: Session) -> None:
    login_official(client, db_session)
    response = client.get(f"/v1/windows/{uuid.uuid4()}")
    assert response.status_code == 404


def test_close_a_window_sets_its_cut_off_to_now(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    window = _open_window(
        client, db_session, tournament_id, closes_at=_CLOSES_AT.isoformat()
    )
    before = datetime.now(UTC)
    response = client.patch(f"/v1/windows/{window['id']}", json={"status": "closed"})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "closed"
    assert before <= datetime.fromisoformat(body["closes_at"]) <= datetime.now(UTC)


def test_closing_a_closed_window_keeps_its_close_time(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    window = _open_window(client, db_session, tournament_id)
    first = client.patch(f"/v1/windows/{window['id']}", json={"status": "closed"})
    second = client.patch(f"/v1/windows/{window['id']}", json={"status": "closed"})
    assert second.json()["closes_at"] == first.json()["closes_at"]


def test_a_window_closes_at_its_cut_off(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    window = _open_window(
        client, db_session, tournament_id, closes_at=_CLOSES_AT.isoformat()
    )
    row = db_session.get(LineupWindow, uuid.UUID(str(window["id"])))
    assert row is not None
    row.closes_at = datetime.now(UTC) - timedelta(minutes=1)
    db_session.add(row)
    db_session.commit()
    response = client.get(f"/v1/windows/{window['id']}")
    assert response.json()["status"] == "closed"


def test_closing_a_window_that_has_not_opened_is_409(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    window = _open_window(
        client, db_session, tournament_id, opens_at=_OPENS_AT.isoformat()
    )
    response = client.patch(f"/v1/windows/{window['id']}", json={"status": "closed"})
    assert response.status_code == 409
    assert response.json()["detail"] == "This Lineup Window has not opened yet."


def test_reopen_a_closed_window_with_a_new_cut_off(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    window = _open_window(client, db_session, tournament_id)
    client.patch(f"/v1/windows/{window['id']}", json={"status": "closed"})
    later = (datetime.now(UTC) + timedelta(hours=1)).replace(microsecond=0)
    response = client.patch(
        f"/v1/windows/{window['id']}", json={"closes_at": later.isoformat()}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "open"
    assert datetime.fromisoformat(body["closes_at"]) == later


def test_a_cut_off_in_the_past_is_rejected(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    # Opened an hour ago, so a cut-off a minute ago falls after it opens.
    opened = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    window = _open_window(client, db_session, tournament_id, opens_at=opened)
    earlier = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    response = client.patch(f"/v1/windows/{window['id']}", json={"closes_at": earlier})
    assert response.status_code == 422
    assert (
        response.json()["detail"] == "A Lineup Window's cut-off must be in the future."
    )


def test_close_and_a_new_cut_off_together_are_rejected(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    window = _open_window(client, db_session, tournament_id)
    response = client.patch(
        f"/v1/windows/{window['id']}",
        json={"status": "closed", "closes_at": _CLOSES_AT.isoformat()},
    )
    assert response.status_code == 422


def test_reopening_without_a_cut_off_is_rejected(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    window = _open_window(client, db_session, tournament_id)
    client.patch(f"/v1/windows/{window['id']}", json={"status": "closed"})
    response = client.patch(f"/v1/windows/{window['id']}", json={"status": "open"})
    assert response.status_code == 422


def test_extend_a_cut_off(client: TestClient, db_session: Session) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    window = _open_window(
        client,
        db_session,
        tournament_id,
        opens_at=_OPENS_AT.isoformat(),
        closes_at=_CLOSES_AT.isoformat(),
    )
    later = (_CLOSES_AT + timedelta(hours=1)).isoformat()
    response = client.patch(f"/v1/windows/{window['id']}", json={"closes_at": later})
    assert response.status_code == 200
    assert datetime.fromisoformat(
        response.json()["closes_at"]
    ) == datetime.fromisoformat(later)


def test_extend_rejects_a_cut_off_before_it_opens(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    window = _open_window(
        client, db_session, tournament_id, opens_at=_OPENS_AT.isoformat()
    )
    response = client.patch(
        f"/v1/windows/{window['id']}",
        json={"closes_at": (_OPENS_AT - timedelta(minutes=1)).isoformat()},
    )
    assert response.status_code == 422


def test_an_empty_patch_is_rejected(client: TestClient, db_session: Session) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    window = _open_window(client, db_session, tournament_id)
    response = client.patch(f"/v1/windows/{window['id']}", json={})
    assert response.status_code == 422


def test_patch_without_the_official_role_is_forbidden(
    client: TestClient, db_session: Session
) -> None:
    login_plain(client, db_session)
    response = client.patch(f"/v1/windows/{uuid.uuid4()}", json={"status": "closed"})
    assert response.status_code == 403


def test_patch_a_missing_window_is_404(client: TestClient, db_session: Session) -> None:
    login_official(client, db_session)
    response = client.patch(f"/v1/windows/{uuid.uuid4()}", json={"status": "closed"})
    assert response.status_code == 404


@pytest.mark.parametrize(
    "body",
    [{}, {"team_ids": None}, {"team_ids": []}],
    ids=["missing teams", "null teams", "no teams"],
)
def test_open_requires_at_least_one_team(
    client: TestClient, db_session: Session, body: dict[str, object]
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    make_team(db_session, uuid.UUID(tournament_id), name="Northern")
    response = client.post(
        f"/v1/tournaments/{tournament_id}/windows",
        json={
            "opens_at": _OPENS_AT.isoformat(),
            "closes_at": _CLOSES_AT.isoformat(),
            **body,
        },
    )
    assert response.status_code == 422
    assert [error["loc"] for error in response.json()["detail"]] == [
        ["body", "team_ids"]
    ]
    assert client.get(f"/v1/tournaments/{tournament_id}/windows").json() == []


def test_open_a_window_for_selected_teams(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    team_id = str(make_team(db_session, uuid.UUID(tournament_id), name="Northern").id)
    make_team(db_session, uuid.UUID(tournament_id), name="Southern")
    window = _open_window(client, db_session, tournament_id, team_ids=[team_id])
    response = client.get(f"/v1/windows/{window['id']}/teams")
    assert response.status_code == 200
    assert response.json() == {"teams": [{"id": team_id, "name": "Northern"}]}


def test_open_rejects_a_team_from_another_tournament(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    other_tournament_id = _create_tournament(client)
    other_team_id = str(
        make_team(db_session, uuid.UUID(other_tournament_id), name="Outsider").id
    )
    response = client.post(
        f"/v1/tournaments/{tournament_id}/windows",
        json={
            "opens_at": _OPENS_AT.isoformat(),
            "closes_at": _CLOSES_AT.isoformat(),
            "team_ids": [other_team_id],
        },
    )
    assert response.status_code == 422
    assert response.json()["detail"] == (
        "Every admitted team must belong to the Lineup Window's tournament."
    )


def test_open_rejects_an_unknown_team(client: TestClient, db_session: Session) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    response = client.post(
        f"/v1/tournaments/{tournament_id}/windows",
        json={
            "opens_at": _OPENS_AT.isoformat(),
            "closes_at": _CLOSES_AT.isoformat(),
            "team_ids": [str(uuid.uuid4())],
        },
    )
    assert response.status_code == 422
    assert response.json()["detail"] == (
        "Every admitted team must belong to the Lineup Window's tournament."
    )


def test_set_the_admitted_teams_on_a_window(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    team_id = str(make_team(db_session, uuid.UUID(tournament_id), name="Central").id)
    other_id = str(make_team(db_session, uuid.UUID(tournament_id), name="Western").id)
    window = _open_window(client, db_session, tournament_id, team_ids=[other_id])
    response = client.patch(f"/v1/windows/{window['id']}", json={"team_ids": [team_id]})
    assert response.status_code == 200
    teams = client.get(f"/v1/windows/{window['id']}/teams").json()
    assert [team["id"] for team in teams["teams"]] == [team_id]


def test_removing_every_team_is_rejected(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    team_id = str(make_team(db_session, uuid.UUID(tournament_id), name="Southern").id)
    window = _open_window(client, db_session, tournament_id, team_ids=[team_id])
    response = client.patch(f"/v1/windows/{window['id']}", json={"team_ids": []})
    assert response.status_code == 422
    assert [error["loc"] for error in response.json()["detail"]] == [
        ["body", "team_ids"]
    ]
    teams = client.get(f"/v1/windows/{window['id']}/teams").json()
    assert [team["id"] for team in teams["teams"]] == [team_id]


def test_a_team_added_later_is_not_admitted(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    team_id = str(make_team(db_session, uuid.UUID(tournament_id), name="Northern").id)
    window = _open_window(client, db_session, tournament_id, team_ids=[team_id])
    make_team(db_session, uuid.UUID(tournament_id), name="Latecomer")
    teams = client.get(f"/v1/windows/{window['id']}/teams").json()
    assert [team["id"] for team in teams["teams"]] == [team_id]


def test_reopen_for_specific_teams_in_one_step(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    team_id = str(make_team(db_session, uuid.UUID(tournament_id), name="Eastern").id)
    window = _open_window(client, db_session, tournament_id)
    client.patch(f"/v1/windows/{window['id']}", json={"status": "closed"})
    later = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    response = client.patch(
        f"/v1/windows/{window['id']}",
        json={"closes_at": later, "team_ids": [team_id]},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "open"
    teams = client.get(f"/v1/windows/{window['id']}/teams").json()
    assert [team["id"] for team in teams["teams"]] == [team_id]


def test_patch_rejects_a_team_from_another_tournament(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    other_tournament_id = _create_tournament(client)
    other_team_id = str(
        make_team(db_session, uuid.UUID(other_tournament_id), name="Stranger").id
    )
    window = _open_window(client, db_session, tournament_id)
    response = client.patch(
        f"/v1/windows/{window['id']}", json={"team_ids": [other_team_id]}
    )
    assert response.status_code == 422


def test_teams_on_a_missing_window_is_404(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    response = client.get(f"/v1/windows/{uuid.uuid4()}/teams")
    assert response.status_code == 404


def test_delete_a_window_that_has_not_opened(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    team_id = str(make_team(db_session, uuid.UUID(tournament_id), name="Northern").id)
    window = _open_window(
        client,
        db_session,
        tournament_id,
        opens_at=_OPENS_AT.isoformat(),
        team_ids=[team_id],
    )
    response = client.delete(f"/v1/windows/{window['id']}")
    assert response.status_code == 204
    assert client.get(f"/v1/windows/{window['id']}").status_code == 404
    # Its admitted-team rows go with it; the team itself stays.
    assert db_session.exec(select(LineupWindowTeam)).all() == []
    assert db_session.get(Team, uuid.UUID(team_id)) is not None


def test_deleting_an_opened_window_is_409(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    window = _open_window(client, db_session, tournament_id)
    response = client.delete(f"/v1/windows/{window['id']}")
    assert response.status_code == 409
    assert response.json()["detail"] == "This Lineup Window has already opened."


def test_delete_a_missing_window_is_404(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    response = client.delete(f"/v1/windows/{uuid.uuid4()}")
    assert response.status_code == 404


def test_delete_without_the_official_role_is_forbidden(
    client: TestClient, db_session: Session
) -> None:
    login_plain(client, db_session)
    response = client.delete(f"/v1/windows/{uuid.uuid4()}")
    assert response.status_code == 403


def test_open_a_window_with_a_description(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    window = _open_window(
        client, db_session, tournament_id, description="  Semi-finals  "
    )
    assert window["description"] == "Semi-finals"
    dashboard = client.get(f"/v1/tournaments/{tournament_id}/dashboard").json()
    assert dashboard["windows"][0]["description"] == "Semi-finals"


def test_a_description_over_100_characters_is_rejected(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    response = client.post(
        f"/v1/tournaments/{tournament_id}/windows", json={"description": "x" * 101}
    )
    assert response.status_code == 422


def test_change_keep_and_remove_a_description(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    window = _open_window(client, db_session, tournament_id, description="Semi-finals")
    url = f"/v1/windows/{window['id']}"

    changed = client.patch(url, json={"description": "Ties starting at 2pm"})
    assert changed.json()["description"] == "Ties starting at 2pm"
    # Leaving it out of an update keeps it.
    kept = client.patch(url, json={"closes_at": _CLOSES_AT.isoformat()})
    assert kept.json()["description"] == "Ties starting at 2pm"
    removed = client.patch(url, json={"description": ""})
    assert removed.json()["description"] is None


def test_a_changed_description_is_trimmed_and_limited(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    window = _open_window(client, db_session, tournament_id, description="Semi-finals")
    url = f"/v1/windows/{window['id']}"
    assert client.patch(url, json={"description": "x" * 101}).status_code == 422
    assert client.patch(url, json={"description": "   "}).json()["description"] is None


def test_a_closed_window_can_only_be_reopened(
    client: TestClient, db_session: Session
) -> None:
    login_official(client, db_session)
    tournament_id = _create_tournament(client)
    team_id = str(make_team(db_session, uuid.UUID(tournament_id), name="Northern").id)
    window = _open_window(client, db_session, tournament_id, description="Semi-finals")
    url = f"/v1/windows/{window['id']}"
    client.patch(url, json={"status": "closed"})

    assert client.patch(url, json={"description": "Final"}).status_code == 409
    assert client.patch(url, json={"team_ids": [team_id]}).status_code == 409
    assert client.get(url).json()["description"] == "Semi-finals"
