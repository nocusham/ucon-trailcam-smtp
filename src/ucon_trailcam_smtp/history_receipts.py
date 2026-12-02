"""Historical delivery evidence, independent of the original automatic receipt.

All writes require the existing queue lock. A reservation is uncertain
until confirmed accepted or proven not submitted.
"""
import json
from typing import NamedTuple

from ucon_trailcam_smtp.smtp_retry import table_exists


def exists(db):
    return table_exists(db, 'historical_deliveries')


def exclusion(db, alias, *, uncertain_only=False):
    if not exists(db):
        return ''
    return (' AND NOT EXISTS (SELECT 1 FROM historical_deliveries hd WHERE '
            f'hd.camera_uid={alias}.camera_uid AND hd.itemid={alias}.itemid'
            + (' AND hd.accepted_utc IS NULL' if uncertain_only else '') + ')')


def protected(db, uid, ident):
    return exists(db) and db.execute('SELECT 1 FROM historical_deliveries WHERE camera_uid=? '
                                     'AND itemid=? LIMIT 1', (uid,ident)).fetchone() is not None


def camera_uncertain(db, uid):
    """Both senders share a camera-wide interlock, including old queue formats."""
    if db.execute("SELECT 1 FROM events WHERE camera_uid=? AND state='uncertain' LIMIT 1",
                  (uid,)).fetchone():
        return True
    return any(table_exists(db, table) and db.execute(
        f'SELECT 1 FROM {table} WHERE camera_uid=? AND accepted_utc IS NULL LIMIT 1',
        (uid,)).fetchone() for table in ('deliveries', 'historical_deliveries'))


def event_uncertain(db, uid, ident):
    return exists(db) and db.execute('SELECT 1 FROM historical_deliveries WHERE camera_uid=? '
                                     'AND itemid=? AND accepted_utc IS NULL LIMIT 1',(uid,ident)).fetchone() is not None


def observations(db, uid, begin, end):
    if not exists(db):
        return {}
    rows = db.execute('SELECT itemid,et_utc,accepted_utc,metadata_json FROM historical_deliveries '
                      'WHERE camera_uid=? AND et_utc>=? AND et_utc<? ORDER BY started_utc,message_id',
                      (uid,begin,end))
    result = {}
    for ident,stamp,accepted,raw in rows:
        previous = result.get(ident)
        if previous and previous[0]!=stamp:
            raise ValueError('Historical receipt identity conflict')
        state = 'uncertain' if accepted is None or (previous and previous[1]=='uncertain') else 'sent_history'
        result[ident]=(stamp,state,raw)
    return result


def reserve(db, uid, records, message_id, now, route, *, resend=False, allow_unknown=False):
    """Reserve a single message's verified records before SMTP, atomically."""
    if not records or not message_id or type(now) is not int or now<=0:
        raise ValueError('Invalid historical message reservation')
    with db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('''CREATE TABLE IF NOT EXISTS historical_deliveries (
            camera_uid TEXT NOT NULL, itemid TEXT NOT NULL, message_id TEXT NOT NULL,
            et_utc INTEGER NOT NULL, started_utc INTEGER NOT NULL, accepted_utc INTEGER,
            metadata_json TEXT NOT NULL, path TEXT NOT NULL, sha256 TEXT NOT NULL,
            size INTEGER NOT NULL, route_json TEXT NOT NULL,
            PRIMARY KEY(camera_uid,itemid,message_id))''')
        if camera_uncertain(db,uid):
            raise ValueError('Camera has unresolved SMTP outcome')
        for rec in records:
            ident,stamp = rec['itemid'],rec['et_utc']
            if rec['camera_uid']!=uid or type(stamp) is not int or stamp<=0:
                raise ValueError('Historical message identity mismatch')
            event = db.execute('SELECT et_utc,state FROM events WHERE camera_uid=? AND itemid=?',
                               (uid,ident)).fetchone()
            prior = db.execute('SELECT et_utc FROM historical_deliveries WHERE camera_uid=? AND itemid=?',
                               (uid,ident)).fetchall()
            if (event and event[0]!=stamp) or any(p[0]!=stamp for p in prior):
                raise ValueError('Historical event timestamp conflict')
            accepted = None
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='deliveries'").fetchone():
                accepted = db.execute('SELECT accepted_utc FROM deliveries WHERE camera_uid=? AND itemid=?',
                                      (uid,ident)).fetchone()
            if accepted is not None and (type(accepted[0]) is not int or accepted[0]<=0):
                raise ValueError('Unresolved original SMTP receipt')
            known = bool(prior or accepted or (event and event[1] in ('sent','sent_history','sent_manual')))
            if known and not resend:
                raise ValueError('Known prior delivery requires --resend')
            if not known and event is None and not allow_unknown:
                raise ValueError('Unknown prior delivery requires --allow-unknown-history')
            if event and event[1] not in ('pending','downloaded','expired','sent','sent_history','sent_manual',
                                          'smtp_oversize'):
                raise ValueError('Unexpected original event state')
            db.execute('INSERT INTO historical_deliveries VALUES (?,?,?,?,?,NULL,?,?,?,?,?)',
                       (uid,ident,message_id,stamp,now,json.dumps(rec['metadata'],ensure_ascii=False,allow_nan=False),
                        rec['path'],rec['sha256'],rec['size'],json.dumps(route,ensure_ascii=False,allow_nan=False)))


