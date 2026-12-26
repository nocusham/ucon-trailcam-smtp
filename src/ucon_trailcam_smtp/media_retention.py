"""Remove verified accepted and expired definitely unsent local originals."""
import argparse
import hashlib
import json
import os
import re
import sqlite3
import stat
import time
from itertools import chain
from contextlib import ExitStack, closing
from dataclasses import dataclass
from pathlib import Path
from ucon_trailcam_smtp.media_mounts import require_same_mount
from ucon_trailcam_smtp.safe_diagnostics import error_fields
from ucon_trailcam_smtp import route_state, queue_schema
from ucon_trailcam_smtp.history_receipts import checked_group, event_uncertain


@dataclass(frozen=True)
class Retention:
    enabled: bool = True
    days: int = 1  # Legacy day-based configuration.
    automatic_days: int = 90
    sent_image_hours: int | None = None
    metadata_days: int = 90
    delivery_receipt_days: int = 90
    incomplete_days: int = 7
    telemetry_days: int = 90

    @property
    def image_seconds(self):
        return self.sent_image_hours * 3600 if self.sent_image_hours is not None else self.days * 86400


def parse_retention(raw):
    if raw is None:
        return Retention()
    if not isinstance(raw, dict) or set(raw) - {'enabled', 'days', 'automatic_days', 'sent_image_hours',
                                                     'metadata_days', 'delivery_receipt_days', 'incomplete_days', 'telemetry_days'}:
        raise ValueError('Invalid retention configuration')
    enabled, days = raw.get('enabled', True), raw.get('days', 1)
    if type(enabled) is not bool or type(days) is not int or not 1 <= days <= 3650:
        raise ValueError('Invalid retention options')
    automatic_days = raw.get('automatic_days', 90)
    if type(automatic_days) is not int or not 1 <= automatic_days <= 3650:
        raise ValueError('Invalid automatic image age limit')
    hours = raw.get('sent_image_hours')
    if 'sent_image_hours' in raw and ('days' in raw or type(hours) is not int or not 1 <= hours <= 87600):
        raise ValueError('Invalid sent image hours or conflicting legacy days')
    metadata_days = raw.get('metadata_days', 90)
    receipt_days = raw.get('delivery_receipt_days', 90)
    incomplete_days = raw.get('incomplete_days', 7)
    telemetry_days = raw.get('telemetry_days', 90)
    if any(type(v) is not int or not 1 <= v <= 3650 for v in (metadata_days, receipt_days, incomplete_days, telemetry_days)):
        raise ValueError('Invalid metadata, receipt, incomplete attempt or telemetry retention days')
    return Retention(enabled, days, automatic_days, hours, metadata_days, receipt_days, incomplete_days, telemetry_days)


def capture_cutoff(now, automatic_days=90):
    """Inclusive lower capture-time bound for automatic processing."""
    if type(now) is not int or now < 0 or type(automatic_days) is not int or not 1 <= automatic_days <= 3650:
        raise ValueError('Invalid automatic capture window')
    return max(0, now - automatic_days * 86400)


def ordered_pages(db, query, params=()):
    """Fetch bounded pages while callers update or remove processed rows."""
    after = ()
    while True:
        seek = ' WHERE (order_at,camera_uid,itemid) > (?,?,?)' if after else ''
        rows = db.execute(f'SELECT * FROM ({query})' + seek +
                          ' ORDER BY order_at,camera_uid,itemid LIMIT 128', (*params, *after)).fetchall()
        if not rows:
            return
        yield from rows
        if len(rows) < 128:
            return
        last = rows[-1]
        after = (last[-1], last[0], last[1])


