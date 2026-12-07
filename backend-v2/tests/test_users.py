"""Admin account management: creation, roles and safety guards."""

import pytest
from sqlalchemy import select

from app.db.models import AuditLog, OrganizationMembership, User
from app.db.session import SessionLocal

PASSWORD = 'viewer-password-123'


def bearer(client, email, password):
    response = client.post('/api/v1/auth/login', json={'email': email, 'password': password})
    assert response.status_code == 200, response.text
    return {'Authorization': 'Bearer ' + response.json()['access_token']}


@pytest.fixture
def headers(client, admin_account):
    return bearer(client, admin_account['email'], admin_account['password'])


def create(client, org, headers, email='viewer@example.com', role='viewer', password=PASSWORD):
    return client.post(
        f'/api/v1/organizations/{org}/users',
        headers=headers,
        json={'email': email, 'password': password, 'role': role},
    )


def test_admin_creates_viewer_and_viewer_is_read_only(client, admin_account, headers):
    org = admin_account['org_id']
    response = create(client, org, headers)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body['email'] == 'viewer@example.com'
    assert body['role'] == 'viewer'
    assert body['is_active'] is True

    members = client.get(f'/api/v1/organizations/{org}/users', headers=headers)
    assert members.status_code == 200
    assert {item['email'] for item in members.json()} == {
        admin_account['email'], 'viewer@example.com',
    }

    viewer = bearer(client, 'viewer@example.com', PASSWORD)
    assert client.get(f'/api/v1/organizations/{org}/users', headers=viewer).status_code == 404
    assert create(client, org, viewer, email='other@example.com').status_code == 404


def test_duplicate_email_and_email_normalisation(client, admin_account, headers):
    org = admin_account['org_id']
    assert create(client, org, headers, email='Dup@Example.com').status_code == 201
    conflict = create(client, org, headers, email='dup@example.com')
    assert conflict.status_code == 409

    with SessionLocal() as db:
        stored = db.scalar(select(User).where(User.email == 'dup@example.com'))
        assert stored is not None


def test_short_password_is_rejected(client, admin_account, headers):
    response = create(client, admin_account['org_id'], headers, password='short')
    assert response.status_code == 422


def test_admin_can_change_role_and_audit_is_recorded(client, admin_account, headers):
    org = admin_account['org_id']
    member_id = create(client, org, headers).json()['id']

    updated = client.patch(
        f'/api/v1/organizations/{org}/users/{member_id}',
        headers=headers,
        json={'role': 'operator'},
    )
    assert updated.status_code == 200
    assert updated.json()['role'] == 'operator'

    with SessionLocal() as db:
        actions = db.scalars(select(AuditLog.action).where(AuditLog.target_id == member_id)).all()
        assert 'user.create.viewer' in actions
        assert 'user.update.operator' in actions


def test_admin_cannot_demote_or_disable_self(client, admin_account, headers):
    org = admin_account['org_id']
    admin_id = admin_account['user_id']

    demote = client.patch(
        f'/api/v1/organizations/{org}/users/{admin_id}',
        headers=headers,
        json={'role': 'viewer'},
    )
    assert demote.status_code == 400

    disable = client.patch(
        f'/api/v1/organizations/{org}/users/{admin_id}',
        headers=headers,
        json={'is_active': False},
    )
    assert disable.status_code == 400


def test_disabled_account_loses_access(client, admin_account, headers):
    org = admin_account['org_id']
    member_id = create(client, org, headers, email='disabled@example.com').json()['id']
    viewer = bearer(client, 'disabled@example.com', PASSWORD)

    disabled = client.patch(
        f'/api/v1/organizations/{org}/users/{member_id}',
        headers=headers,
        json={'is_active': False},
    )
    assert disabled.status_code == 200
    assert disabled.json()['is_active'] is False

    assert client.get('/api/v1/auth/me', headers=viewer).status_code == 401
    assert client.post('/api/v1/auth/login', json={
        'email': 'disabled@example.com', 'password': PASSWORD,
    }).status_code == 401


def test_unknown_member_returns_404(client, admin_account, headers):
    response = client.patch(
        f'/api/v1/organizations/{admin_account["org_id"]}/users/does-not-exist',
        headers=headers,
        json={'role': 'viewer'},
    )
    assert response.status_code == 404


def test_membership_role_changes_are_persisted(client, admin_account, headers):
    org = admin_account['org_id']
    member_id = create(client, org, headers, email='persist@example.com').json()['id']
    client.patch(
        f'/api/v1/organizations/{org}/users/{member_id}',
        headers=headers,
        json={'role': 'operator'},
    )
    with SessionLocal() as db:
        membership = db.scalar(select(OrganizationMembership).where(
            OrganizationMembership.organization_id == org,
            OrganizationMembership.user_id == member_id,
        ))
        assert membership is not None
        assert membership.role == 'operator'