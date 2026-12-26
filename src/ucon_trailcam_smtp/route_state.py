"""Shared invariants for automatic plans, historical evidence and file ownership.

The caller holds the queue lock. All mutations participate in its transaction.
"""
import json

from ucon_trailcam_smtp.safe_diagnostics import RecipientChanged


def bind(db, uid, name, recipient):
    key = recipient.lower()
    row = db.execute('SELECT recipient_key FROM smtp_route_bindings WHERE camera_uid=? AND route_name=?',
                     (uid, name)).fetchone()
    if row is None:
        db.execute('INSERT INTO smtp_route_bindings VALUES (?,?,?)', (uid, name, key))
    elif row != (key,):
        raise RecipientChanged()
    return key


def check_bindings(db, profiles):
    """Check all configured names before any network access, without changing previews."""
    for profile in profiles:
        for route in profile.routes:
            row = db.execute('SELECT recipient_key FROM smtp_route_bindings '
                             'WHERE camera_uid=? AND route_name=?', (profile.queue_key, route.route_name)).fetchone()
            if row and row != (route.recipient.lower(),):
                raise RecipientChanged()


def create_event(db, uid, ident, stamp, raw, targets):
    plan = {name: bind(db, uid, name, address) for name, address in targets}
    if not plan or len(plan) != len(targets) or len(set(plan.values())) != len(plan):
        raise ValueError('Missing or ambiguous route plan')
    if db.execute('SELECT 1 FROM historical_deliveries WHERE camera_uid=? AND itemid=? AND et_utc<>? '
                  'UNION ALL SELECT 1 FROM delivery_marks WHERE camera_uid=? AND itemid=? AND et_utc<>?',
                  (uid, ident, stamp) * 2).fetchone():
        raise ValueError('Conflicting historical identity')
    db.execute("INSERT INTO events VALUES (?,?,?,?,'pending',?)",
               (uid, ident, stamp, raw, json.dumps(plan, sort_keys=True)))
    for name, key in plan.items():
        mark = db.execute('SELECT accepted_utc FROM delivery_marks WHERE camera_uid=? AND itemid=? '
                          'AND recipient_key=?', (uid, ident, key)).fetchone()
        db.execute('INSERT INTO event_routes(camera_uid,itemid,route_name,state,accepted_utc) VALUES (?,?,?,?,?)',
                   (uid, ident, name, 'accepted' if mark else 'open', mark[0] if mark else None))
    refresh(db, uid, ident)


def receipt_target(db, uid, name):
    row = db.execute('SELECT recipient_key FROM smtp_route_bindings WHERE camera_uid=? AND route_name=?',
                     (uid, name)).fetchone()
    if not row:
        raise ValueError('Missing SMTP route binding')
    return row[0]


def blocked(db, uid, key=None):
    """An unresolved attempt locks this mailbox on this camera, including aliases."""
    for table, predicate in (('event_routes', "state='uncertain'"), ('deliveries', 'accepted_utc IS NULL'),
                             ('historical_deliveries', 'accepted_utc IS NULL')):
        if db.execute(f'SELECT 1 FROM {table} JOIN smtp_route_bindings USING(camera_uid,route_name) '
                      f'WHERE camera_uid=? AND {predicate} AND (? IS NULL OR recipient_key=?) LIMIT 1',
                      (uid, key, key)).fetchone():
            return True
    return False


def target_state(db, uid, ident, key):
    """History eligibility for a single recipient. Never infer success from the aggregate."""
    if not consistent(db, uid, ident):
        raise ValueError('Inconsistent event route evidence')
    if db.execute('SELECT 1 FROM delivery_marks WHERE camera_uid=? AND itemid=? AND recipient_key=?',
                  (uid, ident, key)).fetchone():
        return 'sent_history'
    row = db.execute('SELECT state FROM event_routes JOIN smtp_route_bindings USING(camera_uid,route_name) '
                     'WHERE camera_uid=? AND itemid=? AND recipient_key=?', (uid, ident, key)).fetchone()
    if row is None:
        return 'unknown_history'
    return {'open': 'pending', 'accepted': 'sent'}.get(row[0], row[0])


def mark(db, uid, ident, stamp, name, accepted):
    if type(accepted) is not int or accepted <= 0:
        raise ValueError('Invalid SMTP acceptance')
    key = receipt_target(db, uid, name)
    cur = db.execute('''INSERT INTO delivery_marks VALUES (?,?,?,?,?)
        ON CONFLICT(camera_uid,itemid,recipient_key) DO UPDATE SET
        accepted_utc=MAX(accepted_utc,excluded.accepted_utc) WHERE et_utc=excluded.et_utc''',
                     (uid, ident, key, stamp, accepted))
    if cur.rowcount != 1:
        raise ValueError('Conflicting delivery timestamp')
    db.execute("""UPDATE event_routes SET state='accepted',
        accepted_utc=MAX(COALESCE(accepted_utc,0),?),prepare_due_utc=0
        WHERE camera_uid=? AND itemid=? AND route_name IN
        (SELECT route_name FROM smtp_route_bindings WHERE camera_uid=? AND recipient_key=?)""",
               (accepted, uid, ident, uid, key))
    refresh(db, uid, ident)


