"""Offline resolution and transactional acceptance of automatic SMTP evidence."""
import json

from ucon_trailcam_smtp.history_receipts import UncertainMessage, record_resolution
from ucon_trailcam_smtp.smtp_retry import release_unsent, table_exists


def _uncertain_message(db, uid, message_id):
    route = ('r.route_json' if table_exists(db, 'delivery_routes') else 'NULL')
    join_route = (' LEFT JOIN delivery_routes r USING(camera_uid,itemid)' if route != 'NULL' else '')
    rows = db.execute(
        f'SELECT d.itemid,e.et_utc,d.started_utc,d.accepted_utc,e.state,{route} '
        'FROM deliveries d LEFT JOIN events e USING(camera_uid,itemid)' + join_route +
        ' WHERE d.camera_uid=? AND d.message_id=? ORDER BY d.itemid',
        (uid, message_id)).fetchall()
    if not rows:
        raise ValueError('Automatic message not found')
    started, route_json = rows[0][2], rows[0][5]
    if (type(started) is not int or started <= 0 or
            (route_json is not None and not isinstance(json.loads(route_json), dict))):
        raise ValueError('Invalid automatic message evidence')
    if any(not ident or type(stamp) is not int or began != started or accepted is not None
           or state != 'uncertain' or saved_route != route_json
           for ident, stamp, began, accepted, state, saved_route in rows):
        raise ValueError('Automatic message is not consistently unresolved')
    return UncertainMessage(uid, message_id, started, route_json,
                            tuple((ident, stamp) for ident, stamp, *_ in rows))


def list_uncertain(db, uid):
    if not table_exists(db, 'deliveries'):
        return []
    ids = db.execute('SELECT DISTINCT message_id FROM deliveries WHERE camera_uid=? '
                     'AND accepted_utc IS NULL', (uid,))
    return sorted((_uncertain_message(db, uid, mid) for mid, in ids),
                  key=lambda message: (message.started_utc, message.message_id))


def mark_accepted(db, uid, items, accepted):
    """Commit event and SMTP acceptance together in the caller's transaction."""
    for ident, stamp in items:
        state = db.execute("UPDATE events SET state='sent' WHERE camera_uid=? "
                           "AND itemid=? AND et_utc=? AND state='uncertain'", (uid, ident, stamp))
        receipt = db.execute('UPDATE deliveries SET accepted_utc=? WHERE camera_uid=? '
                             'AND itemid=? AND accepted_utc IS NULL', (accepted, uid, ident))
        if state.rowcount != 1 or receipt.rowcount != 1:
            raise ValueError('Cannot commit automatic SMTP acceptance')


def resolve_uncertain(db, expected, decision, now, evidence):
    """The operator supplies evidence for the entire message under the queue lock."""
    if (decision not in ('accepted', 'not-submitted') or type(now) is not int
            or now < expected.started_utc or db.in_transaction):
        raise ValueError('Invalid automatic resolution')
    if not (isinstance(evidence, str) and 1 <= len(evidence) <= 512 and evidence.isprintable()):
        raise ValueError('An evidence reference is required')
    with db:
        db.execute('BEGIN IMMEDIATE')
        current = _uncertain_message(db, expected.camera_uid, expected.message_id)
        if current != expected:
            raise ValueError('Automatic message changed since inspection')
        uid = current.camera_uid
        if db.execute("SELECT 1 FROM events e LEFT JOIN deliveries d USING(camera_uid,itemid) "
                      "WHERE e.camera_uid=? AND e.state='uncertain' "
                      "AND (d.itemid IS NULL OR d.accepted_utc IS NOT NULL) LIMIT 1", (uid,)).fetchone():
            raise ValueError('Automatic message group may be incomplete')
        record_resolution(db, 'automatic', current, decision, now, evidence)
        if decision == 'accepted':
            mark_accepted(db, uid, current.items, now)
            if table_exists(db, 'smtp_retries'):
                db.execute('DELETE FROM smtp_retries WHERE camera_uid=?', (uid,))
        else:
            release_unsent(db, uid, current.message_id, current.items)
    return len(current.items)