def eligible(db, uid, ident, cutoff, preview_expiry=0):
    """Check all destinations, including historical resends outside the plan."""
    args = uid, ident
    state, stamp = db.execute('SELECT state,et_utc FROM events WHERE camera_uid=? AND itemid=?', args).fetchone()
    if not route_state.consistent(db, *args):
        return False
    if state not in ('sent', 'sent_manual', 'partial', 'expired', 'sent_history'):
        if not (state == 'downloaded' and stamp < preview_expiry):
            return False
    for table in ('deliveries', 'historical_deliveries'):
        for name, mid, accepted in db.execute(f'SELECT route_name,message_id,accepted_utc FROM {table} '
                                              'WHERE camera_uid=? AND itemid=?', args):
            if not accepted:
                return False
            checked_group(db, uid, name, mid, accepted, automatic=table == 'deliveries')
        stamp_check = ' OR d.et_utc<>?' if table == 'historical_deliveries' else ''
        if db.execute(f"""SELECT 1 FROM {table} d JOIN smtp_route_bindings USING(camera_uid,route_name)
                LEFT JOIN delivery_marks m USING(camera_uid,itemid,recipient_key)
                WHERE camera_uid=? AND itemid=? AND (d.accepted_utc IS NULL OR m.accepted_utc IS NULL
                    OR d.accepted_utc>m.accepted_utc {stamp_check})""",
                      (*args, stamp) if stamp_check else args).fetchone():
            return False
    return not db.execute('SELECT 1 FROM delivery_marks WHERE camera_uid=? AND itemid=? '
                          'AND (et_utc<>? OR accepted_utc>?)', (*args, stamp, cutoff)).fetchone()


def candidates(db, cutoff, preview_expiry=0):
    """One row per original for automatic, historical, partial and expired events."""
    rows = ordered_pages(db, """SELECT e.camera_uid,e.itemid,d.path,d.sha256,d.size,e.et_utc AS order_at
        FROM events e JOIN downloads d USING(camera_uid,itemid)
        LEFT JOIN media_cleanup c USING(camera_uid,itemid)
        WHERE (c.removed_utc IS NULL OR c.removed_utc=0)
        AND (e.state IN ('sent','sent_manual','partial','expired') OR e.et_utc<?)""", (preview_expiry,))
    for row in rows:
        # A committed deletion intent survives a later increase of the interval.
        limit = 2**63-1 if deletion_intent(db, *row[:2], row[4]) else cutoff
        if eligible(db, *row[:2], limit, preview_expiry):
            yield row[:-1]


def expire_pending(db, cutoff, *, apply, active=None):
    """Expire individual open obligations, including paused and removed names."""
    with db:
        if apply:
            db.execute('BEGIN IMMEDIATE')
        rows = db.execute("""SELECT r.camera_uid,r.itemid,r.route_name
            FROM event_routes r JOIN events e USING(camera_uid,itemid)
            JOIN smtp_route_bindings b USING(camera_uid,route_name)
            WHERE r.state='open' AND e.et_utc<?
            AND NOT EXISTS (SELECT 1 FROM historical_deliveries h
                JOIN smtp_route_bindings x USING(camera_uid,route_name)
                WHERE h.camera_uid=r.camera_uid AND h.itemid=r.itemid AND x.recipient_key=b.recipient_key)
            AND NOT EXISTS (SELECT 1 FROM delivery_marks m WHERE m.camera_uid=r.camera_uid
                AND m.itemid=r.itemid AND m.recipient_key=b.recipient_key)
            AND NOT EXISTS (SELECT 1 FROM deliveries d WHERE d.camera_uid=r.camera_uid
                AND d.itemid=r.itemid AND d.route_name=r.route_name)
            ORDER BY e.et_utc,r.camera_uid,r.itemid,r.route_name LIMIT 1000""", (cutoff,)).fetchall()
        if apply:
            for uid, ident, name in rows:
                if not route_state.consistent(db, uid, ident):
                    raise ValueError('Inconsistent expiry evidence')
                route_state.change_state(db, uid, ident, name, 'open', 'expired')
                discard_expired_retry(db, uid, ident, active)
    return len(rows)


def discard_expired_retry(db, uid, ident, active=None):
    names = active.get(uid, ()) if active is not None else None
    if route_state.needed(db, uid, ident, names):
        return
    failed = db.execute('SELECT failures FROM download_retries WHERE camera_uid=? AND itemid=?',
                        (uid, ident)).fetchone()
    db.execute('DELETE FROM download_retries WHERE camera_uid=? AND itemid=?', (uid, ident))
    if failed and failed[0] > 0:
        # Expiration is not evidence that the camera recovered.
        predicate, params = route_state.needs_download(names)
        remaining = db.execute("""SELECT 1 FROM download_retries r JOIN events e USING(camera_uid,itemid)
            WHERE e.camera_uid=? AND r.failures>0 AND """ + predicate + ' LIMIT 1', (uid, *params)).fetchone()
        if remaining is None:
            db.execute("DELETE FROM health_incidents WHERE category='camera' AND scope=?", (uid,))


