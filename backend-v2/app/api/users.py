"""Organization membership and account management for administrators."""
from typing import Annotated

from argon2 import PasswordHasher
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user, require_org_role
from app.api.schemas import MemberOutput, UserCreateInput, UserUpdateInput
from app.db.models import AuditLog, OrganizationMembership, User
from app.db.session import get_db

router = APIRouter(prefix='/organizations/{organization_id}/users', tags=['users'])
password_hasher = PasswordHasher()


def member_output(user: User, membership: OrganizationMembership) -> MemberOutput:
    return MemberOutput(
        id=user.id,
        email=user.email,
        role=membership.role,
        is_active=user.is_active,
        created_at=user.created_at,
    )


def active_admin_count(db: Session, organization_id: str) -> int:
    return db.scalar(
        select(func.count()).select_from(OrganizationMembership)
        .join(User, User.id == OrganizationMembership.user_id)
        .where(
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.role == 'admin',
            User.is_active.is_(True),
        )
    ) or 0


@router.get('', response_model=list[MemberOutput])
def list_members(
    organization_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    require_org_role(db, user, organization_id, admin=True)
    rows = db.execute(
        select(User, OrganizationMembership)
        .join(OrganizationMembership, OrganizationMembership.user_id == User.id)
        .where(OrganizationMembership.organization_id == organization_id)
        .order_by(User.email)
    ).all()
    return [member_output(member, membership) for member, membership in rows]


@router.post('', response_model=MemberOutput, status_code=201)
def create_member(
    organization_id: str,
    body: UserCreateInput,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    require_org_role(db, user, organization_id, admin=True)
    email = str(body.email).strip().lower()
    if db.scalar(select(User.id).where(User.email == email)) is not None:
        raise HTTPException(409, 'Email is already registered')
    member = User(email=email, password_hash=password_hasher.hash(body.password))
    db.add(member)
    db.flush()
    membership = OrganizationMembership(
        organization_id=organization_id, user_id=member.id, role=body.role,
    )
    db.add_all([
        membership,
        AuditLog(
            organization_id=organization_id, actor_user_id=user.id,
            action=f'user.create.{body.role}', target_type='user', target_id=member.id,
        ),
    ])
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, 'Email is already registered') from None
    db.refresh(member)
    return member_output(member, membership)


@router.patch('/{member_id}', response_model=MemberOutput)
def update_member(
    organization_id: str,
    member_id: str,
    body: UserUpdateInput,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    require_org_role(db, user, organization_id, admin=True)
    membership = db.scalar(select(OrganizationMembership).where(
        OrganizationMembership.organization_id == organization_id,
        OrganizationMembership.user_id == member_id,
    ))
    member = db.get(User, member_id)
    if membership is None or member is None:
        raise HTTPException(404, 'Member not found')

    new_role = body.role if body.role is not None else membership.role
    new_active = body.is_active if body.is_active is not None else member.is_active
    if member.id == user.id and (new_role != 'admin' or not new_active):
        raise HTTPException(400, 'You cannot remove your own administrator access')
    if (membership.role == 'admin' and (new_role != 'admin' or not new_active)
            and active_admin_count(db, organization_id) <= 1):
        raise HTTPException(409, 'At least one active administrator is required')

    changed = new_role != membership.role or new_active != member.is_active
    membership.role = new_role
    member.is_active = new_active
    if changed:
        state = 'active' if new_active else 'disabled'
        db.add(AuditLog(
            organization_id=organization_id, actor_user_id=user.id,
            action=f'user.update.{new_role}.{state}', target_type='user', target_id=member.id,
        ))
    db.commit()
    db.refresh(member)
    return member_output(member, membership)
