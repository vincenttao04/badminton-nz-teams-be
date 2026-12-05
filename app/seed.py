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

"""Idempotent first-release seed (US-44, TSK-17).

Stands up a Technical Official who can sign in, and one tournament with a team
that can log in and has an approved list, standing in for what Phase A will
later produce.

Safe to run repeatedly: uv run python -m app.seed
"""


def _demo_entries() -> list[ApprovedListEntryInput]:
    m1 = PlayerInput("DEMO-M1", "Demo Man One")
    m2 = PlayerInput("DEMO-M2", "Demo Man Two")
    m3 = PlayerInput("DEMO-M3", "Demo Man Three")
    f1 = PlayerInput("DEMO-F1", "Demo Woman One")
    f2 = PlayerInput("DEMO-F2", "Demo Woman Two")
    f3 = PlayerInput("DEMO-F3", "Demo Woman Three")
    return [
        ApprovedListEntryInput(Event.MENS_SINGLES, 1, m1, None),
        ApprovedListEntryInput(Event.WOMENS_SINGLES, 1, f1, None),
        ApprovedListEntryInput(Event.MENS_DOUBLES, 1, m2, m3),
        ApprovedListEntryInput(Event.WOMENS_DOUBLES, 1, f2, f3),
        ApprovedListEntryInput(Event.MIXED_DOUBLES, 1, m1, f1),
    ]


def seed(db: Session) -> Team:
    """Create, or reuse, the demo official, tournament, team, access code, and
    list."""
    settings = get_settings()
    get_or_create_official(
        db,
        email=settings.seed_official_email,
        full_name="Demo Official",
        password=settings.seed_official_password,
    )

    # Runs from today (3 Dec) + one month so the demo stays active for lccal use.
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)

    association = get_or_create_association(db, "Demo Association")
    assert association.id is not None
    tournament = get_or_create_tournament(
        db,
        name="Demo Open",
        starts_at=today,
        ends_at=today + timedelta(days=30),
        mens_singles_matches=1,
        womens_singles_matches=1,
        mens_doubles_matches=1,
        womens_doubles_matches=1,
        mixed_doubles_matches=1,
    )
    assert tournament.id is not None
    team = get_or_create_team(
        db,
        name="Demo Team",
        association_id=association.id,
        tournament_id=tournament.id,
    )
    assert team.id is not None
    if team.access_details is None:
        set_access_details(db, team, settings.seed_team_access_code)
    if not team_has_approved_list(db, team.id):
        create_approved_list(db, team.id, _demo_entries())
    return team


def main() -> None:
    settings = get_settings()
    with Session(get_engine()) as db:
        team = seed(db)
        team_name = team.name
        team_id = team.id
    print("Seed complete.")
    print(f"  Official:    {settings.seed_official_email}")
    print(f"  Password:    {settings.seed_official_password}")
    print(f"  Team:        {team_name} ({team_id})")
    print(f"  Access code: {settings.seed_team_access_code}")
    print("  Officials sign in at /login; teams at /team/login.")


if __name__ == "__main__":
    main()
