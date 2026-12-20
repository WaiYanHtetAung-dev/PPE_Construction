"""Tests for the admin detector-model selection."""

import json

from app.config import get_settings
from app.db.models import ModelVersion
from app.db.session import SessionLocal
from tests.model_fixtures import seed_verified_model


def login(client, email='admin@ppe.example', password='strong-test-password'):
    response = client.post('/api/v1/auth/login', json={'email': email, 'password': password})
    assert response.status_code == 200, response.text
    return {'Authorization': f'Bearer {response.json()["access_token"]}'}


def url(org_id):
    return f'/api/v1/organizations/{org_id}/detector-model'


def seed_model(artifact_ref='local/model.onnx', class_map=None, verified=True):
    with SessionLocal.begin() as db:
        model = ModelVersion(
            model_key='local-model-' + artifact_ref.split('/')[-1].replace('.', '-'),
            version='local-1', artifact_ref=artifact_ref, artifact_sha256='b' * 64,
            class_map=class_map if class_map is not None else {'person': 'person', 'hardhat': 'helmet'},
        )
        db.add(model)
        db.flush()
        if verified:
            seed_verified_model(db, model)
        return model.id


def configure(monkeypatch, tmp_path, artifact='local/model.onnx'):
    settings = get_settings()
    monkeypatch.setattr(settings, 'detector_settings_file', str(tmp_path / 'detector-settings.json'))
    monkeypatch.setattr(settings, 'detection_model_dir', str(tmp_path / 'models'))
    monkeypatch.setattr(settings, 'model_artifact_namespace', 'local')
    monkeypatch.setattr(settings, 'detection_model_path', '/opt/ppe/finalboss-raw.onnx')
    target = tmp_path / 'models' / 'model.onnx'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b'onnx')
    return target


def test_detector_model_requires_authentication(client, admin_account):
    assert client.get(url(admin_account['org_id'])).status_code == 401


def test_detector_model_lists_options_and_saves_selection(client, admin_account, tmp_path, monkeypatch):
    target = configure(monkeypatch, tmp_path)
    model_id = seed_model()

    headers = login(client)
    initial = client.get(url(admin_account['org_id']), headers=headers)
    assert initial.status_code == 200
    body = initial.json()
    assert body['model_version_id'] is None
    assert body['fallback_model'] == 'finalboss-raw.onnx'
    assert body['directory_configured'] is True
    assert [option['id'] for option in body['options']] == [model_id]
    assert body['options'][0]['classes'] == ['hardhat', 'person']
    assert body['options'][0]['installed'] is True

    saved = client.put(url(admin_account['org_id']), json={'model_version_id': model_id},
                       headers=headers)
    assert saved.status_code == 200, saved.text
    assert saved.json()['model_version_id'] == model_id
    assert saved.json()['artifact'] == 'local/model.onnx'

    stored = json.loads((tmp_path / 'detector-model.json').read_text(encoding='utf-8'))
    assert stored['model_version_id'] == model_id
    assert stored['artifact'] == 'local/model.onnx'

    cleared = client.put(url(admin_account['org_id']), json={'model_version_id': None},
                         headers=headers)
    assert cleared.status_code == 200
    assert cleared.json()['model_version_id'] is None
    assert cleared.json()['fallback_model'] == 'finalboss-raw.onnx'


def test_detector_model_rejects_unknown_and_unverified_versions(client, admin_account, tmp_path, monkeypatch):
    configure(monkeypatch, tmp_path)
    hidden = seed_model(artifact_ref='local/hidden.onnx', verified=False)
    headers = login(client)
    assert client.put(url(admin_account['org_id']), json={'model_version_id': hidden},
                      headers=headers).status_code == 404
    assert client.put(url(admin_account['org_id']),
                      json={'model_version_id': '3f1c2f2e-0000-4000-8000-000000000000'},
                      headers=headers).status_code == 404


def test_detector_model_requires_an_installed_artifact(client, admin_account, tmp_path, monkeypatch):
    configure(monkeypatch, tmp_path)
    missing = seed_model(artifact_ref='local/absent.onnx')
    headers = login(client)
    response = client.put(url(admin_account['org_id']), json={'model_version_id': missing},
                          headers=headers)
    assert response.status_code == 409


def test_detector_model_requires_a_canonical_class(client, admin_account, tmp_path, monkeypatch):
    configure(monkeypatch, tmp_path)
    unusable = seed_model(class_map={})
    headers = login(client)
    response = client.put(url(admin_account['org_id']), json={'model_version_id': unusable},
                          headers=headers)
    assert response.status_code == 422


def test_selection_without_a_model_directory_is_not_installed(client, admin_account, tmp_path, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, 'detector_settings_file', str(tmp_path / 'detector-settings.json'))
    monkeypatch.setattr(settings, 'detection_model_dir', '')
    monkeypatch.setattr(settings, 'model_artifact_namespace', 'local')
    model_id = seed_model()
    headers = login(client)
    body = client.get(url(admin_account['org_id']), headers=headers).json()
    assert body['directory_configured'] is False
    assert body['options'][0]['installed'] is False
    assert client.put(url(admin_account['org_id']), json={'model_version_id': model_id},
                      headers=headers).status_code == 409
