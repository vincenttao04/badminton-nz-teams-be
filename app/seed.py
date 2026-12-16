"""Idempotent first-release seed (US-44, TSK-17).

Stands up a Technical Official who can sign in, and one running tournament
modelled on Badminton New Zealand's senior Inter-Association teams event, the
Wisden & Slazenger Cup: the six teams of its Wisden Cup pool, each able to log
in with an approved list, standing in for what Phase A will later produce.
Event, team and association names are real; the players are fictional.

Safe to run repeatedly: uv run python -m app.seed
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import combinations, product

from sqlmodel import Session

from app.config import get_settings
from app.db import get_engine
from app.models import Event, Team
from app.services.approved_lists import (
    ApprovedListEntryInput,
    PlayerInput,
    create_approved_list,
    team_has_approved_list,
)
from app.services.associations import get_or_create_association
from app.services.teams import get_or_create_team, set_access_details
from app.services.tournaments import get_or_create_tournament
from app.services.users import get_or_create_official


@dataclass(frozen=True)
class SeedTeam:
    name: str
    association: str
    # Prefixes the players' member ids, unique across teams.
    code: str
    # Strongest first. A senior team has four to six of each (Inter-Association
    # Bylaws 2026, rule 8(a)).
    men: tuple[str, ...]
    women: tuple[str, ...]


TEAMS = (
    SeedTeam(
        "North Harbour 1",
        "North Harbour",
        "NH1",
        (
            "Liam Chen",
            "Arjun Patel",
            "Mason Tapsell",
            "Kenji Watanabe",
            "Oliver Ngata",
            "Ethan Kim",
        ),
        (
            "Grace Liu",
            "Aroha Parata",
            "Mei Tanaka",
            "Sophie Walker",
            "Priya Sharma",
            "Hannah Cho",
        ),
    ),
    SeedTeam(
        "Auckland 1",
        "Auckland",
        "AK1",
        ("Daniel Wong", "Rohan Mehta", "Tama Hohaia", "Lucas Nguyen", "Samuel Fifita"),
        ("Emily Zhang", "Ananya Iyer", "Charlotte Brown", "Mia Faleolo", "Jasmine Ong"),
    ),
    SeedTeam(
        "North Harbour 2",
        "North Harbour",
        "NH2",
        ("Jack Thompson", "Kevin Tran", "Nikhil Rao", "Wiremu Kereama"),
        ("Isla Morgan", "Yuki Sato", "Leilani Tuilagi", "Chloe Park"),
    ),
    SeedTeam(
        "Waitakere",
        "Waitakere",
        "WTK",
        ("Ryan Lim", "Hamish Fraser", "Vikram Singh", "Josiah Tauiliili"),
        (
            "Ruby Edwards",
            "Kahurangi Wihongi",
            "Sarah Huang",
            "Anika Joshi",
            "Lily Bennett",
        ),
    ),
    SeedTeam(
        "Canterbury 1",
        "Canterbury",
        "CAN1",
        (
            "Thomas Reid",
            "Benjamin Ho",
            "Aditya Kumar",
            "Matiu Rangi",
            "George Campbell",
            "Ivan Petrov",
        ),
        ("Olivia Hughes", "Tia Moana", "Rachel Yip", "Zara Ali", "Amelia Scott"),
    ),
    SeedTeam(
        "Wellington North",
        "Wellington North",
        "WN",
        (
            "William Leung",
            "Hemi Paewai",
            "Nathan Goh",
            "Sione Taufa",
            "Callum McKenzie",
        ),
        ("Ella Robinson", "Anahera Tipene", "Vivian Cheung", "Shreya Nair"),
    ),
)

# A player (singles) or a pair (doubles and mixed).
Unit = tuple[PlayerInput, PlayerInput | None]


def _players(team: SeedTeam, code: str, names: Sequence[str]) -> list[PlayerInput]:
    """A team's players of one sex, strongest first."""
    return [
        PlayerInput(f"{team.code}-{code}{number}", name)
        for number, name in enumerate(names, start=1)
    ]


def _ranked(event: Event, units: Sequence[Unit]) -> list[ApprovedListEntryInput]:
    """An event's units in approved order, from position 1."""
    return [
        ApprovedListEntryInput(event, position, player, partner)
        for position, (player, partner) in enumerate(units, start=1)
    ]


def _pairs(
    first: Sequence[PlayerInput], second: Sequence[PlayerInput], same: bool
) -> list[Unit]:
    """Every pair from two ranked groups (or within one, when `same`), strongest
    first: by the partners' combined ranking, then the higher-ranked partner."""
    ranked = (
        combinations(enumerate(first), 2)
        if same
        else product(enumerate(first), enumerate(second))
    )
    ordered = sorted(ranked, key=lambda pair: (pair[0][0] + pair[1][0], pair[0][0]))
    return [(player, partner) for (_, player), (_, partner) in ordered]


def _entries(team: SeedTeam) -> list[ApprovedListEntryInput]:
    """A team's approved list: each player in singles, and every possible
    doubles and mixed pair."""
    men = _players(team, "M", team.men)
    women = _players(team, "F", team.women)
    return [
        *_ranked(Event.MENS_SINGLES, [(man, None) for man in men]),
        *_ranked(Event.WOMENS_SINGLES, [(woman, None) for woman in women]),
        *_ranked(Event.MENS_DOUBLES, _pairs(men, men, same=True)),
        *_ranked(Event.WOMENS_DOUBLES, _pairs(women, women, same=True)),
        *_ranked(Event.MIXED_DOUBLES, _pairs(men, women, same=False)),
    ]


def seed(db: Session) -> list[Team]:
    """Create, or reuse, the official, tournament, teams, access codes, and
    lists."""
    settings = get_settings()
    get_or_create_official(
        db,
        email=settings.seed_official_email,
        full_name="Demo Official",
        password=settings.seed_official_password,
    )

    # Runs from the start of today (UTC) for 30 days, so the seed stays active
    # for local use.
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    # A senior tie (Inter-Association Bylaws 2026, rule 9(a)(i)).
    tournament = get_or_create_tournament(
        db,
        name="Wisden & Slazenger Cup",
        starts_at=today,
        ends_at=today + timedelta(days=30),
        mens_singles_matches=2,
        womens_singles_matches=2,
        mens_doubles_matches=2,
        womens_doubles_matches=2,
        mixed_doubles_matches=4,
    )
    assert tournament.id is not None

    teams: list[Team] = []
    for seed_team in TEAMS:
        association = get_or_create_association(db, seed_team.association)
        assert association.id is not None
        team = get_or_create_team(
            db,
            name=seed_team.name,
            association_id=association.id,
            tournament_id=tournament.id,
        )
        assert team.id is not None
        if team.access_details is None:
            set_access_details(db, team, settings.seed_team_access_code)
        if not team_has_approved_list(db, team.id):
            create_approved_list(db, team.id, _entries(seed_team))
        teams.append(team)
    return teams


def main() -> None:
    settings = get_settings()
    with Session(get_engine()) as db:
        teams = [(team.name, team.id) for team in seed(db)]
    print("Seed complete.")
    print(f"  Official:    {settings.seed_official_email}")
    print(f"  Password:    {settings.seed_official_password}")
    for name, team_id in teams:
        print(f"  Team:        {name} ({team_id})")
    print(f"  Access code: {settings.seed_team_access_code} (every team)")
    print("  Officials sign in at /login; teams at /team/login.")


if __name__ == "__main__":
    main()
