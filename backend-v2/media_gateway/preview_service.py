"""Private media read plane for bounded, short browser playback clips."""

import asyncio
import json
import os
from collections import deque
from contextlib import aclosing, asynccontextmanager
from dataclasses import dataclass, field
from fractions import Fraction
from io import BytesIO
from pathlib import Path
from typing import Literal
from uuid import UUID

import av
import numpy as np
from anyio import to_thread
from pydantic import BaseModel, ConfigDict, Field, model_validator
from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.responses import StreamingResponse
from PIL import Image, ImageOps

from app.contracts.media_preview import MAX_PREVIEW_BYTES, CameraMediaStatus
from inference_worker.auth import read_token, require_token
from media_gateway.frame_queue import FrameQueue
from media_gateway.network_source import central_rtsp_source, direct_camera_source, stream_path
from media_gateway.sampler import sample_camera
from media_gateway.site_publisher import secret_file
from media_gateway.video_source import MAX_HEIGHT, MAX_WIDTH

FRAME_BYTES = MAX_WIDTH * MAX_HEIGHT * 3
PREVIEW_WIDTH = int(os.environ.get('PPE_PREVIEW_WIDTH', '960'))
PREVIEW_HEIGHT = int(os.environ.get('PPE_PREVIEW_HEIGHT', '540'))
PREVIEW_SIZE = (PREVIEW_WIDTH, PREVIEW_HEIGHT)
if not (320 <= PREVIEW_WIDTH <= MAX_WIDTH and 180 <= PREVIEW_HEIGHT <= MAX_HEIGHT):
    raise ValueError('PPE_PREVIEW dimensions are outside the supported range')
PREVIEW_JPEG_QUALITY = int(os.environ.get('PPE_PREVIEW_JPEG_QUALITY', '88'))
if not 60 <= PREVIEW_JPEG_QUALITY <= 95:
    raise ValueError('PPE_PREVIEW_JPEG_QUALITY must be between 60 and 95')
FRAME_RATE = int(os.environ.get('PPE_PREVIEW_FPS', '15'))
if not 1 <= FRAME_RATE <= 30:
    raise ValueError('PPE_PREVIEW_FPS must be between 1 and 30')
PREVIEW_FPS = FRAME_RATE
STREAM_INTERVAL = float(os.environ.get('PPE_STREAM_INTERVAL', '0.033'))
if not 0.01 <= STREAM_INTERVAL <= 1:
    raise ValueError('PPE_STREAM_INTERVAL must be between 0.01 and 1')
NO_STORE = {'Cache-Control': 'no-store'}
MJPEG_BOUNDARY = 'frame'


class DetectionOverlay(BaseModel):
    model_config = ConfigDict(extra='forbid')

    class_key: Literal['person', 'helmet', 'vest']
    score: float = Field(ge=0, le=1)
    box: tuple[float, float, float, float]

    @model_validator(mode='after')
    def valid_box(self):
        x1, y1, x2, y2 = self.box
        if x1 < 0 or y1 < 0 or x1 >= x2 or y1 >= y2:
            raise ValueError('Invalid overlay box')
        return self


class DetectionOverlayPayload(BaseModel):
    model_config = ConfigDict(extra='forbid')

    camera_id: UUID
    width: int = Field(gt=0, le=MAX_WIDTH)
    height: int = Field(gt=0, le=MAX_HEIGHT)
    detections: list[DetectionOverlay] = Field(max_length=100)


try:  # aiortc is optional: the MJPEG preview still works without it.
    from aiortc import RTCPeerConnection, RTCSessionDescription, VideoStreamTrack

    WEBRTC_AVAILABLE = True
except ImportError:  # pragma: no cover - dependency guard
    WEBRTC_AVAILABLE = False


@dataclass
class StreamState:
    frames: deque[bytes] = field(default_factory=lambda: deque(maxlen=2))
    last_sample: float | None = None
    processing_latency_ms: float = 0
    opens: int = 0
    decoded_frames: int = 0
    decoded_bytes: int = 0
    dropped_frames: int = 0
    serial: int = 0
    overlays: list[DetectionOverlay] = field(default_factory=list)
    overlay_width: int = 0
    overlay_height: int = 0
    jpeg_serial: int = -1
    jpeg_payload: bytes | None = None
    jpeg_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    updated: asyncio.Condition = field(default_factory=asyncio.Condition)

    def status(self, now):
        online = self.last_sample is not None and now - self.last_sample < 5
        return CameraMediaStatus(state='online' if online else 'offline',
                                 preview_available=online and bool(self.frames))


