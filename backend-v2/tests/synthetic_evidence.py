"""In-process ADR-007 experiment. These routes are only mounted by the test suite."""

from base64 import b64decode
from datetime import timedelta
from hashlib import sha256
from hmac import compare_digest
from pathlib import Path
from threading import Lock
from typing import Annotated, Protocol
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import Bearer, aware, get_current_user, now_utc, require_org_role
from app.db.models import AuditLog, Camera, EvidenceAsset, Incident, Site, User
from app.db.session import get_db

MAX_BYTES = 1024 * 1024
TEST_READ_WINDOW = timedelta(minutes=5)

# Generated from an 8x8 solid-color RGB image with no camera input.
JPEG = b64decode(
    '/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRof'
    'Hh0aHBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwh'
    'MjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjL/wAAR'
    'CAAIAAgDASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAX/xAAUEAEAAAAAAAAAAAAA'
    'AAAAAAAA/8QAFAEBAAAAAAAAAAAAAAAAAAAABv/EABQRAQAAAAAAAAAAAAAAAAAAAAD/2gAM'
    'AwEAAhEDEQA/AIwBqFv/2Q=='
)


class EvidenceStoreError(RuntimeError):
    """A private fixture object could not be stored, read or removed."""


class EvidenceObjects(Protocol):
    def put(self, key: str, data: bytes) -> None: ...
    def read(self, key: str, limit: int) -> bytes: ...
    def remove(self, key: str) -> None: ...


class DirectoryEvidenceObjects:
    def __init__(self, root: Path):
        root.mkdir(mode=0o700)
        self.root = root

    def put(self, key: str, data: bytes) -> None:
        path = self.root / key
        created = False
        try:
            with path.open('xb') as stream:
                created = True
                stream.write(data)
        except OSError:
            if created:
                self.remove(key)
            raise EvidenceStoreError from None

    def read(self, key: str, limit: int) -> bytes:
        try:
            with (self.root / key).open('rb') as stream:
                return stream.read(limit)
        except OSError:
            raise EvidenceStoreError from None

    def remove(self, key: str) -> None:
        try:
            (self.root / key).unlink(missing_ok=True)
        except OSError:
            raise EvidenceStoreError from None


def add_incident(db: Session, org_id: str) -> Incident:
    site = Site(name='Evidence lab site', organization_id=org_id)
    db.add(site)
    db.flush()
    camera = Camera(name='Evidence lab camera', site_id=site.id, stream_ref='stream:lab/evidence')
    db.add(camera)
    db.flush()
    incident = Incident(organization_id=org_id, site_id=site.id, camera_id=camera.id,
                        violation_type='synthetic_evidence', detected_at=now_utc())
    db.add(incident)
    db.flush()
    return incident


def _incident_query(organization_id: str, incident_id: str):
    return (
        select(Incident)
        .join(Site, Site.id == Incident.site_id)
        .join(Camera, (Camera.id == Incident.camera_id) & (Camera.site_id == Site.id))
        .where(Incident.id == incident_id, Incident.organization_id == organization_id,
               Site.organization_id == organization_id)
    )


def _read_object(objects: EvidenceObjects, key: str) -> bytes:
    try:
        return objects.read(key, MAX_BYTES + 1)
    except EvidenceStoreError:
        raise HTTPException(503, 'Evidence storage unavailable') from None


def create_evidence_lab(
    objects: EvidenceObjects, *, writer_token: str, scope: tuple[str, str, str], fixture_digest: str,
) -> FastAPI:
    """Restrict the disposable lab to one permitted JPEG and camera scope."""
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    write_lock = Lock()
    organization, site, camera = scope

    @app.put('/lab/evidence/{incident_id}', status_code=201)
    async def upload(
        incident_id: UUID, request: Request, response: Response,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(Bearer)],
        db: Annotated[Session, Depends(get_db)],
    ):
        if credentials is None or not compare_digest(credentials.credentials.encode(), writer_token.encode()):
            raise HTTPException(401, 'Authentication required')
        if request.headers.get('content-type') != 'image/jpeg':
            raise HTTPException(415, 'Expected image/jpeg')
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > MAX_BYTES:
                raise HTTPException(413, 'Evidence exceeds the lab size limit')
            data.extend(chunk)
        if not compare_digest(sha256(data).hexdigest(), fixture_digest):
            raise HTTPException(422, 'Expected the generated lab JPEG')

        asset_id = uuid5(NAMESPACE_URL, f'ppe-synthetic-evidence:{incident_id}')
        object_key = f'{asset_id.hex}-{fixture_digest}.jpg'
        with write_lock:
            incident = db.scalar(_incident_query(organization, str(incident_id)).where(
                Incident.site_id == site, Incident.camera_id == camera,
            ))
            if incident is None:
                raise HTTPException(404, 'Incident not found')
            existing = db.get(EvidenceAsset, str(asset_id))
            if existing is not None:
                if existing.incident_id != incident.id or existing.object_key != object_key:
                    raise HTTPException(409, 'Evidence conflict')
                if not compare_digest(sha256(_read_object(objects, object_key)).hexdigest(), fixture_digest):
                    raise HTTPException(503, 'Evidence integrity check failed')
                response.status_code = 200
                return {'id': str(asset_id)}

            try:
                objects.put(object_key, bytes(data))
            except EvidenceStoreError:
                raise HTTPException(503, 'Evidence storage unavailable') from None
            try:
                db.add(EvidenceAsset(id=str(asset_id), incident_id=incident.id,
                                     object_key=object_key, media_type='image/jpeg'))
                db.commit()
            except Exception:
                db.rollback()
                try:
                    objects.remove(object_key)
                except EvidenceStoreError:
                    raise HTTPException(503, 'Evidence cleanup unavailable') from None
                raise
        return {'id': str(asset_id)}

    @app.get('/api/v1/organizations/{organization_id}/incidents/{incident_id}/evidence/{asset_id}')
    def download(
        organization_id: UUID, incident_id: UUID, asset_id: UUID,
        user: Annotated[User, Depends(get_current_user)],
        db: Annotated[Session, Depends(get_db)],
    ) -> Response:
        denied = HTTPException(404, 'Evidence not found')
        org_id = str(organization_id)
        try:
            require_org_role(db, user, org_id, admin=True)
        except HTTPException as error:
            if error.status_code != 404:
                raise
            raise denied from None
        incident = db.scalar(_incident_query(org_id, str(incident_id)))
        if incident is None:
            raise denied
        asset = db.get(EvidenceAsset, str(asset_id))
        if asset is None or asset.incident_id != incident.id:
            raise denied
        if aware(asset.created_at) + TEST_READ_WINDOW <= now_utc():
            raise denied
        object_key = f'{asset_id.hex}-{fixture_digest}.jpg'
        if asset.object_key != object_key or asset.media_type != 'image/jpeg':
            raise HTTPException(503, 'Evidence integrity check failed')
        data = _read_object(objects, object_key)
        if not compare_digest(sha256(data).hexdigest(), fixture_digest):
            raise HTTPException(503, 'Evidence integrity check failed')
        db.add(AuditLog(organization_id=org_id, actor_user_id=user.id, action='evidence.downloaded',
                        target_type='evidence', target_id=str(asset_id)))
        db.commit()
        return Response(data, media_type='image/jpeg', headers={
            'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
        })

    return app
