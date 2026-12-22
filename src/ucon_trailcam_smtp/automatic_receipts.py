"""Commit or resolve one complete automatic route reservation under queue lock."""
from ucon_trailcam_smtp import history_receipts, route_state
from ucon_trailcam_smtp.smtp_retry import clear_retry, release_unsent


def list_uncertain(db, uid, name=None):
    return history_receipts.list_uncertain(db, uid, name, automatic=True)


def mark_accepted(db, uid, name, message_id, items, accepted):
    for ident, stamp in items:
        receipt = db.execute('UPDATE deliveries SET accepted_utc=? WHERE camera_uid=? AND route_name=? '
                             'AND itemid=? AND message_id=? AND accepted_utc IS NULL',
                             (accepted, uid, name, ident, message_id))
        row = db.execute('SELECT et_utc,r.state FROM events JOIN event_routes r USING(camera_uid,itemid) '
                         'WHERE camera_uid=? AND itemid=? AND route_name=?', (uid, ident, name)).fetchone()
        if receipt.rowcount != 1 or row != (stamp, 'uncertain'):
            raise ValueError('Cannot commit automatic SMTP acceptance')
        route_state.mark(db, uid, ident, stamp, name, accepted)
    clear_retry(db, uid, name)


def resolve_uncertain(db, expected, decision, now, evidence, *, cutoff=0):
    if (decision not in ('accepted', 'not-submitted') or type(now) is not int
            or now < expected.started_utc or db.in_transaction):
        raise ValueError('Invalid automatic resolution')
    if not (isinstance(evidence, str) and 1 <= len(evidence) <= 512 and evidence.isprintable()):
        raise ValueError('An evidence reference is required')
    with db:
        db.execute('BEGIN IMMEDIATE')
        uid, name, mid = expected.camera_uid, expected.route_name, expected.message_id
        current = history_receipts.uncertain_message(db, uid, name, mid, automatic=True)
        if current != expected:
            raise ValueError('Automatic message changed since inspection')
        if db.execute("""SELECT 1 FROM event_routes r LEFT JOIN deliveries d USING(camera_uid,itemid,route_name)
            WHERE r.camera_uid=? AND r.route_name=? AND r.state='uncertain'
            AND (d.itemid IS NULL OR d.accepted_utc IS NOT NULL) LIMIT 1""", (uid, name)).fetchone():
            raise ValueError('Automatic message group may be incomplete')
        history_receipts.record_resolution(db, 'automatic', current, decision, now, evidence)
        if decision == 'accepted':
            mark_accepted(db, uid, name, mid, current.items, now)
        else:
            release_unsent(db, uid, name, mid, current.items, cutoff=cutoff)
    return len(current.items)
