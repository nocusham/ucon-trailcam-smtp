"""Ucon account discovery for the internal camera interface.

The application supplies Ucon credentials and schedules calls. This provider
never switches portals, starts a relay or retries a failed request on its own.
"""
import asyncio
import hmac
import re
import time
from base64 import urlsafe_b64encode
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from math import ceil
from uuid import uuid4

import httpx

from .contracts import CameraError, Device, Reader, Reason, Stage

_ORIGIN = 'https://portal-uni-acc.ubiam.com'
_LOGIN = '/api/v3/login'
_DEVICES = '/api/v2/user/device_list'
_EVENTS = '/api/user/qry/cloudvideo/list/v2'
_VERSION = '2.0.10'
_TIMEOUT = 30.0
type ReaderFactory = Callable[[str, str], Reader]


def _encode_password(password: str) -> str:
    """Ucon wire encoding documented in docs/UBOX_RESEARCH.md. Treat as a secret."""
    digest = hmac.digest(b'', password.encode('utf-8'), 'sha1')
    return urlsafe_b64encode(digest).decode('ascii').replace('=', ',')


@dataclass(frozen=True, repr=False)
class _Session:
    token: str
    uuid: str


@dataclass(frozen=True, repr=False)
class PhotoSample:
    """Transient type-1 observations. The caller must strip IDs before recording evidence."""
    photos: tuple[tuple[str, int], ...]
    rejected: int
    other_types: int


async def _post(client: httpx.AsyncClient, path: str, uuid: str, body: dict[str, object],
                token: str | None = None) -> dict[str, object]:
    headers = {
        'Content-Type': 'application/json; charset=utf-8',
        'User-Agent': f'ucon/{_VERSION}',
        'X-Ubiaapi-Callcontext': f'source=app&app=ucon&ver={_VERSION}&uuid={uuid}&lang=en',
    }
    if token is not None:
        headers['X-Ubia-Auth-Usertoken'] = token
    client.cookies.clear()
    response = await client.post(_ORIGIN + path, headers=headers, json=body)
    if path != _LOGIN and response.status_code in (401, 403):
        raise CameraError(Stage.ACCOUNT, Reason.EXPIRED)
    if response.status_code != 200:
        raise CameraError(Stage.ACCOUNT, Reason.FAILED)
    try:
        payload = response.json()
    except ValueError:
        raise CameraError(Stage.ACCOUNT, Reason.INVALID) from None
    if not isinstance(payload, dict) or type(payload.get('code')) is not int:
        raise CameraError(Stage.ACCOUNT, Reason.INVALID)
    if path == _LOGIN and payload['code'] == 20005:
        raise CameraError(Stage.ACCOUNT, Reason.LOGIN_BLOCKED)
    if payload['code'] != 0:
        raise CameraError(Stage.ACCOUNT, Reason.FAILED)
    data = payload.get('data')
    if not isinstance(data, dict):
        raise CameraError(Stage.ACCOUNT, Reason.INVALID)
    return data


def _bind_reader(uid: str, passwords: dict[str, str | None],
                 factory: ReaderFactory | None) -> Callable[[], Reader]:
    """Bind only this snapshot. Clearing it revokes old factories and drops passwords."""
    def new_reader() -> Reader:
        if uid not in passwords:
            raise CameraError(Stage.OPEN, Reason.EXPIRED)
        password = passwords[uid]
        if password is None:
            raise CameraError(Stage.OPEN, Reason.AMBIGUOUS)
        if not password:
            raise CameraError(Stage.OPEN, Reason.MISSING)
        if factory is None:
            raise CameraError(Stage.OPEN, Reason.UNAVAILABLE)
        return factory(uid, password)

    return new_reader


