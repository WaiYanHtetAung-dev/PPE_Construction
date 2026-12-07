import json
from uuid import uuid4

import pytest
from PIL import Image

from media_gateway import camera_probe, preview_service
from media_gateway.camera_url import CameraUrlError, redact_camera_url, validate_camera_url
from media_gateway.network_source import direct_camera_source

PRIVATE_URL = 'rtsp://viewer:secret@192.168.1.64:554/Streaming/Channels/101'


def test_validate_camera_url_accepts_private_and_loopback():
    assert validate_camera_url(PRIVATE_URL).host == '192.168.1.64'
    assert validate_camera_url(PRIVATE_URL).port == 554
    assert validate_camera_url(PRIVATE_URL).secured is True
    assert validate_camera_url('rtsp://127.0.0.1/live').port == 554
    assert validate_camera_url('rtsp://10.0.0.5:8554/pilot-one').secured is False
    dahua = validate_camera_url('rtsp://admin:pw@192.168.1.108:554/cam/realmonitor?channel=1&subtype=0')
    assert dahua.path == '/cam/realmonitor' and dahua.secured is True
    assert redact_camera_url(
        'rtsp://admin:pw@192.168.1.108:554/cam/realmonitor?channel=1&subtype=0',
    ).endswith('/cam/realmonitor?channel=1&subtype=0')


@pytest.mark.parametrize('url', [
    'http://192.168.1.64/stream',
    'rtsp://8.8.8.8/stream',
    'rtsp://example.com/stream',
    'rtsp://192.168.1.64/',
    'rtsp://192.168.1.64/stream#frag',
    'rtsp://192.168.1.64:99999/stream',
    'rtsp://192.168.1.64/str eam',
    'rtsp://192.168.1.64/stream?channel=1|subtype=0',
    'rtsp://0.0.0.0/stream',
    'rtsp://224.0.0.1/stream',
    '',
])
def test_validate_camera_url_rejects_unsafe(url):
    with pytest.raises(CameraUrlError):
        validate_camera_url(url)


def test_redact_camera_url_hides_credentials():
    redacted = redact_camera_url(PRIVATE_URL)
    assert 'secret' not in redacted and 'viewer' not in redacted
    assert redacted == 'rtsp://***@192.168.1.64:554/Streaming/Channels/101'
    assert redact_camera_url('rtsp://192.168.1.64/live') == 'rtsp://192.168.1.64/live'


def test_direct_camera_source_validates_before_use():
    assert callable(direct_camera_source(PRIVATE_URL))
    for bad in ('not-a-url', 'rtsp://8.8.8.8/x', 'rtsp://192.168.1.64/'):
        with pytest.raises(ValueError):
            direct_camera_source(bad)


class _FakeCodec:
    name = 'h264'


class _FakeVideo:
    def __init__(self, frames=3, width=1920, height=1080):
        stream = type('Stream', (), {
            'codec_context': _FakeCodec(), 'width': width, 'height': height,
            'average_rate': 25,
        })()
        frame = type('Frame', (), {
            'width': width, 'height': height,
            'to_image': lambda self: Image.new('RGB', (width, height)),
        })()
        self.streams = type('Streams', (), {'video': [stream]})()
        self._frames = [frame for _ in range(frames)]

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def decode(self, _stream):
        yield from self._frames


def test_probe_camera_reports_stream_and_snapshot(tmp_path):
    output = tmp_path / 'cam.jpg'
    result = camera_probe.probe_camera(
        PRIVATE_URL, frames=2, opener=lambda *a, **k: _FakeVideo(),
        snapshot_path=str(output),
    )
    assert result['codec'] == 'h264'
    assert (result['width'], result['height']) == (1920, 1080)
    assert result['frames_read'] == 2
    assert result['within_gateway_limits'] is True
    assert 'secret' not in result['url']
    assert output.read_bytes()[:2] == b'\xff\xd8'


def test_probe_camera_flags_oversized_stream():
    result = camera_probe.probe_camera(
        PRIVATE_URL, frames=1, opener=lambda *a, **k: _FakeVideo(width=2560, height=1440),
    )
    assert result['within_gateway_limits'] is False


def test_probe_camera_human_summary_has_no_credentials():
    result = camera_probe.probe_camera(
        PRIVATE_URL, frames=1, opener=lambda *a, **k: _FakeVideo(),
    )
    summary = camera_probe.describe(result)
    assert 'Camera reachable' in summary and 'secret' not in summary


def test_main_requires_a_url_source():
    with pytest.raises(SystemExit):
        camera_probe.main([])


def test_main_prints_result(capsys, monkeypatch):
    monkeypatch.setattr(camera_probe, 'probe_camera', lambda url, **kwargs: {
        'url': redact_camera_url(url), 'host': '192.168.1.64', 'port': 554,
        'authenticated': True, 'frames_read': 2, 'codec': 'h264', 'width': 1920,
        'height': 1080, 'reported_fps': 25.0, 'elapsed_seconds': 0.1,
        'startup_seconds': 0.05, 'measured_fps': 20.0, 'within_gateway_limits': True,
    })
    assert camera_probe.main(['--url', PRIVATE_URL]) == 0
    output = capsys.readouterr().out
    assert 'Camera reachable' in output and 'secret' not in output


def test_read_secret_url_roundtrip_and_rejects_empty(tmp_path):
    path = tmp_path / 'cam.txt'
    path.write_text(PRIVATE_URL + '\n', encoding='ascii')
    assert camera_probe.read_secret_url(str(path)) == PRIVATE_URL
    path.write_text('\n', encoding='ascii')
    with pytest.raises(ValueError):
        camera_probe.read_secret_url(str(path))


def _binding_files(tmp_path, entry_for):
    url_file = tmp_path / 'cam.txt'
    url_file.write_text(PRIVATE_URL + '\n', encoding='ascii')
    token_file = tmp_path / 'token'
    token_file.write_text('t' * 40, encoding='ascii')
    bindings_file = tmp_path / 'bindings.json'
    bindings_file.write_text(json.dumps({str(uuid4()): entry_for(str(url_file))}), encoding='ascii')
    return bindings_file, token_file, str(url_file)


def test_from_environment_builds_direct_camera_binding(tmp_path, monkeypatch):
    bindings_file, token_file, url_file = _binding_files(tmp_path, lambda url: {
        'stream_ref': 'stream:pilot/gate-01', 'camera_url_file': url,
    })
    monkeypatch.setenv('MEDIA_BINDINGS_FILE', str(bindings_file))
    monkeypatch.setenv('MEDIA_GATEWAY_TOKEN_FILE', str(token_file))
    monkeypatch.delenv('MEDIA_RTSP_HOST', raising=False)
    assert preview_service.from_environment() is not None


def test_from_environment_rejects_ambiguous_binding(tmp_path, monkeypatch):
    bindings_file, token_file, url_file = _binding_files(tmp_path, lambda url: {
        'stream_ref': 'stream:pilot/gate-01', 'path': 'fixture', 'camera_url_file': url,
    })
    monkeypatch.setenv('MEDIA_BINDINGS_FILE', str(bindings_file))
    monkeypatch.setenv('MEDIA_GATEWAY_TOKEN_FILE', str(token_file))
    with pytest.raises(ValueError):
        preview_service.from_environment()
