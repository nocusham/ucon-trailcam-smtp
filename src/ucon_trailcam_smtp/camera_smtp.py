"""Explicit per-camera SMTP routing test; no cloud or camera access."""
import argparse
import datetime as dt
import re
import sqlite3
import time
import tomllib
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ucon_trailcam_smtp import queue_schema, route_state
from ucon_trailcam_smtp.cloud_providers import DEFAULT_PROVIDER, camera_key, get_provider
from ucon_trailcam_smtp.history_receipts import camera_uncertain
from ucon_trailcam_smtp.local_credentials import read_secret_values
from ucon_trailcam_smtp.mail_subject import DEFAULT_TIMEZONE
from ucon_trailcam_smtp.queue_smtp import (
    DeliveryError,
    process,
    ready_rows,
    validate_destination,
)
from ucon_trailcam_smtp.safe_diagnostics import DownloadMigrationError, error_fields
from ucon_trailcam_smtp.service_download import parse_batch_limit
from ucon_trailcam_smtp.smtp_pacing import Pacer, parse_interval, validate_interval
from ucon_trailcam_smtp.smtp_retry import retry_due
from ucon_trailcam_smtp.smtp_size import DEFAULT_MAX_MESSAGE_BYTES
from ucon_trailcam_smtp.smtp_transport import (
    public_revierwelt_route,
    require_secure_authentication,
)
from ucon_trailcam_smtp.video_jpeg import DEFAULT_TARGET_MIME_BYTES, VideoJpegConfig

VIDEO_JPEG_KEYS = frozenset((
    'max_panels', 'separator_px', 'min_score', 'secondary_min_ratio',
    'min_separation_s', 'warmup_frames', 'initial_quality', 'min_quality',
    'quality_step', 'target_mime_bytes',
))
_VIDEO_JPEG_FLOAT_KEYS = frozenset(('min_score', 'secondary_min_ratio', 'min_separation_s'))


@dataclass(frozen=True)
class ImageFooter:
    enabled: bool = False
    timezone: str | None = None


@dataclass(frozen=True)
class VideoJpegSettings:
    max_panels: int = 2
    separator_px: int = 4
    min_score: float = 0.003
    secondary_min_ratio: float = 0.25
    min_separation_s: float = 2.0
    warmup_frames: int = 2
    initial_quality: int = 85
    min_quality: int = 35
    quality_step: int = 8
    target_mime_bytes: int = DEFAULT_TARGET_MIME_BYTES

    def to_config(self, **overrides) -> VideoJpegConfig:
        values = {key: getattr(self, key) for key in VIDEO_JPEG_KEYS}
        for key, val in overrides.items():
            if val is not None or key == 'nice_adjustment':
                values[key] = val
        return VideoJpegConfig(**values)


@dataclass(frozen=True)
class Destination:
    name: str  # Camera alias for subjects and footer text.
    uid: str
    enabled: bool
    host: str
    port: int
    security: str
    sender: str
    recipient: str
    username: str
    password_env: str
    mode: str
    limit: int
    route_name: str
    password: str = field(default="", repr=False)
    max_message_bytes: int = DEFAULT_MAX_MESSAGE_BYTES
    timezone: str = DEFAULT_TIMEZONE
    camera_timezone: str | None = None
    image_footer: ImageFooter = ImageFooter()
    provider: str = DEFAULT_PROVIDER

    @property
    def queue_key(self) -> str:
        return camera_key(self.provider, self.uid)

    @property
    def footer_timezone(self):
        if self.image_footer.enabled:
            return self.image_footer.timezone or self.camera_timezone or self.timezone
        return None

    def route(self):
        return {key: getattr(self, key) for key in
                ('name', 'route_name', 'host', 'port', 'security', 'sender', 'recipient', 'mode')}


@dataclass(frozen=True)
class Camera:
    name: str
    uid: str
    enabled: bool
    routes: tuple[Destination, ...]
    inactivity_warning: bool
    inactivity_days: int
    download_batch_limit: int
    timezone: str
    reader: str | None
    camera_timezone: str | None
    image_footer: ImageFooter
    video_jpeg: VideoJpegSettings = VideoJpegSettings()
    provider: str = DEFAULT_PROVIDER

    @property
    def queue_key(self) -> str:
        return camera_key(self.provider, self.uid)

    def selected(self, name=None):
        routes = [r for r in self.routes if self.enabled and r.enabled
                  and (name is None or r.route_name == name)]
        if name is not None and not routes:
            raise DeliveryError('Unknown or disabled SMTP route')
        return routes


