"""Select due originals in bounded SD windows, independent of calendar days."""
import json

from ucon_trailcam_smtp.cloud_providers import split_camera_key
from ucon_trailcam_smtp.history_receipts import observations
from ucon_trailcam_smtp.route_state import needs_download
from ucon_trailcam_smtp.media_retention import capture_cutoff
from ucon_trailcam_smtp.smtp_retry import table_exists

WINDOW_SECONDS = 3600
DEFAULT_BATCH_LIMIT = 3
MAX_BATCH_LIMIT = 100  # Experimental software limit, not a camera capability.
NEIGHBOR_SECONDS = 4  # Two cloud timestamps can each be two seconds away from one SD file.


def validate_batch_limit(value):
    if type(value) is not int or not 1 <= value <= MAX_BATCH_LIMIT:
        raise ValueError('Download batch limit must be an integer in 1–100')
    return value


def parse_batch_limit(raw, default=DEFAULT_BATCH_LIMIT):
    """Missing download section inherits the validated default."""
    validate_batch_limit(default)
    if raw is None:
        return default
    if not isinstance(raw, dict) or set(raw) - {'batch_limit'}:
        raise ValueError('Invalid download configuration')
    return validate_batch_limit(raw.get('batch_limit', default))


def effective_batch_limit(profile, override=None):
    return validate_batch_limit(profile.download_batch_limit if override is None else override)


def _cursor(db, camera_key):
    provider, _ = split_camera_key(camera_key)
    if provider != 'ucon':
        return None  # UBox has no Ucon cloud photo event cursor.
    if not table_exists(db, 'cloud_cursors'):
        return None  # Standalone queues do not track cloud polling.
    row = db.execute('SELECT last_end FROM cloud_cursors WHERE camera_uid=?', (camera_key,)).fetchone()
    if (row is None and table_exists(db, 'cloud_runtime')
            and not db.execute("SELECT 1 FROM cloud_runtime WHERE provider='ucon'").fetchone()):
        return None
    if row is None or type(row[0]) is not int:
        raise ValueError('Missing cloud cursor for camera')
    return row[0]


def plan_download(db, uid, now, limit, *, automatic_days=90, active=None):
    validate_batch_limit(limit)
    cutoff = capture_cutoff(now, automatic_days)
    # Do not reserve or wake at an unpolled edge of a catch-up or current window.
    cursor = _cursor(db, uid)
    through = now if cursor is None else min(now, cursor - NEIGHBOR_SECONDS - 1)
    condition, args = needs_download(active)
    rows = db.execute("""SELECT e.itemid,e.et_utc FROM events e
                      LEFT JOIN download_retries r USING(camera_uid,itemid)
                      WHERE e.camera_uid=? AND e.et_utc BETWEEN ? AND ?
                      AND COALESCE(r.next_due,e.et_utc)<=?
                      AND json_type(e.metadata_json,'$.type')='integer'
                      AND json_extract(e.metadata_json,'$.type')=1""" + ' AND ' + condition +
                      ' ORDER BY COALESCE(r.next_due,e.et_utc),e.et_utc,e.itemid LIMIT ?',
                      (uid, cutoff, through, now, *args, limit)).fetchall()
    if not rows:
        return None
    begin = rows[0][1]
    end = min(now + 1, begin + WINDOW_SECONDS)
    selected = [ident for ident, stamp in rows if begin <= stamp < end]
    return begin, end, selected


def known_captures(db, uid: str, begin: int, end: int, extra=()) -> dict[str, int]:
    """Include identities outside the selection, even if only historical evidence remains."""
    stamps: dict[str, int] = {}

    def include(ident: str, stamp: int) -> None:
        if stamps.setdefault(ident, stamp) != stamp:
            raise ValueError('Conflicting cloud capture identity')

    for ident, stamp in db.execute('SELECT itemid,et_utc FROM events WHERE camera_uid=? '
                                   'AND et_utc>=? AND et_utc<?', (uid, begin, end)):
        include(ident, stamp)
    for ident, (stamp, _, _) in observations(db, uid, begin, end).items():
        include(ident, stamp)
    for ident, stamp in extra:
        if begin <= stamp < end:
            include(ident, stamp)
    return stamps


def exclusive_original(db, uid, ident, stamp, sd, extra=()):
    """Revalidate the selected SD second against all known identities, including unselected ones."""
    if type(sd) is not int or type(stamp) is not int or abs(sd - stamp) > 2:
        raise ValueError('Invalid original timestamp')
    known = known_captures(db, uid, sd - 2, sd + 3, extra)
    return not any(other != ident or value != stamp for other, value in known.items())


def delivery_hold(db, row):
    """A managed download needs a later successful poll before its first submission."""
    uid, ident, stamp, raw_meta, sd = row[:5]
    try:
        meta = json.loads(raw_meta)
    except (TypeError, ValueError):
        meta = None
    derived = isinstance(meta, dict) and meta.get('source_kind') == 'video_derived'
    if (derived and uid.startswith('ubox:') and ident == f'ubox-sd-{stamp}'
            and type(stamp) is int and type(sd) is int and stamp == sd
            and meta.get('type') == 4 and isinstance(meta.get('video_derived'), dict)
            and 'clip_path' not in meta['video_derived']):
        # These events originate on SD. An adjacent SD second is a distinct
        # clip, while a second identity at the same timestamp remains unsafe.
        known = known_captures(db, uid, sd, sd + 1)
        return None if known == {ident: stamp} else 'ambiguous'
    if not exclusive_original(db, uid, ident, stamp, sd):
        return 'ambiguous'
    if derived:
        return None
    cursor = _cursor(db, uid)
    if cursor is not None:
        if cursor <= stamp + NEIGHBOR_SECONDS:
            return 'cloud_window'
        if table_exists(db, 'download_retries'):
            attempt = db.execute('SELECT last_attempt FROM download_retries '
                                 'WHERE camera_uid=? AND itemid=?', (uid, ident)).fetchone()
            if attempt and cursor <= attempt[0]:
                return 'next_poll'
    return None
