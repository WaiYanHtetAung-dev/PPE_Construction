import argparse
import asyncio

import httpx
import pytest

from scripts.release_health import MAX_BODY_BYTES, check, https_origin


def run_check(responder, deadline=1):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(responder), follow_redirects=False) as client:
            return await check(client, https_origin('https://ppe.example'), deadline)

    return asyncio.run(run())


def test_ready_requires_liveness_and_database():
    def responder(request):
        assert request.method == 'GET'
        return httpx.Response(200, json={'status': 'ok' if request.url.path.endswith('/live') else 'ready'})

    report = run_check(responder)
    assert report['ok']
    assert [item['path'] for item in report['checks']] == ['/health/live', '/health/ready']


@pytest.mark.parametrize(('response', 'outcome'), [
    (httpx.Response(503, text='synthetic-sensitive-upstream-error'), 'http_error'),
    (httpx.Response(302, headers={'Location': 'https://unexpected.example/'}), 'http_error'),
    (httpx.Response(200, content=b'x' * (MAX_BODY_BYTES + 1)), 'invalid_response'),
    (httpx.Response(200, content=b'malformed'), 'invalid_response'),
    (httpx.Response(200, json={'status': 'ok'}), 'invalid_response'),
])
def test_readiness_failures_are_redacted(response, outcome):
    def responder(request):
        if request.url.path == '/health/live':
            return httpx.Response(200, json={'status': 'ok'})
        assert request.url.host == 'ppe.example'
        return response

    report = run_check(responder)
    assert not report['ok']
    assert report['checks'][1]['outcome'] == outcome
    assert 'synthetic-sensitive-upstream-error' not in str(report)
    assert 'unexpected.example' not in str(report)


def test_total_deadline_is_reported():
    async def responder(_request):
        await asyncio.sleep(1)
        return httpx.Response(200)

    report = run_check(responder, deadline=0.01)
    assert not report['ok']
    assert all(item['outcome'] == 'timeout' for item in report['checks'])


@pytest.mark.parametrize('invalid', [
    'http://ppe.example', 'https://user:secret@ppe.example', 'https://ppe.example/api',
    'https://ppe.example/?token=fixture', 'https://ppe.example/#fragment',
])
def test_probe_requires_an_uncredentialed_https_origin(invalid):
    with pytest.raises(argparse.ArgumentTypeError):
        https_origin(invalid)