def string(obj, key, *, optional=False):
    value = obj.get(key, '' if optional else None)
    if not isinstance(value, str) or value != value.strip() or (not optional and not value):
        raise DeliveryError('Invalid or missing configuration string')
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise DeliveryError('Control character in configuration')
    return value


def mailbox(value):
    if not re.fullmatch(r'[A-Za-z0-9.!#$%&\'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z0-9-]+', value):
        raise DeliveryError('Use exactly one bare email address per sender and recipient')
    return value


def named_zone(zone):
    # Exclude host-specific aliases and alternate zone database trees.
    if (not isinstance(zone, str) or zone in ('localtime', 'posixrules')
            or zone.startswith(('posix/', 'right/'))):
        return False
    try:
        ZoneInfo(zone)
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        return False
    return True


def parse_image_footer(raw):
    if not isinstance(raw, dict) or set(raw) - {'enabled', 'timezone'}:
        raise ValueError('Invalid camera image_footer configuration')
    enabled = raw.get('enabled', False)
    if type(enabled) is not bool:
        raise ValueError('image_footer.enabled must be a boolean')
    if 'timezone' in raw and not named_zone(raw['timezone']):
        raise ValueError('image_footer.timezone must be a valid IANA name')
    return ImageFooter(enabled, raw.get('timezone'))


def parse_video_jpeg(raw):
    if not isinstance(raw, dict) or set(raw) - VIDEO_JPEG_KEYS:
        raise ValueError('Invalid camera video_jpeg configuration')
    defaults = VideoJpegSettings()
    values = {key: raw.get(key, getattr(defaults, key)) for key in VIDEO_JPEG_KEYS}
    try:
        VideoJpegConfig(**values)
    except ValueError as exc:
        raise ValueError(f'video_jpeg.{exc}') from None
    for key in _VIDEO_JPEG_FLOAT_KEYS:
        values[key] = float(values[key])
    return VideoJpegSettings(**values)


def camera_download(raw, default_limit, *, active):
    """An omitted reader used to select the SDK, even with a camera clock zone."""
    if not isinstance(raw, dict) or set(raw) - {'reader', 'camera_timezone', 'batch_limit'}:
        raise ValueError('Invalid camera download configuration')
    options = raw.copy()
    reader = options.pop('reader', None)
    zone = options.pop('camera_timezone', None)
    # Legacy profiles can remain disabled or be inspected by the offline resolver.
    if reader != 'native' and (active or reader not in (None, 'sdk')):
        raise DownloadMigrationError
    if (zone is not None or reader == 'native') and not named_zone(zone):
        raise DownloadMigrationError
    return parse_batch_limit(options, default_limit), reader, zone


