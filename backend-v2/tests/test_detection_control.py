from uuid import uuid4

import pytest

from app.api import detection_control
from app.config import get_settings
from app.db.models import Camera, Site
from app.db.session import SessionLocal


@pytest.fixture
def detection_access(admin_account, client):
    organization = admin_account['org_id']
    login = client.post(
        '/api/v1/auth/login',
        json={key: admin_account[key] for key in ('email', 'password')},
    )
    assert login.status_code == 200
    with SessionLocal.begin() as db:
        site = Site(name='Detection site', organization_id=organization)
        db.add(site)
        db.flush()
        first = Camera(name='Detection camera A', site_id=site.id,
                       stream_ref='stream:detection/a')
        second = Camera(name='Detection camera B', site_id=site.id,
                        stream_ref='stream:detection/b')
        db.add_all([first, second])
        db.flush()
        camera_ids = (first.id, second.id)
    return organization, camera_ids, {'Authorization': 'Bearer ' + login.json()['access_token']}


class FakeProcess:
    instances: list['FakeProcess'] = []

    def __init__(self, arguments, **kwargs):
        self.arguments = arguments
        self.kwargs = kwargs
        self.returncode = None
        FakeProcess.instances.append(self)

    def poll(self):
        return self.returncode

    def terminate(self):
        self.returncode = -15

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.returncode = -9


@pytest.fixture(autouse=True)
def isolated_supervisor(monkeypatch):
    monkeypatch.setattr(detection_control, '_workers', {})
    monkeypatch.setattr(FakeProcess, 'instances', [])
    monkeypatch.setattr(detection_control.subprocess, 'Popen', FakeProcess)
    yield


def configure(monkeypatch, source='gateway'):
    settings = get_settings()
    monkeypatch.setattr(settings, 'detection_enabled', True)
    monkeypatch.setattr(settings, 'detection_source', source)
    monkeypatch.setattr(settings, 'detection_model_path', 'model.onnx')
    monkeypatch.setattr(settings, 'detection_ingest_token_file', 'ingest.token')
    monkeypatch.setattr(settings, 'detection_evidence_dir', 'evidence')
    monkeypatch.setattr(settings, 'detection_log_file', '')
    monkeypatch.setattr(settings, 'detection_max_workers', 8)
    monkeypatch.setattr(settings, 'detection_camera_url_file', 'camera.url')
    monkeypatch.setattr(settings, 'detection_gateway_origin', 'http://127.0.0.1:8090')
    monkeypatch.setattr(settings, 'detection_gateway_token_file', 'gateway.token')
    return settings


def status_url(organization, camera):
    return f'/api/v1/organizations/{organization}/detection?camera_id={camera}'


def start(client, headers, organization, camera):
    return client.post(status_url(organization, camera).replace('detection?', 'detection/start?'),
                       headers=headers)


def stop(client, headers, organization, camera):
    return client.post(status_url(organization, camera).replace('detection?', 'detection/stop?'),
                       headers=headers)


def test_detection_control_is_disabled_by_default(client, detection_access):
    organization, (camera, _), headers = detection_access
    assert start(client, headers, organization, camera).status_code == 503


def test_detection_control_starts_and_stops_worker(client, detection_access, monkeypatch):
    organization, (camera, _), headers = detection_access
    configure(monkeypatch, source='rtsp')

    assert client.get(status_url(organization, camera), headers=headers).json()['running'] is False
    started = start(client, headers, organization, camera)
    assert started.status_code == 200 and started.json()['running'] is True
    assert client.get(status_url(organization, camera), headers=headers).json()['running'] is True
    stopped = stop(client, headers, organization, camera)
    assert stopped.status_code == 200 and stopped.json()['running'] is False


def test_detection_status_and_stop_are_scoped_per_camera(
        client, detection_access, monkeypatch):
    organization, (first, second), headers = detection_access
    configure(monkeypatch)

    assert start(client, headers, organization, first).json()['running'] is True
    first_state = client.get(status_url(organization, first), headers=headers).json()
    second_state = client.get(status_url(organization, second), headers=headers).json()
    assert first_state['running'] is True
    assert first_state['camera_id'] == first
    assert second_state['running'] is False

    stop(client, headers, organization, first)
    assert client.get(status_url(organization, first), headers=headers).json()['running'] is False
    assert client.get(status_url(organization, second), headers=headers).json()['running'] is False

    assert len(FakeProcess.instances) == 1


def test_gateway_source_runs_independent_workers_per_camera(
        client, detection_access, monkeypatch):
    organization, (first, second), headers = detection_access
    configure(monkeypatch, source='gateway')

    assert start(client, headers, organization, first).json()['running'] is True
    assert start(client, headers, organization, second).json()['running'] is True
    assert len(FakeProcess.instances) == 2
    for process, camera in zip(FakeProcess.instances, (first, second)):
        arguments = process.arguments
        assert arguments[arguments.index('--camera') + 1] == camera
        assert arguments[arguments.index('--stream-ref') + 1].startswith('stream:detection/')

    stopped = stop(client, headers, organization, first)
    assert stopped.json()['running'] is False
    assert FakeProcess.instances[0].returncode == -15
    assert FakeProcess.instances[1].returncode is None
    assert client.get(status_url(organization, second), headers=headers).json()['running'] is True

    stop(client, headers, organization, second)
    assert FakeProcess.instances[1].returncode == -15


def test_direct_rtsp_source_allows_one_camera_at_a_time(
        client, detection_access, monkeypatch):
    organization, (first, second), headers = detection_access
    configure(monkeypatch, source='rtsp')

    assert start(client, headers, organization, first).status_code == 200
    rejected = start(client, headers, organization, second)
    assert rejected.status_code == 409
    assert client.get(status_url(organization, second), headers=headers).json()['running'] is False

    assert stop(client, headers, organization, first).status_code == 200
    assert start(client, headers, organization, second).status_code == 200


def test_detection_reports_worker_exit(client, detection_access, monkeypatch):
    organization, (camera, _), headers = detection_access
    configure(monkeypatch)

    assert start(client, headers, organization, camera).json()['running'] is True
    FakeProcess.instances[0].returncode = 3
    state = client.get(status_url(organization, camera), headers=headers).json()
    assert state['running'] is False
    assert state['exit_code'] == 3


def test_detection_honours_worker_capacity(client, detection_access, monkeypatch):
    organization, (first, second), headers = detection_access
    settings = configure(monkeypatch)
    monkeypatch.setattr(settings, 'detection_max_workers', 1)

    assert start(client, headers, organization, first).status_code == 200
    assert start(client, headers, organization, second).status_code == 503


def test_detection_rejects_unknown_camera(client, detection_access):
    organization, _, headers = detection_access
    url = f'/api/v1/organizations/{organization}/detection?camera_id={uuid4()}'
    assert client.get(url, headers=headers).status_code == 404
