"""Private route evidence. All writes require the shared queue lock."""
import json
from typing import NamedTuple

from ucon_trailcam_smtp import route_state as routes
from ucon_trailcam_smtp.smtp_retry import clear_retry, record_failure


def camera_uncertain(db, uid, recipient=None):
    return routes.blocked(db, uid, recipient.lower() if recipient else None)


def event_uncertain(db, uid, ident):
    return db.execute('SELECT 1 FROM historical_deliveries WHERE camera_uid=? AND itemid=? '
                      'AND accepted_utc IS NULL LIMIT 1', (uid, ident)).fetchone() is not None


def protected(db, uid, ident, recipient):
    key = recipient.lower()
    return (routes.blocked(db, uid, key)
            or routes.target_state(db, uid, ident, key) != 'pending')


def observations(db, uid, begin, end):
    """Include compact and unselected identities for cloud/SD matching."""
    rows = db.execute('SELECT itemid,et_utc,accepted_utc,metadata_json FROM historical_deliveries '
                      'WHERE camera_uid=? AND et_utc>=? AND et_utc<? ORDER BY started_utc,message_id',
                      (uid, begin, end))
    result = {}
    for ident, stamp, accepted, raw in rows:
        previous = result.get(ident)
        if previous and previous[0] != stamp:
            raise ValueError('Historical receipt identity conflict')
        state = 'uncertain' if accepted is None or (previous and previous[1] == 'uncertain') else 'sent_history'
        result[ident] = (stamp, state, raw)
    for ident, stamp in db.execute('SELECT itemid,et_utc FROM delivery_marks WHERE camera_uid=? '
                                   'AND et_utc>=? AND et_utc<?', (uid, begin, end)):
        prior = result.setdefault(ident, (stamp, 'sent_history', json.dumps(
            {'itemid': ident, 'et_utc': stamp, 'type': 1})))
        if prior[0] != stamp:
            raise ValueError('Historical receipt identity conflict')
    return result


def snapshot(route, items):
    """A missing group member must remain detectable after an interruption."""
    return json.dumps({**route, 'items': sorted(items)}, ensure_ascii=False, allow_nan=False)


def reserve(db, uid, records, message_id, now, route, *, resend=False, allow_unknown=False, pacer=None):
    if not records or not message_id or type(now) is not int or now <= 0:
        raise ValueError('Invalid historical message reservation')
    name = route['route_name']
    saved = snapshot(route, [(r['itemid'], r['et_utc']) for r in records])
    with db:
        db.execute('BEGIN IMMEDIATE')
        key = routes.bind(db, uid, name, route['recipient'])
        if camera_uncertain(db, uid, key):
            raise ValueError('Route has unresolved SMTP outcome')
        if pacer is not None and not pacer.reserve_in_transaction(uid, name):
            return False
        for rec in records:
            ident, stamp = rec['itemid'], rec['et_utc']
            if rec['camera_uid'] != uid or type(stamp) is not int or stamp <= 0:
                raise ValueError('Historical message identity mismatch')
            for table in ('events', 'historical_deliveries', 'delivery_marks'):
                if db.execute(f'SELECT 1 FROM {table} WHERE camera_uid=? AND itemid=? AND et_utc<>?',
                              (uid, ident, stamp)).fetchone():
                    raise ValueError('Historical event timestamp conflict')
            state = routes.target_state(db, uid, ident, key)
            if state in ('sent', 'sent_history') and not resend:
                raise ValueError('Known prior delivery requires --resend')
            if state == 'unknown_history' and not allow_unknown:
                raise ValueError('Unknown prior delivery requires --allow-unknown-history')
            db.execute('INSERT INTO historical_deliveries VALUES (?,?,?,?,?,?,NULL,?,?,?,?,?)',
                       (uid, name, ident, message_id, stamp, now,
                        json.dumps(rec['metadata'], ensure_ascii=False, allow_nan=False),
                        rec['path'], rec['sha256'], rec['size'], saved))
            routes.refresh(db, uid, ident)
    return True


def _complete(db, group, accepted):
    args = (group.camera_uid, group.route_name, group.message_id)
    sql = ' WHERE camera_uid=? AND route_name=? AND message_id=? AND accepted_utc IS NULL'
    if accepted is None:
        cur = db.execute('DELETE FROM historical_deliveries' + sql, args)
    else:
        cur = db.execute('UPDATE historical_deliveries SET accepted_utc=?' + sql, (accepted, *args))
    if cur.rowcount != len(group.items):
        raise ValueError('Historical resolution group mismatch')
    for ident, stamp in group.items:
        if accepted is None:
            routes.refresh(db, group.camera_uid, ident)
        else:
            routes.mark(db, group.camera_uid, ident, stamp, group.route_name, accepted)
    if accepted is not None:
        clear_retry(db, *args[:2])


