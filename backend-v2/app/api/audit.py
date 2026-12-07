"""Admin-only audit trail for an organization.

Audit rows are written by user management and incident transitions. This router
exposes them read-only so administrators can review account changes.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user, require_org_role
from app.api.schemas import AuditLogOutput, AuditLogPage
from app.db.models import AuditLog, User
from app.db.session import get_db

router = APIRouter(prefix='/organizations/{organization_id}', tags=['audit'])


@router.get('/audit-logs', response_model=AuditLogPage)
def list_audit_logs(
    organization_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    require_org_role(db, user, organization_id, admin=True)
    condition = AuditLog.organization_id == organization_id
    total = db.scalar(
        select(func.count()).select_from(AuditLog).where(condition)
    ) or 0
    rows = db.execute(
        select(AuditLog, User.email)
        .outerjoin(User, User.id == AuditLog.actor_user_id)
        .where(condition)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return AuditLogPage(
        items=[
            AuditLogOutput(
                id=entry.id,
                action=entry.action,
                target_type=entry.target_type,
                target_id=entry.target_id,
                actor_email=email,
                created_at=entry.created_at,
            )
            for entry, email in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )
