"""Pilot detection supervisor: start/stop rules workers from the dashboard.

The business API never imports detector code; it only spawns the same
`python -m rules_worker` process an operator would run by hand. Each camera gets
its own supervised worker, so two cameras can run detection at the same time and
stopping one never touches the other.

The direct RTSP source still uses a single protected URL file
(`DETECTION_CAMERA_URL_FILE`), so with `DETECTION_SOURCE=rtsp` only one camera may
run at a time. The preview-gateway source (`DETECTION_SOURCE=gateway`) addresses
frames by camera ID and alias, so it is the multi-camera path.
"""

from __future__ import annotations

import atexit
import os
import subprocess
import sys
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, BinaryIO
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user, require_org_role
from app.config import get_settings
from app.db.models import Camera, Site, User
from app.db.session import get_db

router = APIRouter(prefix='/organizations/{organization_id}/detection', tags=['detection control'])
ROOT = Path(__file__).resolve().parents[2]


class DetectionState(BaseModel):
    camera_id: UUID
    running: bool
    started_at: datetime | None = None
    exit_code: int | None = None


@dataclass
class _Worker:
    process: subprocess.Popen | None = None
    started_at: datetime | None = None
    exit_code: int | None = None
    log: BinaryIO | None = None


WorkerKey = tuple[str, str]

_lock = threading.Lock()
_workers: dict[WorkerKey, _Worker] = {}


def _key(organization_id: str, camera_id: str) -> WorkerKey:
    return organization_id, str(camera_id)


def _model_path(settings) -> str:
    """The selected local artifact, or the deployment default when none applies."""
    from app.api.detector_model import selected_model_path

    return selected_model_path() or settings.detection_model_path


def _refresh_locked(key: WorkerKey) -> _Worker | None:
    """Reap a worker whose process has exited and remember its exit code."""
    worker = _workers.get(key)
    if worker is None:
        return None
    if worker.process is not None and worker.process.poll() is not None:
        worker.exit_code = worker.process.returncode
        worker.process = None
        worker.started_at = None
    if worker.process is None and worker.log is not None:
        worker.log.close()
        worker.log = None
    return worker


def _state_locked(key: WorkerKey) -> DetectionState:
    worker = _refresh_locked(key) or _Worker()
    running = worker.process is not None
    return DetectionState(
        camera_id=key[1],
        running=running,
        started_at=worker.started_at if running else None,
        exit_code=None if running else worker.exit_code,
    )


def _stop_locked(key: WorkerKey) -> None:
    worker = _refresh_locked(key)
    if worker is None:
        return
    if worker.process is not None:
        if worker.process.poll() is None:
            worker.process.terminate()
            try:
                worker.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                worker.process.kill()
                worker.process.wait(timeout=5)
        worker.exit_code = worker.process.returncode
        worker.process = None
        worker.started_at = None
    if worker.log is not None:
        worker.log.close()
        worker.log = None


def _stop_all() -> None:
    with _lock:
        for key in list(_workers):
            _stop_locked(key)


def _running_count_locked() -> int:
    return sum(
        1 for key in list(_workers)
        if (_refresh_locked(key) or _Worker()).process is not None
    )


def _required_paths(settings) -> list[tuple[str, str]]:
    pairs = [
        ('DETECTION_MODEL_PATH', _model_path(settings)),
        ('DETECTION_INGEST_TOKEN_FILE', settings.detection_ingest_token_file),
        ('DETECTION_EVIDENCE_DIR', settings.detection_evidence_dir),
    ]
    if settings.detection_source == 'gateway':
        pairs.extend([
            ('DETECTION_GATEWAY_ORIGIN', settings.detection_gateway_origin),
            ('DETECTION_GATEWAY_TOKEN_FILE', settings.detection_gateway_token_file),
        ])
    else:
        pairs.append(('DETECTION_CAMERA_URL_FILE', settings.detection_camera_url_file))
    missing = [name for name, value in pairs if not value]
    if missing:
        raise HTTPException(503, 'Detection control is not configured')
    return pairs


def _log_path(settings, camera: Camera) -> Path | None:
    if not settings.detection_log_file:
        return None
    configured = Path(settings.detection_log_file)
    return configured.with_name(f'{configured.stem}-{camera.id}{configured.suffix}')


