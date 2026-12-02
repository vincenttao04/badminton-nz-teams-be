from sqlmodel import Session, select

from app.auth.hashing import hash_secret
from app.models import Role, RoleAssignment, User


def get_or_create_official(
    db: Session, *, email: str, full_name: str, password: str
) -> User:
    """Find a user by email, or create one with the Technical Official role.
    An existing password is left unchanged."""
    user = db.exec(select(User).where(User.email == email)).one_or_none()
    if user is None:
        user = User(
            email=email, full_name=full_name, hashed_password=hash_secret(password)
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    assert user.id is not None

    assignment = db.exec(
        select(RoleAssignment).where(
            RoleAssignment.user_id == user.id,
            RoleAssignment.role == Role.TECHNICAL_OFFICIAL,
        )
    ).first()
    if assignment is None:
        db.add(RoleAssignment(user_id=user.id, role=Role.TECHNICAL_OFFICIAL))
        db.commit()
    return user
