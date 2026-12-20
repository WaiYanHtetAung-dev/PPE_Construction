"""Admin selection of the detector artifact the rules workers load.

The confidence threshold lives in ``detector-settings.json``; the chosen model
lives in its own small JSON document beside it, so neither control can corrupt
the other. Only a model version identifier and its opaque artifact key are
stored: the real file is resolved under ``DETECTION_MODEL_DIR`` at worker start,
and a selection that no longer resolves falls back to ``DETECTION_MODEL_PATH``
instead of silently disabling detection.
"""

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user, require_org_role
from app.config import get_settings
from app.db.model_eligibility import eligible_model_version
from app.db.models import AuditLog, ModelVersion, User
from app.db.session import get_db
from app.model_artifacts import within_namespace

router = APIRouter(prefix='/organizations/{organization_id}', tags=['detector'])
SELECTION_NAME = 'detector-model.json'


class ModelSelection(BaseModel):
    """The persisted pointer to the selected detector artifact."""

    model_version_id: UUID | None = None
    artifact: str | None = None
    updated_at: datetime | None = None


class DetectorModelOption(BaseModel):
    id: str
    model_key: str
    version: str
    artifact: str
    classes: list[str]
    installed: bool


class DetectorModelState(BaseModel):
    model_version_id: str | None
    model_key: str | None
    version: str | None
    artifact: str | None
    updated_at: datetime | None
    directory_configured: bool
    fallback_model: str | None
    options: list[DetectorModelOption]


class DetectorModelInput(BaseModel):
    model_config = ConfigDict(extra='forbid')

    model_version_id: UUID | None


def selection_path() -> Path:
    settings = get_settings()
    return Path(settings.detector_settings_file).resolve().with_name(SELECTION_NAME)


def read_selection() -> ModelSelection:
    try:
        path = selection_path()
        if not path.is_file():
            return ModelSelection()
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return ModelSelection()
    if not isinstance(data, dict):
        return ModelSelection()
    try:
        model_id = UUID(str(data['model_version_id'])) if data.get('model_version_id') else None
    except (ValueError, TypeError):
        return ModelSelection()
    artifact = data.get('artifact')
    if artifact is not None and not isinstance(artifact, str):
        artifact = None
    updated_at = data.get('updated_at') if isinstance(data.get('updated_at'), str) else None
    return ModelSelection(model_version_id=model_id, artifact=artifact, updated_at=updated_at)


def write_selection(model_version_id: UUID | None, artifact: str | None) -> None:
    path = selection_path()
    payload = {
        'model_version_id': str(model_version_id) if model_version_id else None,
        'artifact': artifact,
        'updated_at': datetime.now(timezone.utc).isoformat(),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'.{path.name}.tmp')
    temporary.write_text(json.dumps(payload, indent=2), encoding='utf-8')
    os.replace(temporary, path)


def artifact_path(artifact: str) -> Path | None:
    """Resolve an artifact key under the configured local model directory."""
    settings = get_settings()
    namespace = settings.model_artifact_namespace
    if not settings.detection_model_dir or not within_namespace(artifact, namespace):
        return None
    root = Path(settings.detection_model_dir).resolve()
    candidate = (root / artifact.removeprefix(namespace + '/')).resolve()
    if root not in candidate.parents:
        return None
    return candidate


def installed_path(artifact: str) -> Path | None:
    path = artifact_path(artifact)
    return path if path is not None and path.is_file() else None


def selected_model_path() -> str | None:
    """The artifact file the detection supervisor should hand to a worker."""
    selection = read_selection()
    if not selection.artifact:
        return None
    path = installed_path(selection.artifact)
    return str(path) if path is not None else None


def canonical_classes(class_map: dict) -> list[str]:
    if not isinstance(class_map, dict):
        return []
    return sorted({str(label) for label in class_map})


def options(db: Session) -> list[DetectorModelOption]:
    versions = db.scalars(
        select(ModelVersion).where(eligible_model_version(db)).order_by(
            ModelVersion.model_key, ModelVersion.version,
        )
    ).all()
    return [
        DetectorModelOption(
            id=version.id, model_key=version.model_key, version=version.version,
            artifact=version.artifact_ref, classes=canonical_classes(version.class_map),
            installed=installed_path(version.artifact_ref) is not None,
        )
        for version in versions
    ]


def state(db: Session) -> DetectorModelState:
    settings = get_settings()
    selection = read_selection()
    version = (
        db.get(ModelVersion, str(selection.model_version_id))
        if selection.model_version_id else None
    )
    return DetectorModelState(
        model_version_id=version.id if version else None,
        model_key=version.model_key if version else None,
        version=version.version if version else None,
        artifact=version.artifact_ref if version else None,
        updated_at=selection.updated_at,
        directory_configured=bool(settings.detection_model_dir),
        fallback_model=Path(settings.detection_model_path).name if settings.detection_model_path else None,
        options=options(db),
    )


@router.get('/detector-model', response_model=DetectorModelState)
def get_detector_model(
    organization_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    require_org_role(db, user, organization_id, roles=('admin', 'operator', 'viewer'))
    return state(db)


@router.put('/detector-model', response_model=DetectorModelState)
def set_detector_model(
    organization_id: str,
    body: DetectorModelInput,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    require_org_role(db, user, organization_id, admin=True)
    version = None
    if body.model_version_id is not None:
        version = db.scalar(select(ModelVersion).where(
            ModelVersion.id == str(body.model_version_id), eligible_model_version(db),
        ))
        if version is None:
            raise HTTPException(404, 'Model version not found')
        if not canonical_classes(version.class_map):
            raise HTTPException(422, 'Model exposes no canonical PPE class')
        if installed_path(version.artifact_ref) is None:
            raise HTTPException(409, 'Model artifact is not installed on this host')
    try:
        write_selection(body.model_version_id, version.artifact_ref if version else None)
    except OSError:
        raise HTTPException(503, 'Detector model selection is not writable') from None

    db.add(AuditLog(organization_id=organization_id, actor_user_id=user.id,
                    action='detector.model' if version else 'detector.model_clear',
                    target_type='detector_settings',
                    target_id=version.id if version else 'default'))
    db.commit()

    from app.api import detection_control

    detection_control.restart_organization_workers(organization_id, db)
    return state(db)