def load_profiles(path, *, offline=False):
    with Path(path).open('rb') as source:
        data = tomllib.load(source)
    if set(data) - {'timezone', 'cameras', 'alerts', 'download_retry', 'retention', 'download',
                    'smtp_pacing', 'logging'}:
        raise DeliveryError('Unknown top-level configuration option')
    if not isinstance(data.get('cameras'), list) or not data['cameras']:
        raise DeliveryError('Expected a nonempty [[cameras]] list')
    timezone = data.get('timezone', DEFAULT_TIMEZONE)
    try:
        ZoneInfo(timezone)
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        raise ValueError('timezone must be a valid IANA name such as Europe/Berlin') from None
    from ucon_trailcam_smtp.local_logging import parse_logging
    parse_logging(data.get('logging'))
    from ucon_trailcam_smtp.health_alerts import parse_alerts
    parse_alerts(data.get('alerts'))
    from ucon_trailcam_smtp.download_retry import parse_retry
    parse_retry(data.get('download_retry'))
    from ucon_trailcam_smtp.media_retention import parse_retention
    parse_retention(data.get('retention'))
    default_download = parse_batch_limit(data.get('download'))
    parse_interval(data.get('smtp_pacing'))
    profiles = []
    names, camera_keys = set(), set()
    for entry in data['cameras']:
        if not isinstance(entry, dict) or set(entry) - {'name', 'provider', 'uid', 'enabled', 'smtp_routes', 'inactivity_warning',
                                                       'inactivity_days', 'download', 'image_footer', 'video_jpeg'}:
            raise DeliveryError('Unknown camera option')
        raw_provider = entry.get('provider')
        try:
            provider = get_provider(raw_provider).name
        except ValueError:
            raise DeliveryError('Invalid or missing camera provider') from None
        name, uid = string(entry, 'name'), string(entry, 'uid')
        try:
            key = camera_key(provider, uid)
        except ValueError:
            raise DeliveryError('Invalid camera UID') from None
        enabled = entry.get('enabled', True)
        inactivity_warning = entry.get('inactivity_warning', False)
        inactivity_days = entry.get('inactivity_days', 7)
        if type(inactivity_warning) is not bool or type(inactivity_days) is not int or not 1 <= inactivity_days <= 365:
            raise DeliveryError('Invalid camera inactivity options')
        if type(enabled) is not bool or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', name):
            raise DeliveryError('Invalid camera name or enabled flag')
        download_limit, reader, camera_zone = camera_download(
            entry.get('download', {}), default_download,
            active=enabled and not offline)
        if name in names or key in camera_keys:
            raise DeliveryError('Duplicate camera name or UID')
        names.add(name)
        camera_keys.add(key)
        footer = parse_image_footer(entry.get('image_footer', {}))
        video_jpeg = parse_video_jpeg(entry.get('video_jpeg', {}))
        raw_routes = entry.get('smtp_routes')
        if not isinstance(raw_routes, list) or not raw_routes:
            raise DeliveryError('Expected a nonempty [[cameras.smtp_routes]] list')
        routes, recipients, route_names = [], set(), set()
        for smtp in raw_routes:
            if not isinstance(smtp, dict) or set(smtp) - {
                    'name', 'enabled', 'host', 'port', 'security', 'from', 'to', 'username',
                    'password_env', 'password', 'mode', 'limit', 'max_message_bytes', 'image_footer'}:
                raise DeliveryError('Unknown SMTP route option')
            route_name = string(smtp, 'name')
            active = smtp.get('enabled', True)
            if (not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', route_name)
                    or route_name in route_names or type(active) is not bool):
                raise DeliveryError('Invalid or duplicate SMTP route name or enabled flag')
            route_names.add(route_name)
            override = smtp.get('image_footer', {})
            parsed = parse_image_footer(override)
            effective = ImageFooter(override.get('enabled', footer.enabled),
                                    parsed.timezone or footer.timezone)
            host = string(smtp, 'host')
            if not re.fullmatch(r'[A-Za-z0-9.:-]+', host):
                raise DeliveryError('Invalid SMTP host')
            security = smtp.get('security', 'starttls')
            mode = smtp.get('mode', 'single')
            if security not in ('none', 'starttls', 'tls') or mode not in ('single', 'grouped'):
                raise DeliveryError('Invalid SMTP security or mode')
            port = smtp.get('port', {'none': 25, 'starttls': 587, 'tls': 465}[security])
            limit = smtp.get('limit', 3)
            if type(port) is not int or not 1 <= port <= 65535 or type(limit) is not int or not 1 <= limit <= 10:
                raise DeliveryError('Invalid SMTP port or batch limit')
            max_message_bytes = smtp.get('max_message_bytes', DEFAULT_MAX_MESSAGE_BYTES)
            if type(max_message_bytes) is not int or max_message_bytes <= 0:
                raise DeliveryError('SMTP max_message_bytes must be a positive integer')
            sender, recipient = mailbox(string(smtp, 'from')), mailbox(string(smtp, 'to'))
            username, password_env = string(smtp, 'username', optional=True), string(smtp, 'password_env', optional=True)
            password = string(smtp, 'password', optional=True)
            if password and (password != 'mail' or not public_revierwelt_route(host, username, [recipient])):
                raise DeliveryError('Literal SMTP password allowed only for the public Revierwelt credential')
            if (password and password_env or bool(username) != bool(password_env or password)
                    or (password_env and not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', password_env))):
                raise DeliveryError('SMTP username requires exactly one password source')
            if security == 'none' and username and not public_revierwelt_route(host, username, [recipient]):
                raise DeliveryError('Private SMTP credentials require certificate-verified TLS or STARTTLS')
            validate_destination(mode, host, recipient)
            if recipient.lower() in recipients:
                raise DeliveryError('Duplicate SMTP recipient')
            recipients.add(recipient.lower())
            routes.append(Destination(name, uid, active, host, port, security, sender, recipient,
                                      username, password_env, mode, limit, route_name, password,
                                      max_message_bytes, timezone, camera_zone, effective, provider=provider))
        if enabled and not any(r.enabled for r in routes):
            raise DeliveryError('Enabled camera requires an enabled SMTP route')
        profiles.append(Camera(name, uid, enabled, tuple(routes), inactivity_warning, inactivity_days,
                               download_limit, timezone, reader, camera_zone, footer, video_jpeg,
                               provider=provider))
    return profiles


def warn_plaintext(profiles, *, emit=print):
    names = ', '.join(f'{p.name}/{r.route_name}' for p in profiles for r in p.selected() if r.security == 'none')
    if names:
        emit(f'WARNING: Unencrypted SMTP configured for: {names}. '
             'Configure certificate-verified TLS or STARTTLS when available.')


def warn_shared_revierwelt(profiles, *, emit=print, camera=None):
    """Group all active routes before filtering warnings for a single camera."""
    groups = {}
    for profile in profiles:
        for route in profile.selected():
            recipient = route.recipient.lower()
            if recipient.endswith('@revierwelt.de'):
                groups.setdefault(recipient, []).append((profile.name, route.route_name))
    for pairs in groups.values():
        if len(pairs) < 2 or (camera is not None and all(name != camera for name, _ in pairs)):
            continue
        names = ', '.join(f'{name}/{route}' for name, route in pairs)
        emit(f'WARNING: Shared Revierwelt recipient configured across cameras: {names}. '
             'Deliveries will appear under the same Revierwelt device.')


def warn_paused(db, profiles, days, now, *, emit=print):
    active = {(p.queue_key, r.route_name) for p in profiles for r in p.selected()}
    aliases = {p.queue_key: p.name for p in profiles}
    present = {(p.queue_key, r.route_name) for p in profiles for r in p.routes}
    rows = db.execute("""SELECT camera_uid,route_name,
        SUM(r.state='open'), MIN(CASE WHEN r.state='open' THEN et_utc END),
        SUM(r.state='uncertain'),SUM(r.state='smtp_oversize')
        FROM (SELECT camera_uid,route_name,r.state,et_utc FROM event_routes r JOIN events USING(camera_uid,itemid)
              WHERE r.state IN ('open','uncertain','smtp_oversize')
              UNION ALL SELECT camera_uid,route_name,'uncertain',et_utc FROM historical_deliveries
              WHERE accepted_utc IS NULL) r GROUP BY camera_uid,route_name""")
    for uid, name, count, stamp, uncertain, holds in rows:
        if (uid, name) in active:
            continue
        label = f"{aliases.get(uid, 'removed camera')}/{name}"
        reason = 'disabled' if (uid, name) in present else 'removed or renamed'
        remaining = max(0, stamp + days * 86400 + 1 - now) if count else 0
        emit(f'WARNING: {label} {reason}; paused={count}; earliest expiry in {remaining}s; '
             f'uncertain={uncertain}; size holds={holds}. Re-enable before expiry to resume. '
             'Use resolve for uncertain messages.')


def route_batch(db, profiles, begin, end, *, preview_sent=False, send_enabled=False,
                load_image, build_message, send_message, environ=None, emit=print, pacer=None,
                observations=None, route_name=None, wait=False, priority_due=None):
    if preview_sent and send_enabled:
        raise DeliveryError('Sent preview cannot send')
    route_state.check_bindings(db, profiles)
    selected = [r for p in profiles for r in p.selected(route_name)]
    if send_enabled and pacer is not None and not wait and not pacer.due():
        emit('SMTP interval not elapsed; images deferred.')
        return 0
    if environ is None:
        environ = read_secret_values() if send_enabled else {}
    state = 'sent' if preview_sent else 'downloaded'
    jobs = []
    failed = False
    for p in selected:
        label = f'{p.name}/{p.route_name}'
        held, = db.execute("SELECT COUNT(*) FROM event_routes WHERE camera_uid=? AND route_name=? "
                           "AND state='smtp_oversize'", (p.queue_key, p.route_name)).fetchone()
        if held:
            emit(f'Camera {label}: SMTP size holds={held}; originals retained.')
        if not preview_sent and camera_uncertain(db, p.queue_key, p.recipient):
            emit(f'Camera {label}: blocked by uncertain delivery; no SMTP')
            failed = True
            continue
        if send_enabled and not retry_due(db, p.queue_key, p.route_name, int(time.time())):
            emit(f'Camera {label}: SMTP retry not due; deferred.')
            continue
        limit = 1 if send_enabled and pacer and p.mode == 'single' else p.limit
        items = ready_rows(db, begin, end, limit, state, camera_uid=p.queue_key, route_name=p.route_name,
                           for_delivery=send_enabled, emit=emit)
        if not items:
            continue
        password = None
        if send_enabled and p.username:
            password = p.password or environ.get(p.password_env)
            if not password:
                raise DeliveryError('Missing configured SMTP password')
            require_secure_authentication(p.security, p.host, p.username, password, [p.recipient])
        jobs.append((p, items, password))
    if send_enabled and pacer is not None:
        last = pacer.last_target()
        def order(job):
            key = job[0].queue_key, job[0].route_name
            return key <= last, key
        jobs.sort(key=order)
    for p, items, password in jobs:
        if send_enabled and pacer is not None:
            if priority_due and priority_due():
                emit('Image SMTP deferred; due alarm has priority.')
                break
            if wait:
                while not pacer.due():
                    time.sleep(1)
            elif not pacer.due():
                emit('SMTP interval not elapsed; remaining originals deferred.')
                break
        label = f'{p.name}/{p.route_name}'
        emit(f'Camera {label}: ready={len(items)}, mode={p.mode}, security={p.security}')
        def send(msg):
            send_message(msg, p.host, p.port, p.security, p.username or None, password)
        try:
            code = process(db, items, load_image=load_image, build_message=build_message,
                           sender=p.sender, recipient=p.recipient, mode=p.mode,
                           send=send if send_enabled else None, route=p.route(), emit=emit, pacer=pacer,
                           max_message_bytes=p.max_message_bytes, timezone=p.timezone,
                           footer_timezone=p.footer_timezone,
                           observation=observations.get(p.queue_key) if observations else None)
        except sqlite3.Error:
            raise
        except Exception as exc:
            emit(f'Camera {label}: failed; stage=delivery_prepare_or_commit {error_fields(exc)}')
            failed = True
        else:
            failed |= bool(code)
    return int(failed)


def main():
    from ucon_trailcam_smtp.mail_message import (
        build_message,
        load_original,
        send_message,
    )
    from ucon_trailcam_smtp.queue_download import batch_lock
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True, type=Path)
    parser.add_argument('--queue-db', required=True, type=Path)
    parser.add_argument('--day', required=True, type=dt.date.fromisoformat)
    parser.add_argument('--tz', default='Europe/Berlin')
    parser.add_argument('--camera', help='Select one configured camera name')
    parser.add_argument('--route', help='One enabled route on the selected camera')
    parser.add_argument('--preview-sent', action='store_true')
    parser.add_argument('--send', action='store_true')
    parser.add_argument('--smtp-interval', type=int, help='Explicit manual interval override (1–3600 seconds)')
    args = parser.parse_args()
    if args.route is not None and not args.camera:
        parser.error('--route requires --camera')
    if args.preview_sent and args.send:
        parser.error('--preview-sent cannot be combined with --send')
    try:
        configured = profiles = load_profiles(args.config, offline=not args.send)
        with args.config.open('rb') as source:
            interval = parse_interval(tomllib.load(source).get('smtp_pacing'))
        if args.smtp_interval is not None:
            interval = validate_interval(args.smtp_interval)
        if args.camera:
            profiles = [p for p in profiles if p.name == args.camera]
            if not profiles:
                raise DeliveryError('Unknown configured camera')
        warn_plaintext(profiles)
        warn_shared_revierwelt(configured, camera=args.camera)
        tz = ZoneInfo(args.tz)
        begin = int(dt.datetime.combine(args.day, dt.time.min, tzinfo=tz).timestamp())
        end = int(dt.datetime.combine(args.day + dt.timedelta(days=1), dt.time.min, tzinfo=tz).timestamp())
        with batch_lock(args.queue_db), closing(sqlite3.connect(args.queue_db, timeout=10)) as db:
            queue_schema.validate(db)
            route_state.check_bindings(db, configured)
            if not args.send:
                print('Validation only; no SMTP or state changes.')
            return route_batch(db, profiles, begin, end, route_name=args.route, wait=True, preview_sent=args.preview_sent,
                               send_enabled=args.send, load_image=load_original,
                               build_message=build_message, send_message=send_message,
                               pacer=Pacer(db, interval) if args.send else None)
    except (Exception, KeyboardInterrupt) as exc:
        print(f'Camera SMTP stopped; {error_fields(exc)}. Check configuration and queue.')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
