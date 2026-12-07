"""Admin-only audit log listing for account and incident changes."""

import pytest

PASSWORD = 'viewer-password-123'


def bearer(client, email, password):
    response = client.post('/api/v1/auth/login', json={'email': email, 'password': password})
    assert response.status_code == 200, response.text
    return {'Authorization': 'Bearer ' + response.json()['access_token']}


@pytest.fixture
def headers(client, admin_account):
    return bearer(client, admin_account['email'], admin_account['password'])


def create(client, org, headers, email='audit-viewer@example.com', role='viewer'):
    response = client.post(
        f'/api/v1/organizations/{org}/users',
        headers=headers,
        json={'email': email, 'password': PASSWORD, 'role': role},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_admin_lists_account_audit_entries(client, admin_account, headers):
    org = admin_account['org_id']
    member = create(client, org, headers)
    updated = client.patch(
        f'/api/v1/organizations/{org}/users/{member["id"]}',
        headers=headers,
        json={'role': 'operator'},
    )
    assert updated.status_code == 200

    response = client.get(f'/api/v1/organizations/{org}/audit-logs', headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    actions = [item['action'] for item in body['items']]
    assert 'user.create.viewer' in actions
    assert 'user.update.operator' in actions
    assert body['total'] >= 2
    assert body['limit'] == 50 and body['offset'] == 0
    assert all(item['actor_email'] == admin_account['email'] for item in body['items'])
    assert all(item['target_id'] == member['id'] for item in body['items'])


def test_audit_log_pagination(client, admin_account, headers):
    org = admin_account['org_id']
    create(client, org, headers, email='audit-one@example.com')
    create(client, org, headers, email='audit-two@example.com')

    first = client.get(
        f'/api/v1/organizations/{org}/audit-logs?limit=1&offset=0', headers=headers,
    )
    second = client.get(
        f'/api/v1/organizations/{org}/audit-logs?limit=1&offset=1', headers=headers,
    )
    assert first.status_code == second.status_code == 200
    assert first.json()['total'] == second.json()['total'] == 2
    assert len(first.json()['items']) == len(second.json()['items']) == 1
    assert first.json()['items'][0]['id'] != second.json()['items'][0]['id']


def test_non_admin_cannot_read_audit_logs(client, admin_account, headers):
    org = admin_account['org_id']
    create(client, org, headers, email='audit-viewer@example.com')
    viewer = bearer(client, 'audit-viewer@example.com', PASSWORD)
    assert client.get(
        f'/api/v1/organizations/{org}/audit-logs', headers=viewer,
    ).status_code == 404
    assert client.get(
        '/api/v1/organizations/does-not-exist/audit-logs', headers=headers,
    ).status_code == 404