def aggregate(states, downloaded, automatic, historical_hold):
    if not states or not set(states) <= {'open', 'uncertain', 'accepted', 'expired', 'smtp_oversize'}:
        raise ValueError('Empty or invalid route plan')
    if historical_hold or 'uncertain' in states:
        return 'uncertain'
    if 'smtp_oversize' in states:
        return 'smtp_oversize'
    if 'open' in states:
        return 'downloaded' if downloaded else 'pending'
    if 'expired' in states:
        return 'partial' if 'accepted' in states else 'expired'
    if not downloaded:
        return 'sent_history'
    return 'sent' if automatic else 'sent_manual'


def projected(db, uid, ident):
    args = (uid, ident)
    event = db.execute('SELECT plan_json FROM events WHERE camera_uid=? AND itemid=?', args).fetchone()
    if not event:
        return None  # Historical export outside the automatic queue.
    rows = db.execute('SELECT route_name,recipient_key,state FROM event_routes '
                      'JOIN smtp_route_bindings USING(camera_uid,route_name) '
                      'WHERE camera_uid=? AND itemid=?', args).fetchall()
    plan = {name: key for name, key, _ in rows}
    if len(set(plan.values())) != len(plan) or plan != json.loads(event[0]):
        raise ValueError('Inconsistent automatic route plan')
    def has(table, extra=''):
        return db.execute(f'SELECT 1 FROM {table} WHERE camera_uid=? AND itemid=?' + extra, args).fetchone()
    return aggregate({r[2] for r in rows}, has('downloads'), has('deliveries', ' AND accepted_utc>0'),
                     has('historical_deliveries', ' AND accepted_utc IS NULL'))


def consistent(db, uid, ident):
    """The aggregate, plan and evidence must agree before any irreversible action."""
    args = uid, ident
    event = db.execute('SELECT state,et_utc FROM events WHERE camera_uid=? AND itemid=?', args).fetchone()
    if not event:
        return True
    if event[0] != projected(db, *args):
        return False
    if db.execute("""SELECT 1 FROM event_routes r JOIN smtp_route_bindings USING(camera_uid,route_name)
            LEFT JOIN delivery_marks m USING(camera_uid,itemid,recipient_key)
            LEFT JOIN deliveries d USING(camera_uid,itemid,route_name)
            LEFT JOIN delivery_routes s USING(camera_uid,itemid,route_name)
            WHERE camera_uid=? AND itemid=? AND (
                r.accepted_utc IS NOT m.accepted_utc OR m.et_utc<>?
                OR (d.message_id IS NULL)<>(s.route_json IS NULL)
                OR (r.state='uncertain')<>(d.message_id IS NOT NULL AND d.accepted_utc IS NULL)
                OR (d.accepted_utc IS NOT NULL AND (r.state<>'accepted' OR d.accepted_utc>r.accepted_utc)))""",
                  (*args, event[1])).fetchone():
        return False
    return True


def refresh(db, uid, ident):
    state = projected(db, uid, ident)
    if state is not None:
        db.execute('UPDATE events SET state=? WHERE camera_uid=? AND itemid=?', (state, uid, ident))
    return state


def change_state(db, uid, ident, name, before, after):
    cur = db.execute('UPDATE event_routes SET state=?,prepare_due_utc=0 '
                     'WHERE camera_uid=? AND itemid=? AND route_name=? AND state=?',
                     (after, uid, ident, name, before))
    if cur.rowcount != 1:
        raise ValueError('Route state changed before submission')
    refresh(db, uid, ident)


def needs_download(active=None):
    """SQL for an event aliased e. Check each open target before applying LIMIT."""
    names = '' if active is None else ' AND r.route_name IN (SELECT value FROM json_each(?))'
    return ("""NOT EXISTS (SELECT 1 FROM downloads d WHERE d.camera_uid=e.camera_uid AND d.itemid=e.itemid)
        AND NOT EXISTS (SELECT 1 FROM media_cleanup c WHERE c.camera_uid=e.camera_uid AND c.itemid=e.itemid)
        AND NOT EXISTS (SELECT 1 FROM deliveries d WHERE d.camera_uid=e.camera_uid AND d.itemid=e.itemid)
        AND NOT EXISTS (SELECT 1 FROM event_routes h WHERE h.camera_uid=e.camera_uid AND h.itemid=e.itemid
                        AND h.state IN ('uncertain','smtp_oversize'))
        AND EXISTS (SELECT 1 FROM event_routes r JOIN smtp_route_bindings b USING(camera_uid,route_name)
        WHERE r.camera_uid=e.camera_uid AND r.itemid=e.itemid AND r.state='open'""" + names + """
        AND NOT EXISTS (SELECT 1 FROM historical_deliveries h
            JOIN smtp_route_bindings x USING(camera_uid,route_name)
            WHERE h.camera_uid=r.camera_uid AND x.recipient_key=b.recipient_key AND h.accepted_utc IS NULL)
        AND NOT EXISTS (SELECT 1 FROM event_routes u JOIN smtp_route_bindings x USING(camera_uid,route_name)
            WHERE u.camera_uid=r.camera_uid AND x.recipient_key=b.recipient_key AND u.state='uncertain')
        AND NOT EXISTS (SELECT 1 FROM delivery_marks m WHERE m.camera_uid=r.camera_uid
            AND m.itemid=r.itemid AND m.recipient_key=b.recipient_key))""",
            () if active is None else (json.dumps(list(active)),))


def needed(db, uid, ident, active=None):
    sql, params = needs_download(active)
    return bool(db.execute('SELECT 1 FROM events e WHERE camera_uid=? AND itemid=? AND ' + sql,
                           (uid, ident, *params)).fetchone())