def deletion_intent(db, uid, ident, size):
    row = db.execute('SELECT removed_utc,size FROM media_cleanup WHERE camera_uid=? AND itemid=?',
                     (uid, ident)).fetchone()
    if row is None:
        return False
    if row != (0, size):
        raise ValueError('Unexpected cleanup receipt')
    return True


def finish_cleanup(db, uid, ident, now, size):
    with db:
        cur = db.execute('UPDATE media_cleanup SET removed_utc=? WHERE camera_uid=? AND itemid=? '
                         'AND removed_utc=0 AND size=?', (now, uid, ident, size))
        if cur.rowcount != 1:
            raise ValueError('Missing verified deletion intent')


def safe_directory(fd):
    info = os.fstat(fd)
    if info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise ValueError('Managed media directory not private to service owner')


class OriginalMismatch(ValueError):
    """An owner-controlled regular file disagrees with its recorded content."""


def inspect_original(db, root, root_fd, row, *, apply, now, cutoff=0):
    uid, ident, raw_path, digest, size = row
    key = hashlib.sha256(json.dumps([uid, ident]).encode()).hexdigest()
    path = Path(raw_path)
    rel = path.relative_to(root)
    if (len(rel.parts) != 3 or rel.parts[0] != key
            or not re.fullmatch(r'attempt-[A-Za-z0-9_-]+', rel.parts[1])
            or path.suffix.lower() not in ('.jpg', '.jpeg')
            or '..' in rel.parts or type(size) is not int or not 0 < size <= 16*1024*1024):
        raise ValueError('Unexpected managed media path or size')
    if db.execute('SELECT count(*) FROM downloads WHERE path=?', (raw_path,)).fetchone()[0] != 1:
        raise ValueError('Shared original path')
    pending = deletion_intent(db, uid, ident, size)
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as stack:
        key_fd = os.open(key, directory_flags, dir_fd=root_fd)
        stack.callback(os.close, key_fd)
        safe_directory(key_fd)
        require_same_mount(root_fd, key_fd)
        attempt_fd = os.open(rel.parts[1], directory_flags, dir_fd=key_fd)
        stack.callback(os.close, attempt_fd)
        safe_directory(attempt_fd)
        require_same_mount(root_fd, attempt_fd)
        try:
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=attempt_fd)
        except FileNotFoundError:
            if not pending:
                raise
            # The intent was committed after verifying the original, before
            # unlink. Only that exact missing path may be reconciled.
            if apply:
                os.fsync(attempt_fd)
                finish_cleanup(db, uid, ident, now, size)
        else:
            with os.fdopen(fd, 'rb') as source:
                info = os.fstat(source.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                        or info.st_nlink != 1):
                    raise ValueError('Unexpected original file identity')
                require_same_mount(root_fd, source.fileno())
                if info.st_size != size:
                    raise OriginalMismatch('Original differs from receipt')
                data = source.read(size+1)
                if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
                    raise OriginalMismatch('Original differs from receipt')
                current = os.stat(path.name, dir_fd=attempt_fd, follow_symlinks=False)
                if (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns) != (
                        info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns):
                    raise ValueError('Original changed during verification')
                if apply:
                    if not pending:
                        with db:
                            db.execute('BEGIN IMMEDIATE')
                            if not eligible(db, uid, ident, cutoff):
                                raise ValueError('Original no longer eligible for removal')
                            db.execute('INSERT INTO media_cleanup VALUES (?,?,0,?)', (uid, ident, size))
                    os.unlink(path.name, dir_fd=attempt_fd)
                    os.fsync(attempt_fd)
                    finish_cleanup(db, uid, ident, now, size)
        if apply:
            # Remove only empty, known attempt/key directories; never recurse.
            for name, parent in ((rel.parts[1], key_fd), (key, root_fd)):
                try:
                    os.rmdir(name, dir_fd=parent)
                except OSError:
                    pass
    return size


