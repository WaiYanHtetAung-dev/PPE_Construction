"""Admin-only organization account management.

Creates and maintains the people who may sign in to an organization. Roles map
to the existing membership roles: ``admin`` (full control), ``operator`` and
``viewer`` (read-only).
"""

from typing import Annotated

from argon2 import PasswordHasher
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user, require_org_role
from app.api.schemas import MemberOutput, UserCreateInput, UserUpdateInput
from app.db.models import AuditLog, OrganizationMembership, User
from app.db.session import get_db

router = APIRouter(prefix='/organizations/{organization_id}', tags=['users'])
password_hasher = PasswordHasher()


def _member(user: User, role: str) -> MemberOutput:
    return MemberOutput(
        id=user.id,
        email=user.email,
        role=role,
        is_active=user.is_active,
        created_at=user.created_at,
    )


def _active_admin_count(db: Session, organization_id: str) -> int:
    return db.scalar(
        select(func.count())
        .select_from(OrganizationMembership)
        .join(User, User.id == OrganizationMembership.user_id)
        .where(
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.role == 'admin',
            User.is_active.is_(True),
        )
    ) or 0


def _membership(db: Session, organization_id: str, member_id: str) -> OrganizationMembership | None:
    return db.scalar(select(OrganizationMembership).where(
        OrganizationMembership.organization_id == organization_id,
        OrganizationMembership.user_id == member_id,
    ))


@router.get('/users', response_model=list[MemberOutput])
def list_members(
    organization_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    require_org_role(db, user, organization_id, admin=True)
    rows = db.execute(
        select(User, OrganizationMembership.role)
        .join(OrganizationMembership, OrganizationMembership.user_id == User.id)
        .where(OrganizationMembership.organization_id == organization_id)
        .order_by(User.created_at, User.email)
    ).all()
    return [_member(member, role) for member, role in rows]


@router.post('/users', response_model=MemberOutput, status_code=status.HTTP_201_CREATED)
def create_member(
    organization_id: str,
    body: UserCreateInput,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    require_org_role(db, user, organization_id, admin=True)
    email = body.email.strip().lower()
    if db.scalar(select(User).where(User.email == email)) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, 'Email already registered')

    created = User(email=email, password_hash=password_hasher.hash(body.password))
    db.add(created)
    db.flush()
    db.add(OrganizationMembership(
        organization_id=organization_id, user_id=created.id, role=body.role,
    ))
    db.add(AuditLog(
        organization_id=organization_id, actor_user_id=user.id,
        action=f'user.create.{body.role}', target_type='user', target_id=created.id,
    ))
    db.commit()
    return _member(created, body.role)


@router.patch('/users/{member_id}', response_model=MemberOutput)
def update_member(
    organization_id: str,
    member_id: str,
    body: UserUpdateInput,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    require_org_role(db, user, organization_id, admin=True)
    member = db.get(User, member_id)
    membership = _membership(db, organization_id, member_id)
    if member is None or membership is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, 'Member not found')

    if body.role is not None and body.role != membership.role:
        if member_id == user.id and body.role != 'admin':
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, 'You cannot remove your own admin role',
            )
        if membership.role == 'admin' and _active_admin_count(db, organization_id) <= 1:
            raise HTTPException(
                status.HTTP_409_CONFLICT, 'The last active admin cannot be demoted',
            )
        membership.role = body.role

    if body.is_active is not None and body.is_active != member.is_active:
        if member_id == user.id and not body.is_active:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, 'You cannot disable your own account',
            )
        last_admin = membership.role == 'admin' and _active_admin_count(db, organization_id) <= 1
        if not body.is_active and last_admin:
            raise HTTPException(
                status.HTTP_409_CONFLICT, 'The last active admin cannot be disabled',
            )
        member.is_active = body.is_active

    db.add(AuditLog(
        organization_id=organization_id, actor_user_id=user.id,
        action=f'user.update.{membership.role}', target_type='user', target_id=member_id,
    ))
    db.commit()
    return _member(member, membership.role)