def finish(db, uid, message_id, now, count):
    if type(now) is not int or now<=0 or count<1:
        raise ValueError('Invalid historical acceptance')
    with db:
        db.execute('BEGIN IMMEDIATE')
        cur = db.execute('UPDATE historical_deliveries SET accepted_utc=? WHERE camera_uid=? '
                         'AND message_id=? AND accepted_utc IS NULL',(now,uid,message_id))
        if cur.rowcount!=count:
            raise ValueError('Historical receipt acceptance mismatch')


def rollback_unsent(db, uid, message_id, count):
    """Only call after transport proves the message was never submitted."""
    if count<1:
        raise ValueError('Invalid historical rollback')
    with db:
        db.execute('BEGIN IMMEDIATE')
        cur = db.execute('DELETE FROM historical_deliveries WHERE camera_uid=? AND message_id=? '
                         'AND accepted_utc IS NULL',(uid,message_id))
        if cur.rowcount!=count:
            raise ValueError('Historical receipt rollback mismatch')


class UncertainMessage(NamedTuple):
    """Private operator snapshot of one complete unresolved SMTP message."""
    camera_uid: str
    message_id: str
    started_utc: int
    route_json: str | None
    items: tuple


def _uncertain_message(db, uid, message_id):
    rows = db.execute(
        'SELECT itemid,et_utc,started_utc,accepted_utc,route_json '
        'FROM historical_deliveries WHERE camera_uid=? AND message_id=? ORDER BY itemid',
        (uid,message_id)).fetchall()
    if not rows:
        raise ValueError('Historical message not found')
    started, route = rows[0][2], rows[0][4]
    if (type(started) is not int or started<=0 or not isinstance(route,str)
            or not isinstance(json.loads(route),dict)):
        raise ValueError('Invalid historical message evidence')
    if any(type(stamp) is not int or stamp<=0 or not isinstance(ident,str) or not ident
           or type(began) is not int or began!=started or accepted is not None or saved_route!=route
           for ident,stamp,began,accepted,saved_route in rows):
        raise ValueError('Historical message is not consistently unresolved')
    return UncertainMessage(uid,message_id,started,route,
                            tuple((ident,stamp) for ident,stamp,_,_,_ in rows))


def list_uncertain(db, uid):
    """Read-only snapshot; no lazy schema initialization or receipt writes."""
    if not exists(db):
        return []
    ids = db.execute('SELECT DISTINCT message_id FROM historical_deliveries '
                     'WHERE camera_uid=? AND accepted_utc IS NULL',(uid,)).fetchall()
    return sorted((_uncertain_message(db,uid,mid) for mid, in ids),
                  key=lambda m:(m.started_utc,m.message_id))


def record_resolution(db, kind, message, decision, now, evidence):
    """Retain the decision and original reservation inside the resolution transaction."""
    db.execute('''CREATE TABLE IF NOT EXISTS delivery_resolutions (
            kind TEXT NOT NULL, camera_uid TEXT NOT NULL, message_id TEXT NOT NULL,
            started_utc INTEGER NOT NULL, resolved_utc INTEGER NOT NULL,
            decision TEXT NOT NULL, route_json TEXT, items_json TEXT NOT NULL, evidence TEXT,
            PRIMARY KEY(kind,camera_uid,message_id))''')
    db.execute('INSERT INTO delivery_resolutions VALUES (?,?,?,?,?,?,?,?,?)',
               (kind, message.camera_uid, message.message_id, message.started_utc, now,
                decision, message.route_json, json.dumps(message.items), evidence))


def resolve_uncertain(db, expected, decision, now):
    """Resolve a complete message after explicit operator verification.

    The caller must hold the shared queue lock and ensure the service is
    stopped. The expected snapshot must come from list_uncertain. The
    accepted decision records the confirmation time, not an inferred
    transport timestamp. not-submitted requires positive evidence that
    SMTP did not accept the message; absence from an inbox is insufficient.
    No transport, event transitions, retry reset or file deletion here.
    """
    if not isinstance(expected,UncertainMessage) or decision not in ('accepted','not-submitted'):
        raise ValueError('Invalid historical resolution decision')
    if type(now) is not int or now<=0 or now<expected.started_utc:
        raise ValueError('Invalid historical resolution timestamp')
    if db.in_transaction:
        raise ValueError('Historical resolution requires an idle transaction')
    with db:
        db.execute('BEGIN IMMEDIATE')
        if not exists(db):
            raise ValueError('Historical message not found')
        current = _uncertain_message(db,expected.camera_uid,expected.message_id)
        if current!=expected:
            raise ValueError('Historical message changed since inspection')
        record_resolution(db, 'historical', current, decision, now, None)
        if decision=='accepted':
            cur = db.execute('UPDATE historical_deliveries SET accepted_utc=? '
                             'WHERE camera_uid=? AND message_id=? AND accepted_utc IS NULL',
                             (now,current.camera_uid,current.message_id))
        else:
            cur = db.execute('DELETE FROM historical_deliveries '
                             'WHERE camera_uid=? AND message_id=? AND accepted_utc IS NULL',
                             (current.camera_uid,current.message_id))
        if cur.rowcount!=len(current.items):
            raise ValueError('Historical resolution group mismatch')
    return len(current.items)
