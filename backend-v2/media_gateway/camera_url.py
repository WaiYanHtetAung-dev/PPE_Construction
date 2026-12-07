"""Validate operator-provided RTSP camera addresses for direct LAN ingest.

The dashboard stores only an opaque ``stream:`` alias. The media gateway keeps
the real RTSP address (including credentials) in a protected file that this
module parses and validates. Public addresses are rejected so a mistyped or
hostile alias cannot turn the gateway into an open relay or an SSRF probe.
"""

from dataclasses import dataclass
from ipaddress import AddressValueError, IPv4Address
from re import fullmatch
from socket import AF_INET, SOCK_STREAM, gaierror, getaddrinfo
from urllib.parse import urlsplit

DEFAULT_RTSP_PORT = 554
SAFE_QUERY = r'[A-Za-z0-9_.=&%-]{0,160}'


class CameraUrlError(ValueError):
    """Raised when an RTSP camera URL is missing, malformed or unsafe."""


@dataclass(frozen=True, slots=True)
class CameraAddress:
    """A validated private-network RTSP camera target."""

    host: str
    port: int
    path: str
    secured: bool


def _private_ipv4(value: str) -> IPv4Address:
    try:
        address = IPv4Address(value)
    except AddressValueError:
        raise CameraUrlError('Camera host must be a private IPv4 address') from None
    if (address.is_unspecified or address.is_multicast or address.is_reserved
            or not (address.is_private or address.is_loopback)):
        raise CameraUrlError('Camera host must be on a private network')
    return address


def _private_host(host: str, *, resolve: bool) -> IPv4Address:
    try:
        return _private_ipv4(host)
    except CameraUrlError:
        if not resolve:
            raise
    try:
        results = getaddrinfo(host, None, AF_INET, SOCK_STREAM)
    except gaierror:
        raise CameraUrlError('Camera host could not be resolved') from None
    addresses = [IPv4Address(item[4][0]) for item in results]
    if not addresses:
        raise CameraUrlError('Camera host could not be resolved')
    for address in addresses:
        if (address.is_unspecified or address.is_multicast or address.is_reserved
                or not (address.is_private or address.is_loopback)):
            raise CameraUrlError('Camera host must resolve only to private addresses')
    return addresses[0]


def validate_camera_url(url: str, *, resolve: bool = True) -> CameraAddress:
    """Validate an ``rtsp://`` URL and require a private camera host.

    Set ``resolve=False`` when a literal IPv4 address is guaranteed and DNS
    should not be consulted.
    """
    if not isinstance(url, str) or not 1 <= len(url) <= 512:
        raise CameraUrlError('Invalid camera URL')
    if any(not 33 <= ord(char) <= 126 for char in url):
        raise CameraUrlError('Invalid camera URL')
    parsed = urlsplit(url)
    if parsed.scheme != 'rtsp' or not parsed.hostname or parsed.fragment:
        raise CameraUrlError('Camera URL must be a plain rtsp:// address')
    if not fullmatch(SAFE_QUERY, parsed.query):
        raise CameraUrlError('Camera URL query is not allowed')
    try:
        port = parsed.port or DEFAULT_RTSP_PORT
    except ValueError:
        raise CameraUrlError('Invalid camera URL port') from None
    if not 1 <= port <= 65535:
        raise CameraUrlError('Invalid camera URL port')
    path = parsed.path or ''
    if len(path) < 2 or not path.startswith('/') or any(char in path for char in ' \t\\'):
        raise CameraUrlError('Camera URL needs a stream path such as /Streaming/Channels/101')
    _private_host(parsed.hostname, resolve=resolve)
    return CameraAddress(
        host=parsed.hostname, port=port, path=path,
        secured=bool(parsed.username or parsed.password),
    )


def redact_camera_url(url: str) -> str:
    """Return the URL with any embedded userinfo replaced by ``***``."""
    parsed = urlsplit(url)
    port = f':{parsed.port}' if parsed.port else ''
    userinfo = '***@' if (parsed.username or parsed.password) else ''
    query = f'?{parsed.query}' if parsed.query else ''
    return f'{parsed.scheme}://{userinfo}{parsed.hostname or ""}{port}{parsed.path}{query}'
