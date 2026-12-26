"""Explicit UBIA cloud provider specifications (Ucon and UBox) without cross-portal fallback."""
from collections.abc import Callable, Mapping
from dataclasses import dataclass
import ipaddress
import re
import unicodedata

from ucon_trailcam_smtp.camera import ucon_protocol

DEFAULT_PROVIDER = 'ucon'
PROVIDERS = ('ucon', 'ubox')
MAX_CAMERA_UID_LENGTH = 512

UBOX_LOGIN_ORIGIN = 'https://portal-uni.ubianet.com'
UBOX_LOGIN_PATH = '/api/pub/account/login/v3'
UBOX_DEVICES_PATH = '/api/user/qry/device/list/v2'
UBOX_VERSION = '1.1.372'

# Exact verified HTTPS portal hosts for server-assigned UBox svcloc.api_dn values.
# Investigating additional regional UBIA portal hosts is tracked separately under #65.
UBOX_ALLOWED_API_HOSTS = frozenset((
    'portal-uni.ubianet.com',
    'portal-uni-acc.ubiam.com',
))

_HOSTNAME_RE = re.compile(
    r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?'
    r'(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+'
)


class DisallowedApiHostError(ValueError):
    """Fixed sanitized error raised when a server-assigned API host fails validation."""

    def __init__(self):
        super().__init__('Disallowed cloud API host')


def ubox_headers(uuid: str, token: str | None = None) -> dict[str, str]:
    result = {
        'Content-Type': 'application/json; charset=utf-8',
        'User-Agent': f'ubox/{UBOX_VERSION}',
        'X-UbiaAPI-CallContext': (
            f'source=app&app=ubox&os=android&ver={UBOX_VERSION}&uuid={uuid}&lang=en'
        ),
    }
    if token is not None:
        result['X-Ubia-Auth-UserToken'] = token
    return result


def ubox_login_body(account: str, encoded: str) -> dict[str, object]:
    return {
        'app': 'ubox',
        'app_version': UBOX_VERSION,
        'lang': 'en',
        'device_type': 1,
        'brand': 'Android',
        'account': account,
        'password': encoded,
    }


@dataclass(frozen=True)
class CloudProvider:
    name: str
    display_name: str
    account_env: str
    password_env: str
    login_origin: str
    login_path: str
    devices_path: str
    allowed_api_hosts: frozenset[str]
    allows_assigned_host: bool
    headers_builder: Callable[[str, str | None], dict[str, str]]
    login_body_builder: Callable[[str, str], dict[str, object]]

    @property
    def allowed_origins(self) -> frozenset[str]:
        return frozenset(f'https://{host}' for host in self.allowed_api_hosts) | {self.login_origin}

    def headers(self, uuid: str, token: str | None = None) -> dict[str, str]:
        return self.headers_builder(uuid, token)

    def login_body(self, account: str, encoded: str) -> dict[str, object]:
        return self.login_body_builder(account, encoded)


UCON_PROVIDER = CloudProvider(
    name='ucon',
    display_name='Ucon',
    account_env='UCON_ACCOUNT',
    password_env='UCON_PASSWORD',
    login_origin=ucon_protocol.ORIGIN,
    login_path=ucon_protocol.LOGIN,
    devices_path=ucon_protocol.DEVICES,
    allowed_api_hosts=frozenset(('portal-uni-acc.ubiam.com',)),
    allows_assigned_host=False,
    headers_builder=ucon_protocol.headers,
    login_body_builder=ucon_protocol.login_body,
)

UBOX_PROVIDER = CloudProvider(
    name='ubox',
    display_name='UBox',
    account_env='UBOX_ACCOUNT',
    password_env='UBOX_PASSWORD',
    login_origin=UBOX_LOGIN_ORIGIN,
    login_path=UBOX_LOGIN_PATH,
    devices_path=UBOX_DEVICES_PATH,
    allowed_api_hosts=UBOX_ALLOWED_API_HOSTS,
    allows_assigned_host=True,
    headers_builder=ubox_headers,
    login_body_builder=ubox_login_body,
)

_REGISTRY: dict[str, CloudProvider] = {
    UCON_PROVIDER.name: UCON_PROVIDER,
    UBOX_PROVIDER.name: UBOX_PROVIDER,
}


def get_provider(name: str = DEFAULT_PROVIDER) -> CloudProvider:
    if type(name) is not str or name not in _REGISTRY:
        raise ValueError('Unsupported cloud provider')
    return _REGISTRY[name]


def validate_api_host(host: object, allowed_hosts: frozenset[str]) -> str:
    """Validate a bare ASCII hostname against a fixed allowlist; fail closed on any other value."""
    if (type(host) is not str or not host or len(host) > 253
            or not host.isascii() or host != host.strip()
            or not _HOSTNAME_RE.fullmatch(host)):
        raise DisallowedApiHostError()
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise DisallowedApiHostError()
    normalized = host.lower()
    if normalized not in allowed_hosts:
        raise DisallowedApiHostError()
    return normalized


def validate_api_origin(value: object, allowed_hosts: frozenset[str]) -> str:
    """Validate an assigned HTTPS origin or bare ASCII hostname against a fixed allowlist.

    Live UBox logins return `svcloc.api_dn` with an `https://` prefix (for example
    `https://portal-uni-acc.ubiam.com`). Only exact `https://<host>` or bare `<host>`
    values with no port, path, query, fragment, userinfo, whitespace or IP literal are
    accepted; plaintext `http://` and all other origins fail closed.
    """
    if type(value) is not str or not value or value != value.strip():
        raise DisallowedApiHostError()
    candidate = value[len('https://'):] if value.startswith('https://') else value
    host = validate_api_host(candidate, allowed_hosts)
    return f'https://{host}'


def resolve_api_origin(provider: CloudProvider, login_data: Mapping[str, object]) -> str:
    """Return a validated HTTPS API origin for post-login calls without cross-portal fallback."""
    if not provider.allows_assigned_host:
        return provider.login_origin
    if 'svcloc' not in login_data:
        return provider.login_origin
    svcloc = login_data['svcloc']
    if not isinstance(svcloc, dict):
        raise DisallowedApiHostError()
    if 'api_dn' not in svcloc:
        return provider.login_origin
    return validate_api_origin(svcloc['api_dn'], provider.allowed_api_hosts)


def _valid_raw_uid(uid: object) -> str:
    if (type(uid) is not str or not uid or uid != uid.strip()
            or len(uid) > MAX_CAMERA_UID_LENGTH
            or any(ord(c) < 32 or ord(c) == 127 or c in ('\u2028', '\u2029')
                   or unicodedata.category(c).startswith('C') for c in uid)):
        raise ValueError('Invalid camera UID')
    return uid


def camera_key(provider: str, uid: str) -> str:
    """Return canonical '{provider}:{uid}' queue identity after strict validation."""
    spec = get_provider(provider)
    return f'{spec.name}:{_valid_raw_uid(uid)}'


def split_camera_key(key: str) -> tuple[str, str]:
    """Split a canonical '{provider}:{uid}' queue identity strictly on the first colon."""
    if type(key) is not str or ':' not in key:
        raise ValueError('Invalid canonical camera key')
    provider, uid = key.split(':', 1)
    spec = get_provider(provider)
    return spec.name, _valid_raw_uid(uid)
