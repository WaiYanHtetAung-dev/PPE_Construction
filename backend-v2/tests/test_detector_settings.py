"""Tests for the dashboard-controlled detection confidence setting."""

import json

from app.config import get_settings


def login(client, email='admin@ppe.example', password='strong-test-password'):
    response = client.post('/api/v1/auth/login', json={'email': email, 'password': password})
    assert response.status_code == 200, response.text
    return {'Authorization': f'Bearer {response.json()["access_token"]}'}


def url(org_id):
    return f'/api/v1/organizations/{org_id}/detector-settings'


def test_detector_settings_requires_authentication(client, admin_account):
    assert client.get(url(admin_account['org_id'])).status_code == 401


def test_detector_settings_defaults_then_persists(client, admin_account, tmp_path, monkeypatch):
    target = tmp_path / 'detector-settings.json'
    monkeypatch.setattr(get_settings(), 'detector_settings_file', str(target))

    headers = login(client)
    initial = client.get(url(admin_account['org_id']), headers=headers)
    assert initial.status_code == 200
    assert initial.json() == {'confidence': 0.35, 'updated_at': None}

    saved = client.put(url(admin_account['org_id']), json={'confidence': 0.2}, headers=headers)
    assert saved.status_code == 200
    assert saved.json()['confidence'] == 0.2
    assert saved.json()['updated_at'] is not None

    on_disk = json.loads(target.read_text(encoding='utf-8'))
    assert on_disk['confidence'] == 0.2

    again = client.get(url(admin_account['org_id']), headers=headers)
    assert again.json()['confidence'] == 0.2


def test_detector_settings_rejects_out_of_range(client, admin_account, tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), 'detector_settings_file',
                        str(tmp_path / 'detector-settings.json'))
    headers = login(client)
    for value in (0.0, 1.0, -1, 'high'):
        response = client.put(url(admin_account['org_id']), json={'confidence': value},
                              headers=headers)
        assert response.status_code == 422