def _start_locked(key: WorkerKey, camera: Camera, organization_id: str) -> None:
    settings = get_settings()
    if not settings.detection_enabled:
        raise HTTPException(503, 'Detection control is disabled')
    _required_paths(settings)
    worker = _refresh_locked(key) or _Worker()
    _workers[key] = worker
    if worker.process is not None:
        return
    if settings.detection_source != 'gateway' and any(
            other != key and (_refresh_locked(other) or _Worker()).process is not None
            for other in list(_workers)):
        raise HTTPException(
            409,
            'Direct RTSP detection supports one camera at a time; '
            'use DETECTION_SOURCE=gateway for multiple cameras',
        )
    if _running_count_locked() >= settings.detection_max_workers:
        raise HTTPException(503, 'Detection worker capacity is exhausted')
    python = settings.detection_python or sys.executable
    source_args = (
        ['--gateway-origin', settings.detection_gateway_origin,
         '--gateway-token-file', settings.detection_gateway_token_file,
         '--camera-id', camera.id, '--stream-ref', camera.stream_ref]
        if settings.detection_source == 'gateway' else
        ['--url-file', settings.detection_camera_url_file]
    )
    arguments = [
        python, '-u', '-m', 'rules_worker',
        *source_args,
        '--model', _model_path(settings),
        '--ingest-url', settings.detection_ingest_url or 'http://127.0.0.1:8001',
        '--ingest-token-file', settings.detection_ingest_token_file,
        '--organization', organization_id,
        '--site', camera.site_id,
        '--camera', camera.id,
        '--interval', '1.0',
        '--confidence', '0.35',
        '--required', '3',
        '--evidence-dir', settings.detection_evidence_dir,
        '--settings-file', settings.detector_settings_file,
    ]
    environment = os.environ.copy()
    environment['PYTHONPATH'] = str(ROOT)
    environment['PPE_RTSP_TRANSPORT'] = environment.get('PPE_RTSP_TRANSPORT', 'udp')
    if settings.detection_source == 'gateway':
        environment['PPE_GATEWAY_ORIGIN'] = settings.detection_gateway_origin
        environment['PPE_GATEWAY_TOKEN_FILE'] = settings.detection_gateway_token_file
        environment['PPE_GATEWAY_CAMERA_ID'] = camera.id
        environment['PPE_GATEWAY_STREAM_REF'] = camera.stream_ref
    log_path = _log_path(settings, camera)
    if log_path is not None:
        worker.log = log_path.open('ab')
        output = worker.log
    else:
        output = subprocess.DEVNULL
    try:
        worker.process = subprocess.Popen(
            arguments, cwd=str(ROOT), env=environment,
            stdout=output, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
        )
    except BaseException:
        if worker.log is not None:
            worker.log.close()
            worker.log = None
        raise
    worker.started_at = datetime.now(timezone.utc)
    worker.exit_code = None


def camera_for_org(organization_id: str, camera_id: UUID, db: Session) -> Camera:
    camera = db.scalar(select(Camera).join(Site).where(
        Camera.id == str(camera_id), Site.organization_id == organization_id,
    ))
    if camera is None:
        raise HTTPException(404, 'Camera not found')
    return camera


def operator(
    organization_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    require_org_role(db, user, organization_id, roles=('admin', 'operator'))
    return user


@router.get('', response_model=DetectionState)
def detection_status(
    organization_id: str,
    camera_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    require_org_role(db, user, organization_id)
    camera_for_org(organization_id, camera_id, db)
    with _lock:
        return _state_locked(_key(organization_id, camera_id))


@router.post('/start', response_model=DetectionState)
def start_detection(
    organization_id: str,
    camera_id: UUID,
    _user: Annotated[User, Depends(operator)],
    db: Annotated[Session, Depends(get_db)],
):
    camera = camera_for_org(organization_id, camera_id, db)
    with _lock:
        _start_locked(_key(organization_id, camera_id), camera, organization_id)
        return _state_locked(_key(organization_id, camera_id))


@router.post('/stop', response_model=DetectionState)
def stop_detection(
    organization_id: str,
    camera_id: UUID,
    _user: Annotated[User, Depends(operator)],
    db: Annotated[Session, Depends(get_db)],
):
    camera_for_org(organization_id, camera_id, db)
    with _lock:
        _stop_locked(_key(organization_id, camera_id))
        return _state_locked(_key(organization_id, camera_id))


def restart_organization_workers(organization_id: str, db: Session) -> int:
    """Restart running workers of one organization so they load a new model."""
    with _lock:
        keys = [
            key for key in list(_workers)
            if key[0] == organization_id
            and (_refresh_locked(key) or _Worker()).process is not None
        ]
    restarted = 0
    for key in keys:
        camera = db.get(Camera, key[1])
        if camera is None:
            continue
        try:
            with _lock:
                _stop_locked(key)
                _start_locked(key, camera, organization_id)
        except HTTPException:
            continue
        restarted += 1
    return restarted


@atexit.register
def _shutdown() -> None:
    _stop_all()
