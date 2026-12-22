"""Shared automatic and historical cooldown per camera and named route."""
from ucon_trailcam_smtp.route_state import change_state


def table_exists(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def retry_due(db, uid, name, now):
    row = db.execute('SELECT next_due FROM smtp_retries WHERE camera_uid=? AND route_name=?',
                     (uid, name)).fetchone()
    return row is None or now >= row[0]


def record_failure(db, uid, name, now):
    """Call inside the same transaction that releases a proven unsent reservation."""
    row = db.execute('SELECT failures FROM smtp_retries WHERE camera_uid=? AND route_name=?',
                     (uid, name)).fetchone()
    failures = (row[0] if row else 0) + 1
    delay = min(3600, 300 * 2 ** min(failures - 1, 10))
    db.execute('INSERT OR REPLACE INTO smtp_retries VALUES (?,?,?,?,?)',
               (uid, name, failures, now, now + delay))
    return delay


def rollback_unsent(db, rows, message_id, name, now):
    uid = rows[0][0]
    if any(row[0] != uid for row in rows):
        raise ValueError('Mixed SMTP retry batch')
    with db:
        db.execute('BEGIN IMMEDIATE')
        release_unsent(db, uid, name, message_id, ((row[1], row[2]) for row in rows))
        return record_failure(db, uid, name, now)


def release_unsent(db, uid, name, message_id, items, *, cutoff=0):
    """Release a whole proven unsent group in the caller's transaction."""
    for ident, stamp in items:
        receipt = db.execute('DELETE FROM deliveries WHERE camera_uid=? AND itemid=? AND route_name=? '
                             'AND message_id=? AND accepted_utc IS NULL', (uid, ident, name, message_id))
        snapshot = db.execute('DELETE FROM delivery_routes WHERE camera_uid=? AND itemid=? AND route_name=?',
                              (uid, ident, name))
        if (receipt.rowcount != 1 or snapshot.rowcount != 1 or
                db.execute('SELECT et_utc FROM events WHERE camera_uid=? AND itemid=?',
                           (uid, ident)).fetchone() != (stamp,)):
            raise ValueError('Cannot safely restore unsent delivery')
        change_state(db, uid, ident, name, 'uncertain', 'expired' if stamp < cutoff else 'open')


def record_setup_failure(db, uid, name, now):
    with db:
        db.execute('BEGIN IMMEDIATE')
        return record_failure(db, uid, name, now)


def clear_retry(db, uid, name):
    db.execute('DELETE FROM smtp_retries WHERE camera_uid=? AND route_name=?', (uid, name))
