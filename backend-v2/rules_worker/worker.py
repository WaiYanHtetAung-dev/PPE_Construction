"""Rules workload: camera frames -> PPE detector -> confirmed incidents.

This is the missing piece that turns raw detections into business events. Each
sampled frame is run through the approved raw ONNX profile, helmet/vest boxes are
associated with people, and a violation is only submitted to the private
incident-ingestion endpoint after it persists for several observations.

The real RTSP URL is read from a protected file and never logged. Detections are
sent to the ingestion service with a dedicated bearer credential.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Callable
from uuid import UUID, uuid4

import httpx

from app.contracts.inference import FrameRef, InferenceOptions, InferenceRequest
from media_gateway.camera_probe import read_secret_url
from media_gateway.camera_url import CameraUrlError, validate_camera_url
from rules_worker.association import PPE_CATEGORIES, associate, missing_checked
from rules_worker.evidence import EvidenceError, EvidenceStore
from rules_worker.state import ConfirmationPolicy, IncidentTracker

MODEL_KEY = 'finalboss'
MODEL_VERSION = 'raw-v1'
SAMPLE_JPEG_QUALITY = 85
MIN_CONFIDENCE = 0.05
MAX_CONFIDENCE = 0.95


class ConfidenceSetting:
    """Read the shared confidence threshold, reloading when the file changes.

    Operators change sensitivity from the dashboard; the API writes the same JSON
    file this reads. A missing, partial or out-of-range document keeps the last
    known good value so a bad write can never disable detection.
    """

    def __init__(self, path: str, fallback: float):
        self.path = Path(path)
        self.value = fallback
        self._stamp: tuple[int, int] | None = None

    def refresh(self) -> float:
        try:
            stat = self.path.stat()
        except OSError:
            return self.value
        stamp = (stat.st_mtime_ns, stat.st_size)
        if stamp == self._stamp:
            return self.value
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            value = float(data['confidence'])
        except (OSError, ValueError, KeyError, TypeError):
            return self.value
        if MIN_CONFIDENCE <= value <= MAX_CONFIDENCE:
            self.value = value
            self._stamp = stamp
        return self.value


def _rtsp_transport() -> str:
    value = os.environ.get('PPE_RTSP_TRANSPORT', 'tcp')
    if value not in ('tcp', 'udp'):
        raise ValueError('PPE_RTSP_TRANSPORT must be tcp or udp')
    return value


def _open_options(timeout: float) -> dict:
    transport = _rtsp_transport()
    return {
        'rtsp_transport': transport,
        'allowed_media_types': 'video',
        'protocol_whitelist': 'tcp,udp,rtp',
        'timeout': str(int(timeout * 1_000_000)),
    }


def encode_jpeg(image) -> bytes:
    with BytesIO() as output:
        image.save(output, 'JPEG', quality=SAMPLE_JPEG_QUALITY)
        return output.getvalue()


@dataclass
class IngestClient:
    base_url: str
    token: str
    organization_id: str
    site_id: str
    camera_id: str
    client: httpx.Client

    @classmethod
    def from_token_file(cls, base_url, token_file, organization_id, site_id, camera_id):
        token = Path(token_file).read_text(encoding='ascii').rstrip('\r\n')
        if not 32 <= len(token) <= 256 or not token.isascii():
            raise ValueError('Invalid ingestion credential')
        return cls(base_url.rstrip('/'), token, organization_id, site_id, camera_id,
                   httpx.Client(timeout=4, trust_env=False, follow_redirects=False))

    def submit(self, violation_type: str, detected_at: datetime) -> dict:
        if type(detected_at) is not datetime or detected_at.tzinfo is None:
            raise ValueError('detected_at must be timezone aware')
        body = {
            'event_id': str(uuid4()),
            'organization_id': self.organization_id,
            'site_id': self.site_id,
            'camera_id': self.camera_id,
            'detected_at': detected_at.astimezone(timezone.utc).isoformat(),
            'violation_type': violation_type,
        }
        response = self.client.post(f'{self.base_url}/internal/v1/incidents', json=body,
                                    headers={'Authorization': f'Bearer {self.token}'})
        response.raise_for_status()
        return response.json()


class DetectionPipeline:
    """Frame-by-frame rules pipeline with injectable inference for tests."""

    def __init__(self, infer: Callable[[bytes, FrameRef], list], ingest: IngestClient,
                 tracker: IncidentTracker | None = None, confidence: float = 0.35,
                 clock: Callable[[], float] = time.monotonic, log: Callable[[str], None] = print,
                 evidence: EvidenceStore | None = None,
                 ppe_classes: frozenset[str] = PPE_CATEGORIES):
        self.infer = infer
        self.ingest = ingest
        self.tracker = tracker or IncidentTracker()
        self.confidence = confidence
        self.clock = clock
        self.log = log
        self.evidence = evidence
        self.ppe_classes = frozenset(ppe_classes) & PPE_CATEGORIES
        self.samples = 0
        self.last_people = 0
        self.last_missing: set[str] = set()
        self.last_detections: list = []

    def process(self, jpeg: bytes, width: int, height: int) -> list[str]:
        ref = FrameRef(object_key='rules/live', width=width, height=height,
                       content_type='image/jpeg')
        request = InferenceRequest(request_id=uuid4(), frame_id=str(uuid4()),
                                   model_key=MODEL_KEY, model_version=MODEL_VERSION, frame=ref,
                                   options=InferenceOptions(confidence_threshold=self.confidence))
        detections = self.infer(jpeg, request)
        self.last_detections = detections
        people = associate(detections)
        missing = missing_checked(people, self.ppe_classes) if self.ppe_classes else set()
        self.last_people, self.last_missing = len(people), missing
        self.samples += 1
        now = self.clock()
        violations = self.tracker.observe(missing, now)
        if not violations:
            return violations

        captured_at = datetime.now(timezone.utc)
        record = None
        if self.evidence is not None:
            try:
                record = self.evidence.save(jpeg, violations, captured_at)
                self.log(f'evidence saved: {record.image.name}')
            except (EvidenceError, OSError) as error:
                self.log(f'evidence save failed: {type(error).__name__}')

        created: list[dict[str, str]] = []
        for violation in violations:
            try:
                result = self.ingest.submit(violation, captured_at)
                incident_id = str(result.get('incident_id'))
                created.append({'violation_type': violation, 'incident_id': incident_id})
                self.log(f'incident created: {violation} -> {incident_id}')
            except (httpx.HTTPError, OSError, ValueError) as error:
                self.log(f'incident submit failed ({violation}): {type(error).__name__}')

        if record is not None and created:
            try:
                self.evidence.attach(record, created)
            except OSError as error:
                self.log(f'evidence attach failed: {type(error).__name__}')
        return violations


def _model_artifact(model_path: str) -> bytes:
    return Path(model_path).read_bytes()


def _rtsp_frames(av, url: str, timeout: float):
    from contextlib import contextmanager

    @contextmanager
    def opened():
        with av.open(url, format='rtsp', timeout=(timeout, timeout),
                     options=_open_options(timeout)) as video:
            yield video.decode(video.streams.video[0])

    return opened()


def run(url: str | None, model_path: str, ingest: IngestClient, *, interval: float = 1.0,
        confidence: float = 0.35, policy: ConfirmationPolicy | None = None,
        duration: float | None = None, open_timeout: float = 8.0, reconnect_seconds: float = 5.0,
        log: Callable[[str], None] = print, evidence_dir: str | None = None,
        settings_file: str | None = None) -> None:
    import av

    from inference_worker.onnx_cpu import CpuRuntime
    from inference_worker.yolo_generic import PROFILE as GENERIC_PROFILE
    from inference_worker.yolo_generic import CpuRuntime as GenericCpuRuntime
    from inference_worker.yolo_generic import read_profile

    if url is not None:
        validate_camera_url(url)
    artifact = _model_artifact(model_path)
    if read_profile(artifact) == GENERIC_PROFILE:
        runtime = GenericCpuRuntime()
        log('runtime: generic YOLO detect profile')
    else:
        runtime = CpuRuntime()
        log('runtime: finalboss raw PPE profile')
    evidence = EvidenceStore(evidence_dir) if evidence_dir else None
    if evidence is not None:
        log(f'evidence directory: {evidence.directory.resolve()}')
    setting = ConfidenceSetting(settings_file, confidence) if settings_file else None
    if setting is not None:
        confidence = setting.refresh()
        log(f'confidence setting: {setting.path.resolve()} (start={confidence})')
    deadline = None if duration is None else time.monotonic() + duration
    stream_client = None
    if url is None:
        from rules_worker.stream_client import GatewayFrameClient

        stream_client = GatewayFrameClient.from_environment()
    with runtime.load(artifact) as model:
        supports = frozenset(getattr(model, 'supports', frozenset({'person', 'helmet', 'vest'})))
        ppe_classes = supports & PPE_CATEGORIES
        if not ppe_classes:
            log('model reports people only; PPE violation rules are disabled')
        pipeline = DetectionPipeline(
            lambda jpeg, request: runtime.infer(model, jpeg, request),
            ingest, IncidentTracker(policy or ConfirmationPolicy()), confidence, log=log,
            evidence=evidence, ppe_classes=ppe_classes,
        )
        while deadline is None or time.monotonic() < deadline:
            try:
                frames = (stream_client.frames() if stream_client is not None else
                          _rtsp_frames(av, url, open_timeout))
                with frames as decoded_frames:
                    last_sample = 0.0
                    for frame in decoded_frames:
                        if deadline is not None and time.monotonic() >= deadline:
                            return
                        now = time.monotonic()
                        if now - last_sample < interval:
                            continue
                        last_sample = now
                        if setting is not None:
                            previous = pipeline.confidence
                            pipeline.confidence = setting.refresh()
                            if pipeline.confidence != previous:
                                log(f'confidence updated: {pipeline.confidence}')
                        if isinstance(frame, tuple):
                            jpeg, width, height = frame
                        else:
                            image = frame.to_image()
                            jpeg = encode_jpeg(image)
                            width, height = image.width, image.height
                        try:
                            violations = pipeline.process(jpeg, width, height)
                        except Exception as error:  # keep sampling after a bad frame
                            log(f'sample failed ({type(error).__name__}); continuing')
                            continue
                        if stream_client is not None:
                            stream_client.publish_overlay(
                                width, height,
                                [
                                    {
                                        'class_key': item.class_key,
                                        'score': item.score,
                                        'box': item.bbox_xyxy,
                                    }
                                    for item in pipeline.last_detections
                                ],
                            )
                        log(f'sample {pipeline.samples}: people={pipeline.last_people} '
                            f'missing={sorted(pipeline.last_missing)}'
                            + (f' -> {violations}' if violations else ''))
            except (av.FFmpegError, OSError, IndexError) as error:
                log(f'stream error ({type(error).__name__}); reconnecting in {reconnect_seconds}s')
                if deadline is not None and time.monotonic() + reconnect_seconds >= deadline:
                    return
                time.sleep(reconnect_seconds)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='PPE rules workload for the incident pipeline')
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--url', help='RTSP URL (can expose the password in history)')
    source.add_argument('--url-file', help='protected ASCII file containing the RTSP URL')
    source.add_argument('--gateway-origin', help='loopback preview gateway origin for shared camera frames')
    parser.add_argument('--model', required=True, help='raw ONNX PPE detector artifact')
    parser.add_argument('--gateway-token-file', default=None)
    parser.add_argument('--camera-id', default=None)
    parser.add_argument('--stream-ref', default=None)
    parser.add_argument('--ingest-url', default='http://127.0.0.1:8001')
    parser.add_argument('--ingest-token-file', required=True)
    parser.add_argument('--organization', required=True)
    parser.add_argument('--site', required=True)
    parser.add_argument('--camera', required=True)
    parser.add_argument('--interval', type=float, default=1.0)
    parser.add_argument('--confidence', type=float, default=0.35)
    parser.add_argument('--required', type=int, default=3)
    parser.add_argument('--cooldown', type=float, default=120.0)
    parser.add_argument('--clear', type=float, default=5.0)
    parser.add_argument('--duration', type=float, default=None,
                        help='optional run time in seconds (default: until interrupted)')
    parser.add_argument('--evidence-dir', default='evidence',
                        help='directory for confirmed-violation snapshots (empty string disables)')
    parser.add_argument('--settings-file', default=None,
                        help='shared JSON file to reload the confidence threshold from')
    args = parser.parse_args(argv)

    try:
        for value, name in ((args.organization, 'organization'), (args.site, 'site'),
                            (args.camera, 'camera')):
            UUID(value)
        url = read_secret_url(args.url_file) if args.url_file else args.url
        if args.gateway_origin:
            if not args.gateway_token_file or not args.camera_id or not args.stream_ref:
                raise ValueError('Gateway source requires token file, camera ID, and stream alias')
            os.environ['PPE_GATEWAY_ORIGIN'] = args.gateway_origin
            os.environ['PPE_GATEWAY_TOKEN_FILE'] = args.gateway_token_file
            os.environ['PPE_GATEWAY_CAMERA_ID'] = args.camera_id
            os.environ['PPE_GATEWAY_STREAM_REF'] = args.stream_ref
        ingest = IngestClient.from_token_file(args.ingest_url, args.ingest_token_file,
                                              args.organization, args.site, args.camera)
    except (CameraUrlError, ValueError, OSError) as error:
        print(f'FAIL: {error}', file=sys.stderr)
        return 3

    try:
        run(url, args.model, ingest, interval=args.interval, confidence=args.confidence,
            policy=ConfirmationPolicy(args.required, args.cooldown, args.clear),
            duration=args.duration, evidence_dir=args.evidence_dir or None,
            settings_file=args.settings_file)
    except (CameraUrlError, ValueError, OSError) as error:
        print(f'FAIL: {error}', file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        return 0
    finally:
        ingest.client.close()
    return 0
