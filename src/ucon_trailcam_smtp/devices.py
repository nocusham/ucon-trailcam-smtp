"""List Ucon account cameras and stable UIDs for initial setup; no relay or SMTP."""
import argparse
import asyncio
import datetime as dt
import json
import logging
import re
import sys
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

from ucon_trailcam_smtp.camera_smtp import named_zone
from ucon_trailcam_smtp.camera_telemetry import device_info, flag, integer
from ucon_trailcam_smtp.local_credentials import CredentialError
from ucon_trailcam_smtp.mail_subject import DEFAULT_TIMEZONE
from ucon_trailcam_smtp.safe_diagnostics import cloud_fields, error_fields

MAX_UID_LENGTH = 512
MAX_ALIAS_LENGTH = 64
MAX_TIMESTAMP = 4102444800

_ANSI_ESCAPE = re.compile(
    r'\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])'
)
_UMLAUT_TRANSLATION = str.maketrans({
    'ä': 'ae', 'ö': 'oe', 'ü': 'ue',
    'Ä': 'Ae', 'Ö': 'Oe', 'Ü': 'Ue',
    'ß': 'ss',
})
_CREDENTIAL_MESSAGES = frozenset((
    'Configured credential file does not exist',
    'Cannot safely open credential file',
    'Credential file must be owned by the process user and have mode 400 or 600',
    'Credential file too large',
    'Cannot read credential file',
    'Invalid or duplicate credential file entry',
))

SINGLE_CLIENT_REMINDER = (
    'Reminder: Stop any running worker and close the Ucon app before running '
    'this command (strictly one active client per Ucon account).'
)
PRIVACY_REMINDER = (
    'Keep this output private; device UIDs and camera names are '
    'account-specific and must not be published.'
)
TOML_REVIEW_REMINDER = (
    'Review aliases, camera_timezone and [[cameras.smtp_routes]] placeholders '
    'before setting enabled = true.'
)


class DeviceListError(ValueError):
    """Fixed sanitized guidance for malformed or ambiguous cloud device lists."""

    def __init__(self, guidance):
        self.guidance = guidance
        super().__init__(guidance)


class MissingCredentialsError(ValueError):
    """Raised when required Ucon credentials are unavailable."""


@dataclass(frozen=True)
class DeviceRecord:
    uid: str
    raw_name: str
    display_name: str
    online_state: str | None = None
    battery: int | None = None
    signal: int | None = None
    charging: int | None = None
    low_power: int | None = None
    latest_active_utc: int | None = None


def _is_forbidden_char(char):
    code = ord(char)
    return (code < 32 or code == 127 or char in ('\u2028', '\u2029')
            or unicodedata.category(char).startswith('C'))


def sanitize_text(value):
    """Strip ANSI escape sequences and control characters; collapse to one line."""
    if not isinstance(value, str):
        return ''
    text = _ANSI_ESCAPE.sub('', value)
    parts = []
    for char in text:
        if char.isspace():
            parts.append(' ')
        elif not _is_forbidden_char(char):
            parts.append(char)
    return ' '.join(''.join(parts).split())


def validate_uid(value):
    if (not isinstance(value, str) or not value or value != value.strip()
            or len(value) > MAX_UID_LENGTH
            or any(_is_forbidden_char(char) for char in value)):
        raise DeviceListError('Device discovery returned an invalid or missing device UID')
    return value


def _online_state(value):
    if isinstance(value, str) and len(value) <= 3 and value.isascii() and value.isdigit():
        return value
    return None


def parse_devices(devices, *, now=None):
    """Extract only allowlisted device fields and fail closed on invalid or duplicate UIDs."""
    if not isinstance(devices, list):
        raise DeviceListError('Device discovery returned an invalid device list')
    upper_time = min(now, MAX_TIMESTAMP) if type(now) is int and now > 0 else MAX_TIMESTAMP
    records = []
    seen_uids = set()
    for entry in devices:
        if not isinstance(entry, dict):
            raise DeviceListError('Device discovery returned an invalid device entry')
        uid = validate_uid(entry.get('device_uid'))
        if uid in seen_uids:
            raise DeviceListError('Device discovery returned duplicate device UIDs')
        seen_uids.add(uid)
        raw_name = sanitize_text(entry.get('device_name'))
        display_name = raw_name or '(unnamed)'
        info = device_info(entry, uid) or {}
        records.append(DeviceRecord(
            uid=uid,
            raw_name=raw_name,
            display_name=display_name,
            online_state=_online_state(info.get('online_state')),
            battery=integer(info.get('battery'), 0, 100),
            signal=integer(info.get('signal'), 0, 255),
            charging=flag(info.get('is_battery_charging')),
            low_power=flag(info.get('is_low_power')),
            latest_active_utc=integer(info.get('latest_active_utc'), 1, upper_time),
        ))
    return tuple(records)


