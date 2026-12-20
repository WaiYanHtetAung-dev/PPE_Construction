"""Admin control for the live PPE detection confidence threshold.

The rules worker reads the same small JSON document and applies a new value on the
next sampled frame, so operators can tune sensitivity without restarting the
detector. The file is written atomically, only ever holds the threshold and its
timestamp, and is not part of the business database. Camera, model and credential
detail never enter this file.
"""

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user, require_org_role
from app.config import get_settings
from app.db.models import AuditLog, User
from app.db.session import get_db

router = APIRouter(prefix='/organizations/{organization_id}', tags=['detector'])

MIN_CONFIDENCE = 0.05
MAX_CONFIDENCE = 0.95
DEFAULT_CONFIDENCE = 0.35


class DetectorSettingsOutput(BaseModel):
    confidence: float
    updated_at: datetime | None


class DetectorSettingsInput(BaseModel):
    model_config = ConfigDict(extra='forbid')

    confidence: float = Field(ge=MIN_CONFIDENCE, le=MAX_CONFIDENCE)


def settings_path() -> Path:
    return Path(get_settings().detector_settings_file).resolve()


def read_settings() -> DetectorSettingsOutput:
    data: dict = {}
    try:
        path = settings_path()
        if path.is_file():
            data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        data = {}

    confidence = data.get('confidence', DEFAULT_CONFIDENCE)
    if (not isinstance(confidence, (int, float)) or isinstance(confidence, bool)
            or not MIN_CONFIDENCE <= float(confidence) <= MAX_CONFIDENCE):
        confidence = DEFAULT_CONFIDENCE
    updated_at = data.get('updated_at')
    if not isinstance(updated_at, str):
        updated_at = None
    return DetectorSettingsOutput(confidence=float(confidence), updated_at=updated_at)


def write_settings(confidence: float) -> None:
    path = settings_path()
    updated_at = datetime.now(timezone.utc).isoformat()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'.{path.name}.tmp')
    temporary.write_text(
        json.dumps({'confidence': confidence, 'updated_at': updated_at}, indent=2),
        encoding='utf-8',
    )
    os.replace(temporary, path)


@router.get('/detector-settings', response_model=DetectorSettingsOutput)
def get_detector_settings(
    organization_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    require_org_role(db, user, organization_id, roles=('admin', 'operator', 'viewer'))
    return read_settings()


@router.put('/detector-settings', response_model=DetectorSettingsOutput)
def set_detector_settings(
    organization_id: str,
    body: DetectorSettingsInput,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    require_org_role(db, user, organization_id, admin=True)
    try:
        write_settings(body.confidence)
    except OSError:
        raise HTTPException(503, 'Detection settings are not writable') from None
    db.add(AuditLog(organization_id=organization_id, actor_user_id=user.id,
                    action='detector.confidence', target_type='detector_settings',
                    target_id='confidence'))
    db.commit()
    return read_settings()
