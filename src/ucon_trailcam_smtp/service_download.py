"""Select due originals in bounded SD windows, independent of calendar days."""
from ucon_trailcam_smtp.history_receipts import exclusion, observations
from ucon_trailcam_smtp.media_retention import capture_cutoff

WINDOW_SECONDS = 3600
DEFAULT_BATCH_LIMIT = 3
MAX_BATCH_LIMIT = 100  # Experimental software limit, not a camera capability.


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


def plan_download(db, uid, now, limit, *, automatic_days=90):
    validate_batch_limit(limit)
    cutoff = capture_cutoff(now, automatic_days)
    rows = db.execute("""SELECT e.itemid,e.et_utc FROM events e
                      LEFT JOIN download_retries r USING(camera_uid,itemid)
                      WHERE e.camera_uid=? AND e.state='pending' AND e.et_utc BETWEEN ? AND ?
                      AND COALESCE(r.next_due,e.et_utc)<=?
                      AND json_type(e.metadata_json,'$.type')='integer'
                      AND json_extract(e.metadata_json,'$.type')=1""" + exclusion(db, 'e') +
                      ' ORDER BY COALESCE(r.next_due,e.et_utc),e.et_utc,e.itemid LIMIT ?',
                      (uid, cutoff, now, now, limit)).fetchall()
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
