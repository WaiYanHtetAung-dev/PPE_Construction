"""Child process for decoding a configured source with FFmpeg via PyAV."""

import os
import sys
from pathlib import Path

import av

from media_gateway.video_source import HEADER, MAX_HEIGHT, MAX_WIDTH


def rtsp_options() -> dict:
    transport = os.environ.get('PPE_RTSP_TRANSPORT', 'tcp')
    if transport not in ('tcp', 'udp'):
        raise ValueError('PPE_RTSP_TRANSPORT must be tcp or udp')
    options = {
        'rtsp_transport': transport,
        'allowed_media_types': 'video',
        'protocol_whitelist': 'tcp,udp,rtp',
        # Prefer the newest complete picture over FFmpeg's normal live-input
        # buffering. TCP avoids packet loss; these bounds prevent a damaged or
        # slow camera from building a multi-second playback queue.
        'fflags': 'nobuffer+discardcorrupt',
        'flags': 'low_delay',
        'max_delay': '0',
        'probesize': '32768',
        'analyzeduration': '0',
        'err_detect': 'ignore_err',
    }
    if transport == 'udp':
        options.update({'buffer_size': '1048576', 'reorder_queue_size': '1024'})
    return options


def decode(video, *, live=False) -> None:
    output = sys.stdout.buffer
    stream = video.streams.video[0]
    # A single decoder thread cannot keep up with this 1920x1080 RTSP feed;
    # when decode falls behind, the browser receives old frames and latency grows.
    # Let FFmpeg choose the available codec threads for live input.
    stream.codec_context.thread_count = 0 if live else 1
    target_width = int(os.environ.get('PPE_DECODE_WIDTH', '0')) if live else 0
    target_height = int(os.environ.get('PPE_DECODE_HEIGHT', '0')) if live else 0
    if bool(target_width) != bool(target_height):
        raise ValueError('PPE_DECODE dimensions must be set together')
    if target_width or target_height:
        if not (320 <= target_width <= MAX_WIDTH and 180 <= target_height <= MAX_HEIGHT):
            raise ValueError('PPE_DECODE dimensions are outside the supported range')
    if not 1 <= stream.width <= MAX_WIDTH or not 1 <= stream.height <= MAX_HEIGHT:
        raise ValueError('Video dimensions exceed decoder bounds')
    previous = None
    for frame in video.decode(stream):
        if not 1 <= frame.width <= MAX_WIDTH or not 1 <= frame.height <= MAX_HEIGHT:
            raise ValueError('Frame dimensions exceed decoder bounds')
        if frame.pts is None or not frame.time_base:
            if live:
                continue
            raise ValueError('Frame has no presentation timestamp')
        timestamp = float(frame.pts * frame.time_base)
        if live and previous is not None and timestamp <= previous:
            continue
        previous = timestamp
        if target_width and (frame.width != target_width or frame.height != target_height):
            frame = frame.reformat(width=target_width, height=target_height, format='rgb24')
        pixels = frame.to_ndarray(format='rgb24')
        output.write(HEADER.pack(timestamp, frame.width, frame.height))
        output.write(pixels.tobytes())
        output.flush()


if __name__ == '__main__':
    if sys.argv[1] in ('--central-rtsp', '--camera-rtsp'):
        endpoint = sys.stdin.buffer.read(513)
        if not 1 <= len(endpoint) <= 512:
            raise ValueError('Invalid RTSP decoder configuration')
        with av.open(endpoint.decode('ascii'), format='rtsp', timeout=(3, 3),
                     options=rtsp_options()) as video:
            decode(video, live=True)
    else:
        with Path(sys.argv[1]).open('rb') as source, av.open(
            source, format='mov', options={'enable_drefs': '0'},
        ) as video:
            decode(video)
