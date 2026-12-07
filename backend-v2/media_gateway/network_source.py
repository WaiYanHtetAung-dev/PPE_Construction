"""Construct an RTSP reader from operator-owned central-ingress configuration."""

from ipaddress import IPv4Address
from re import fullmatch

from media_gateway.camera_url import validate_camera_url
from media_gateway.video_source import decoder_process


def stream_path(value: str) -> str:
    if not fullmatch(r'[A-Za-z0-9_-]{1,64}(?:/[A-Za-z0-9_-]{1,64}){0,2}', value):
        raise ValueError('Invalid provisioned stream path')
    return value


def identifier_secret(value: str) -> str:
    if not fullmatch(r'[A-Za-z0-9_-]{16,64}', value):
        raise ValueError('Invalid media secret')
    return value


def central_rtsp_source(host: str, port: int, path: str, username: str, password: str):
    address = IPv4Address(host)
    if (not address.is_loopback or not 1 <= port <= 65535
            or not fullmatch(r'[A-Za-z0-9_-]{1,48}', username)):
        raise ValueError('Invalid central ingress configuration')
    uri = f'rtsp://{username}:{identifier_secret(password)}@{address}:{port}/{stream_path(path)}'
    return lambda: decoder_process('--central-rtsp', secret_url=uri)


def direct_camera_source(url: str):
    """Read a private LAN camera directly, for a same-network pilot gateway.

    The URL is validated once here and passed to the decoder child over stdin so
    the camera password never appears in process arguments or logs.
    """
    validate_camera_url(url)
    return lambda: decoder_process('--camera-rtsp', secret_url=url)

