"""Check application behavior before and after the disposable CI restore."""

import argparse
import hashlib
import os
from datetime import datetime, timedelta, timezone

from sqlalchemy.engine import make_url

ORG = 'c3c81421-fa74-4b88-ae74-6dec0abbd101'
OTHER_ORG = 'c3c81421-fa74-4b88-ae74-6dec0abbd102'
SITE = 'c3c81421-fa74-4b88-ae74-6dec0abbd103'
CAMERA = 'c3c81421-fa74-4b88-ae74-6dec0abbd104'
OPERATOR = 'c3c81421-fa74-4b88-ae74-6dec0abbd105'
PENDING = 'c3c81421-fa74-4b88-ae74-6dec0abbd106'
DELIVERED = 'c3c81421-fa74-4b88-ae74-6dec0abbd107'
ACTIVE_TOKEN = 'disposable-restore-active-session'
REVOKED_TOKEN = 'disposable-restore-revoked-session'
INGEST_TOKEN = 'disposable-restore-ingestion-test-token'
DETECTED_AT = datetime(2026, 1, 1, tzinfo=timezone.utc)
RETRY_AT = DETECTED_AT + timedelta(days=36500)
PREFIX = f'/api/v1/organizations/{ORG}'
INGEST_PATH = '/internal/v1/incidents'


def check_database(phase):
    database = 'ppe_ci' if phase == 'seed' else 'ppe_restore_ci'
    url = make_url(os.environ.get('DATABASE_URL') or 'sqlite://')
    if (os.environ.get('APP_ENV') != 'ci' or os.environ.get('GITHUB_ACTIONS') != 'true'
            or (url.drivername, url.username, url.host, url.port, url.database) !=
            ('postgresql+psycopg', 'ppe_ci', '127.0.0.1', 5432, database) or url.query):
        raise SystemExit('Restore acceptance requires the matching disposable GitHub Actions database')


def event_body(event_id):
    return {'event_id': event_id, 'organization_id': ORG, 'site_id': SITE,
            'camera_id': CAMERA, 'detected_at': DETECTED_AT.isoformat(),
            'violation_type': 'synthetic_restore'}


def bearer(token):
    return {'Authorization': f'Bearer {token}'}


def seed():
    from fastapi.testclient import TestClient

    from app.db.models import Camera, IncidentOutbox, Organization, OrganizationMembership, SessionToken, Site, User, utcnow
    from app.db.session import SessionLocal
    from app.incident_ingestion import create_ingestion
    from app.main import app

    now = utcnow()
    with SessionLocal.begin() as db:
        db.add_all([Organization(id=ORG, name='Restore North'), Organization(id=OTHER_ORG, name='Restore South'),
                    User(id=OPERATOR, email='restore-operator@example.com', password_hash='unused-fixture')])
        db.flush()
        db.add_all([Site(id=SITE, organization_id=ORG, name='Restore site'),
                    OrganizationMembership(organization_id=ORG, user_id=OPERATOR, role='admin')])
        db.flush()
        db.add(Camera(id=CAMERA, site_id=SITE, name='Restore camera', stream_ref='stream:restore/security-fixture'))
        for token, revoked_at in ((ACTIVE_TOKEN, None), (REVOKED_TOKEN, now)):
            db.add(SessionToken(token_hash=hashlib.sha256(token.encode()).hexdigest(), user_id=OPERATOR,
                                expires_at=now + timedelta(hours=1), revoked_at=revoked_at))

    with TestClient(create_ingestion(INGEST_TOKEN)) as client:
        for event_id in (PENDING, DELIVERED):
            response = client.post(INGEST_PATH, json=event_body(event_id), headers=bearer(INGEST_TOKEN))
            assert response.status_code == 201

    with SessionLocal.begin() as db:
        pending = db.get(IncidentOutbox, PENDING)
        pending.attempts, pending.retry_at = 2, RETRY_AT
        pending_id = pending.incident_id
        delivered = db.get(IncidentOutbox, DELIVERED)
        delivered.attempts, delivered.published_at = 1, now

    with TestClient(app) as client:
        changed = client.patch(f'{PREFIX}/incidents/{pending_id}/status',
                               json={'status': 'acknowledged'}, headers=bearer(ACTIVE_TOKEN))
        assert changed.status_code == 200


def verify():
    from fastapi.testclient import TestClient
    from sqlalchemy import select

    from app.db.models import AuditLog, IncidentOutbox, utcnow
    from app.db.session import SessionLocal
    from app.incident_ingestion import create_ingestion
    from app.main import app
    from app.scripts.incident_outbox import DeliveryResult, deliver_one
    from app.scripts.outbox_status import inspect_pending

    with TestClient(app) as client:
        assert client.get('/health/ready').status_code == 200
        assert client.get(f'{PREFIX}/incidents', headers=bearer(REVOKED_TOKEN)).status_code == 401
        headers = bearer(ACTIVE_TOKEN)
        assert client.get(f'/api/v1/organizations/{OTHER_ORG}/incidents', headers=headers).status_code == 404
        restored = client.get(f'{PREFIX}/incidents', headers=headers)
        assert restored.status_code == 200 and restored.json()['total'] == 2
        states = {row['id']: row['status'] for row in restored.json()['items']}

    with TestClient(create_ingestion(INGEST_TOKEN)) as client:
        for event_id in (PENDING, DELIVERED):
            repeat = client.post(INGEST_PATH, json=event_body(event_id), headers=bearer(INGEST_TOKEN))
            assert repeat.status_code == 200
            event_body_mismatch = event_body(event_id) | {'violation_type': 'synthetic_conflict'}
            assert client.post(INGEST_PATH, json=event_body_mismatch, headers=bearer(INGEST_TOKEN)).status_code == 409
            with SessionLocal() as db:
                assert db.get(IncidentOutbox, event_id).incident_id == repeat.json()['incident_id']

    with SessionLocal() as db:
        pending, delivered = db.get(IncidentOutbox, PENDING), db.get(IncidentOutbox, DELIVERED)
        status = inspect_pending(db, utcnow())
        assert (status.pending, status.due, status.retrying) == (1, 0, 1)
        assert (pending.attempts, pending.retry_at, pending.published_at) == (2, RETRY_AT, None)
        assert delivered.attempts == 1 and delivered.retry_at is None and delivered.published_at is not None
        assert states == {pending.incident_id: 'acknowledged', delivered.incident_id: 'open'}
        audit = db.scalars(select(AuditLog).where(AuditLog.target_id == pending.incident_id)).one()
        assert (audit.organization_id, audit.actor_user_id, audit.action) == (ORG, OPERATOR, 'incident.acknowledged')

    def unexpected_publish(_event):
        raise AssertionError('Restored delivered event or future retry was selected for publication')

    with SessionLocal() as db:
        assert deliver_one(db, unexpected_publish) is DeliveryResult.EMPTY
    print('PPE_POSTGRES_RESTORE_APP: revoked session, tenant scope, audit and outbox replay verified')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=('seed', 'verify'))
    phase = parser.parse_args().phase
    check_database(phase)
    {'seed': seed, 'verify': verify}[phase]()
