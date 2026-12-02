"""Opt-in evidence acceptance with an emulated S3 bucket and disposable PostgreSQL."""

import os
from base64 import b64encode
from contextlib import closing, contextmanager
from hashlib import sha256
from secrets import token_urlsafe
from uuid import uuid4

import boto3
import pytest
from argon2 import PasswordHasher
from botocore.client import BaseClient
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from fastapi.testclient import TestClient
from moto import mock_aws
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.api.auth import router as auth_router
from app.db.models import AuditLog, EvidenceAsset, Organization, OrganizationMembership, User
from app.db.session import SessionLocal, get_db
from scripts.ci_checks import disposable_postgres_url
from tests.synthetic_evidence import JPEG, EvidenceStoreError, add_incident, create_evidence_lab


class S3EvidenceObjects:
    def __init__(self, client: BaseClient, bucket: str):
        self.client = client
        self.bucket = bucket

    def put(self, key: str, data: bytes) -> None:
        checksum = b64encode(sha256(data).digest()).decode('ascii')
        try:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType='image/jpeg',
                                   IfNoneMatch='*', ChecksumSHA256=checksum)
        except (BotoCoreError, ClientError, OSError):
            raise EvidenceStoreError from None

    def read(self, key: str, limit: int) -> bytes:
        try:
            with closing(self.client.get_object(Bucket=self.bucket, Key=key)['Body']) as stream:
                return stream.read(limit)
        except (BotoCoreError, ClientError, OSError):
            raise EvidenceStoreError from None

    def remove(self, key: str) -> None:
        try:
            self.client.delete_object(Bucket=self.bucket, Key=key)
        except (BotoCoreError, ClientError, OSError):
            raise EvidenceStoreError from None


@contextmanager
def evidence_sessions():
    url = os.environ.get('PPE_DISPOSABLE_POSTGRES_URL')
    if not url:
        yield SessionLocal
        return

    engine = create_engine(disposable_postgres_url(url), hide_parameters=True,
                           connect_args={'connect_timeout': 3, 'options': '-c statement_timeout=5000'})
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                yield sessionmaker(bind=connection, join_transaction_mode='create_savepoint')
            finally:
                transaction.rollback()
    finally:
        engine.dispose()


def test_s3_evidence_round_trip(monkeypatch):
    # The mock scope and explicit fixture credentials keep the test off real AWS.
    endpoint = 'https://evidence-fixture.invalid'
    monkeypatch.setenv('MOTO_S3_CUSTOM_ENDPOINTS', endpoint)
    monkeypatch.setenv('S3_IGNORE_SUBDOMAIN_BUCKETNAME', 'true')
    with mock_aws(config={'core': {'service_whitelist': ['s3']}}), evidence_sessions() as sessions:
        with closing(boto3.client(
            's3', region_name='us-east-1', aws_access_key_id='fixture-access',
            aws_secret_access_key='fixture-secret', endpoint_url=endpoint,
            config=Config(s3={'addressing_style': 'path'}, connect_timeout=2, read_timeout=2,
                          retries={'total_max_attempts': 1}),
        )) as s3:
            run_evidence_round_trip(s3, sessions, monkeypatch)


def run_evidence_round_trip(s3, sessions, monkeypatch):
    bucket = 'ppe-synthetic-evidence-fixture'
    s3.create_bucket(Bucket=bucket)
    objects = S3EvidenceObjects(s3, bucket)
    email, password, writer = f'{uuid4().hex}@ppe.example.com', token_urlsafe(32), token_urlsafe(32)
    with sessions.begin() as db:
        suffix = uuid4().hex
        north = Organization(name=f'Evidence North {suffix}')
        south = Organization(name=f'Evidence South {suffix}')
        admin = User(email=email, password_hash=PasswordHasher().hash(password))
        db.add_all([north, south, admin])
        db.flush()
        db.add_all([OrganizationMembership(user_id=admin.id, organization_id=org.id, role='admin')
                    for org in (north, south)])
        incident = add_incident(db, north.id)
        south_incident = add_incident(db, south.id)
        scope = (north.id, incident.site_id, incident.camera_id)
        incident_id, south_id, south_incident_id, actor = incident.id, south.id, south_incident.id, admin.id

    def db_dependency():
        with sessions() as db:
            yield db

    app = create_evidence_lab(objects, writer_token=writer, scope=scope, fixture_digest=sha256(JPEG).hexdigest())
    app.include_router(auth_router, prefix='/api/v1')
    app.dependency_overrides[get_db] = db_dependency

    with TestClient(app, raise_server_exceptions=False) as client:
        login = client.post('/api/v1/auth/login', json={'email': email, 'password': password})
        assert login.status_code == 200
        reader = {'Authorization': f'Bearer {login.json()["access_token"]}'}
        writer_headers = {'Authorization': f'Bearer {writer}', 'Content-Type': 'image/jpeg'}
        upload = f'/lab/evidence/{incident_id}'
        assert client.put(f'/lab/evidence/{south_incident_id}', content=JPEG, headers=writer_headers).status_code == 404

        def reject_commit(_db):
            raise RuntimeError('Injected evidence metadata commit failure')

        with monkeypatch.context() as failure:
            failure.setattr(Session, 'commit', reject_commit)
            assert client.put(upload, content=JPEG, headers=writer_headers).status_code == 500
        assert s3.list_objects_v2(Bucket=bucket)['KeyCount'] == 0

        first = client.put(upload, content=JPEG, headers=writer_headers)
        replay = client.put(upload, content=JPEG, headers=writer_headers)
        assert (first.status_code, replay.status_code) == (201, 200)
        assert first.json() == replay.json() and set(first.json()) == {'id'}
        asset_id = first.json()['id']

        with sessions() as db:
            asset = db.get(EvidenceAsset, asset_id)
            assert asset.incident_id == incident_id and asset.media_type == 'image/jpeg'
            assert db.scalar(select(func.count()).select_from(EvidenceAsset).where(
                EvidenceAsset.incident_id == incident_id,
            )) == 1
            key = asset.object_key
        assert [item['Key'] for item in s3.list_objects_v2(Bucket=bucket)['Contents']] == [key]
        assert objects.read(key, 1) == JPEG[:1]
        with pytest.raises(EvidenceStoreError):
            objects.put(key, b'overwrite')

        north_url = f'/api/v1/organizations/{scope[0]}/incidents/{incident_id}/evidence/{asset_id}'
        south_url = f'/api/v1/organizations/{south_id}/incidents/{south_incident_id}/evidence/{asset_id}'
        assert client.get(north_url).status_code == 401
        assert client.get(south_url, headers=reader).status_code == 404
        retrieved = client.get(north_url, headers=reader)
        assert retrieved.status_code == 200 and retrieved.content == JPEG
        assert retrieved.headers['cache-control'] == 'no-store'

        # Bypass the adapter only to simulate out-of-band corruption in the emulator.
        s3.put_object(Bucket=bucket, Key=key, Body=b'corrupted')
        assert client.get(north_url, headers=reader).status_code == 503
        objects.remove(key)
        assert s3.list_objects_v2(Bucket=bucket)['KeyCount'] == 0
        assert client.get(north_url, headers=reader).status_code == 503

    with sessions() as db:
        audit = db.scalar(select(AuditLog).where(AuditLog.action == 'evidence.downloaded',
                                                AuditLog.target_id == asset_id))
        assert (audit.organization_id, audit.actor_user_id) == (scope[0], actor)
