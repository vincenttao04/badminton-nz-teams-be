from collections import Counter
from datetime import UTC, datetime
from math import comb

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
from app.rules import Entry, Lineup, check_lineup
from app.seed import TEAMS, seed
from app.services.lineups import approved_list_input, tie_format_for_team
from app.services.tournaments import tie_format_of


def test_seed_is_idempotent(db_session: Session) -> None:
    first = seed(db_session)
    second = seed(db_session)

    assert [team.id for team in first] == [team.id for team in second]
    # North Harbour enters two teams.
    assert len(db_session.exec(select(Association)).all()) == 5
    assert len(db_session.exec(select(Tournament)).all()) == 1
    assert len(db_session.exec(select(Team)).all()) == 6
    assert len(db_session.exec(select(RankedTeamList)).all()) == 6
    players = sum(len(team.men) + len(team.women) for team in TEAMS)
    assert len(db_session.exec(select(Player)).all()) == players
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


def test_each_seeded_team_lists_every_pair(db_session: Session) -> None:
    for team, seeded in zip(seed(db_session), TEAMS, strict=True):
        assert team.id is not None
        approved = approved_list_input(db_session, team.id)
        count = Counter(entry.event for entry in approved.entries)
        men, women = len(seeded.men), len(seeded.women)
        assert 4 <= men <= 6 and 4 <= women <= 6
        assert count == {
            Event.MENS_SINGLES: men,
            Event.WOMENS_SINGLES: women,
            Event.MENS_DOUBLES: comb(men, 2),
            Event.WOMENS_DOUBLES: comb(women, 2),
            Event.MIXED_DOUBLES: men * women,
        }


def test_each_seeded_team_can_field_a_valid_lineup(db_session: Session) -> None:
    for team in seed(db_session):
        assert team.id is not None
        tie_format = tie_format_for_team(db_session, team)
        approved = approved_list_input(db_session, team.id)
        # Each event filled in approved order, skipping a unit whose player is
        # already in that event, makes a passing lineup.
        entries: list[Entry] = []
        for event in Event:
            picked: list[Entry] = []
            for entry in sorted(approved.entries, key=lambda entry: entry.position):
                taken = {player for unit in picked for player in unit.players()}
                if entry.event == event and not taken & entry.players():
                    picked.append(entry)
            picked = picked[: tie_format.count_for(event)]
            entries += [
                entry.model_copy(update={"position": slot})
                for slot, entry in enumerate(picked, start=1)
            ]
        lineup = Lineup(entries=entries)
        assert check_lineup(lineup, approved, tie_format).ok