def reconcile_originals(db, root, now, *, apply=False, emit=print):
    """Requeue missing/changed unsent originals with an explicit operator action."""
    root = Path(root).resolve(strict=True)
    guard = ''.join(f' AND NOT EXISTS (SELECT 1 FROM {table} x WHERE '
                    'x.camera_uid=e.camera_uid AND x.itemid=e.itemid)'
                    for table in ('deliveries', 'delivery_routes', 'media_cleanup',
                                  'historical_deliveries', 'delivery_marks'))
    guard += """ AND EXISTS (SELECT 1 FROM event_routes r WHERE r.camera_uid=e.camera_uid
                  AND r.itemid=e.itemid AND r.state='open')
                AND NOT EXISTS (SELECT 1 FROM event_routes r WHERE r.camera_uid=e.camera_uid
                  AND r.itemid=e.itemid AND r.state NOT IN ('open','expired'))"""
    rows = ordered_pages(db, 'SELECT e.camera_uid,e.itemid,d.path,d.sha256,d.size,e.et_utc AS order_at '
                         'FROM events e JOIN downloads d USING(camera_uid,itemid) '
                         "WHERE e.state='downloaded'" + guard)
    count = 0
    with ExitStack() as stack:
        root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        stack.callback(os.close, root_fd)
        safe_directory(root_fd)
        for selected in rows:
            row = selected[:-1]
            uid, ident, path, digest, size = row
            if route_state.projected(db, uid, ident) != "downloaded":
                continue
            try:
                inspect_original(db, root, root_fd, row, apply=False, now=now)
            except FileNotFoundError:
                reason = 'missing'
            except OriginalMismatch:
                reason = 'content_changed'
            except (OSError, ValueError, TypeError) as exc:
                emit(f'Original repair skipped; {error_fields(exc)}.')
                continue
            else:
                continue
            if apply:
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    changed = db.execute("UPDATE events AS e SET state='pending' "
                                         "WHERE e.camera_uid=? AND e.itemid=? AND e.state='downloaded'" + guard,
                                         (uid, ident))
                    if changed.rowcount != 1:
                        raise ValueError('Unsent original changed during reconciliation')
                    db.execute('INSERT INTO original_repairs VALUES (?,?,?,?,?,?,?)',
                               (path, uid, ident, digest, size, reason, now))
                    removed = db.execute('DELETE FROM downloads WHERE camera_uid=? AND itemid=? AND path=?',
                                         (uid, ident, path))
                    if removed.rowcount != 1:
                        raise ValueError('Original receipt changed during reconciliation')
            count += 1
            emit(f'Unsent original repair: reason={reason}; apply={apply}. Existing files retained.')
    emit(f'Unsent originals requiring repair: {count}; apply={apply}.')
    return count


def reconcile_historical(db, *, apply, active=None):
    """Credit only an unambiguous exact mailbox match, including renamed routes."""
    with db:
        if apply:
            db.execute('BEGIN IMMEDIATE')
        rows = db.execute("""SELECT e.camera_uid,e.itemid,e.et_utc,r.route_name,MAX(h.accepted_utc)
            FROM events e JOIN event_routes r USING(camera_uid,itemid)
            JOIN smtp_route_bindings b USING(camera_uid,route_name)
            JOIN historical_deliveries h ON h.camera_uid=e.camera_uid AND h.itemid=e.itemid
            JOIN smtp_route_bindings x ON x.camera_uid=h.camera_uid AND x.route_name=h.route_name
            WHERE x.recipient_key=b.recipient_key AND r.state IN ('open','expired','smtp_oversize')
            GROUP BY e.camera_uid,e.itemid,r.route_name
            HAVING MIN(h.et_utc)=e.et_utc AND MAX(h.et_utc)=e.et_utc
            AND COUNT(*)=COUNT(h.accepted_utc) AND MIN(h.accepted_utc)>0 LIMIT 1000""").fetchall()
        if apply:
            for uid, ident, stamp, name, accepted in rows:
                key = route_state.receipt_target(db, uid, name)
                for saved_name, mid, when in db.execute('''SELECT route_name,message_id,accepted_utc
                        FROM historical_deliveries JOIN smtp_route_bindings USING(camera_uid,route_name)
                        WHERE camera_uid=? AND itemid=? AND recipient_key=?''', (uid, ident, key)):
                    checked_group(db, uid, saved_name, mid, when)
                route_state.mark(db, uid, ident, stamp, name, accepted)
                discard_expired_retry(db, uid, ident, active)
            # A normal history acceptance already updated the plan atomically.
            for uid, ident in db.execute("""SELECT camera_uid,itemid FROM download_retries
                    JOIN events USING(camera_uid,itemid) WHERE state IN ('sent_history','expired','partial')
                    LIMIT 1000""").fetchall():
                discard_expired_retry(db, uid, ident, active)
    return len(rows)