class PreviewQueue(FrameQueue):
    def __init__(self, states):
        self.states = states
        super().__init__(max_cameras=len(states), max_bytes=len(states) * FRAME_BYTES,
                         max_frame_bytes=FRAME_BYTES)

    def offer(self, sample):
        replaced = sample.camera_id in self._pending
        admitted = super().offer(sample)
        if replaced or not admitted:
            self.states[sample.camera_id].dropped_frames += 1
        return admitted

    def depth(self, camera_id):
        return int(camera_id in self._pending)


def normalize_frame(data: bytes, width: int, height: int) -> bytes:
    with Image.frombytes('RGB', (width, height), data) as image:
        return ImageOps.fit(image, PREVIEW_SIZE, method=Image.Resampling.BILINEAR).tobytes()


def encode_jpeg(payload: bytes) -> bytes:
    with Image.frombytes('RGB', PREVIEW_SIZE, payload) as image:
        with BytesIO() as output:
            image.save(
                output, 'JPEG', quality=PREVIEW_JPEG_QUALITY,
                optimize=False, subsampling=1,
            )
            return output.getvalue()


def encode_clip(frames):
    with BytesIO() as output:
        with av.open(output, 'w', format='mp4') as video:
            stream = video.add_stream(
                'libx264', rate=PREVIEW_FPS,
                options={'preset': 'fast', 'crf': '20', 'tune': 'zerolatency'},
            )
            stream.width, stream.height = PREVIEW_SIZE
            stream.pix_fmt = 'yuv420p'
            stream.codec_context.thread_count = 1
            for index, data in enumerate(frames):
                pixels = np.frombuffer(data, dtype=np.uint8).reshape(PREVIEW_SIZE[1], PREVIEW_SIZE[0], 3)
                frame = av.VideoFrame.from_ndarray(pixels, format='rgb24')
                frame.pts = index
                frame.time_base = Fraction(1, PREVIEW_FPS)
                video.mux(stream.encode(frame))
            video.mux(stream.encode())
        return output.getvalue()


if WEBRTC_AVAILABLE:
    class CameraVideoTrack(VideoStreamTrack):
        """Push the newest decoded frame whenever the WebRTC sender asks for one."""

        def __init__(self, state: StreamState):
            super().__init__()
            self.state = state
            self.serial = -1

        async def recv(self):
            state = self.state
            while True:
                async with state.updated:
                    await state.updated.wait_for(lambda: state.serial != self.serial)
                    self.serial = state.serial
                    payload = state.frames[-1] if state.frames else None
                if payload is not None:
                    break
            pixels = np.frombuffer(payload, dtype=np.uint8).reshape(
                PREVIEW_SIZE[1], PREVIEW_SIZE[0], 3,
            )
            frame = av.VideoFrame.from_ndarray(np.ascontiguousarray(pixels), format='rgb24')
            frame.pts = int(asyncio.get_running_loop().time() * 90000)
            frame.time_base = Fraction(1, 90000)
            return frame


