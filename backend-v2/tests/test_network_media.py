from io import BytesIO

import av
import pytest

from media_gateway._decode_video import rtsp_options
from media_gateway.camera_probe import _open_options as probe_options
from media_gateway.network_source import (
    central_rtsp_source,
    direct_camera_source,
)
from media_gateway.preview_service import PREVIEW_SIZE, encode_clip
from media_gateway.site_publisher import publish_command


def test_network_source_rejects_non_ingress_and_unsafe_paths():
    for host, path in (('example.invalid', 'fixture'), ('8.8.8.8', 'fixture'), ('10.1.2.3', 'fixture'),
                       ('127.0.0.1', '../fixture'), ('127.0.0.1', 'fixture?pass=oops')):
        with pytest.raises(ValueError):
            central_rtsp_source(host, 8554, path, 'reader', 's' * 24)
    with pytest.raises(ValueError):
        publish_command('rtsp://8.8.8.8/test', 'ingress.invalid', 8890, 'fixture', 'site', 'p' * 24, 's' * 24)


def test_direct_camera_source_accepts_private_camera_only():
    assert callable(direct_camera_source('rtsp://192.168.1.64:554/Streaming/Channels/101'))
    for bad in ('http://192.168.1.64/stream', 'rtsp://8.8.8.8/stream', 'rtsp://192.168.1.64/'):
        with pytest.raises(ValueError):
            direct_camera_source(bad)


def test_rtsp_transport_is_configurable_for_broken_tcp_paths(monkeypatch):
    monkeypatch.delenv('PPE_RTSP_TRANSPORT', raising=False)
    assert rtsp_options()['rtsp_transport'] == 'tcp'
    assert probe_options(5)['rtsp_transport'] == 'tcp'
    monkeypatch.setenv('PPE_RTSP_TRANSPORT', 'udp')
    assert rtsp_options()['rtsp_transport'] == 'udp'
    assert probe_options(5)['rtsp_transport'] == 'udp'
    # FFmpeg still needs TCP for the RTSP control channel even with RTP over UDP.
    assert rtsp_options()['protocol_whitelist'] == 'tcp,udp,rtp'
    monkeypatch.setenv('PPE_RTSP_TRANSPORT', 'sctp')
    with pytest.raises(ValueError, match='PPE_RTSP_TRANSPORT'):
        rtsp_options()
    with pytest.raises(ValueError, match='PPE_RTSP_TRANSPORT'):
        probe_options(5)


def test_preview_encoder_produces_decodable_bounded_h264():
    clip = encode_clip([bytes(PREVIEW_SIZE[0] * PREVIEW_SIZE[1] * 3)] * 3)
    assert clip[4:8] == b'ftyp'
    with av.open(BytesIO(clip)) as video:
        assert video.streams.video[0].codec_context.name == 'h264'
        assert len(list(video.decode(video=0))) == 3
