"""MIME message sizing and recently observed limits for each SMTP route."""
import json
import time

from ucon_trailcam_smtp.smtp_retry import table_exists


DEFAULT_MAX_MESSAGE_BYTES = 10 * 1024 * 1024
SIZE_LIMIT_TTL = 24 * 60 * 60


def message_bytes(message):
    return len(message.as_bytes(policy=message.policy.clone(linesep='\r\n')))


def _route_key(route):
    return json.dumps([route.get(key) for key in ('host', 'port', 'security', 'sender', 'recipient')])


def effective_limit(db, uid, route, configured):
    if route is None or not table_exists(db, 'smtp_size_limits'):
        return configured
    now = int(time.time())
    saved = db.execute('SELECT size_limit FROM smtp_size_limits WHERE camera_uid=? AND route_key=? '
                       'AND observed_utc BETWEEN ? AND ?', (uid, _route_key(route), now - SIZE_LIMIT_TTL, now)).fetchone()
    return min(configured, saved[0]) if saved else configured


def remember_limit(db, uid, route, limit):
    if route is None:
        return
    with db:
        db.execute('''CREATE TABLE IF NOT EXISTS smtp_size_limits (
            camera_uid TEXT PRIMARY KEY, route_key TEXT NOT NULL,
            size_limit INTEGER NOT NULL, observed_utc INTEGER NOT NULL)''')
        db.execute('INSERT OR REPLACE INTO smtp_size_limits VALUES (?,?,?,?)',
                   (uid, _route_key(route), limit, int(time.time())))
