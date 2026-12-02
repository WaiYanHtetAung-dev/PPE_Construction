"""One-shot HTTPS liveness and database readiness probe for an external monitor."""

import argparse
import asyncio
import json
import ssl
from time import monotonic

import httpx

CHECKS = {'/health/live': 'ok', '/health/ready': 'ready'}
MAX_BODY_BYTES = 4096


def https_origin(value: str) -> httpx.URL:
    try:
        origin = httpx.URL(value)
    except httpx.InvalidURL:
        raise argparse.ArgumentTypeError('Expected a HTTPS origin') from None
    if (origin.scheme != 'https' or not origin.host or origin.userinfo or origin.query
            or origin.fragment or origin.path not in ('', '/')):
        raise argparse.ArgumentTypeError('Expected a HTTPS origin without credentials, path or query')
    return origin


async def probe(client: httpx.AsyncClient, origin: httpx.URL, path: str, expected: str, deadline: float) -> dict:
    started = monotonic()
    report: dict[str, str | int] = {'path': path}
    try:
        async with asyncio.timeout(deadline):
            async with client.stream('GET', origin.copy_with(path=path),
                                     headers={'Accept': 'application/json'}) as response:
                report['http_status'] = response.status_code
                if response.status_code != 200:
                    report['outcome'] = 'http_error'
                else:
                    data = bytearray()
                    async for chunk in response.aiter_bytes(chunk_size=MAX_BODY_BYTES + 1):
                        if len(data) + len(chunk) > MAX_BODY_BYTES:
                            report['outcome'] = 'invalid_response'
                            break
                        data.extend(chunk)
                    else:
                        value = json.loads(data)
                        report['outcome'] = (
                            'ok' if isinstance(value, dict) and value.get('status') == expected else 'invalid_response'
                        )
    except (TimeoutError, httpx.TimeoutException):
        report['outcome'] = 'timeout'
    except httpx.RequestError:
        report['outcome'] = 'transport_error'
    except ValueError:
        report['outcome'] = 'invalid_response'
    report['elapsed_ms'] = round((monotonic() - started) * 1000)
    return report


async def check(client: httpx.AsyncClient, origin: httpx.URL, deadline: float) -> dict:
    results = await asyncio.gather(*(probe(client, origin, path, expected, deadline)
                                     for path, expected in CHECKS.items()))
    return {'ok': all(result['outcome'] == 'ok' for result in results), 'checks': results}


async def check_https(origin: httpx.URL, trust: ssl.SSLContext, deadline: float) -> dict:
    async with httpx.AsyncClient(verify=trust, timeout=None, trust_env=False, follow_redirects=False) as client:
        return await check(client, origin, deadline)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--origin', required=True, type=https_origin)
    parser.add_argument('--ca-file', help='Approved CA bundle for an internal HTTPS origin')
    parser.add_argument('--deadline-seconds', default=5, type=int, choices=range(1, 61), metavar='1..60')
    args = parser.parse_args()
    try:
        trust = ssl.create_default_context(cafile=args.ca_file)
    except OSError:
        parser.error('Could not load the configured trust bundle')
    report = asyncio.run(check_https(args.origin, trust, args.deadline_seconds))
    print(json.dumps(report, separators=(',', ':')))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
