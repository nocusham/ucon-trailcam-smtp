"""Account-scoped UBIA REST API (Ucon and UBox), shared by intake and CLI tools."""
from dataclasses import dataclass
import re
from uuid import uuid4

import httpx
from ucon_trailcam_smtp.camera import ucon_protocol as protocol
from ucon_trailcam_smtp.cloud_providers import (
    DEFAULT_PROVIDER,
    DisallowedApiHostError,
    get_provider,
    resolve_api_origin,
)
from ucon_trailcam_smtp.safe_diagnostics import error_kind
from ucon_trailcam_smtp.camera_selection import SelectionError, select_device


@dataclass(frozen=True)
class ProviderSession:
    provider: str
    headers: dict[str, str]
    api_origin: str


class ApiError(Exception):
    """Contains only a fixed stage label and numeric status, never raw responses."""

    def __init__(self, message, *, stage=None, api_code=None, http_status=None, diagnostic_kind=None):
        super().__init__(message)
        self.stage, self.api_code, self.http_status = stage, api_code, http_status
        self.diagnostic_kind = diagnostic_kind


async def post_json(client, path, headers, body, stage, *, origin=None):
    base = protocol.ORIGIN if origin is None else origin
    try:
        response = await client.post(base + path, headers=headers, json=body)
    except httpx.HTTPError as exc:
        raise ApiError(f'{stage}: transport failure ({error_kind(exc)})', stage=stage,
                       diagnostic_kind=error_kind(exc)) from None
    if response.status_code != 200:
        raise ApiError(f'{stage}: HTTP {response.status_code}', stage=stage, http_status=response.status_code)
    try:
        payload = response.json()
    except ValueError:
        raise ApiError(f'{stage}: invalid JSON', stage=stage, diagnostic_kind='invalid_json') from None
    if not isinstance(payload, dict):
        raise ApiError(f'{stage}: unexpected response shape', stage=stage, diagnostic_kind='invalid_schema')
    if type(payload.get('code')) is not int or payload['code'] != 0:
        code = payload.get('code')
        code = code if type(code) is int else 'unavailable'
        raise ApiError(f'{stage}: API code {code}', stage=stage, api_code=code if type(code) is int else None,
                       diagnostic_kind='api_code' if type(code) is int else 'invalid_schema')
    data = payload.get('data')
    if not isinstance(data, dict):
        raise ApiError(f'{stage}: missing data object', stage=stage, diagnostic_kind='invalid_schema')
    return data


def _post_provider(client, path, headers, body, stage, *, origin):
    if origin == protocol.ORIGIN:
        return post_json(client, path, headers, body, stage)
    return post_json(client, path, headers, body, stage, origin=origin)


def _extract_session(login, fallback_uuid):
    if 'Token' in login and 'token' in login and login['Token'] != login['token']:
        raise ApiError('login: conflicting token fields', stage='login', diagnostic_kind='invalid_schema')
    token = login.get('Token', login.get('token'))
    if not isinstance(token, str) or not re.fullmatch(r'[!-~]+', token):
        raise ApiError('login: missing token', stage='login', diagnostic_kind='invalid_schema')
    raw_uuid = login.get('uuid')
    session_uuid = fallback_uuid if raw_uuid is None else raw_uuid
    if not isinstance(session_uuid, str) or not re.fullmatch(r'[a-zA-Z0-9._-]+', session_uuid):
        raise ApiError('login: invalid session uuid', stage='login', diagnostic_kind='invalid_schema')
    return token, session_uuid


async def open_session(client, account, password, *, provider=DEFAULT_PROVIDER) -> tuple[ProviderSession, list]:
    spec = get_provider(provider)
    app_uuid = str(uuid4())
    login = await _post_provider(
        client,
        spec.login_path,
        spec.headers(app_uuid),
        spec.login_body(account, protocol.encode_password(password)),
        'login',
        origin=spec.login_origin,
    )
    token, session_uuid = _extract_session(login, app_uuid)
    try:
        api_origin = resolve_api_origin(spec, login)
    except DisallowedApiHostError:
        raise ApiError('login: disallowed API host', stage='login', diagnostic_kind='disallowed_host') from None
    session = ProviderSession(spec.name, spec.headers(session_uuid, token), api_origin)
    devices = await list_devices(client, session.headers, provider=spec.name, origin=session.api_origin)
    return session, devices


async def discover_devices(client, account, password, *, provider=DEFAULT_PROVIDER):
    session, devices = await open_session(client, account, password, provider=provider)
    return session.headers, devices


async def list_devices(client, headers, *, provider=None, origin=None):
    if isinstance(headers, ProviderSession):
        if provider is not None and headers.provider != provider:
            raise ApiError('device discovery: provider mismatch', stage='device discovery',
                           diagnostic_kind='disallowed_host')
        spec = get_provider(headers.provider)
        target_origin = headers.api_origin if origin is None else origin
        auth_headers = headers.headers
    else:
        spec = get_provider(DEFAULT_PROVIDER if provider is None else provider)
        target_origin = spec.login_origin if origin is None else origin
        auth_headers = headers
    if target_origin not in spec.allowed_origins:
        raise ApiError('device discovery: disallowed API host', stage='device discovery',
                       diagnostic_kind='disallowed_host')
    return (await _post_provider(client, spec.devices_path, auth_headers, {},
                                 'device discovery', origin=target_origin)).get('infos')


async def authenticate(client, account, password, index, *, camera_uid=None):
    headers, devices = await discover_devices(client, account, password)
    try:
        device = select_device(devices, index, uid=camera_uid)
    except SelectionError as exc:
        raise ApiError(str(exc)) from None
    return headers, device['device_uid']


async def list_cloud_events(client, headers, uid, begin, end):
    result = await post_json(client, protocol.EVENTS, headers,
                             {'device_uids': [uid], 'begin': begin, 'end': end},
                             'cloud event list')
    items = result.get('items')
    if not isinstance(items, list):
        raise ApiError('cloud event list: missing items array', stage='cloud event list', diagnostic_kind='invalid_schema')
    return result
