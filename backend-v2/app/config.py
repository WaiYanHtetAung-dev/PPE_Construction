from functools import lru_cache
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

DEVELOPMENT_DATABASE_PASSWORD = 'local_dev_password_change_me'
DEVELOPMENT_DATABASE_URL = (
    f'postgresql+psycopg://ppe:{DEVELOPMENT_DATABASE_PASSWORD}@localhost:5432/ppe'
)
MAX_DATABASE_URL_BYTES = 4096


def database_url_from_file(path: Path) -> str:
    try:
        if not path.is_file():
            raise ValueError('DATABASE_URL_FILE must refer to a readable file')
        with path.open('rb') as source:
            raw = source.read(MAX_DATABASE_URL_BYTES + 1)
        value = raw.decode('utf-8').rstrip('\r\n')
    except (OSError, UnicodeError):
        raise ValueError('Could not read DATABASE_URL_FILE') from None
    if len(raw) > MAX_DATABASE_URL_BYTES or not value or any(char in value for char in ('\r', '\n', '\0')):
        raise ValueError('DATABASE_URL_FILE must contain one nonempty database URL of at most 4096 bytes')
    return value


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', extra='ignore', hide_input_in_errors=True)

    database_url: str = Field(default=DEVELOPMENT_DATABASE_URL, repr=False, exclude=True)
    database_url_file: Path | None = None
    app_env: str = 'development'
    enable_api_docs: bool = False
    cors_origins: list[str] = Field(default_factory=list)
    session_ttl_hours: int = Field(default=12, ge=1, le=168)
    login_max_failures: int = Field(default=5, ge=1, le=100)
    login_failure_window_seconds: int = Field(default=300, ge=1, le=86400)
    model_artifact_namespace: str = ''
    media_gateway_origin: str = ''
    media_gateway_token_file: str = ''
    media_webrtc_whep_url: str = ''
    detection_source: str = 'rtsp'
    detection_gateway_origin: str = ''
    detection_gateway_token_file: str = ''
    detector_settings_file: str = 'detector-settings.json'
    detection_enabled: bool = False
    detection_python: str = ''
    detection_camera_url_file: str = ''
    detection_model_path: str = ''
    detection_model_dir: str = ''
    detection_ingest_url: str = ''
    detection_ingest_token_file: str = ''
    detection_evidence_dir: str = ''
    detection_log_file: str = ''
    detection_max_workers: int = Field(default=8, ge=1, le=64)

    @model_validator(mode='before')
    @classmethod
    def load_database_url_file(cls, data):
        if not isinstance(data, dict) or data.get('database_url_file') is None:
            return data
        if 'database_url' in data:
            raise ValueError('Set one of DATABASE_URL or DATABASE_URL_FILE')
        path = data['database_url_file']
        if not isinstance(path, (str, Path)):
            raise ValueError('DATABASE_URL_FILE must be a file path')
        return {**data, 'database_url': database_url_from_file(Path(path))}

    @model_validator(mode='after')
    def validate_production_settings(self) -> 'Settings':
        if self.detection_source not in {'rtsp', 'gateway'}:
            raise ValueError('DETECTION_SOURCE must be rtsp or gateway')
        if self.app_env.strip().lower() not in {'production', 'prod'}:
            return self
        try:
            url = make_url(self.database_url)
        except (ArgumentError, ValueError):
            raise ValueError('Production requires a valid PostgreSQL database URL') from None
        if url.drivername != 'postgresql+psycopg' or not url.database:
            raise ValueError('Production requires a PostgreSQL database URL using psycopg')
        if url.password == DEVELOPMENT_DATABASE_PASSWORD:
            raise ValueError('Production requires a database credential distinct from the development default')
        if self.enable_api_docs:
            raise ValueError('Production requires public API docs to be disabled')
        if '*' in self.cors_origins:
            raise ValueError('Production requires an explicit CORS origin allowlist')
        return self


@lru_cache

def get_settings() -> Settings:
    return Settings()
