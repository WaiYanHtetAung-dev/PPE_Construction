from tests.test_api import login


def test_admin_creates_account_and_lists_members(client, admin_account):
    headers = login(client)
    org_id = admin_account['org_id']
    response = client.post(f'/api/v1/organizations/{org_id}/users', headers=headers, json={
        'email': 'Operator@PPE.example',
        'password': 'operator-test-password',
        'role': 'operator',
    })
    assert response.status_code == 201, response.text
    created = response.json()
    assert created['email'] == 'operator@ppe.example'
    assert created['role'] == 'operator'
    assert created['is_active'] is True

    members = client.get(f'/api/v1/organizations/{org_id}/users', headers=headers)
    assert members.status_code == 200
    assert [member['email'] for member in members.json()] == [
        'admin@ppe.example', 'operator@ppe.example',
    ]

    operator_headers = login(client, 'operator@ppe.example', 'operator-test-password')
    assert client.get('/api/v1/auth/me', headers=operator_headers).status_code == 200
    assert client.get(
        f'/api/v1/organizations/{org_id}/users', headers=operator_headers,
    ).status_code == 404


def test_duplicate_email_is_rejected(client, admin_account):
    headers = login(client)
    response = client.post(
        f'/api/v1/organizations/{admin_account["org_id"]}/users', headers=headers, json={
            'email': 'admin@ppe.example',
            'password': 'another-test-password',
            'role': 'viewer',
        },
    )
    assert response.status_code == 409
    assert response.json()['detail'] == 'Email is already registered'


def test_admin_updates_role_and_disables_account(client, admin_account):
    headers = login(client)
    org_id = admin_account['org_id']
    created = client.post(f'/api/v1/organizations/{org_id}/users', headers=headers, json={
        'email': 'viewer@ppe.example', 'password': 'viewer-test-password', 'role': 'viewer',
    }).json()
    path = f'/api/v1/organizations/{org_id}/users/{created["id"]}'

    promoted = client.patch(path, headers=headers, json={'role': 'operator'})
    assert promoted.status_code == 200 and promoted.json()['role'] == 'operator'
    member_headers = login(client, 'viewer@ppe.example', 'viewer-test-password')
    assert client.post(
        f'/api/v1/organizations/{org_id}/sites', headers=member_headers, json={'name': 'Nope'},
    ).status_code == 404

    disabled = client.patch(path, headers=headers, json={'is_active': False})
    assert disabled.status_code == 200 and disabled.json()['is_active'] is False
    assert client.post('/api/v1/auth/login', json={
        'email': 'viewer@ppe.example', 'password': 'viewer-test-password',
    }).status_code == 401
    assert client.get('/api/v1/auth/me', headers=member_headers).status_code == 401


def test_admin_cannot_lock_themselves_out(client, admin_account):
    headers = login(client)
    org_id = admin_account['org_id']
    path = f'/api/v1/organizations/{org_id}/users/{admin_account["user_id"]}'
    assert client.patch(path, headers=headers, json={'role': 'viewer'}).status_code == 400
    assert client.patch(path, headers=headers, json={'is_active': False}).status_code == 400


def test_second_admin_can_be_managed(client, admin_account):
    headers = login(client)
    org_id = admin_account['org_id']
    created = client.post(f'/api/v1/organizations/{org_id}/users', headers=headers, json={
        'email': 'second-admin@ppe.example',
        'password': 'second-admin-password',
        'role': 'admin',
    })
    assert created.status_code == 201
    path = f'/api/v1/organizations/{org_id}/users/{created.json()["id"]}'
    demoted = client.patch(path, headers=headers, json={'role': 'viewer'})
    assert demoted.status_code == 200 and demoted.json()['role'] == 'viewer'
    disabled = client.patch(path, headers=headers, json={'is_active': False})
    assert disabled.status_code == 200 and disabled.json()['is_active'] is False
