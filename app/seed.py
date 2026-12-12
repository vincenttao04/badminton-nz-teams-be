"""Idempotent first-release seed (US-44, TSK-17).

Stands up a Technical Official who can sign in, and one running tournament
with two teams that can log in, each with an approved list, standing in for
what Phase A will later produce.

Safe to run repeatedly: uv run python -m app.seed
"""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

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

TEAM_KEYS = ("A", "B")
_ORDINALS = ("One", "Two", "Three", "Four", "Five")

# A player (singles) or a pair (doubles and mixed).
Unit = tuple[PlayerInput, PlayerInput | None]


def _players(team_key: str, code: str, label: str) -> list[PlayerInput]:
    """Five players of one sex for a team, strongest first."""
    return [
        PlayerInput(
            f"DEMO-{team_key}-{code}{number}", f"Demo {team_key} {label} {ordinal}"
        )
        for number, ordinal in enumerate(_ORDINALS, start=1)
    ]


def _ranked(event: Event, units: Sequence[Unit]) -> list[ApprovedListEntryInput]:
    """An event's units in approved order, from position 1."""
    return [
        ApprovedListEntryInput(event, position, player, partner)
        for position, (player, partner) in enumerate(units, start=1)
    ]


def _demo_entries(team_key: str) -> list[ApprovedListEntryInput]:
    """A team's approved list of five men and five women. The top units of each
    event field the tie on their own; the spare units give the lineup builder
    real choices, including pairs that share a player."""
    men = _players(team_key, "M", "Man")
    women = _players(team_key, "F", "Woman")
    m1, m2, m3, m4, m5 = men
    f1, f2, f3, f4, f5 = women
    return [
        *_ranked(Event.MENS_SINGLES, [(man, None) for man in men]),
        *_ranked(Event.WOMENS_SINGLES, [(woman, None) for woman in women]),
        *_ranked(Event.MENS_DOUBLES, [(m1, m2), (m3, m4), (m2, m5)]),
        *_ranked(Event.WOMENS_DOUBLES, [(f1, f2), (f3, f4), (f2, f5)]),
        *_ranked(Event.MIXED_DOUBLES, list(zip(men, women, strict=True))),
    ]


def seed(db: Session) -> list[Team]:
    """Create, or reuse, the demo official, tournament, teams, access codes,
    and lists."""
    settings = get_settings()
    get_or_create_official(
        db,
        email=settings.seed_official_email,
        full_name="Demo Official",
        password=settings.seed_official_password,
    )

    # Runs from the start of today (UTC) for 30 days, so the demo stays active
    # for local use.
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)

    association = get_or_create_association(db, "Demo Association")
    assert association.id is not None
    tournament = get_or_create_tournament(
        db,
        name="Demo Open",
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
    for team_key in TEAM_KEYS:
        team = get_or_create_team(
            db,
            name=f"Demo Team {team_key}",
            association_id=association.id,
            tournament_id=tournament.id,
        )
        assert team.id is not None
        if team.access_details is None:
            set_access_details(db, team, settings.seed_team_access_code)
        if not team_has_approved_list(db, team.id):
            create_approved_list(db, team.id, _demo_entries(team_key))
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
    print(f"  Access code: {settings.seed_team_access_code} (both teams)")
    print("  Officials sign in at /login; teams at /team/login.")


if __name__ == "__main__":
    main()
