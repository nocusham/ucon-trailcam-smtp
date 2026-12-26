"""Synthetic named destinations and queue-v3 receipts for offline tests."""
import json
from types import SimpleNamespace

from ucon_trailcam_smtp import event_queue, route_state
from ucon_trailcam_smtp.camera_smtp import Camera
from ucon_trailcam_smtp.cloud_providers import camera_key
from ucon_trailcam_smtp.history_receipts import snapshot
from ucon_trailcam_smtp.queue_schema import initialize

NAME = 'primary'
ADDRESS = 'r@example.invalid'
ROUTE = dict(route_name=NAME, recipient=ADDRESS, host='smtp.example.invalid',
             security='tls', port=465, sender='s@example.invalid')


def camera(*routes):
    first = routes[0]
    return Camera(first.name, first.uid, True, routes, False, 7, 3, first.timezone,
                  'native', first.camera_timezone, first.image_footer, provider=first.provider)


def ingest(path, uid, items):
    key = uid if ':' in uid else camera_key('ucon', uid)
    route = SimpleNamespace(uid=uid, queue_key=key, enabled=True, route_name=NAME, recipient=ADDRESS)
    return event_queue.ingest_events(path, key, items, routes=[route])


def seed(db, uid, ident, stamp, state='pending', raw=None, *, recipient=ADDRESS, accepted=123,
         message_id=None):
    raw = raw or json.dumps({'itemid': ident, 'et_utc': stamp, 'type': 1})
    route_state.create_event(db, uid, ident, stamp, raw, [(NAME, recipient)])
    if state in ('sent', 'uncertain'):
        when = accepted if state == 'sent' else None
        db.execute('INSERT INTO deliveries VALUES (?,?,?,?,?,?)',
                   (uid, NAME, ident, message_id or ident, 1, when))
        db.execute('INSERT INTO delivery_routes VALUES (?,?,?,?)',
                   (uid, NAME, ident, snapshot(dict(ROUTE, recipient=recipient), [(ident, stamp)])))
    if state in ('sent', 'sent_manual', 'sent_history') and accepted:
        route_state.mark(db, uid, ident, stamp, NAME, accepted)
    elif state in ('uncertain', 'smtp_oversize', 'expired'):
        route_state.change_state(db, uid, ident, NAME, 'open', state)
    db.execute('UPDATE events SET state=? WHERE camera_uid=? AND itemid=?', (state, uid, ident))


def seed_many(db, rows):
    for row in rows:
        seed(db, *row)
