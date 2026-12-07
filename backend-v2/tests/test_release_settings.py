import os
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import DEVELOPMENT_DATABASE_URL, Settings
from scripts.ci_checks import disposable_postgres_url

FIXTURE_URL = 'postgresql+psycopg://fixture:synthetic-db-password@database.example.test/ppe_fixture'


@pytest.fixture
def clean_settings_environment(monkeypatch):
    for name in ('APP_ENV', 'DATABASE_URL', 'DATABASE_URL_FILE', 'ENABLE_API_DOCS', 'CORS_ORIGINS'):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_development_default(clean_settings_environment):
    settings = Settings(_env_file=None)
    assert settings.database_url == DEVELOPMENT_DATABASE_URL
    assert settings.app_env == 'development'


def test_production_secret_file_and_serialization(tmp_path, clean_settings_environment):
    source = tmp_path / 'database-url'
    source.write_bytes((FIXTURE_URL + '\r\n').encode())
    clean_settings_environment.setenv('APP_ENV', 'production')
    clean_settings_environment.setenv('DATABASE_URL_FILE', str(source))
    settings = Settings(_env_file=None)
    assert settings.database_url == FIXTURE_URL
    assert FIXTURE_URL not in repr(settings)
    assert 'database_url' not in settings.model_dump()
    assert FIXTURE_URL not in settings.model_dump_json()


def test_inline_production_database_url_is_still_supported(clean_settings_environment):
    settings = Settings(_env_file=None, app_env='production', database_url=FIXTURE_URL,
                        cors_origins=['https://dashboard.example.test'])
    assert settings.database_url == FIXTURE_URL


def test_database_sources_are_unambiguous(tmp_path, clean_settings_environment):
    with pytest.raises(ValidationError, match='Set one of DATABASE_URL or DATABASE_URL_FILE') as error:
        Settings(_env_file=None, database_url=FIXTURE_URL, database_url_file=tmp_path / 'unreadable')
    assert FIXTURE_URL not in str(error.value)


@pytest.mark.parametrize('content', [b'', b'\n', b'x' * 4097, b'one\ntwo', b'\0candidate', b'\xff'])
def test_invalid_database_secret_file_is_rejected(tmp_path, clean_settings_environment, content):
    source = tmp_path / 'database-url'
    source.write_bytes(content)
    with pytest.raises(ValidationError, match='DATABASE_URL_FILE'):
        Settings(_env_file=None, database_url_file=source)


@pytest.mark.parametrize('source_name', ['missing', '.'])
def test_database_secret_file_must_be_readable(tmp_path, clean_settings_environment, source_name):
    with pytest.raises(ValidationError, match='DATABASE_URL_FILE'):
        Settings(_env_file=None, database_url_file=tmp_path / source_name)


@pytest.mark.parametrize(('overrides', 'reason'), [
    ({}, 'development default'),
    ({'database_url': DEVELOPMENT_DATABASE_URL.replace('localhost', 'other.example.test')}, 'development default'),
    ({'database_url': 'sqlite+pysqlite:///:memory:'}, 'using psycopg'),
    ({'database_url': 'invalid-url-with-synthetic-db-password'}, 'valid PostgreSQL database URL'),
    ({'database_url': FIXTURE_URL, 'enable_api_docs': True}, 'public API docs to be disabled'),
    ({'database_url': FIXTURE_URL, 'cors_origins': ['*']}, 'explicit CORS origin allowlist'),
])
def test_production_rejects_unsafe_configuration(clean_settings_environment, overrides, reason):
    with pytest.raises(ValidationError, match=reason) as error:
        Settings(_env_file=None, app_env='prod', **overrides)
    assert 'synthetic-db-password' not in str(error.value)
    assert DEVELOPMENT_DATABASE_URL not in str(error.value)


def test_postgres_api_and_alembic_read_the_same_secret_file(tmp_path):
    raw_url = os.environ.get('PPE_DISPOSABLE_POSTGRES_URL')
    if not raw_url:
        pytest.skip('Set PPE_DISPOSABLE_POSTGRES_URL to the migrated disposable PostgreSQL service')
    url = disposable_postgres_url(raw_url)
    source = tmp_path / 'database-url'
    source.touch(mode=0o600, exist_ok=False)
    source.write_text(url.render_as_string(hide_password=False) + '\n', encoding='utf-8')
    env = os.environ.copy()
    env.pop('DATABASE_URL', None)
    env.update(APP_ENV='production', DATABASE_URL_FILE=str(source), ENABLE_API_DOCS='false', CORS_ORIGINS='[]')
    backend = Path(__file__).resolve().parents[1]
    commands = [
        ['-c', "from fastapi.testclient import TestClient; from app.main import app; "
         "client = TestClient(app); assert client.get('/health/ready').json() == {'status': 'ready'}; "
         "assert client.get('/docs').status_code == 404"],
        ['-m', 'alembic', 'current', '--check-heads'],
    ]
    for command in commands:
        result = subprocess.run([sys.executable, *command], cwd=backend, env=env,
                                timeout=20, capture_output=True)
        assert result.returncode == 0, 'Could not validate disposable PostgreSQL access through the secret file'