def cleanup(db, root, policy, now, *, apply=False, emit=print, active=None):
    if apply and not policy.enabled:
        raise ValueError('Enable retention explicitly before deleting files')
    if type(now) is not int or now <= 0:
        raise ValueError('Invalid cleanup timestamp')
    reconciled = reconcile_historical(db, apply=apply, active=active)
    if reconciled:
        emit(f'Retention: historical_reconciled={reconciled}; apply={apply}.')
    cutoff = capture_cutoff(now, policy.automatic_days)
    pending_count = expire_pending(db, cutoff, apply=apply, active=active)
    emit(f'Retention: expired_pending={pending_count}; apply={apply}.')
    image_cutoff = now - policy.image_seconds
    rows = candidates(db, image_cutoff, 0 if apply else cutoff)
    first = next(rows, None)
    if first is None:
        emit('Retention: eligible=0; removed=0; no file changes.')
        return 0, 0, 0
    root = Path(root).resolve(strict=True)
    count = total = skipped = 0
    with ExitStack() as stack:
        root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        stack.callback(os.close, root_fd)
        safe_directory(root_fd)
        for row in chain((first,), rows):
            if count >= 100:
                break
            try:
                size = inspect_original(db, root, root_fd, row, apply=apply, now=now, cutoff=image_cutoff)
            except (OSError, ValueError, TypeError) as exc:
                emit(f'Retention candidate skipped; {error_fields(exc)}.')
                skipped += 1
                continue
            count += 1
            total += size
    emit(f'Retention: {"removed" if apply else "would_remove"}={count}, bytes={total}, skipped={skipped}; receipts retained.')
    return count, total, skipped


