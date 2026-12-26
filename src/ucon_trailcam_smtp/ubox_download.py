"""Passive UBox activity hints and sequential, verified SD clip delivery."""
import hashlib
import json
import sqlite3
import tempfile
import time
from pathlib import Path

from . import route_state
from .camera import CameraError, Reason, Stage, p4p_relay
from .camera.ubox_relay import UBoxReader, unique_videos
from .camera_selection import SelectionError, relay_credentials, select_device
from .camera_telemetry import device_info, integer
from .cloud_image import validate_original
from .cloud_providers import split_camera_key
from .download_retry import FAILURE_REASONS, record_camera_incident
from .event_metadata import event_battery
from .health_alerts import observe
from .media_retention import capture_cutoff
from .native_download import retry_reason
from .queue_download import store_download
from .queue_smtp import DeliveryError
from .safe_diagnostics import VideoDecodeError, VideoValidationError
from .video_delivery import _encode_base_jpeg, _save_private_new
from .video_jpeg import render_clip_scene, video_attachment_filename

UBOX_OVERLAP_S = 15 * 60
MIN_SESSION_GAP_S = 30
SELF_ACTIVITY_GRACE_S = 30
UBOX_FAILURE_REASONS = (*FAILURE_REASONS, 'video_decode')


def _activity(device, uid):
    info = device_info(device, uid) or {}
    return integer(info.get('latest_active_utc'), 1, 4102444800)


def sync_ubox_activity(db, key, device, now):
    """Baseline the first valid hint. Preserve pending work across idle polls and failures."""
    provider, uid = split_camera_key(key)
    if provider != 'ubox' or device.get('device_uid') != uid or type(now) is not int or now <= 0:
        raise ValueError('Invalid UBox observation')
    stamp = _activity(device, uid)
    if stamp is None:
        return
    with db:
        db.execute('BEGIN IMMEDIATE')
        baseline, last = db.execute('SELECT baseline_active_utc,last_session_utc FROM ubox_intake '
                                    'WHERE camera_uid=?', (key,)).fetchone()
        if baseline is not None and stamp <= baseline:
            return
        if baseline is None or (last is not None and stamp <= last + SELF_ACTIVITY_GRACE_S):
            db.execute('UPDATE ubox_intake SET baseline_active_utc=? WHERE camera_uid=?', (stamp, key))
        else:
            db.execute('UPDATE ubox_intake SET pending_active_utc=MAX(COALESCE(pending_active_utc,0),?) '
                       'WHERE camera_uid=?', (stamp, key))


def ubox_due(db, key, now, *, routes=None):
    if not db.execute('''SELECT 1 FROM ubox_intake WHERE camera_uid=?
            AND (pending_active_utc IS NOT NULL OR more_clips=1) AND next_due<=?
            AND (last_session_utc IS NULL OR last_session_utc<=?)''',
                      (key, now, now - MIN_SESSION_GAP_S)).fetchone():
        return False
    if routes is None:
        # Without a current profile, defer conservatively on any uncertain route.
        return not route_state.blocked(db, key)
    return any(not route_state.blocked(db, key, r.recipient.lower()) for r in routes)


def _itemid(stamp):
    return f'ubox-sd-{stamp}'


def select_unprocessed_clips(db, key, records, *, start_utc, now, automatic_days=90):
    """Deduplicate by camera and SD second even after media or event pruning."""
    begin = max(start_utc, capture_cutoff(now, automatic_days))
    candidates = unique_videos(records, begin, now + 60)
    known = '''SELECT 1 FROM downloads WHERE camera_uid=:key AND sd_time=:stamp
               UNION ALL SELECT 1 FROM downloads WHERE camera_uid=:key AND itemid=:id
               UNION ALL SELECT 1 FROM events WHERE camera_uid=:key AND itemid=:id
               UNION ALL SELECT 1 FROM delivery_marks WHERE camera_uid=:key AND itemid=:id
               UNION ALL SELECT 1 FROM media_cleanup WHERE camera_uid=:key AND itemid=:id LIMIT 1'''
    return [r for r in candidates if not db.execute(
        known, {'key': key, 'stamp': r.start_time, 'id': _itemid(r.start_time)}).fetchone()]


async def _read_one(db, profile, device, now, automatic_days):
    key = profile.queue_key
    start, last = db.execute('SELECT start_utc,last_scan_utc FROM ubox_intake WHERE camera_uid=?',
                             (key,)).fetchone()
    begin = max(start, last - UBOX_OVERLAP_S, capture_cutoff(now, automatic_days))
    uid, password, _ = relay_credentials(device)
    if (profile.provider != 'ubox' or uid != profile.uid or profile.reader != 'native'
            or not profile.camera_timezone or begin >= now + 60):
        raise CameraError(Stage.SELECT, Reason.IDENTITY)
    directory = p4p_relay.DirectoryEvidence()
    peers = await p4p_relay.discover_relay_endpoints(uid, directory)
    if not peers:
        timeout = directory.dns_timeouts or directory.query_timeouts
        raise CameraError(Stage.OPEN, Reason.TIMEOUT if timeout else Reason.UNAVAILABLE)
    reader = UBoxReader(uid, password, relay=peers[0], alternatives=peers[1:])
    try:
        reader.open()
        pages = reader.pages(begin, now + 60)
        rows = (row for page in pages for row in page.records)
        clips = select_unprocessed_clips(db, key, rows, start_utc=begin, now=now, automatic_days=automatic_days)
        clip = reader.clip(clips[0]) if clips else None
        if clips and clip.recording != clips[0]:
            raise CameraError(Stage.DOWNLOAD, Reason.IDENTITY)
    finally:
        try:
            reader.close()
        finally:
            # Even a failed session may produce a delayed cloud activity echo.
            closed = int(time.time())
            with db:
                db.execute('UPDATE ubox_intake SET last_session_utc=? WHERE camera_uid=?', (closed, key))
    return clip, max(0, len(clips) - 1), closed


