"""Authorize human camera reads and forward to a separate loopback media service."""

import asyncio
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user, require_org_role
from app.config import get_settings
from app.contracts.media_preview import MAX_PREVIEW_BYTES, CameraMediaStatus
from app.db.models import Camera, Site, User
from app.db.session import get_db

router = APIRouter(prefix='/organizations/{organization_id}/cameras', tags=['camera media'])
READ_HEADERS = {'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'}
STREAM_HEADERS = {
    **READ_HEADERS,
    'Cache-Control': 'no-store, no-transform',
    'X-Accel-Buffering': 'no',
}


class WebRtcOffer(BaseModel):
    model_config = ConfigDict(extra='forbid')

    sdp: str = Field(min_length=1, max_length=100_000)
    type: Literal['offer'] = 'offer'


def get_camera(organization_id: str, camera_id: UUID, user: Annotated[User, Depends(get_current_user)],
               db: Annotated[Session, Depends(get_db)]):
    require_org_role(db, user, organization_id)
    camera = db.scalar(select(Camera).join(Site).where(
        Camera.id == str(camera_id), Site.organization_id == organization_id,
    ))
    if camera is None:
        raise HTTPException(404, 'Camera not found')
    return camera


def gateway_endpoint() -> tuple[httpx.URL, str]:
    settings = get_settings()
    try:
        origin = httpx.URL(settings.media_gateway_origin)
        if (origin.scheme != 'http' or origin.host != '127.0.0.1' or origin.port is None
                or origin.userinfo or origin.path not in ('', '/') or origin.query or origin.fragment):
            raise ValueError('Expected loopback media service')
        with Path(settings.media_gateway_token_file).open(encoding='ascii') as source:
            token = source.read(258).rstrip('\r\n')
        if not 32 <= len(token) <= 256 or any(not 33 <= ord(char) <= 126 for char in token):
            raise ValueError('Invalid media service credential')
    except (OSError, ValueError):
        raise HTTPException(503, 'Camera media unavailable') from None
    return origin, token


def whep_endpoint() -> httpx.URL | None:
    raw = get_settings().media_webrtc_whep_url
    if not raw:
        return None
    try:
        url = httpx.URL(raw)
        if (url.scheme != 'http' or url.host != '127.0.0.1' or url.port is None
                or url.userinfo or url.query or url.fragment or not url.path.endswith('/whep')):
            raise ValueError('Expected loopback WHEP endpoint')
    except ValueError:
        raise HTTPException(503, 'Camera stream unavailable') from None
    return url


async def gateway_read(camera: Camera, resource: str, content_type: str, limit: int) -> bytes | None:
    origin, token = gateway_endpoint()
    try:
        async with asyncio.timeout(4), httpx.AsyncClient(base_url=origin, trust_env=False,
                                                          follow_redirects=False, timeout=3) as client:
            async with client.stream(
                'GET', f'/internal/v1/cameras/{UUID(camera.id)}/{resource}',
                params={'stream_ref': camera.stream_ref},
                headers={'Authorization': f'Bearer {token}', 'Accept-Encoding': 'identity'},
            ) as response:
                if response.status_code == 404:
                    return None
                if (response.status_code != 200 or response.headers.get('content-type') != content_type
                        or response.headers.get('content-encoding', 'identity') != 'identity'):
                    raise ValueError('Invalid media service response')
                data = bytearray()
                async for chunk in response.aiter_raw(chunk_size=65536):
                    if len(data) + len(chunk) > limit:
                        raise ValueError('Oversize media response')
                    data.extend(chunk)
                return bytes(data)
    except (httpx.HTTPError, OSError, TimeoutError, ValueError):
        raise HTTPException(503, 'Camera media unavailable') from None


@router.get('/{camera_id}/media/status', response_model=CameraMediaStatus)
async def camera_status(camera: Annotated[Camera, Depends(get_camera)], response: Response):
    response.headers.update(READ_HEADERS)
    if not camera.enabled:
        return CameraMediaStatus(state='disabled')
    if not get_settings().media_gateway_origin:
        return CameraMediaStatus(state='not_monitored')
    data = await gateway_read(camera, 'status', 'application/json', 4096)
    if data is None:
        return CameraMediaStatus(state='not_monitored')
    try:
        return CameraMediaStatus.model_validate_json(data, strict=True)
    except ValueError:
        raise HTTPException(503, 'Camera media unavailable') from None


@router.get('/{camera_id}/media/preview', response_class=Response,
            responses={200: {'content': {'video/mp4': {}}}})
