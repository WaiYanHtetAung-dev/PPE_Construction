"""Loopback WHEP service: camera RTSP -> WebRTC for the dashboard live view.

Runs in its own virtualenv because aiortc pins an older cryptography API than
the business backend. The camera URL is read from a protected file so the
password never appears in process arguments or logs.

    python -m media_gateway.webrtc_service --url-file C:\\secrets\\cam-preview.url

The service listens on 127.0.0.1 only; the API authorizes users and proxies the
SDP exchange, so the browser never talks to this port directly.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import threading
import time
from fractions import Fraction
from typing import Any

import av
import numpy as np
from aiohttp import web
from aiortc import RTCPeerConnection, RTCSessionDescription, VideoStreamTrack

MAX_WIDTH = 1920
MAX_HEIGHT = 1080
MAX_OUTPUT_FPS = int(os.environ.get('PPE_WEBRTC_FPS', '20'))
if not 1 <= MAX_OUTPUT_FPS <= 30:
    raise ValueError('PPE_WEBRTC_FPS must be between 1 and 30')


def rtsp_options() -> dict[str, str]:
    transport = os.environ.get('PPE_RTSP_TRANSPORT', 'udp')
    if transport not in ('tcp', 'udp'):
        raise ValueError('PPE_RTSP_TRANSPORT must be tcp or udp')
    return {
        'rtsp_transport': transport,
        'allowed_media_types': 'video',
        'protocol_whitelist': 'tcp,udp,rtp',
    }


class FrameSource:
    """Decode the camera in a worker thread and keep the newest RGB frame."""

    def __init__(self, url: str):
        self.url = url
        self.condition = threading.Condition()
        self.generation = 0
        self.frame: np.ndarray | None = None
        self.online = False
        self.stopped = False
        self.last_frame_at = 0.0
        self.source_fps = 0.0
        self._fps_window_started = time.monotonic()
        self._fps_window_frames = 0
        self.thread = threading.Thread(target=self._run, name='camera-decode', daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.stopped = True

    def _publish(self, frame: np.ndarray | None, online: bool) -> None:
        with self.condition:
            if frame is not None:
                self.frame = frame
                self.generation += 1
            self.online = online
            if frame is not None:
                self.last_frame_at = time.monotonic()
                self._fps_window_frames += 1
                elapsed = self.last_frame_at - self._fps_window_started
                if elapsed >= 2.0:
                    self.source_fps = self._fps_window_frames / elapsed
                    self._fps_window_frames = 0
                    self._fps_window_started = self.last_frame_at
            self.condition.notify_all()

    def _run(self) -> None:
        while not self.stopped:
            try:
                with av.open(self.url, format='rtsp', timeout=(5, 5),
                             options=rtsp_options()) as video:
                    stream = video.streams.video[0]
                    stream.thread_type = 'AUTO'
                    for decoded in video.decode(stream):
                        if self.stopped:
                            return
                        if (not 1 <= decoded.width <= MAX_WIDTH
                                or not 1 <= decoded.height <= MAX_HEIGHT):
                            raise ValueError('Camera frame exceeds bounds')
                        self._publish(decoded.to_ndarray(format='rgb24'), True)
            except Exception as exc:  # noqa: BLE001 - reconnect on any decoder failure
                # Never log the RTSP URL: it carries the camera credentials.
                print(f'webrtc decoder: {type(exc).__name__} (errno {getattr(exc, "errno", None)})',
                      flush=True)
                self._publish(None, False)
                time.sleep(2)

    def wait(self, seen: int, timeout: float = 2.0):
        with self.condition:
            self.condition.wait_for(
                lambda: self.generation != seen or not self.online, timeout=timeout,
            )
            return self.generation, self.frame, self.online


class CameraTrack(VideoStreamTrack):
    kind = 'video'

    def __init__(self, source: FrameSource):
        super().__init__()
        self.source = source
        self.seen = -1

    async def recv(self) -> av.VideoFrame:
        pts, time_base = await self.next_timestamp()
        while True:
            generation, frame, online = await asyncio.to_thread(self.source.wait, self.seen)
            if frame is not None and generation != self.seen and online:
                self.seen = generation
                break
            if not online:
                await asyncio.sleep(0.25)
        image = av.VideoFrame.from_ndarray(np.ascontiguousarray(frame), format='rgb24')
        image.pts = pts
        image.time_base = time_base
        return image


def build_app(source: FrameSource) -> web.Application:
    peers: set[RTCPeerConnection] = set()

    async def healthz(_request: web.Request) -> web.Response:
        with source.condition:
            return web.json_response({
                'online': source.online,
                'generation': source.generation,
                'source_fps': round(source.source_fps, 1),
            })

    async def whep(request: web.Request) -> web.Response:
        if request.content_type == 'application/sdp':
            sdp = (await request.text()).strip()
        else:
            try:
                payload: Any = await request.json()
                sdp = payload['sdp']
            except (ValueError, KeyError, TypeError):
                raise web.HTTPBadRequest(text='Invalid session description') from None
        if not isinstance(sdp, str) or not sdp.lstrip().startswith('v='):
            raise web.HTTPBadRequest(text='Invalid session description')

        peer = RTCPeerConnection()
        peers.add(peer)

        @peer.on('connectionstatechange')
        async def on_state() -> None:
            if peer.connectionState in ('failed', 'closed', 'disconnected'):
                await peer.close()
                peers.discard(peer)

        try:
            peer.addTrack(CameraTrack(source))
            await peer.setRemoteDescription(RTCSessionDescription(sdp=sdp, type='offer'))
            answer = await peer.createAnswer()
            await peer.setLocalDescription(answer)
        except Exception:
            await peer.close()
            peers.discard(peer)
            raise web.HTTPBadRequest(text='Invalid session description') from None
        assert peer.localDescription is not None
        return web.Response(
            status=201, text=peer.localDescription.sdp, content_type='application/sdp',
        )

    async def close(_app: web.Application) -> None:
        for peer in tuple(peers):
            await peer.close()
        source.stop()

    app = web.Application()
    app.add_routes([web.get('/healthz', healthz), web.post('/whep', whep)])
    app.on_shutdown.append(close)
    return app


def main() -> int:
    parser = argparse.ArgumentParser(description='Camera WebRTC (WHEP) service')
    parser.add_argument('--url-file', required=True)
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8890)
    args = parser.parse_args()

    with open(args.url_file, encoding='ascii') as handle:
        url = handle.read(513).strip()
    if not url.startswith('rtsp://') or len(url) > 512:
        raise SystemExit('Invalid camera URL file')

    source = FrameSource(url)
    source.start()
    print(f'webrtc service listening on http://{args.host}:{args.port}(/whep)', flush=True)
    web.run_app(build_app(source), host=args.host, port=args.port, print=None)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())