def _store_clip(args, profile, routes, device, clip):
    """Decode only after logout. Neither the offer name nor a temporary path enters the queue."""
    key = profile.queue_key
    stamp = clip.recording.start_time
    ident = _itemid(stamp)
    cfg = profile.video_jpeg.to_config()
    filename = video_attachment_filename(stamp, timezone=profile.camera_timezone, camera_name=profile.name)
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / 'clip.mp4'
        _save_private_new(clip.data, source)
        scene, diagnostics = render_clip_scene(source, config=cfg, scrub_tokens=(profile.uid, key, profile.name))
        try:
            if diagnostics.clip_sha256 != clip.sha256_hex or diagnostics.clip_bytes != len(clip.data):
                raise VideoValidationError('Unexpected source clip identity')
            data, width, height = _encode_base_jpeg(scene, filename)
        finally:
            scene.close()

    meta = {
        'itemid': ident, 'et_utc': stamp, 'type': 4, 'source_kind': 'video_derived',
        'battery': event_battery(device_info(device, profile.uid) or {}),
        'video_derived': {
            **diagnostics.to_metadata_dict(quality=cfg.initial_quality, jpeg_bytes=len(data)),
            'initial_quality': cfg.initial_quality, 'min_quality': cfg.min_quality,
            'quality_step': cfg.quality_step, 'target_mime_bytes': cfg.target_mime_bytes,
        },
    }

    def write_base(attempt):
        dest = attempt / filename
        _save_private_new(data, dest)
        return dest

    expected = hashlib.sha256(data).hexdigest(), len(data), width, height
    targets = [(r.route_name, r.recipient) for r in routes]
    store_download(args.queue_db, key, ident, stamp, stamp, args.output_dir, write_base, validate_original,
                   expected=expected, new_event=(json.dumps(meta, allow_nan=False), targets))


def _failure(db, key, now, reason, policy, settings):
    if reason not in UBOX_FAILURE_REASONS:
        raise ValueError('Invalid UBox retry reason')
    with db:
        db.execute('BEGIN IMMEDIATE')
        failures, first = db.execute('SELECT failures,first_failure FROM ubox_intake WHERE camera_uid=?',
                                     (key,)).fetchone()
        first = first if first is not None else now
        failures += 1
        db.execute('''UPDATE ubox_intake SET failures=?,first_failure=?,last_failure=?,next_due=?,reason=?
                      WHERE camera_uid=?''', (failures, first, now, now + policy.delay(failures), reason, key))
        if failures >= 2 and now - first >= settings.threshold('camera'):
            record_camera_incident(db, key, first, now, failures)


async def _complete(db, profile, opened, closed, stamp, remaining, refresh_devices):
    key = profile.queue_key
    post_active = None
    if not remaining and refresh_devices is not None:
        try:
            devices = await refresh_devices()
            post_active = _activity(select_device(devices, uid=profile.uid), profile.uid)
        except sqlite3.Error:
            raise
        except Exception:
            # A cloud refresh is best effort. Never retry a committed clip because it failed.
            print(f'Camera {profile.name}: post-session activity refresh unavailable.')
    with db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('''UPDATE ubox_intake SET last_session_utc=?,
                      last_scan_utc=MAX(last_scan_utc,start_utc,?),more_clips=?,next_due=?,
                      failures=0,first_failure=NULL,last_failure=NULL,reason=NULL WHERE camera_uid=?''',
                   (closed, stamp or opened - 2, int(remaining > 0),
                    closed + MIN_SESSION_GAP_S if remaining else 0, key))
        if not remaining:
            db.execute('''UPDATE ubox_intake SET baseline_active_utc=MAX(COALESCE(baseline_active_utc,0),
                          COALESCE(pending_active_utc,0),?,?),pending_active_utc=NULL WHERE camera_uid=?''',
                       (post_active or 0, closed, key))
    observe(db, 'camera', key, healthy=True, now=closed)


async def download_ubox_one(db, args, profile, devices, policy, settings, *, automatic_days=90,
                            refresh_devices=None):
    """Caller holds the queue lock. A burst drains one verified video per eligible cycle."""
    key = profile.queue_key
    routes = profile.selected()
    now = int(time.time())
    if not ubox_due(db, key, now, routes=routes):
        print(f'Camera {profile.name}: no due UBox activity; no relay.')
        return 0
    # Reserve the gap before network I/O, including across worker interruption.
    with db:
        db.execute('UPDATE ubox_intake SET next_due=? WHERE camera_uid=?', (now + MIN_SESSION_GAP_S, key))
    try:
        device = select_device(devices, uid=profile.uid)
        clip, remaining, closed = await _read_one(db, profile, device, now, automatic_days)
    except CameraError as error:
        reason = retry_reason(error) or 'relay_unavailable'
    except TimeoutError:
        reason = 'relay_timeout'
    except (OSError, SelectionError):
        reason = 'relay_unavailable'
    else:
        try:
            if clip is not None:
                _store_clip(args, profile, routes, device, clip)
        except (VideoDecodeError, VideoValidationError, DeliveryError, OSError):
            reason = 'video_decode'
        else:
            await _complete(db, profile, now, closed, clip.recording.start_time if clip else None,
                            remaining, refresh_devices)
            print(f'Camera {profile.name}: UBox clips downloaded={int(clip is not None)}, remaining={remaining}.')
            return 0
    _failure(db, key, int(time.time()), reason, policy, settings)
    print(f'Camera {profile.name}: UBox retry scheduled; reason={reason}.')
    return 1