def prune_metadata(db, root, policy, now, *, apply=False, emit=print):
    """Prune only terminal, reconciled events, independently of media age.

    The caller holds the queue lock. Marks survive detailed receipts and renames.
    """
    if apply and not policy.enabled:
        raise ValueError('Enable retention explicitly before pruning')
    if type(now) is not int or now <= 0:
        raise ValueError('Invalid cleanup timestamp')
    meta_cutoff = capture_cutoff(now, policy.metadata_days)
    auto_cutoff = capture_cutoff(now, policy.automatic_days)
    receipt_cutoff = now - policy.delivery_receipt_days * 86400
    root = Path(root).resolve()
    related = ('downloads', 'media_cleanup', 'download_retries')

    def one(table, columns, uid, ident):
        return db.execute(f'SELECT {columns} FROM {table} WHERE camera_uid=? AND itemid=?',
                          (uid, ident)).fetchone()

    def remove_related(uid, ident):
        for table in related:
            db.execute(f'DELETE FROM {table} WHERE camera_uid=? AND itemid=?', (uid, ident))

    def cleaned(uid, ident):
        original = one('downloads', 'path,size', uid, ident)
        removal = one('media_cleanup', 'removed_utc,size', uid, ident)
        if original is None or removal is None or removal[0] <= 0 or removal[1] != original[1]:
            return False
        try:
            path = Path(original[0])
            key = hashlib.sha256(json.dumps([uid, ident]).encode()).hexdigest()
            rel = path.relative_to(root)
            if (len(rel.parts) != 3 or rel.parts[0] != key or '..' in rel.parts
                    or not re.fullmatch(r'attempt-[A-Za-z0-9_-]+', rel.parts[1])
                    or path.suffix.lower() not in ('.jpg', '.jpeg')):
                return False
            # Never discard the last receipt of a file that still exists,
            # or of a path redirected through a symlink.
            for parent in (root / key, root / key / rel.parts[1]):
                if parent.is_symlink():
                    return False
            path.lstat()
        except FileNotFoundError:
            return True
        except (OSError, TypeError, ValueError):
            return False
        return False

    def safe(uid, ident):
        event = one('events', 'et_utc', uid, ident)
        if event_uncertain(db, uid, ident) or (event and not eligible(db, uid, ident, now)):
            return False
        if one('downloads', 'itemid', uid, ident):
            return bool(event and cleaned(uid, ident))
        return not one('media_cleanup', 'itemid', uid, ident)

    retiring = set()

    def retained(table, uid, ident):
        groups = db.execute(f'SELECT route_name,message_id FROM {table} WHERE camera_uid=? AND itemid=?',
                            (uid, ident))
        return any((table, uid, name, mid) not in retiring for name, mid in groups)

    def retire_groups(table):
        """One message is the smallest unit of detailed receipt retirement."""
        automatic = table == 'deliveries'
        join = (' JOIN events USING(camera_uid,itemid) JOIN delivery_routes USING(camera_uid,itemid,route_name)'
                if automatic else '')
        rows = db.execute(f"""SELECT camera_uid,route_name,message_id FROM {table}
            GROUP BY camera_uid,route_name,message_id
            HAVING COUNT(*)=COUNT(accepted_utc) AND MAX(accepted_utc)<=?
            ORDER BY MAX(accepted_utc)""", (receipt_cutoff,))
        retired = 0
        for uid, name, mid in rows.fetchall():
            if retired >= 1000:
                break
            key = route_state.receipt_target(db, uid, name)
            where = ' WHERE camera_uid=? AND route_name=? AND message_id=?'
            group = db.execute(f'SELECT itemid,et_utc,route_json,accepted_utc FROM {table}' + join
                               + where + ' ORDER BY itemid', (uid, name, mid)).fetchall()
            if not group:
                continue
            raw, accepted = group[0][2:]
            snap = json.loads(raw)
            if (snap.get('items') != [[i, t] for i, t, *_ in group] or snap.get('route_name') != name
                    or snap.get('recipient', '').lower() != key or any(
                        saved != raw or when != accepted or not safe(uid, i)
                        or not db.execute('SELECT 1 FROM delivery_marks WHERE camera_uid=? AND itemid=? '
                                          'AND recipient_key=? AND et_utc=? AND accepted_utc>=?',
                                          (uid, i, key, t, when)).fetchone()
                        for i, t, saved, when in group)):
                continue
            if apply:
                if db.execute(f'DELETE FROM {table}' + where, (uid, name, mid)).rowcount != len(group):
                    raise ValueError('Group changed during receipt retention')
                if automatic:
                    for ident, *_ in group:
                        db.execute('DELETE FROM delivery_routes WHERE camera_uid=? AND itemid=? AND route_name=?',
                                   (uid, ident, name))
                        route_state.refresh(db, uid, ident)
            else:
                retiring.add((table, uid, name, mid))
            retired += len(group)
        return retired

    compacted = retired = deleted = 0
    with db:
        if apply:
            db.execute('BEGIN IMMEDIATE')
        historical = retire_groups('historical_deliveries')
        retire_groups('deliveries')
        rows = ordered_pages(db, """SELECT camera_uid,itemid,state,metadata_json,et_utc AS order_at FROM events
            WHERE state IN ('sent','sent_manual','partial','expired','sent_history')""")
        for uid, ident, state, raw, stamp in rows:
            if compacted + retired + deleted >= 1000:
                break
            if not safe(uid, ident):
                continue
            args = uid, ident
            old = stamp <= meta_cutoff
            detailed = retained('deliveries', *args)
            manual = retained('historical_deliveries', *args)
            if not detailed:
                if apply:
                    remove_related(*args)
                    route_state.refresh(db, *args)
                if old and stamp < auto_cutoff and not manual:
                    if apply:
                        for table in ('event_routes', 'events'):
                            db.execute(f'DELETE FROM {table} WHERE camera_uid=? AND itemid=?', args)
                    deleted += 1
                    continue
                if state in ('sent', 'sent_manual'):
                    retired += 1
            if old:
                metadata = json.loads(raw)
                if not isinstance(metadata, dict):
                    raise ValueError('Invalid retained event metadata')
                minimal = json.dumps({'itemid': ident, 'et_utc': stamp,
                                      'type': metadata.get('type')}, ensure_ascii=False, allow_nan=False)
                if raw != minimal:
                    if apply:
                        db.execute('UPDATE events SET metadata_json=? WHERE camera_uid=? AND itemid=?',
                                   (minimal, uid, ident))
                    compacted += 1
        if apply:
            # Historical-only exports need no synthetic automatic event or plan.
            for uid, ident, stamp in db.execute("""SELECT DISTINCT camera_uid,itemid,et_utc
                    FROM historical_deliveries WHERE et_utc<=? AND accepted_utc>0""", (meta_cutoff,)).fetchall():
                if safe(uid, ident) and not event_uncertain(db, uid, ident):
                    minimal = json.dumps({'itemid': ident, 'et_utc': stamp, 'type': 1})
                    db.execute('UPDATE historical_deliveries SET metadata_json=? WHERE camera_uid=? AND itemid=? '
                               'AND metadata_json<>?', (minimal, uid, ident, minimal))
            db.execute("""DELETE FROM delivery_marks AS m WHERE et_utc<=? AND et_utc<? AND accepted_utc<=?
                AND NOT EXISTS (SELECT 1 FROM events e WHERE e.camera_uid=m.camera_uid AND e.itemid=m.itemid)
                AND NOT EXISTS (SELECT 1 FROM historical_deliveries h
                                WHERE h.camera_uid=m.camera_uid AND h.itemid=m.itemid)""",
                       (meta_cutoff, auto_cutoff, receipt_cutoff))
    emit(f'Retention historical: retired={historical}, apply={apply}.')
    emit(f'Retention metadata: compacted={compacted}, retired_receipts={retired}, '
         f'deleted_events={deleted}; apply={apply}.')
    return compacted, retired, deleted


