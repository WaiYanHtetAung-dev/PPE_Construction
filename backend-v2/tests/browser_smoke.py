"""Opt-in browser smoke against the built frontend and isolated FastAPI test DB."""

import os
import socket
import subprocess
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from threading import Thread

import pytest
import uvicorn
from argon2 import PasswordHasher
from playwright.sync_api import expect, sync_playwright

from app.db.models import (
    Camera,
    Incident,
    OrganizationMembership,
    Site,
    User,
)
from app.db.session import SessionLocal
from app.main import app

FRONTEND = Path(__file__).resolve().parents[2] / 'frontend-v2'
ME = '/api/v1/auth/me'


@pytest.fixture
def smoke_origin(admin_account, tmp_path):
    org_id = admin_account['org_id']
    with SessionLocal.begin() as db:
        site = Site(organization_id=org_id, name='Smoke Test Site')
        db.add(site)
        db.flush()
        camera = Camera(site_id=site.id, name='Smoke Test Camera', stream_ref='stream:smoke-camera')
        db.add(camera)
        db.flush()
        db.add(Incident(organization_id=org_id, site_id=site.id, camera_id=camera.id,
                        violation_type='smoke-violation', detected_at=datetime.now(timezone.utc)))

    assert (FRONTEND / 'dist' / 'index.html').is_file(), 'Run pnpm run build first'
    port_file = tmp_path / 'vite-port'
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        api_port = listener.getsockname()[1]
        api = uvicorn.Server(uvicorn.Config(
            app, workers=1, proxy_headers=False, log_level='warning',
        ))
        thread = Thread(target=api.run, kwargs={'sockets': [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 15
            while not api.started:
                if not thread.is_alive() or time.monotonic() >= deadline:
                    pytest.fail('Disposable FastAPI server failed to start')
                time.sleep(0.05)
            with subprocess.Popen(
                ['node', 'scripts/smoke-preview.mjs', str(port_file)], cwd=FRONTEND,
                env=os.environ | {'PPE_API_ORIGIN': f'http://127.0.0.1:{api_port}'},
            ) as preview:
                try:
                    deadline = time.monotonic() + 15
                    while True:
                        port = port_file.read_text().strip() if port_file.exists() else ''
                        if port.isdecimal() and int(port) > 0:
                            break
                        if preview.poll() is not None or time.monotonic() >= deadline:
                            pytest.fail('Vite preview failed to start')
                        time.sleep(0.05)
                    yield f'http://127.0.0.1:{port}'
                finally:
                    preview.terminate()
                    try:
                        preview.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        preview.kill()
        finally:
            api.should_exit = True
            thread.join(timeout=5)


def sign_in(page, origin, email, password):
    page.goto(origin)
    page.get_by_label('Email').fill(email)
    page.get_by_label('Password').fill(password)
    page.get_by_role('button', name='Sign in').click()
    expect(page.get_by_role('heading', name='Safety overview')).to_be_visible()


def test_same_origin_session_and_data(smoke_origin, admin_account):
    prefix = f"/api/v1/organizations/{admin_account['org_id']}"
    responses = {}

    with sync_playwright() as playwright, closing(playwright.chromium.launch()) as browser:
        page = browser.new_page(service_workers='block')
        page.route('**/*', lambda route: (
            route.continue_() if route.request.url.startswith(f'{smoke_origin}/') else route.abort()
        ))
        page.on('response', lambda response: responses.update({response.url: response.status}))
        assert page.goto(smoke_origin).ok
        sign_in_heading = page.get_by_role('heading', name='Sign in to your workspace')
        expect(sign_in_heading).to_be_visible()
        assert page.request.get(f'{smoke_origin}{ME}').status == 401
        assert page.request.get(f'{smoke_origin}{prefix}/sites').status == 401

        page.get_by_label('Email').fill(admin_account['email'])
        page.get_by_label('Password').fill('incorrect-smoke-password')
        page.get_by_role('button', name='Sign in').click()
        expect(page.get_by_role('alert')).to_have_text('Email or password is incorrect.')
        assert responses[f'{smoke_origin}/api/v1/auth/login'] == 401

        page.get_by_label('Password').fill(admin_account['password'])
        with page.expect_response(f'{smoke_origin}/api/v1/auth/login') as login:
            page.get_by_role('button', name='Sign in').click()
        assert login.value.status == 200
        token = login.value.json()['access_token']
        auth = {'Authorization': f'Bearer {token}'}
        members = page.request.get(f'{smoke_origin}{prefix}/users', headers=auth)
        assert members.status == 200
        assert {item['email'] for item in members.json()} == {admin_account['email']}
        created = page.request.post(f'{smoke_origin}{prefix}/users', headers=auth, data={
            'email': 'smoke-viewer@example.com',
            'password': 'smoke-viewer-password',
            'role': 'viewer',
        })
        assert created.status == 201 and created.json()['role'] == 'viewer'
        audit = page.request.get(f'{smoke_origin}{prefix}/audit-logs', headers=auth)
        assert audit.status == 200
        assert {'user.create.viewer'} <= {item['action'] for item in audit.json()['items']}

        expect(sign_in_heading).to_have_count(0)
        expect(page.get_by_text('Smoke Test Site', exact=True).first).to_be_visible()
        expect(page.get_by_text('Smoke Test Camera', exact=True).first).to_be_visible()
        expect(page.get_by_text('smoke-violation', exact=True).first).to_be_visible()
        assert responses[f'{smoke_origin}{ME}'] == 200
        assert responses[f'{smoke_origin}{prefix}/sites'] == 200
        assert responses[f'{smoke_origin}{prefix}/incidents?limit=100&offset=0'] == 200
        assert any(url.startswith(f'{smoke_origin}{prefix}/sites/') and url.endswith('/cameras')
                   and status == 200 for url, status in responses.items())

        page.get_by_role('link', name='PPE Incidents').click()
        expect(page.get_by_role('heading', name='PPE incidents')).to_be_visible()
        row = page.get_by_role('row').filter(has_text='smoke-violation')
        incident_status = f'{smoke_origin}{prefix}/incidents/*/status'
        page.route(incident_status, lambda route: route.fulfill(status=503))
        row.get_by_role('button', name='Acknowledge').click()
        expect(page.get_by_role('alert')).to_have_text('HTTP 503')
        expect(row.get_by_text('Open', exact=True)).to_be_visible()
        page.unroute(incident_status)
        with page.expect_response(incident_status) as updated:
            row.get_by_role('button', name='Acknowledge').click()
        assert updated.value.status == 200
        expect(row.get_by_text('Acknowledged', exact=True)).to_be_visible()

        page.get_by_role('link', name='Sites & Cameras').click()
        expect(page.get_by_role('heading', name='Sites and cameras')).to_be_visible()
        model_row = page.locator('#cameras').get_by_role('row').filter(has_text='Smoke Test Camera')
        assignment_status = f'{smoke_origin}{prefix}/cameras/*/model'
        assert not any(url.endswith('/model') for url in responses)
        page.route(assignment_status, lambda route: route.fulfill(status=503))
        model_row.get_by_role('button', name='View model assignment').click()
        dialog = page.get_by_role('dialog')
        expect(dialog).to_be_visible()
        expect(dialog.get_by_role('alert')).to_have_text('Could not load the model assignment.')
        page.unroute(assignment_status)
        with page.expect_response(assignment_status) as assignment:
            dialog.get_by_role('button', name='Refresh model assignment').click()
        assert assignment.value.status == 200
        expect(dialog).to_contain_text('No model assigned')
        expect(dialog).to_contain_text('revision 0')
        page.route(assignment_status, lambda route: route.fulfill(status=409))
        with page.expect_response(assignment_status) as conflict:
            dialog.get_by_role('button', name='Save model assignment').click()
        assert conflict.value.request.post_data_json == {
            'model_version_id': None, 'expected_revision': 0,
        }
        expect(dialog.get_by_role('alert')).to_have_text(
            'The assignment changed. Refresh the current assignment before trying again.')
        page.unroute(assignment_status)
        dialog.get_by_role('button', name='Refresh model assignment').click()
        expect(dialog).to_contain_text('No model assigned')
        dialog.get_by_role('button', name='Close dialog').click()
        expect(dialog).to_have_count(0)

        sites_url = f'{smoke_origin}{prefix}/sites'
        page.route(sites_url, lambda route: route.fulfill(status=503))
        page.get_by_role('button', name='Refresh data').click()
        expect(page.get_by_role('alert')).to_contain_text('HTTP 503')
        page.unroute(sites_url)
        with page.expect_response(sites_url) as refreshed:
            page.get_by_role('button', name='Refresh data').click()
        assert refreshed.value.status == 200
        expect(page.get_by_role('alert')).to_have_count(0)
        expect(page.get_by_role('button', name='Refresh data')).to_be_enabled()

        with page.expect_response(f'{smoke_origin}/api/v1/auth/logout') as logout:
            page.get_by_role('button', name='Sign out').click()
        assert logout.value.status == 204
        expect(sign_in_heading).to_be_visible()
        assert page.request.get(f'{smoke_origin}{ME}', headers={
            'Authorization': f'Bearer {token}',
        }).status == 401


def test_viewer_has_read_only_navigation(smoke_origin, admin_account):
    with SessionLocal.begin() as db:
        viewer = User(
            email='viewer@ppe.example',
            password_hash=PasswordHasher().hash('viewer-smoke-password'),
        )
        db.add(viewer)
        db.flush()
        db.add(OrganizationMembership(
            user_id=viewer.id, organization_id=admin_account['org_id'], role='viewer',
        ))

    with sync_playwright() as playwright, closing(playwright.chromium.launch()) as browser:
        page = browser.new_page()
        sign_in(page, smoke_origin, 'viewer@ppe.example', 'viewer-smoke-password')
        expect(page.get_by_role('link', name='Overview')).to_be_visible()
        expect(page.get_by_role('link', name='Users & Permissions')).to_have_count(0)
        expect(page.get_by_role('link', name='Model Management')).to_have_count(0)

        page.evaluate("location.hash = 'models'")
        expect(page.get_by_role('heading', name='Safety overview')).to_be_visible()

        page.evaluate("location.hash = 'users'")
        expect(page.get_by_role('heading', name='Safety overview')).to_be_visible()
        expect(page.get_by_role('alert')).to_have_text(
            'Admin access is required for this section.')

        page.get_by_role('link', name='PPE Incidents').click()
        expect(page.get_by_role('heading', name='PPE incidents')).to_be_visible()
        expect(page.get_by_text('smoke-violation', exact=True).first).to_be_visible()
        expect(page.get_by_role('button', name='Acknowledge')).to_have_count(0)


def test_session_expiry_clears_dashboard_without_an_api_error(smoke_origin, admin_account):
    with sync_playwright() as playwright, closing(playwright.chromium.launch()) as browser:
        page = browser.new_page()
        page.clock.install()
        page.goto(smoke_origin)
        page.get_by_label('Email').fill(admin_account['email'])
        page.get_by_label('Password').fill(admin_account['password'])
        with page.expect_response(f'{smoke_origin}/api/v1/auth/login') as login:
            page.get_by_role('button', name='Sign in').click()
        assert login.value.status == 200
        expiration = login.value.json()['expires_at']
        camera = page.get_by_text('Smoke Test Camera', exact=True).first
        expect(camera).to_be_visible()

        remaining = page.evaluate('(expiration) => Date.parse(expiration) - Date.now()', expiration)
        assert remaining > 0
        page.clock.fast_forward(int(remaining) + 1000)

        expect(page.get_by_role('heading', name='Sign in to your workspace')).to_be_visible()
        expect(page.get_by_role('alert')).to_have_text('Your session has ended. Sign in again.')
        expect(camera).to_have_count(0)
        expect(page.get_by_text('smoke-violation', exact=True)).to_have_count(0)
        expect(page.get_by_label('Password')).to_have_value('')


def test_admin_manages_accounts_and_reviews_audit(smoke_origin, admin_account):
    account = 'managed@example.com'
    with sync_playwright() as playwright, closing(playwright.chromium.launch()) as browser:
        page = browser.new_page()
        sign_in(page, smoke_origin, admin_account['email'], admin_account['password'])

        page.get_by_role('link', name='Users & Permissions').click()
        expect(page.get_by_role('heading', name='Users and permissions')).to_be_visible()

        page.get_by_label('Email', exact=True).fill(account)
        page.get_by_label('Temporary password').fill('managed-password-123')
        page.locator('form select').select_option('viewer')
        with page.expect_response(
            lambda response: response.url.endswith('/users')
            and response.request.method == 'POST'
        ) as created:
            page.get_by_role('button', name='Create account').click()
        assert created.value.status == 201

        row = page.get_by_role('row').filter(has_text=account)
        expect(row).to_be_visible()
        role_select = row.get_by_label(f'Role for {account}')
        expect(role_select).to_have_value('viewer')

        with page.expect_response(
            lambda response: '/users/' in response.url
            and response.request.method == 'PATCH'
        ) as updated:
            role_select.select_option('operator')
        assert updated.value.status == 200
        expect(role_select).to_have_value('operator')

        with page.expect_response(
            lambda response: '/users/' in response.url
            and response.request.method == 'PATCH'
        ) as disabled:
            row.get_by_role('button', name='Disable').click()
        assert disabled.value.status == 200
        expect(row.get_by_text('Disabled', exact=True)).to_be_visible()

        page.get_by_role('link', name='Audit Log').click()
        expect(page.get_by_role('heading', name='Audit log', level=1)).to_be_visible()
        expect(page.get_by_text('user.create.viewer', exact=True).first).to_be_visible()
        expect(page.get_by_text('user.update.operator', exact=True).first).to_be_visible()
        expect(page.get_by_text(admin_account['email'], exact=True).first).to_be_visible()