def finish(db, uid, message_id, now, count, *, name):
    if type(now) is not int or now <= 0 or count < 1:
        raise ValueError('Invalid historical acceptance')
    with db:
        db.execute('BEGIN IMMEDIATE')
        group = uncertain_message(db, uid, name, message_id)
        if len(group.items) != count:
            raise ValueError('Historical receipt acceptance mismatch')
        _complete(db, group, now)


def rollback_unsent(db, uid, message_id, count, *, name, failure_time=None):
    with db:
        db.execute('BEGIN IMMEDIATE')
        group = uncertain_message(db, uid, name, message_id)
        if len(group.items) != count:
            raise ValueError('Historical receipt rollback mismatch')
        _complete(db, group, None)
        if failure_time is not None:
            return record_failure(db, uid, name, failure_time)


class UncertainMessage(NamedTuple):
    camera_uid: str
    route_name: str
    message_id: str
    started_utc: int
    route_json: str
    items: tuple


def uncertain_message(db, uid, name, message_id, *, automatic=False):
    return checked_group(db, uid, name, message_id, None, automatic=automatic)


def checked_group(db, uid, name, message_id, expected, *, automatic=False):
    if automatic:
        sql = """SELECT d.itemid,e.et_utc,d.started_utc,d.accepted_utc,s.route_json,r.state
            FROM deliveries d LEFT JOIN events e USING(camera_uid,itemid)
            LEFT JOIN delivery_routes s USING(camera_uid,itemid,route_name)
            LEFT JOIN event_routes r USING(camera_uid,itemid,route_name)
            WHERE d.camera_uid=? AND d.route_name=? AND d.message_id=? ORDER BY d.itemid"""
    else:
        sql = """SELECT itemid,et_utc,started_utc,accepted_utc,route_json,'uncertain'
            FROM historical_deliveries WHERE camera_uid=? AND route_name=? AND message_id=? ORDER BY itemid"""
    rows = db.execute(sql, (uid, name, message_id)).fetchall()
    if not rows:
        raise ValueError('Unresolved message not found')
    started, raw = rows[0][2], rows[0][4]
    if type(started) is not int or started <= 0 or not isinstance(raw, str):
        raise ValueError('Invalid message evidence')
    required = 'accepted' if automatic and expected is not None else 'uncertain'
    if any(type(stamp) is not int or stamp <= 0 or not ident or began != started or accepted != expected
           or saved != raw or state != required for ident, stamp, began, accepted, saved, state in rows):
        raise ValueError('Message is not consistently unresolved or accepted')
    items = tuple((ident, stamp) for ident, stamp, *_ in rows)
    snapshot = json.loads(raw)
    if (not isinstance(snapshot, dict) or snapshot.get('route_name') != name
            or snapshot.get('items') != [list(x) for x in items]
            or snapshot.get('recipient', '').lower() != routes.receipt_target(db, uid, name)):
        raise ValueError('Incomplete message or group changed since inspection')
    if expected is not None:
        return items
    if any(not routes.consistent(db, uid, ident) for ident, _ in items):
        raise ValueError('Inconsistent event route evidence')
    return UncertainMessage(uid, name, message_id, started, raw, items)


def list_uncertain(db, uid, name=None, *, automatic=False):
    table = 'deliveries' if automatic else 'historical_deliveries'
    ids = db.execute(f'SELECT DISTINCT route_name,message_id FROM {table} WHERE camera_uid=? '
                     'AND accepted_utc IS NULL AND (? IS NULL OR route_name=?)', (uid, name, name))
    return sorted((uncertain_message(db, uid, route, mid, automatic=automatic) for route, mid in ids),
                  key=lambda m: (m.started_utc, m.route_name, m.message_id))


def record_resolution(db, kind, message, decision, now, evidence):
    db.execute('INSERT INTO delivery_resolutions VALUES (?,?,?,?,?,?,?,?,?,?)',
               (kind, message.camera_uid, message.route_name, message.message_id, message.started_utc,
                now, decision, message.route_json, json.dumps(message.items), evidence))


def resolve_uncertain(db, expected, decision, now):
    if db.in_transaction:
        raise ValueError('Resolution needs an idle transaction')
    if (not isinstance(expected, UncertainMessage) or decision not in ('accepted','not-submitted')
            or type(now) is not int or now < expected.started_utc):
        raise ValueError('Invalid historical resolution')
    with db:
        db.execute('BEGIN IMMEDIATE')
        current = uncertain_message(db, expected.camera_uid, expected.route_name, expected.message_id)
        if current != expected:
            raise ValueError('Historical message changed since inspection')
        record_resolution(db, 'historical', current, decision, now, None)
        _complete(db, current, now if decision == 'accepted' else None)
    return len(current.items)