async def camera_preview(camera: Annotated[Camera, Depends(get_camera)]):
    if not camera.enabled or not get_settings().media_gateway_origin:
        raise HTTPException(503, 'Camera preview unavailable')
    data = await gateway_read(camera, 'preview', 'video/mp4', MAX_PREVIEW_BYTES)
    if not data or data[4:8] != b'ftyp':
        raise HTTPException(503, 'Camera preview unavailable')
    return Response(data, media_type='video/mp4', headers=READ_HEADERS)


@router.get('/{camera_id}/media/overlay')
async def camera_overlay(camera: Annotated[Camera, Depends(get_camera)]):
    if not camera.enabled or not get_settings().media_gateway_origin:
        raise HTTPException(503, 'Camera overlay unavailable')
    data = await gateway_read(camera, 'overlay', 'application/json', 128 * 1024)
    if data is None:
        raise HTTPException(503, 'Camera overlay unavailable')
    return Response(data, media_type='application/json', headers=READ_HEADERS)


@router.get('/{camera_id}/media/stream', response_class=StreamingResponse,
            responses={200: {'content': {'multipart/x-mixed-replace': {}}}})
async def camera_stream(camera: Annotated[Camera, Depends(get_camera)]):
    if not camera.enabled or not get_settings().media_gateway_origin:
        raise HTTPException(503, 'Camera stream unavailable')
    origin, token = gateway_endpoint()
    client = httpx.AsyncClient(base_url=origin, trust_env=False, follow_redirects=False,
                               timeout=httpx.Timeout(10, read=None))
    request = client.build_request(
        'GET', f'/internal/v1/cameras/{UUID(camera.id)}/stream',
        params={'stream_ref': camera.stream_ref},
        headers={'Authorization': f'Bearer {token}', 'Accept-Encoding': 'identity'},
    )
    try:
        response = await client.send(request, stream=True)
    except httpx.HTTPError:
        await client.aclose()
        raise HTTPException(503, 'Camera stream unavailable') from None
    content_type = response.headers.get('content-type', '')
    if response.status_code != 200 or not content_type.startswith('multipart/x-mixed-replace'):
        await response.aclose()
        await client.aclose()
        raise HTTPException(503, 'Camera stream unavailable')

    async def relay():
        try:
            async for chunk in response.aiter_raw():
                yield chunk
        finally:
            await response.aclose()
            await client.aclose()

    return StreamingResponse(
        relay(), media_type='multipart/x-mixed-replace; boundary=frame',
        headers={**STREAM_HEADERS, 'Connection': 'keep-alive'},
    )


@router.post('/{camera_id}/media/webrtc')
async def camera_webrtc(
    camera: Annotated[Camera, Depends(get_camera)],
    body: WebRtcOffer,
):
    if not camera.enabled:
        raise HTTPException(503, 'Camera stream unavailable')
    whep = whep_endpoint()
    if whep is not None:
        try:
            async with asyncio.timeout(20), httpx.AsyncClient(
                trust_env=False, timeout=15,
            ) as client:
                reply = await client.post(
                    str(whep), content=body.sdp.encode('utf-8'),
                    headers={'Content-Type': 'application/sdp'},
                )
                reply.raise_for_status()
                answer = reply.text
        except (httpx.HTTPError, OSError, TimeoutError, ValueError):
            raise HTTPException(503, 'Camera stream unavailable') from None
        if not answer.lstrip().startswith('v='):
            raise HTTPException(503, 'Camera stream unavailable')
        return {'sdp': answer, 'type': 'answer'}
    if not get_settings().media_gateway_origin:
        raise HTTPException(503, 'Camera stream unavailable')
    origin, token = gateway_endpoint()
    try:
        async with asyncio.timeout(20), httpx.AsyncClient(
            base_url=origin, trust_env=False, follow_redirects=False, timeout=15,
        ) as client:
            response = await client.post(
                f'/internal/v1/cameras/{UUID(camera.id)}/webrtc',
                params={'stream_ref': camera.stream_ref},
                headers={'Authorization': f'Bearer {token}'},
                json=body.model_dump(),
            )
            response.raise_for_status()
            answer = response.json()
    except (httpx.HTTPError, OSError, TimeoutError, ValueError):
        raise HTTPException(503, 'Camera stream unavailable') from None
    if (not isinstance(answer, dict) or answer.get('type') != 'answer'
            or not isinstance(answer.get('sdp'), str)):
        raise HTTPException(503, 'Camera stream unavailable')
    return answer
