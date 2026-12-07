import hashlib
import secrets
import time
from collections import deque
from datetime import timedelta
from threading import Lock
from typing import Annotated

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api.dependencies import Bearer, get_current_user, now_utc
from app.api.schemas import LoginInput, MembershipOutput, MeOutput, TokenOutput
from app.config import get_settings
from app.db.models import OrganizationMembership, SessionToken, User
from app.db.session import get_db

router = APIRouter(prefix='/auth', tags=['auth'])
password_hasher = PasswordHasher()
NO_STORE = {'Cache-Control': 'no-store'}
MAX_TRACKED_LOGIN_KEYS = 5000
_login_failures: dict[str, deque[float]] = {}
_login_lock = Lock()


def _clock() -> float:
    return time.monotonic()


def reset_login_limits() -> None:
    """Clear the in-process failed-sign-in tracker (tests and operations)."""
    with _login_lock:
        _login_failures.clear()


def _prune(bucket: deque[float], now: float, window: int) -> None:
    while bucket and now - bucket[0] >= window:
        bucket.popleft()


def _login_key(email: str, request: Request) -> str:
    client = request.client.host if request.client else 'unknown'
    return f'{client}|{email}'


def _enforce_login_limit(key: str) -> None:
    settings = get_settings()
    now = _clock()
    with _login_lock:
        bucket = _login_failures.get(key)
        if not bucket:
            return
        _prune(bucket, now, settings.login_failure_window_seconds)
        if len(bucket) >= settings.login_max_failures:
            retry_after = max(
                1, int(settings.login_failure_window_seconds - (now - bucket[0])),
            )
            raise HTTPException(
                429, 'Too many failed sign-in attempts. Try again later.',
                headers={'Retry-After': str(retry_after)},
            )


def _record_failure(key: str) -> None:
    settings = get_settings()
    now = _clock()
    with _login_lock:
        if len(_login_failures) >= MAX_TRACKED_LOGIN_KEYS and key not in _login_failures:
            stalest = min(_login_failures, key=lambda item: _login_failures[item][-1])
            del _login_failures[stalest]
        bucket = _login_failures.setdefault(key, deque())
        _prune(bucket, now, settings.login_failure_window_seconds)
        bucket.append(now)


def _clear_failures(key: str) -> None:
    with _login_lock:
        _login_failures.pop(key, None)


@router.post('/login', response_model=TokenOutput)
def login(
    body: LoginInput,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
):
    email = str(body.email).strip().lower()
    key = _login_key(email, request)
    _enforce_login_limit(key)
    user = db.scalar(select(User).where(User.email == email))
    valid = False
    if user and user.is_active:
        try:
            valid = password_hasher.verify(user.password_hash, body.password)
        except VerificationError:
            valid = False
    if not valid:
        _record_failure(key)
        raise HTTPException(401, 'Invalid credentials')
    _clear_failures(key)
    raw_token = secrets.token_urlsafe(48)
    expires_at = now_utc() + timedelta(hours=get_settings().session_ttl_hours)
    db.add(SessionToken(
        token_hash=hashlib.sha256(raw_token.encode()).hexdigest(),
        user_id=user.id,
        expires_at=expires_at,
    ))
    db.commit()
    response.headers.update(NO_STORE)
    return TokenOutput(access_token=raw_token, expires_at=expires_at)


@router.get('/me', response_model=MeOutput)
def me(
    response: Response,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    memberships = db.scalars(select(OrganizationMembership).where(
        OrganizationMembership.user_id == user.id
    )).all()
    response.headers.update(NO_STORE)
    return MeOutput(id=user.id, email=user.email, memberships=[
        MembershipOutput.model_validate(m) for m in memberships
    ])


@router.post('/logout', status_code=204)
def logout(
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(Bearer)],
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    token_hash = hashlib.sha256(credentials.credentials.encode()).hexdigest()
    db.execute(update(SessionToken).where(
        SessionToken.token_hash == token_hash,
        SessionToken.user_id == user.id,
        SessionToken.revoked_at.is_(None),
    ).values(revoked_at=now_utc()))
    db.commit()
    return Response(status_code=204, headers=NO_STORE)
