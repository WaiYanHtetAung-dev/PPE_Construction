from base64 import b64decode
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from hashlib import sha256
from secrets import token_urlsafe
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.dependencies import now_utc
from app.db.models import AuditLog, Camera, EvidenceAsset, Incident, Organization, OrganizationMembership, Site
from app.db.session import SessionLocal
from tests.synthetic_evidence import MAX_BYTES, create_evidence_lab


# Generated from an 8x8 solid-color RGB image with no camera input.
JPEG = b64decode(
    '/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRof'
    'Hh0aHBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwh'
    'MjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjL/wAAR'
    'CAAIAAgDASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAX/xAAUEAEAAAAAAAAAAAAA'
    'AAAAAAAA/8QAFAEBAAAAAAAAAAAAAAAAAAAABv/EABQRAQAAAAAAAAAAAAAAAAAAAAD/2gAM'
    'AwEAAhEDEQA/AIwBqFv/2Q=='
)


def add_incident(db, org_id):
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


@pytest.fixture
def lab(tmp_path, client, admin_account):
    with SessionLocal.begin() as db:
        south = Organization(name='Evidence lab South')
        db.add(south)
        db.flush()
        db.add(OrganizationMembership(organization_id=south.id, user_id=admin_account['user_id'], role='admin'))
        north_incident = add_incident(db, admin_account['org_id'])
        south_incident = add_incident(db, south.id)
        scope = (north_incident.organization_id, north_incident.site_id, north_incident.camera_id)
        foreign_incident = (south_incident.organization_id, south_incident.id)
        incident_id = north_incident.id

    auth = client.post('/api/v1/auth/login', json={
        'email': admin_account['email'], 'password': admin_account['password'],
    })
    assert auth.status_code == 200
    root = tmp_path / 'objects'
    writer_token = token_urlsafe(32)
    app = create_evidence_lab(root, writer_token=writer_token, scope=scope,
                              fixture_digest=sha256(JPEG).hexdigest())
    with TestClient(app) as evidence:
        yield {
            'client': evidence, 'root': root, 'app': app, 'org': scope[0],
            'incident': incident_id, 'foreign': foreign_incident, 'actor': admin_account['user_id'],
            'reader': {'Authorization': f'Bearer {auth.json()["access_token"]}'},
            'writer': {'Authorization': f'Bearer {writer_token}', 'Content-Type': 'image/jpeg'},
        }


def upload(lab, *, payload=JPEG, incident_id=None, headers=None):
    return lab['client'].put(f'/lab/evidence/{incident_id or lab["incident"]}', content=payload,
                             headers=lab['writer'] if headers is None else headers)


def download_url(lab, asset_id, *, org_id=None, incident_id=None):
    return (f'/api/v1/organizations/{org_id or lab["org"]}/incidents/'
            f'{incident_id or lab["incident"]}/evidence/{asset_id}')


def test_upload_replay_and_authorized_download(lab, client):
    created = upload(lab)
    replayed = upload(lab)
    assert created.status_code == 201 and replayed.status_code == 200
    assert created.json() == replayed.json()
    assert set(created.json()) == {'id'}
    asset_id = created.json()['id']
    url = download_url(lab, asset_id)
    assert client.get(url, headers=lab['reader']).status_code == 404
    response = lab['client'].get(url, headers=lab['reader'])
    assert response.status_code == 200 and response.content == JPEG
    assert response.headers['content-type'] == 'image/jpeg'
    assert response.headers['cache-control'] == 'no-store'
    assert response.headers['x-content-type-options'] == 'nosniff'
    with SessionLocal() as db:
        asset = db.get(EvidenceAsset, asset_id)
        assert asset.incident_id == lab['incident']
        assert db.scalar(select(func.count()).select_from(EvidenceAsset)) == 1
        audit = db.scalar(select(AuditLog).where(AuditLog.action == 'evidence.downloaded'))
        assert (audit.organization_id, audit.actor_user_id, audit.target_id) == (
            lab['org'], lab['actor'], asset_id,
        )
        assert list(lab['root'].iterdir()) == [lab['root'] / asset.object_key]


def test_rejects_invalid_uploads_and_wrong_writer_scope(lab):
    assert upload(lab, headers=lab['reader'] | {'Content-Type': 'image/jpeg'}).status_code == 401
    assert upload(lab, incident_id=lab['foreign'][1]).status_code == 404
    assert upload(lab, payload=b'not a jpeg').status_code == 422
    assert upload(lab, headers=lab['writer'] | {'Content-Type': 'text/plain'}).status_code == 415
    assert upload(lab, payload=b'x' * (MAX_BYTES + 1)).status_code == 413
    assert upload(lab, incident_id='invalid').status_code == 422
    assert not list(lab['root'].iterdir())
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(EvidenceAsset)) == 0


def test_download_rechecks_tenant_role_and_session(lab, client):
    asset_id = upload(lab).json()['id']
    url = download_url(lab, asset_id)
    south, south_incident = lab['foreign']
    assert lab['client'].get(url).status_code == 401
    missing = lab['client'].get(download_url(lab, uuid4()), headers=lab['reader'])
    assert missing.status_code == 404
    for path in [download_url(lab, asset_id, org_id=south),
                 download_url(lab, asset_id, org_id=south, incident_id=south_incident)]:
        other = lab['client'].get(path, headers=lab['reader'])
        assert (other.status_code, other.json()) == (404, missing.json())
    with SessionLocal.begin() as db:
        membership = db.scalar(select(OrganizationMembership).where(
            OrganizationMembership.user_id == lab['actor'],
            OrganizationMembership.organization_id == lab['org'],
        ))
        membership.role = 'viewer'
    assert lab['client'].get(url, headers=lab['reader']).status_code == 404
    assert client.post('/api/v1/auth/logout', headers=lab['reader']).status_code == 204
    assert lab['client'].get(url, headers=lab['reader']).status_code == 401


def test_missing_corrupt_and_expired_objects_are_not_served(lab):
    asset_id = upload(lab).json()['id']
    url = download_url(lab, asset_id)
    path = next(lab['root'].iterdir())
    path.write_bytes(b'tampered')
    assert lab['client'].get(url, headers=lab['reader']).status_code == 503
    assert upload(lab).status_code == 503
    path.unlink()
    assert lab['client'].get(url, headers=lab['reader']).status_code == 503
    path.write_bytes(JPEG)
    with SessionLocal.begin() as db:
        db.get(EvidenceAsset, asset_id).created_at = now_utc() - timedelta(minutes=6)
    assert lab['client'].get(url, headers=lab['reader']).status_code == 404
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(AuditLog)
                         .where(AuditLog.action == 'evidence.downloaded')) == 0


def test_parallel_uploads_share_one_object_and_metadata_row(lab):
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: upload(lab), range(2)))
    assert sorted(response.status_code for response in responses) == [200, 201]
    assert responses[0].json() == responses[1].json()
    assert len(list(lab['root'].iterdir())) == 1
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(EvidenceAsset)) == 1


def test_database_failure_rolls_back_object_write(lab, monkeypatch):
    def failed_commit(_db):
        raise RuntimeError('Injected commit failure')

    with monkeypatch.context() as patch:
        patch.setattr(Session, 'commit', failed_commit)
        with TestClient(lab['app'], raise_server_exceptions=False) as failing:
            response = failing.put(f'/lab/evidence/{lab["incident"]}', content=JPEG, headers=lab['writer'])
    assert response.status_code == 500
    assert not list(lab['root'].iterdir())
    assert upload(lab).status_code == 201
