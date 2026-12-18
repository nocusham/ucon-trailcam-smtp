"""Ucon request format shared by service intake and the read-only account provider."""
import hmac
from base64 import urlsafe_b64encode

ORIGIN = 'https://portal-uni-acc.ubiam.com'
LOGIN = '/api/v3/login'
DEVICES = '/api/v2/user/device_list'
EVENTS = '/api/user/qry/cloudvideo/list/v2'
VERSION = '2.0.10'


def encode_password(password: str) -> str:
    """Ucon wire encoding documented in docs/UBOX_RESEARCH.md. Treat as a secret."""
    digest = hmac.digest(b'', password.encode('utf-8'), 'sha1')
    return urlsafe_b64encode(digest).decode('ascii').replace('=', ',')


def headers(uuid: str, token: str | None = None) -> dict[str, str]:
    result = {
        'Content-Type': 'application/json; charset=utf-8',
        'User-Agent': f'ucon/{VERSION}',
        'X-Ubiaapi-Callcontext': f'source=app&app=ucon&ver={VERSION}&uuid={uuid}&lang=en',
    }
    if token is not None:
        result['X-Ubia-Auth-Usertoken'] = token
    return result


def login_body(account: str, encoded: str) -> dict[str, object]:
    return {'app': 'ucon', 'app_version': VERSION, 'lang': 'en', 'device_type': 1,
            'brand': 'Linux', 'account': account, 'password': encoded}