def create_preview_service(bindings, token):
    """Bindings map a camera UUID to its expected opaque alias and trusted source."""
    if not 1 <= len(bindings) <= 16:
        raise ValueError('Configure between one and sixteen pilot streams')
    states = {camera: StreamState() for camera in bindings}
    queue = PreviewQueue(states)
    encoder = asyncio.Lock()
    peers: set = set()

    @asynccontextmanager
    async def watched(camera, source):
        state = states[camera]
        state.opens += 1

        async def observed(frames):
            async for frame in frames:
                state.decoded_frames += 1
                state.decoded_bytes += len(frame.data)
                yield frame

        try:
            async with source() as frames, aclosing(observed(frames)) as stream:
                yield stream
        finally:
            queue.discard(camera)
            state.frames.clear()
            state.last_sample = None

    async def consume():
        clock = asyncio.get_running_loop().time
        while True:
            if (sample := queue.take()) is None:
                await asyncio.sleep(0.005)
                continue
            state = states[sample.camera_id]
            if sample.width == PREVIEW_WIDTH and sample.height == PREVIEW_HEIGHT:
                payload = sample.data
            else:
                payload = await to_thread.run_sync(
                    normalize_frame, sample.data, sample.width, sample.height)
            state.frames.clear()
            state.frames.append(payload)
            state.serial += 1
            async with state.updated:
                state.updated.notify_all()
            state.last_sample = sample.sampled_monotonic
            state.processing_latency_ms = (clock() - sample.sampled_monotonic) * 1000
            await asyncio.sleep(0)

    @asynccontextmanager
    async def lifespan(_app):
        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(consume())]
            for camera, (_, source) in bindings.items():
                tasks.append(group.create_task(sample_camera(
                    camera, lambda camera=camera, source=source: watched(camera, source), queue,
                    sample_interval=1 / PREVIEW_FPS, frame_timeout=5, retry_initial=0.5, retry_max=5,
                )))
            try:
                yield
            finally:
                for task in tasks:
                    task.cancel()
                for peer in tuple(peers):
                    await peer.close()
                peers.clear()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None,
                  dependencies=[Depends(require_token(token))])

    def lookup(camera_id, stream_ref):
        camera = str(camera_id)
        binding = bindings.get(camera)
        if binding is None or binding[0] != stream_ref:
            raise HTTPException(404, 'Camera media unavailable')
        return states[camera]

    @app.post('/internal/v1/cameras/{camera_id}/overlay', status_code=204)
    async def overlay(camera_id: UUID, stream_ref: str, payload: DetectionOverlayPayload):
        state = lookup(camera_id, stream_ref)
        if payload.camera_id != camera_id:
            raise HTTPException(422, 'Camera identifier mismatch')
        state.overlays = payload.detections
        state.overlay_width = payload.width
        state.overlay_height = payload.height
        return Response(status_code=204)

    @app.get('/internal/v1/cameras/{camera_id}/overlay', response_model=DetectionOverlayPayload)
    async def get_overlay(camera_id: UUID, stream_ref: str):
        state = lookup(camera_id, stream_ref)
        return DetectionOverlayPayload(
            camera_id=camera_id,
            width=state.overlay_width,
            height=state.overlay_height,
            detections=state.overlays,
        )

    @app.get('/internal/v1/cameras/{camera_id}/status', response_model=CameraMediaStatus)
    async def status(camera_id: UUID, stream_ref: str, response: Response):
        response.headers.update(NO_STORE)
        return lookup(camera_id, stream_ref).status(asyncio.get_running_loop().time())

    @app.get('/internal/v1/cameras/{camera_id}/preview')
    async def preview(camera_id: UUID, stream_ref: str):
        state = lookup(camera_id, stream_ref)
        clock = asyncio.get_running_loop().time
        if not state.status(clock()).preview_available or encoder.locked():
            raise HTTPException(503, 'Camera preview unavailable')
        epoch = state.opens
        async with encoder:
            try:
                data = await to_thread.run_sync(encode_clip, tuple(state.frames))
            except (av.error.FFmpegError, ValueError):
                raise HTTPException(503, 'Camera preview unavailable') from None
        if (len(data) > MAX_PREVIEW_BYTES or state.opens != epoch
                or not state.status(clock()).preview_available):
            raise HTTPException(503, 'Camera preview unavailable')
        return Response(data, media_type='video/mp4', headers=NO_STORE)

    @app.post('/internal/v1/cameras/{camera_id}/webrtc')
    async def webrtc(camera_id: UUID, stream_ref: str, offer: dict):
        if not WEBRTC_AVAILABLE:
            raise HTTPException(503, 'WebRTC unavailable')
        state = lookup(camera_id, stream_ref)
        if not state.status(asyncio.get_running_loop().time()).preview_available:
            raise HTTPException(503, 'Camera stream unavailable')
        if (not isinstance(offer, dict) or offer.get('type') != 'offer'
                or not isinstance(offer.get('sdp'), str)):
            raise HTTPException(422, 'Invalid session description')
        peer = RTCPeerConnection()
        peers.add(peer)

        @peer.on('connectionstatechange')
        async def on_connectionstatechange():
            if peer.connectionState in ('failed', 'closed', 'disconnected'):
                await peer.close()
                peers.discard(peer)

        try:
            peer.addTrack(CameraVideoTrack(state))
            await peer.setRemoteDescription(RTCSessionDescription(sdp=offer['sdp'], type=offer['type']))
            answer = await peer.createAnswer()
            await peer.setLocalDescription(answer)
        except Exception:
            await peer.close()
            peers.discard(peer)
            raise HTTPException(400, 'Invalid session description') from None
        assert peer.localDescription is not None
        return {'sdp': peer.localDescription.sdp, 'type': peer.localDescription.type}

    @app.get('/internal/v1/cameras/{camera_id}/stream')
    async def stream(camera_id: UUID, stream_ref: str):
        state = lookup(camera_id, stream_ref)
        clock = asyncio.get_running_loop().time

        async def jpeg_for(serial):
            # Encode each frame at most once for all viewers and keep the
            # event loop free to drain the camera decoders.
            if state.jpeg_serial == serial and state.jpeg_payload is not None:
                return state.jpeg_payload
            async with state.jpeg_lock:
                if state.jpeg_serial == serial and state.jpeg_payload is not None:
                    return state.jpeg_payload
                payload = state.frames[-1] if state.frames else None
                if payload is None:
                    return None
                encoded = await to_thread.run_sync(encode_jpeg, payload)
                state.jpeg_serial = serial
                state.jpeg_payload = encoded
                return encoded

        async def frames():
            serial = -1
            while True:
                if state.status(clock()).preview_available and state.serial != serial:
                    serial = state.serial
                    payload = await jpeg_for(serial)
                    if payload is None:
                        await asyncio.sleep(STREAM_INTERVAL)
                        continue
                    yield (b'--' + MJPEG_BOUNDARY.encode() + b'\r\nContent-Type: image/jpeg\r\n'
                           b'Content-Length: ' + str(len(payload)).encode() + b'\r\n\r\n'
                           + payload + b'\r\n')
                await asyncio.sleep(STREAM_INTERVAL)

        return StreamingResponse(
            frames(), media_type=f'multipart/x-mixed-replace; boundary={MJPEG_BOUNDARY}',
            headers=NO_STORE,
        )

    @app.get('/internal/v1/metrics')
    async def metrics():
        now = asyncio.get_running_loop().time()
        return {camera: {'online': state.status(now).state == 'online',
                         'reconnect_attempts': max(0, state.opens - 1),
                         'decoded_frames_total': state.decoded_frames,
                         'decoded_payload_bytes_total': state.decoded_bytes,
                         'queue_drops_total': state.dropped_frames, 'queue_depth': queue.depth(camera),
                         'processing_latency_ms': state.processing_latency_ms}
                for camera, state in states.items()}

    return app


