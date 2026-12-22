"""MIME message sizing and recently observed limits for each SMTP route."""
import json
import time


DEFAULT_MAX_MESSAGE_BYTES = 10 * 1024 * 1024
SIZE_LIMIT_TTL = 24 * 60 * 60


def message_bytes(message):
    return len(message.as_bytes(policy=message.policy.clone(linesep='\r\n')))


def _route_key(route):
    return json.dumps([route.get(key) for key in ('host', 'port', 'security', 'sender', 'recipient')])


def effective_limit(db, uid, route, configured):
    if route is None:
        return configured
    now = int(time.time())
    saved = db.execute('SELECT size_limit FROM smtp_size_limits WHERE camera_uid=? AND route_name=? AND route_key=? '
                       'AND observed_utc BETWEEN ? AND ?', (uid, route['route_name'], _route_key(route), now - SIZE_LIMIT_TTL, now)).fetchone()
    return min(configured, saved[0]) if saved else configured


def remember_limit(db, uid, route, limit):
    if route is None:
        return
    with db:
        db.execute('''INSERT INTO smtp_size_limits VALUES (?,?,?,?,?)
            ON CONFLICT(camera_uid,route_name) DO UPDATE SET route_key=excluded.route_key,
            size_limit=excluded.size_limit, observed_utc=excluded.observed_utc''',
                   (uid, route['route_name'], _route_key(route), limit, int(time.time())))
