from datetime import UTC, datetime

from sqlmodel import Session, select

from app.auth.hashing import verify_secret
from app.config import get_settings
from app.models import (
    Association,
    Player,
    RankedTeamList,
    Role,
    RoleAssignment,
    Team,
    Tournament,
    User,
)
from app.seed import seed


def test_seed_is_idempotent(db_session: Session) -> None:
    first = seed(db_session)
    second = seed(db_session)

    assert first.id == second.id
    assert len(db_session.exec(select(Association)).all()) == 1
    assert len(db_session.exec(select(Tournament)).all()) == 1
    assert len(db_session.exec(select(Team)).all()) == 1
    assert len(db_session.exec(select(RankedTeamList)).all()) == 1
    assert len(db_session.exec(select(Player)).all()) == 6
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
    team = seed(db_session)
    assert team.access_details is not None
    assert verify_secret(get_settings().seed_team_access_code, team.access_details)


def test_seed_tournament_is_running_now(db_session: Session) -> None:
    seed(db_session)
    tournament = db_session.exec(select(Tournament)).one()
    assert tournament.starts_at <= datetime.now(UTC) < tournament.ends_at