def sanitize_alias(name, index):
    """Convert a device name to a valid [A-Za-z0-9_-]{1,64} camera alias base."""
    text = sanitize_text(name).translate(_UMLAUT_TRANSLATION)
    folded = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode('ascii')
    slug = re.sub(r'[^A-Za-z0-9_-]+', '-', folded.lower())
    slug = re.sub(r'-{2,}', '-', slug).strip('-_')
    slug = slug[:MAX_ALIAS_LENGTH].rstrip('-_')
    return slug or f'camera-{index}'


def unique_aliases(records):
    """Assign deterministic, collision-free aliases valid for camera_smtp.load_profiles."""
    aliases = []
    used = set()
    for index, record in enumerate(records, start=1):
        base = sanitize_alias(record.raw_name, index)
        candidate = base
        suffix_number = 2
        while candidate in used:
            suffix = f'-{suffix_number}'
            prefix = base[:MAX_ALIAS_LENGTH - len(suffix)].rstrip('-_') or 'camera'
            candidate = prefix + suffix
            suffix_number += 1
        used.add(candidate)
        aliases.append(candidate)
    return tuple(aliases)


def format_timestamp(stamp, timezone=DEFAULT_TIMEZONE):
    if type(stamp) is not int or not 1 <= stamp <= MAX_TIMESTAMP:
        return '-'
    local = dt.datetime.fromtimestamp(stamp, ZoneInfo(timezone))
    zone_label = local.tzname() or local.strftime('%z')
    return f'{local:%Y-%m-%d %H:%M:%S} {zone_label}'


def format_battery(record):
    value = f'{record.battery}%' if record.battery is not None else '-'
    flags = []
    if record.charging == 1:
        flags.append('charging')
    if record.low_power == 1:
        flags.append('low_power')
    if flags:
        return f'{value} ({", ".join(flags)})'
    return value


def format_table(records, *, timezone=DEFAULT_TIMEZONE):
    lines = [f'Ucon account cameras ({len(records)} found; tz={timezone}):']
    if not records:
        lines.append('No cameras found in this Ucon account.')
    else:
        headers = ('NAME', 'UID', 'ONLINE', 'BATTERY', 'SIGNAL', 'LAST_ACTIVE')
        rows = [
            (
                record.display_name,
                record.uid,
                record.online_state if record.online_state is not None else '-',
                format_battery(record),
                str(record.signal) if record.signal is not None else '-',
                format_timestamp(record.latest_active_utc, timezone),
            )
            for record in records
        ]
        widths = [max(len(headers[col]), *(len(row[col]) for row in rows)) for col in range(len(headers))]
        lines.append('')
        lines.append('  '.join(headers[col].ljust(widths[col]) if col < len(headers) - 1 else headers[col]
                               for col in range(len(headers))))
        for row in rows:
            lines.append('  '.join(row[col].ljust(widths[col]) if col < len(row) - 1 else row[col]
                                   for col in range(len(row))))
    lines.extend(('', SINGLE_CLIENT_REMINDER, PRIVACY_REMINDER))
    if records:
        lines.append('Tip: Pass --toml to print schema-2 [[cameras]] templates with enabled = false.')
    return '\n'.join(lines) + '\n'


def _toml_string(value):
    return json.dumps(value, ensure_ascii=False)


def format_toml(records):
    """Render schema-2 [[cameras]] configuration templates with enabled = false."""
    if not records:
        return ''
    aliases = unique_aliases(records)
    blocks = []
    for record, alias in zip(records, aliases):
        blocks.append('\n'.join((
            '[[cameras]]',
            f'# Ucon device name: {record.display_name}',
            f'name = {_toml_string(alias)}',
            f'uid = {_toml_string(record.uid)}',
            'enabled = false',
            '',
            '[cameras.download]',
            'reader = "native"',
            '# Confirm the actual camera clock IANA time zone before enabling.',
            f'camera_timezone = {_toml_string(DEFAULT_TIMEZONE)}',
            '',
            '[cameras.image_footer]',
            'enabled = false',
            '',
            '[[cameras.smtp_routes]]',
            'name = "archiv"',
            'enabled = true',
            'host = "smtp.example.invalid"',
            'port = 587',
            'security = "starttls"',
            'from = "sender@example.invalid"',
            'to = "recipient@example.invalid"',
            'username = "sender@example.invalid"',
            'password_env = "SMTP_PASSWORD"',
            'mode = "single"',
            'limit = 1',
            '',
            '# Optional second destination (Revierwelt uses unencrypted SMTP on port 5025).',
            '# Uncomment only after setting a unique @revierwelt.de recipient for this camera.',
            '# [[cameras.smtp_routes]]',
            '# name = "revierwelt"',
            '# enabled = true',
            '# host = "smtp.revierwelt.de"',
            '# port = 5025',
            '# security = "none"',
            '# from = "cam@revierwelt.de"',
            '# to = "REPLACE_WITH_DEVICE@revierwelt.de"',
            '# username = "cam@revierwelt.de"',
            '# password = "mail"',
            '# mode = "single"',
            '# limit = 1',
            '# image_footer = { enabled = true }',
        )))
    return '\n\n'.join(blocks) + '\n'