class UconAccount:
    """One account with reusable authorization and a per-instance request cooldown."""

    def __init__(self, values: Mapping[str, str], *, reader_factory: ReaderFactory | None = None,
                 transport_factory: Callable[[], httpx.AsyncBaseTransport] | None = None,
                 clock: Callable[[], float] = time.monotonic):
        account = values.get('UCON_ACCOUNT')
        password = values.get('UCON_PASSWORD')
        if (not isinstance(account, str) or not account.strip()
                or not isinstance(password, str) or not password):
            raise CameraError(Stage.ACCOUNT, Reason.MISSING)
        self._account = account.strip()
        self._encoded = _encode_password(password)
        self._factory = reader_factory
        self._transport_factory = transport_factory
        self._clock = clock
        self.observe: Callable[[str], None] | None = None
        self._lock = asyncio.Lock()
        self._session: _Session | None = None
        self._passwords: dict[str, str | None] = {}
        self._readings: dict[str, tuple[int | None, int | None]] = {}
        self._blocked = False
        self._delay = 0
        self._next_due = 0.0

    @property
    def retry_after(self) -> int | None:
        """Seconds to wait, or None after an explicit login rejection."""
        if self._blocked:
            return None
        return max(0, ceil(self._next_due - self._clock()))

    async def _login(self, client: httpx.AsyncClient) -> _Session:
        local_uuid = str(uuid4())
        data = await _post(client, _LOGIN, local_uuid, {
            'app': 'ucon', 'app_version': _VERSION, 'lang': 'en', 'device_type': 1,
            'brand': 'Linux', 'account': self._account, 'password': self._encoded,
        })
        token = data.get('Token', data.get('token'))
        uuid = data.get('uuid', local_uuid)
        if (not isinstance(token, str) or not re.fullmatch(r'[!-~]+', token)
                or data.get('token', token) != token
                or not isinstance(uuid, str) or not re.fullmatch(r'[a-zA-Z0-9._-]+', uuid)):
            raise CameraError(Stage.ACCOUNT, Reason.INVALID)
        return _Session(token, uuid)

    def _devices(self, data: dict[str, object]) -> tuple[Device, ...]:
        infos = data.get('infos')
        if not isinstance(infos, list):
            raise CameraError(Stage.ACCOUNT, Reason.INVALID)
        devices = []
        passwords: dict[str, str | None] = {}
        readings: dict[str, tuple[int | None, int | None]] = {}
        for info in infos:
            if not isinstance(info, dict):
                raise CameraError(Stage.ACCOUNT, Reason.INVALID)
            uid = info.get('device_uid')
            if not isinstance(uid, str) or not uid or uid != uid.strip():
                raise CameraError(Stage.ACCOUNT, Reason.INVALID)
            name = info.get('device_name')
            password = info.get('device_pwd')
            # Keep duplicates visible to select_device and refuse either factory.
            if uid in passwords:
                passwords[uid] = None
                readings.pop(uid, None)
            else:
                passwords[uid] = password if isinstance(password, str) else ''
                info_data = info.get('dynamic_info')
                if isinstance(info_data, dict) and info_data.get('device_uid', uid) == uid:
                    battery, signal = info_data.get('battery'), info_data.get('signal')
                    readings[uid] = (battery if type(battery) is int and 0 <= battery <= 100 else None,
                                     signal if type(signal) is int and 0 <= signal <= 255 else None)
            devices.append(Device(uid, _bind_reader(uid, passwords, self._factory),
                                  name if isinstance(name, str) else ''))
        self._passwords = passwords
        self._readings = readings
        return tuple(devices)

    def readings(self, uid: str) -> tuple[int | None, int | None]:
        """Battery and raw signal from the latest unique device record, without extra I/O."""
        return self._readings.get(uid, (None, None))

    async def _query(self, path: str, body: dict[str, object]) -> dict[str, object]:
        try:
            transport = self._transport_factory() if self._transport_factory else None
            async with (asyncio.timeout(_TIMEOUT),
                        httpx.AsyncClient(transport=transport, timeout=_TIMEOUT,
                                          trust_env=False, follow_redirects=False) as client):
                if self._session is None:
                    if self.observe:
                        self.observe('login')
                    self._session = await self._login(client)
                elif self.observe:
                    self.observe('reuse')
                if self.observe:
                    self.observe('devices' if path == _DEVICES else 'events')
                return await _post(client, path, self._session.uuid, body, self._session.token)
        except (TimeoutError, httpx.TimeoutException):
            raise CameraError(Stage.ACCOUNT, Reason.TIMEOUT) from None
        except (httpx.HTTPError, httpx.InvalidURL):
            raise CameraError(Stage.ACCOUNT, Reason.FAILED) from None

    def _check_due(self) -> None:
        if self._blocked:
            raise CameraError(Stage.ACCOUNT, Reason.LOGIN_BLOCKED)
        if self.retry_after:
            raise CameraError(Stage.ACCOUNT, Reason.BACKOFF)

    def _failed(self, reason: Reason) -> None:
        if reason == Reason.LOGIN_BLOCKED:
            self._blocked = True
            return
        if reason == Reason.EXPIRED:
            self._session = None
            self._passwords.clear()
            self._readings.clear()
        self._delay = min(900, 2 * self._delay) if self._delay else 120
        self._next_due = self._clock() + self._delay

    async def photo_sample(self, uid: str, begin: int, end: int) -> PhotoSample:
        """One bounded, inclusive observation for an already discovered device."""
        async with self._lock:
            self._check_due()
            if self._session is None or uid not in self._passwords:
                raise CameraError(Stage.SELECT, Reason.MISSING)
            if self._passwords[uid] is None:
                raise CameraError(Stage.SELECT, Reason.AMBIGUOUS)
            if (type(begin) is not int or type(end) is not int or not 0 < begin < end
                    or end - begin > 3600):
                raise CameraError(Stage.ACCOUNT, Reason.INVALID)
            try:
                data = await self._query(_EVENTS, {'device_uids': [uid], 'begin': begin, 'end': end})
                items = data.get('items')
                if not isinstance(items, list):
                    raise CameraError(Stage.ACCOUNT, Reason.INVALID)
            except CameraError as error:
                self._failed(error.reason)
                raise
            photos: list[tuple[str, int]] = []
            rejected = other = 0
            for item in items:
                if (not isinstance(item, dict) or item.get('uid', item.get('device_uid')) != uid
                        or item.get('device_uid', uid) != uid or type(item.get('type')) is not int):
                    rejected += 1
                    continue
                if item['type'] != 1:
                    other += 1
                    continue
                key, stamp = item.get('itemid'), item.get('et_utc')
                if (type(stamp) is not int or not begin <= stamp <= end
                        or not isinstance(key, str) or not key.strip() or len(key) > 512):
                    rejected += 1
                    continue
                photos.append((key, stamp))
            return PhotoSample(tuple(photos), rejected, other)

    async def discover(self) -> tuple[Device, ...]:
        """Refresh the device list once. A failed refresh never serves stale devices."""
        async with self._lock:
            self._check_due()
            self._passwords.clear()
            self._readings.clear()
            try:
                devices = self._devices(await self._query(_DEVICES, {}))
            except CameraError as error:
                self._failed(error.reason)
                raise
            self._delay = 0
            self._next_due = 0.0
            return devices