def main():
    import tomllib
    from ucon_trailcam_smtp.queue_download import batch_lock
    from ucon_trailcam_smtp.download_attempts import cleanup_attempts
    from ucon_trailcam_smtp.camera_telemetry import prune_history
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--queue-db', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--apply', action='store_true', help='Actually remove eligible files')
    parser.add_argument('--reconcile-originals', action='store_true',
                        help='Preview safe requeue of missing or changed unsent originals; preserves files')
    args = parser.parse_args()
    try:
        with args.config.open('rb') as source:
            config = tomllib.load(source)
            policy = parse_retention(config.get('retention'))
        from ucon_trailcam_smtp.camera_smtp import load_profiles
        profiles = load_profiles(args.config, offline=True)
        active = {p.queue_key: [r.route_name for r in p.selected()] for p in profiles}
        with batch_lock(args.queue_db), closing(sqlite3.connect(
                args.queue_db.resolve().as_uri() + ('?mode=rw' if args.apply else '?mode=ro'), uri=True)) as db:
            queue_schema.validate(db)
            now = int(time.time())
            if args.reconcile_originals:
                reconcile_originals(db, args.output_dir, now, apply=args.apply)
                return 0
            _, _, skipped = cleanup(db, args.output_dir, policy, now, apply=args.apply, active=active)
            prune_metadata(db, args.output_dir, policy, now, apply=args.apply)
            _, attempt_skipped = cleanup_attempts(db, args.output_dir, now, policy.incomplete_days,
                                                  apply=args.apply)
            skipped += attempt_skipped
            prune_history(db, now, policy.telemetry_days, apply=args.apply)
        return int(bool(skipped))
    except (Exception, KeyboardInterrupt) as exc:
        print(f'Retention stopped; {error_fields(exc)}.')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
