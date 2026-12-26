"""Persistent, discovery-only event queue; no download or delivery worker."""
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from ucon_trailcam_smtp import queue_schema, route_state
from ucon_trailcam_smtp.cloud_providers import split_camera_key
from ucon_trailcam_smtp.event_metadata import event_metadata, valid_event_timestamp


class QueueError(Exception):
    pass


def open_queue(path):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        fresh = False
    else:
        os.close(fd)
        fresh = True
    db = sqlite3.connect(path, timeout=10)
    try:
        if fresh:
            queue_schema.initialize(db)
        else:
            queue_schema.validate(db)
        return db
    except Exception:
        db.close()
        raise


def ingest_events(path, camera_key, items, *, routes, observed_ids=None):
    _, raw_uid = split_camera_key(camera_key)
    if not routes or any(route.queue_key != camera_key or not route.enabled for route in routes):
        raise QueueError('Explicit active camera routes required')
    return _ingest(path, camera_key, raw_uid, items, observed_ids,
                   [(r.route_name, r.recipient) for r in routes])


def _ingest(path, key, raw_uid, items, observed_ids, targets):
    """Store matching events and optionally collect committed observations."""
    added = known = rejected = 0
    observed = [] if observed_ids is not None else None
    with closing(open_queue(path)) as db, db:
        # Serialize writers before checking identity.
        db.execute('BEGIN IMMEDIATE')
        table = 'events' if targets else 'diagnostic_events'
        other = 'diagnostic_events' if targets else 'events'
        if db.execute(f'SELECT 1 FROM {other} LIMIT 1').fetchone():
            raise QueueError('Use a detached diagnostic queue')
        if not targets and db.execute('SELECT 1 FROM cloud_runtime').fetchone():
            raise QueueError('Use a detached diagnostic queue')
        for name, address in targets or ():
            route_state.bind(db, key, name, address)
        for item in items:
            if not isinstance(item, dict) or item.get('uid', item.get('device_uid')) != raw_uid:
                rejected += 1
                continue
            ident, stamp = item.get('itemid'), item.get('et_utc')
            if (not isinstance(ident, str) or not ident.strip() or len(ident) > 512
                    or not valid_event_timestamp(stamp)):
                rejected += 1
                continue
            try:
                metadata = json.dumps(event_metadata(item), ensure_ascii=False, allow_nan=False)
            except (ValueError, TypeError):
                rejected += 1
                continue
            if len(metadata.encode('utf-8')) > 1_048_576:
                rejected += 1
                continue
            previous = db.execute(f'SELECT et_utc FROM {table} WHERE camera_uid=? AND itemid=?',
                                  (key, ident)).fetchone()
            if previous is not None:
                if previous[0] != stamp:
                    raise QueueError('Event ID reused with a different timestamp; batch rolled back')
                known += 1
            else:
                if targets:
                    route_state.create_event(db, key, ident, stamp, metadata, targets)
                else:
                    db.execute('INSERT INTO diagnostic_events VALUES (?,?,?,?)', (key, ident, stamp, metadata))
                added += 1
            if observed is not None:
                observed.append(ident)
        pending = db.execute("SELECT count(*) FROM events WHERE camera_uid=? AND state='pending'",
                             (key,)).fetchone()[0]
    if observed is not None:
        observed_ids.extend(observed)
    return added, known, rejected, pending


def ingest_diagnostic_events(path, camera_key, items):
    """Record observations in an isolated queue without automatic deliveries."""
    from ucon_trailcam_smtp.maintenance_guard import require_startable
    from ucon_trailcam_smtp.queue_download import batch_lock

    _, raw_uid = split_camera_key(camera_key)
    require_startable(None, path)
    with batch_lock(path, create=True):
        require_startable(None, path)
        return _ingest(path, camera_key, raw_uid, items, None, None)