def toml_notices(count):
    lines = []
    if count == 0:
        lines.append('No cameras found in this Ucon account.')
    lines.extend((SINGLE_CLIENT_REMINDER, PRIVACY_REMINDER))
    if count > 0:
        lines.append(TOML_REVIEW_REMINDER)
    return '\n'.join(lines) + '\n'


def _credential_error_message(exc):
    message = str(exc)
    if message in _CREDENTIAL_MESSAGES:
        return message
    return 'Invalid or unreadable credential file'


def load_ucon_credentials(secrets_file=None, *, interactive=None, prompt_stream=None):
    from ucon_trailcam_smtp.ucon_auth import read_credentials

    if interactive is None:
        isatty = getattr(sys.stdin, 'isatty', None)
        interactive = bool(isatty and isatty())
    try:
        return read_credentials(interactive=interactive, path=secrets_file,
                                prompt_stream=prompt_stream)
    except CredentialError:
        raise
    except ValueError:
        raise MissingCredentialsError('Account and password are required') from None


async def fetch_devices(account, password, *, transport=None):
    import httpx
    from ucon_trailcam_smtp.cloud_api import discover_devices

    client_options = {'transport': transport} if transport is not None else {}
    async with httpx.AsyncClient(timeout=30, follow_redirects=False, **client_options) as client:
        _, devices = await discover_devices(client, account, password)
        return devices


async def run(args, *, out=None, err=None, now=None, discover=None, interactive=None):
    from ucon_trailcam_smtp.cloud_api import ApiError

    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    if not named_zone(args.tz):
        err.write('Devices stopped: --tz must be a valid IANA time zone name such as Europe/Berlin.\n')
        return 1
    try:
        account, password = load_ucon_credentials(
            args.secrets_file, interactive=interactive, prompt_stream=err)
    except CredentialError as exc:
        err.write(f'Devices stopped: {_credential_error_message(exc)}.\n')
        return 1
    except EOFError:
        err.write('Devices stopped: cancelled while reading credentials.\n')
        return 1
    except MissingCredentialsError:
        err.write('Devices stopped: UCON_ACCOUNT and UCON_PASSWORD are required '
                  '(use --secrets-file, UCON_SECRETS_FILE, environment variables, '
                  'or an interactive terminal).\n')
        return 1
    try:
        devices = await (fetch_devices(account, password) if discover is None
                         else discover(account, password))
        current = int(time.time()) if now is None else now
        records = parse_devices(devices, now=current)
    except ApiError as exc:
        err.write(f'Devices stopped: cloud request failed ({cloud_fields(exc)}).\n')
        return 1
    except DeviceListError as exc:
        err.write(f'Devices stopped: {exc.guidance}.\n')
        return 1
    except Exception as exc:
        err.write(f'Devices stopped: {error_fields(exc)}.\n')
        return 1
    if args.toml:
        content = format_toml(records)
        if content:
            out.write(content)
        err.write(toml_notices(len(records)))
    else:
        out.write(format_table(records, timezone=args.tz))
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        description=__doc__,
        allow_abbrev=False,
        epilog='Stop any running worker and close the Ucon app before running; keep output private.',
    )
    parser.add_argument(
        '--secrets-file', type=Path, default=None,
        help='Private KEY=value credential file (mode 400 or 600); overrides UCON_SECRETS_FILE',
    )
    parser.add_argument(
        '--toml', action='store_true',
        help='Print schema-2 [[cameras]] configuration templates to stdout (enabled = false)',
    )
    parser.add_argument(
        '--tz', default=DEFAULT_TIMEZONE,
        help='IANA time zone for last_active display (default: Europe/Berlin)',
    )
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not named_zone(args.tz):
        parser.error('--tz must be a valid IANA time zone name such as Europe/Berlin')
    logging.disable(logging.CRITICAL)
    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        sys.stderr.write(f'Devices stopped: {error_fields(exc)}.\n')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