def from_environment():
    with Path(os.environ['MEDIA_BINDINGS_FILE']).open(encoding='ascii') as source:
        raw = source.read(16385)
    if len(raw) > 16384:
        raise ValueError('Media bindings exceed the pilot limit')
    entries = json.loads(raw)
    if not isinstance(entries, dict) or not 1 <= len(entries) <= 16:
        raise ValueError('Configure between one and sixteen pilot streams')
    bindings = {}
    aliases = set()
    os.environ.setdefault('PPE_DECODE_WIDTH', '960')
    os.environ.setdefault('PPE_DECODE_HEIGHT', '540')
    central_paths = set()
    central = None
    for key, entry in entries.items():
        camera = str(UUID(key))
        alias = entry['stream_ref']
        if (camera in bindings or not isinstance(alias, str) or not alias.startswith('stream:')
                or alias in aliases):
            raise ValueError('Invalid media binding')
        stream_path(alias.removeprefix('stream:'))
        has_path = 'path' in entry
        has_url = 'camera_url_file' in entry
        if has_path == has_url:
            raise ValueError('Each binding needs exactly one of path or camera_url_file')
        if has_path:
            path = stream_path(entry['path'])
            if path in central_paths:
                raise ValueError('Duplicate central ingress path')
            central_paths.add(path)
            if central is None:
                central = (
                    os.environ['MEDIA_RTSP_HOST'], int(os.environ['MEDIA_RTSP_PORT']),
                    os.environ['MEDIA_RTSP_USER'], secret_file(os.environ['MEDIA_RTSP_PASSWORD_FILE']),
                )
            host, port, username, password = central
            source = central_rtsp_source(host, port, path, username, password)
        else:
            source = direct_camera_source(secret_file(entry['camera_url_file']))
        aliases.add(alias)
        bindings[camera] = (alias, source)
    return create_preview_service(bindings, read_token(os.environ['MEDIA_GATEWAY_TOKEN_FILE']))

