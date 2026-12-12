from datetime import UTC, datetime

from sqlmodel import Session, select

from app.auth.hashing import verify_secret
from app.config import get_settings
from app.models import (
    Association,
    Event,
    Player,
    RankedTeamList,
    Role,
    RoleAssignment,
    Team,
    Tournament,
    User,
)
from app.rules import Lineup, check_lineup
from app.seed import seed
from app.services.lineups import approved_list_input, tie_format_for_team
from app.services.tournaments import tie_format_of


def test_seed_is_idempotent(db_session: Session) -> None:
    first = seed(db_session)
    second = seed(db_session)

    assert [team.id for team in first] == [team.id for team in second]
    assert len(db_session.exec(select(Association)).all()) == 1
    assert len(db_session.exec(select(Tournament)).all()) == 1
    assert len(db_session.exec(select(Team)).all()) == 2
    assert len(db_session.exec(select(RankedTeamList)).all()) == 2
    assert len(db_session.exec(select(Player)).all()) == 20
    assert len(db_session.exec(select(User)).all()) == 1
    assert len(db_session.exec(select(RoleAssignment)).all()) == 1


def test_seed_creates_an_official_who_can_sign_in(db_session: Session) -> None:
    seed(db_session)
    settings = get_settings()
    user = db_session.exec(
        select(User).where(User.email == settings.seed_official_email)
    ).one()
    assert verify_secret(settings.seed_official_password, user.hashed_password)
    assignments = db_session.exec(
        select(RoleAssignment).where(RoleAssignment.user_id == user.id)
    ).all()
    assert [assignment.role for assignment in assignments] == [Role.TECHNICAL_OFFICIAL]


def test_seed_sets_a_working_demo_access_code(db_session: Session) -> None:
    for team in seed(db_session):
        assert team.access_details is not None
        assert verify_secret(get_settings().seed_team_access_code, team.access_details)


def test_seed_tournament_is_running_now(db_session: Session) -> None:
    seed(db_session)
    tournament = db_session.exec(select(Tournament)).one()
    assert tournament.starts_at <= datetime.now(UTC) < tournament.ends_at


def test_seed_tournament_has_a_twelve_match_tie(db_session: Session) -> None:
    seed(db_session)
    tournament = db_session.exec(select(Tournament)).one()
    assert tie_format_of(tournament).matches_per_event == {
        Event.MENS_SINGLES: 2,
        Event.WOMENS_SINGLES: 2,
        Event.MENS_DOUBLES: 2,
        Event.WOMENS_DOUBLES: 2,
        Event.MIXED_DOUBLES: 4,
    }


def test_each_seeded_team_can_field_a_valid_lineup(db_session: Session) -> None:
    for team in seed(db_session):
        assert team.id is not None
        tie_format = tie_format_for_team(db_session, team)
        approved = approved_list_input(db_session, team.id)
        players = {player for entry in approved.entries for player in entry.players()}
        assert len(players) == 10
        # The top units of each event, in approved order, make a passing lineup.
        lineup = Lineup(
            entries=[
                entry
                for entry in approved.entries
                if entry.position <= tie_format.count_for(entry.event)
            ]
        )
        assert check_lineup(lineup, approved, tie_format).ok
