"""Probe an installed RTSP camera before adding it to the dashboard.

Run this on the machine that will host the media gateway, while it is on the
same network as the camera:

    python -m media_gateway.camera_probe --url-file /run/secrets/cam-gate-01.url --snapshot gate.jpg

The command opens the stream over TCP, decodes a bounded number of frames and
reports the codec, size, frame rate and effective decode rate. It never prints
the camera password. Use the report to confirm the camera is reachable and that
the stream is within the gateway limits (<= 1920x1080).
"""

import argparse
import json
import os
import sys
from pathlib import Path
from time import monotonic

import av

from media_gateway.camera_url import CameraUrlError, redact_camera_url, validate_camera_url
from media_gateway.video_source import MAX_HEIGHT, MAX_WIDTH


def read_secret_url(path: str, limit: int = 512) -> str:
    """Read a single RTSP URL from a protected, ASCII-only secret file."""
    with Path(path).open(encoding='ascii') as source:
        raw = source.read(limit + 1)
    value = raw.strip()
    if len(raw) > limit or not value or any(not 33 <= ord(char) <= 126 for char in value):
        raise CameraUrlError('Invalid camera URL file')
    return value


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


def probe_camera(url: str, *, frames: int = 10, timeout: float = 5.0,
                 snapshot_path: str | None = None, opener=None) -> dict:
    """Open a validated RTSP URL, decode frames and return a small report."""
    if not 1 <= frames <= 600:
        raise CameraUrlError('Frame count must be between 1 and 600')
    if not 1 <= timeout <= 30:
        raise CameraUrlError('Timeout must be between 1 and 30 seconds')
    address = validate_camera_url(url)
    open_video = opener or av.open
    started = monotonic()
    opened_at = None
    try:
        with open_video(url, format='rtsp', timeout=(timeout, timeout),
                        options=_open_options(timeout)) as video:
            opened_at = monotonic()
            stream = video.streams.video[0]
            if stream.width is None or stream.height is None:
                raise CameraUrlError('Camera did not report video dimensions')
            frames_read = 0
            last_frame = None
            for frame in video.decode(stream):
                frames_read += 1
                last_frame = frame
                if frames_read >= frames:
                    break
            if frames_read == 0:
                raise CameraUrlError('Camera opened but returned no decodable frames')
            average_rate = stream.average_rate
            reported_fps = float(average_rate) if average_rate else None
            if snapshot_path and last_frame is not None:
                last_frame.to_image().save(snapshot_path, 'JPEG', quality=85)
    except (av.FFmpegError, OSError, IndexError) as error:
        raise CameraUrlError(f'Camera stream failed: {type(error).__name__}') from None
    finished = monotonic()
    measured_fps = None
    if opened_at is not None and finished > opened_at:
        measured_fps = round(frames_read / (finished - opened_at), 2)
    return {
        'url': redact_camera_url(url),
        'host': address.host,
        'port': address.port,
        'authenticated': address.secured,
        'codec': stream.codec_context.name,
        'width': int(stream.width),
        'height': int(stream.height),
        'reported_fps': round(reported_fps, 2) if reported_fps else None,
        'frames_read': frames_read,
        'elapsed_seconds': round(finished - started, 3),
        'startup_seconds': round(opened_at - started, 3) if opened_at is not None else None,
        'measured_fps': measured_fps,
        'within_gateway_limits': (
            int(stream.width) <= MAX_WIDTH and int(stream.height) <= MAX_HEIGHT
        ),
        'snapshot': snapshot_path,
    }


def describe(result: dict) -> str:
    """Render a credential-free human summary of a probe result."""
    limits = ('within 1920x1080' if result.get('within_gateway_limits')
              else 'EXCEEDS 1920x1080 — lower the camera resolution')
    lines = [
        f"Camera reachable: {result['url']}",
        f"  codec     {result.get('codec')}",
        f"  size      {result.get('width')}x{result.get('height')} ({limits})",
        f"  reported  {result.get('reported_fps')} fps",
        f"  measured  {result.get('measured_fps')} fps over {result.get('frames_read')} frames",
    ]
    snapshot = result.get('snapshot')
    if snapshot:
        lines.append(f"  snapshot  {snapshot}")
    return '\n'.join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description='Probe a private RTSP camera for the PPE-DETECTION gateway.',
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--url', help='rtsp:// camera URL (can expose the password in history)')
    source.add_argument('--url-file', help='path to an ASCII file containing the RTSP URL')
    parser.add_argument('--frames', type=int, default=10,
                        help='frames to decode before stopping (default 10)')
    parser.add_argument('--timeout', type=float, default=5.0,
                        help='connection read timeout in seconds (default 5)')
    parser.add_argument('--snapshot', help='optional path to write the last decoded frame as JPEG')
    parser.add_argument('--json', action='store_true', help='emit machine-readable JSON')
    args = parser.parse_args(argv)
    try:
        url = read_secret_url(args.url_file) if args.url_file else args.url
        result = probe_camera(
            url, frames=args.frames, timeout=args.timeout, snapshot_path=args.snapshot,
        )
    except (CameraUrlError, ValueError, OSError) as error:
        if args.json:
            print(json.dumps({'ok': False, 'error': str(error)}))
        else:
            print(f'FAIL: {error}', file=sys.stderr)
        return 3
    if args.json:
        print(json.dumps({'ok': True, **result}, sort_keys=True))
    else:
        print(describe(result))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
