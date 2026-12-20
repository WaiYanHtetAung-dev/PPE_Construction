"""Authenticated bounded-frame client for the local preview gateway."""

from __future__ import annotations

import os
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from urllib.parse import urlencode

import httpx
from PIL import Image

MAX_JPEG_BYTES = 2 * 1024 * 1024
BOUNDARY = b'--frame'


class GatewayFrameClient:
    def __init__(self, origin: str, token: str, camera_id: str, stream_ref: str,
                 overlay_url: str | None = None):
        if not origin.startswith('http://127.0.0.1:') or len(origin) > 128:
            raise ValueError('Gateway origin must be loopback HTTP')
        if not 32 <= len(token) <= 256 or any(not 33 <= ord(c) <= 126 for c in token):
            raise ValueError('Invalid gateway credential')
        if not 1 <= len(camera_id) <= 64 or not stream_ref.startswith('stream:'):
            raise ValueError('Invalid gateway camera binding')
        self.origin = origin.rstrip('/')
        self.token = token
        self.camera_id = camera_id
        self.stream_ref = stream_ref
        self.overlay_url = overlay_url or f'{self.origin}/internal/v1/cameras/{camera_id}/overlay'
        self.sequence = 0

    @classmethod
    def from_environment(cls):
        token_path = os.environ.get('PPE_GATEWAY_TOKEN_FILE', '')
        if not token_path:
            raise ValueError('Gateway token file is not configured')
        token = Path(token_path).read_text(encoding='ascii').rstrip('\r\n')
        return cls(
            os.environ.get('PPE_GATEWAY_ORIGIN', ''), token,
            os.environ.get('PPE_GATEWAY_CAMERA_ID', ''),
            os.environ.get('PPE_GATEWAY_STREAM_REF', ''),
        )

    @contextmanager
    def frames(self):
        url = (f'{self.origin}/internal/v1/cameras/{self.camera_id}/stream?'
               f'{urlencode({"stream_ref": self.stream_ref})}')
        try:
            response_context = httpx.stream(
                'GET', url, headers={'Authorization': f'Bearer {self.token}'},
                timeout=httpx.Timeout(10, connect=3), trust_env=False,
            )
            response = response_context.__enter__()
        except httpx.HTTPError as error:
            raise OSError('Could not connect to the media gateway') from error
        try:
            try:
                response.raise_for_status()
            except httpx.HTTPStatusError as error:
                raise OSError('Media gateway rejected the frame request') from error
            content_type = response.headers.get('content-type', '')
            if not content_type.startswith('multipart/x-mixed-replace'):
                raise OSError('Gateway returned an unsupported frame stream')
            try:
                yield self._decode_parts(response)
            except httpx.HTTPError as error:
                raise OSError('Media gateway frame stream disconnected') from error
        finally:
            response_context.__exit__(None, None, None)

    def publish_overlay(self, width: int, height: int, detections: list[dict]) -> None:
        try:
            response = httpx.post(
                self.overlay_url,
                params={'stream_ref': self.stream_ref},
                headers={'Authorization': f'Bearer {self.token}'},
                json={
                    'camera_id': self.camera_id,
                    'width': width,
                    'height': height,
                    'detections': detections,
                },
                timeout=2,
                trust_env=False,
            )
            response.raise_for_status()
        except httpx.HTTPError:
            return

    def _decode_parts(self, response):
        buffer = bytearray()
        for chunk in response.iter_bytes(chunk_size=65536):
            if not chunk:
                continue
            buffer.extend(chunk)
            while True:
                start = buffer.find(BOUNDARY)
                if start < 0:
                    if len(buffer) > MAX_JPEG_BYTES:
                        del buffer[:-len(BOUNDARY)]
                    break
                header_end = buffer.find(b'\r\n\r\n', start + len(BOUNDARY))
                if header_end < 0:
                    if start:
                        del buffer[:start]
                    break
                header = bytes(buffer[start + len(BOUNDARY):header_end])
                length = None
                for line in header.split(b'\r\n'):
                    if line.lower().startswith(b'content-length:'):
                        try:
                            length = int(line.split(b':', 1)[1].strip())
                        except ValueError:
                            raise OSError('Invalid gateway frame length') from None
                if length is None or not 1 <= length <= MAX_JPEG_BYTES:
                    raise OSError('Invalid gateway frame size')
                frame_start = header_end + 4
                frame_end = frame_start + length
                if len(buffer) < frame_end + 2:
                    if start:
                        del buffer[:start]
                    break
                jpeg = bytes(buffer[frame_start:frame_end])
                del buffer[:frame_end + 2]
                if not jpeg.startswith(b'\xff\xd8') or not jpeg.endswith(b'\xff\xd9'):
                    raise OSError('Invalid gateway JPEG frame')
                self.sequence += 1
                with Image.open(BytesIO(jpeg)) as image:
                    image.load()
                    yield jpeg, image.width, image.height
