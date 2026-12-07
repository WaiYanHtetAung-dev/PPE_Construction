"""Failed sign-in throttling."""

from types import SimpleNamespace

import pytest

import app.api.auth as auth

SETTINGS = SimpleNamespace(
    session_ttl_hours=12,
    login_max_failures=3,
    login_failure_window_seconds=300,
)


@pytest.fixture(autouse=True)
def clear_limits(monkeypatch):
    auth.reset_login_limits()
    monkeypatch.setattr(auth, 'get_settings', lambda: SETTINGS)
    yield
    auth.reset_login_limits()


def test_lockout_after_repeated_failures_expires(client, admin_account, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(auth, '_clock', lambda: now[0])
    bad = {'email': admin_account['email'], 'password': 'not-the-password'}

    for _ in range(3):
        assert client.post('/api/v1/auth/login', json=bad).status_code == 401

    blocked = client.post('/api/v1/auth/login', json={
        'email': admin_account['email'], 'password': admin_account['password'],
    })
    assert blocked.status_code == 429
    assert blocked.json()['detail'] == 'Too many failed sign-in attempts. Try again later.'
    assert int(blocked.headers['Retry-After']) > 0

    now[0] += 301
    recovered = client.post('/api/v1/auth/login', json={
        'email': admin_account['email'], 'password': admin_account['password'],
    })
    assert recovered.status_code == 200
    assert recovered.json()['access_token']


def test_success_clears_failure_counter(client, admin_account, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(auth, '_clock', lambda: now[0])
    bad = {'email': admin_account['email'], 'password': 'not-the-password'}

    assert client.post('/api/v1/auth/login', json=bad).status_code == 401
    assert client.post('/api/v1/auth/login', json={
        'email': admin_account['email'], 'password': admin_account['password'],
    }).status_code == 200
    assert client.post('/api/v1/auth/login', json=bad).status_code == 401
    assert client.post('/api/v1/auth/login', json=bad).status_code == 401
    assert client.post('/api/v1/auth/login', json={
        'email': admin_account['email'], 'password': admin_account['password'],
    }).status_code == 200


def test_lockout_is_scoped_to_email(client, admin_account, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(auth, '_clock', lambda: now[0])
    bad = {'email': admin_account['email'], 'password': 'not-the-password'}
    for _ in range(3):
        client.post('/api/v1/auth/login', json=bad)

    unknown = client.post('/api/v1/auth/login', json={
        'email': 'nobody@example.com', 'password': 'not-the-password',
    })
    assert unknown.status_code == 401
