"""Development-only offline backup and inert recovery rehearsal.

Use only trusted, operator-owned private directories. Stop all writers first.
The existing queue lock excludes cooperating workers, not arbitrary writers.
Never use a rehearsal directory as an active installation.
"""
import argparse
from contextlib import closing, contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import sys
import unicodedata


class BackupError(ValueError):
    pass


def mount_paths():
    # mountinfo includes same-device bind mounts.
    return {Path(re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), line.split()[4]))
            for line in Path('/proc/self/mountinfo').read_text().splitlines()}


def check_tree_mounts(root):
    if any(path != root and path.is_relative_to(root) for path in mount_paths()):
        raise BackupError('Nested mount in backup or media tree')


def directory(path):
    path = Path(path).absolute()
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or path.resolve() != path
            or info.st_uid != os.geteuid() or info.st_mode & 0o022):
        raise BackupError('Expected a real operator-owned directory')
    return path


def regular(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or info.st_uid != os.geteuid() or info.st_mode & 0o022):
        raise BackupError('Expected an operator-owned regular file')
    return info


def disjoint(*paths):
    for i, a in enumerate(paths):
        for b in paths[i + 1:]:
            if a.is_relative_to(b) or b.is_relative_to(a):
                raise BackupError('Source and destination directories must be disjoint')


def new_destination(path):
    path = Path(path).absolute()
    directory(path.parent)
    if path.resolve() != path or path.exists() or path.is_symlink():
        raise BackupError('Destination must not exist')
    return path


@contextmanager
def queue_lock(db):
    # Same lock path and flock protocol as queue_download.batch_lock.
    # Require an existing lock; never create or delete one for backup.
    lock = Path(str(db) + '.lock')
    regular(lock)
    fd = os.open(lock, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BackupError('Queue is locked; stop all workers before backup') from None
        yield


def fingerprint(path):
    regular(path)
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    return {'sha256': digest, 'size': path.stat().st_size}


def copy_file(source, target):
    regular(source)
    with source.open('rb') as reader:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'wb') as writer:
            shutil.copyfileobj(reader, writer)


def copy_tree(source, target):
    source = directory(source)
    check_tree_mounts(source)
    root_device = source.stat().st_dev

    def walk(folder, dest):
        directory(folder)
        dest.mkdir(mode=0o700)
        for item in sorted(folder.iterdir()):
            info = item.lstat()
            if info.st_dev != root_device:
                raise BackupError('Backup or media path crosses a filesystem boundary')
            if stat.S_ISDIR(info.st_mode):
                walk(item, dest / item.name)
            else:
                copy_file(item, dest / item.name)

    walk(source, target)


def read_db(path):
    return sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=5)


def snapshot(source, target):
    regular(source)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    with closing(read_db(source)) as original, closing(sqlite3.connect(target)) as dest:
        original.backup(dest)
        # Produce a standalone DB, not a raw copy of a potentially WAL-backed file.
        dest.execute('PRAGMA journal_mode=DELETE').fetchone()
        dest.commit()


def inventory(root):
    check_tree_mounts(root)
    root_device = root.stat().st_dev
    result = {}
    def walk(folder):
        directory(folder)
        if folder.stat().st_mode & 0o077:
            raise BackupError('Backup directory is not private')
        for path in sorted(folder.iterdir()):
            if path.lstat().st_dev != root_device:
                raise BackupError('Backup path crosses a filesystem boundary')
            rel = path.relative_to(root).as_posix()
            if path.is_dir() and not path.is_symlink():
                walk(path)
            elif rel != 'manifest.json':
                if regular(path).st_mode & 0o077:
                    raise BackupError('Backup file is not private')
                result[rel] = fingerprint(path)
    walk(root)
    return result


def _canonical_camera_key(value):
    if not isinstance(value, str) or ':' not in value:
        return False
    provider, raw_uid = value.split(':', 1)
    return (provider in ('ucon', 'ubox')
            and bool(raw_uid)
            and raw_uid == raw_uid.strip()
            and len(raw_uid) <= 512
            and not any(ord(c) < 32 or ord(c) == 127 or c in ('\u2028', '\u2029')
                        or unicodedata.category(c).startswith('C') for c in raw_uid))


def check_routes(db):
    """Audit the saved plan and message groups without importing candidate code."""
    from deploy.schema_compatibility import check_schema
    check_schema(db)
    if db.execute('PRAGMA foreign_key_check').fetchone():
        raise BackupError('Orphan queue receipt')
    if db.execute('SELECT 1 FROM historical_deliveries WHERE accepted_utc IS NULL').fetchone():
        raise BackupError('Unresolved historical SMTP; preserve external export and resolve before verified backup')
    if db.execute('SELECT 1 FROM media_cleanup WHERE removed_utc<=0').fetchone():
        raise BackupError('Unfinished media deletion; reconcile cleanup before backup')
    if db.execute("""SELECT 1 FROM media_cleanup c LEFT JOIN downloads d USING(camera_uid,itemid)
                     WHERE d.size IS NOT c.size""").fetchone():
        raise BackupError('Cleanup receipt disagrees with original')
    for uid, start, scan, more, failures, due in db.execute(
            'SELECT camera_uid,start_utc,last_scan_utc,more_clips,failures,next_due FROM ubox_intake'):
        if (not _canonical_camera_key(uid) or not uid.startswith('ubox:')
                or any(type(value) is not int for value in (start, scan, more, failures, due))
                or start <= 0 or scan < start or more not in (0, 1) or failures < 0 or due < 0):
            raise BackupError('Invalid UBox intake state')
    bindings = {}
    for uid, name, key in db.execute('SELECT * FROM smtp_route_bindings'):
        if (not _canonical_camera_key(uid) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', name)
                or key != key.lower() or not key.isascii() or key.count('@') != 1):
            raise BackupError('Invalid SMTP binding')
        # A retired name remains reserved even after all its events are gone.
        bindings[uid, name] = key
    recipients = {(uid, key) for (uid, _), key in bindings.items()}
    marks, stamps = {}, {}
    for uid, ident, key, stamp, accepted in db.execute('SELECT * FROM delivery_marks'):
        if (not ident or (uid, key) not in recipients or type(stamp) is not int or stamp <= 0
                or type(accepted) is not int or accepted <= 0
                or stamps.setdefault((uid, ident), stamp) != stamp):
            raise BackupError('Invalid acceptance mark')
        marks[uid, ident, key] = accepted
    groups = {}
    automatic = {}
    for kind, query in (
        ('automatic', """SELECT camera_uid,route_name,itemid,message_id,et_utc,started_utc,
                          accepted_utc,route_json FROM deliveries
                          JOIN events USING(camera_uid,itemid)
                          LEFT JOIN delivery_routes USING(camera_uid,itemid,route_name)"""),
        ('historical', """SELECT camera_uid,route_name,itemid,message_id,et_utc,started_utc,
                          accepted_utc,route_json FROM historical_deliveries""")):
        for uid, name, ident, mid, stamp, start, accepted, raw in db.execute(query):
            key = bindings.get((uid, name))
            if (not key or not ident or not mid or not raw or type(start) is not int or start <= 0
                    or type(stamp) is not int or stamp <= 0 or stamps.setdefault((uid, ident), stamp) != stamp
                    or (accepted is not None and (type(accepted) is not int or accepted < start
                        or marks.get((uid, ident, key), 0) < accepted))):
                raise BackupError('Missing or inconsistent delivery receipt')
            if kind == 'automatic':
                automatic[uid, ident, name] = accepted
            group = groups.setdefault((kind, uid, name, mid), (raw, start, accepted, []))
            if group[:3] != (raw, start, accepted):
                raise BackupError('Inconsistent SMTP message group')
            group[3].append([ident, stamp])
    def check_snapshot(uid, name, raw, items):
        saved = json.loads(raw)
        if (not isinstance(saved, dict) or saved.get('route_name') != name
                or saved.get('items') != sorted(items)
                or saved.get('recipient', '').lower() != bindings[uid, name]):
            raise BackupError('Incomplete or inconsistent SMTP snapshot')
        details = saved.get('image_footer', saved)
        if 'attachments' in details or 'image_footer' in saved:
            attachments = details.get('attachments')
            if (not isinstance(attachments, list)
                    or sorted(entry['itemid'] for entry in attachments) != sorted(i for i, _ in items)
                    or any(not re.fullmatch('[a-f0-9]{64}', entry['sha256'])
                           or any(type(entry[k]) is not int or entry[k] <= 0 for k in ('size','width','height'))
                           for entry in attachments)):
                raise BackupError('Invalid SMTP attachment receipt')

    for (_, uid, name, _), (raw, _, _, items) in groups.items():
        check_snapshot(uid, name, raw, items)
    # Resolution records survive receipt retirement. Verify the saved group even
    # after the original and the corresponding automatic plan have expired.
    for kind, uid, name, mid, start, resolved, decision, raw, items_raw, evidence in db.execute(
            'SELECT * FROM delivery_resolutions'):
        items = json.loads(items_raw)
        if (kind not in ('automatic', 'historical') or decision not in ('accepted', 'not-submitted')
                or not mid or type(start) is not int or type(resolved) is not int or not 0 < start <= resolved
                or not isinstance(items, list) or not items
                or any(not isinstance(item, list) or len(item) != 2 or not isinstance(item[0], str)
                       or not item[0] or type(item[1]) is not int or item[1] <= 0 for item in items)
                or len({i for i, _ in items}) != len(items)
                or (kind == 'automatic' and (not isinstance(evidence, str) or not evidence.isprintable()
                                            or not 1 <= len(evidence) <= 512))):
            raise BackupError('Invalid offline resolution')
        check_snapshot(uid, name, raw, items)
        live = groups.get((kind, uid, name, mid))
        if live and (decision != 'accepted' or (raw, start, resolved) != live[:3]):
            raise BackupError('Resolution disagrees with active receipt')
    if db.execute("""SELECT 1 FROM delivery_routes LEFT JOIN deliveries USING(camera_uid,itemid,route_name)
                     WHERE message_id IS NULL""").fetchone():
        raise BackupError('Orphan delivery snapshot')
    for uid, ident, stamp, state, raw, downloaded in db.execute("""SELECT e.camera_uid,e.itemid,e.et_utc,
            e.state,e.plan_json,d.itemid IS NOT NULL FROM events e LEFT JOIN downloads d USING(camera_uid,itemid)"""):
        plan, states, sent = {}, set(), False
        for name, status, accepted in db.execute('SELECT route_name,state,accepted_utc FROM event_routes '
                                                 'WHERE camera_uid=? AND itemid=?', (uid, ident)):
            key = plan[name] = bindings[uid, name]
            states.add(status)
            receipt = (uid, ident, name)
            if (marks.get((uid, ident, key)) != accepted
                    or (status == 'uncertain') != (receipt in automatic and automatic[receipt] is None)
                    or (receipt in automatic and (not downloaded or status not in ('accepted','uncertain')))
                    or (status in ('uncertain','smtp_oversize') and not downloaded)):
                raise BackupError('Event and delivery receipt disagree')
            sent |= receipt in automatic
        if (not plan or plan != json.loads(raw) or len(set(plan.values())) != len(plan)
                or type(stamp) is not int or stamp <= 0 or stamps.get((uid, ident), stamp) != stamp):
            raise BackupError('Invalid event identity or route plan')
        if 'uncertain' in states:
            expected = 'uncertain'
        elif 'smtp_oversize' in states:
            expected = 'smtp_oversize'
        elif 'open' in states:
            expected = 'downloaded' if downloaded else 'pending'
        elif 'expired' in states:
            expected = 'partial' if 'accepted' in states else 'expired'
        else:
            expected = ('sent' if sent else 'sent_manual') if downloaded else 'sent_history'
        if state != expected:
            raise BackupError('Event and route states disagree')


def check_state(db_path, media, original_media):
    """Validate receipts; media=None checks database consistency only."""
    regular(db_path)
    if media is not None:
        check_tree_mounts(media)
    with closing(read_db(db_path)) as db:
        if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
            raise BackupError('SQLite integrity check failed')
        try:
            check_routes(db)
        except (TypeError, AttributeError, KeyError, json.JSONDecodeError) as exc:
            raise BackupError('Invalid route evidence') from exc
        counts = dict(db.execute('SELECT state,count(*) FROM events GROUP BY state'))
        cleaned = ('EXISTS (SELECT 1 FROM media_cleanup c WHERE c.camera_uid=d.camera_uid AND c.itemid=d.itemid)')
        rows = db.execute('SELECT e.state,e.et_utc,d.sd_time,d.path,d.sha256,d.size,d.width,d.height,' + cleaned +
                          ' FROM downloads d LEFT JOIN events e USING(camera_uid,itemid)')
        seen = set()
        for state, stamp, sd, raw, digest, size, width, height, removed in rows:
            if (type(sd) is not int or type(stamp) is not int or abs(sd-stamp) > 2
                    or any(type(v) is not int or v <= 0 for v in (size, width, height))
                    or not isinstance(digest, str) or not re.fullmatch('[a-f0-9]{64}', digest)):
                raise BackupError('Invalid original receipt')
            path = Path(raw)
            if not path.is_absolute() or '..' in path.parts or not path.is_relative_to(original_media):
                raise BackupError('Original receipt outside source media directory')
            relative = path.relative_to(original_media)
            if not relative.parts or relative in seen or state not in (
                    'sent','downloaded','uncertain','expired','partial','sent_manual','smtp_oversize'):
                raise BackupError('Invalid original receipt')
            seen.add(relative)
            if removed:
                if state not in ('sent','expired','partial','sent_manual'):
                    raise BackupError('Cleanup receipt disagrees with media')
                if media is not None:
                    local = media / relative
                    if local.exists() or local.is_symlink():
                        raise BackupError('Cleanup receipt disagrees with media')
            else:
                if media is not None:
                    local = media / relative
                    if local.resolve() != local or fingerprint(local) != {'sha256': digest, 'size': size}:
                        raise BackupError('Original differs from receipt')
    return counts


def verify_backup(root, *, allow_without_media=False):
    root = directory(root)
    files = inventory(root)
    marker = root / 'manifest.json'
    if regular(marker).st_mode & 0o077:
        raise BackupError('Backup manifest is not private')
    manifest = json.loads(marker.read_text(encoding='utf-8'))
    if not isinstance(manifest, dict) or type(manifest.get('format')) is not int:
        raise BackupError('Unsupported backup manifest')
    partial = manifest['format'] == 2
    if partial:
        if (set(manifest) != {'format','original_media','event_counts','files','media_included'}
                or manifest['media_included'] is not False):
            raise BackupError('Unsupported backup manifest')
        if not allow_without_media:
            raise BackupError('Backup excludes media; explicit partial verification required')
    elif manifest['format'] != 1 or set(manifest) != {'format','original_media','event_counts','files'}:
        raise BackupError('Unsupported backup manifest')
    if files != manifest.get('files'):
        raise BackupError('Backup inventory or digest mismatch')
    required = {'config/config.toml', 'config/.env', 'state/events.sqlite3'}
    if not required <= files.keys() or any(
            name not in required and not name.startswith('state/media/') for name in files):
        raise BackupError('Unexpected backup layout')
    original_media = Path(manifest['original_media'])
    if not original_media.is_absolute() or '..' in original_media.parts:
        raise BackupError('Invalid original media root')
    if partial:
        if set(files) != required or (root/'state/media').exists() or (root/'state/media').is_symlink():
            raise BackupError('Unexpected media in partial backup')
        media = None
    else:
        media = directory(root / 'state/media')
    counts = check_state(root / 'state/events.sqlite3', media, original_media)
    if counts != manifest.get('event_counts'):
        raise BackupError('Backup event counts disagree')
    return manifest


def finalize_backup(destination, media, *, include_media=True):
    """Verify a private completed payload and publish its integrity manifest."""
    # Even when media is omitted, verify the source originals while locked.
    counts = check_state(destination / 'state/events.sqlite3',
                         destination / 'state/media' if include_media else media, media)
    manifest = {'format': 1 if include_media else 2, 'original_media': str(media),
                'event_counts': counts, 'files': inventory(destination)}
    if not include_media:
        manifest['media_included'] = False
    marker = destination / 'manifest.json'
    temporary = destination / '.manifest.pending'
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(manifest, stream, sort_keys=True, indent=2)
            stream.write('\n')
        os.replace(temporary, marker)
        verify_backup(destination, allow_without_media=not include_media)
    except BaseException:
        marker.unlink(missing_ok=True)
        raise
    return counts


@contextmanager
def _locked_backup(config, state, media, destination, *, require_schema=False, include_media=True):
    """Shared implementation; keep the queue lock until caller exits."""
    config, state, media = map(directory, (config, state, media))
    destination = new_destination(destination)
    disjoint(config, state, destination)
    disjoint(config, media, destination)
    db = state / 'events.sqlite3'
    regular(db)
    with queue_lock(db):
        check_tree_mounts(media)
        destination.mkdir(mode=0o700)
        (destination / 'config').mkdir(mode=0o700)
        (destination / 'state').mkdir(mode=0o700)
        for name in ('config.toml', '.env'):
            if name == '.env' and regular(config / name).st_mode & 0o077:
                raise BackupError('Credential file is not private')
            copy_file(config / name, destination / 'config' / name)
        snapshot(db, destination / 'state/events.sqlite3')
        if require_schema:
            from deploy.schema_compatibility import check_schema
            with closing(read_db(destination / 'state/events.sqlite3')) as saved:
                check_schema(saved)
        if include_media:
            copy_tree(media, destination / 'state/media')
        counts = finalize_backup(destination, media, include_media=include_media)
        yield counts


@contextmanager
def locked_backup(config, state, destination):
    """Legacy layout; retain existing offline API for reference fixtures."""
    with _locked_backup(config, state, Path(state) / 'media', destination) as counts:
        yield counts


def installation_destination(root, destination):
    """Allow direct backups, or one level inside a private update group."""
    destination = new_destination(destination)
    backups = root / 'backups'
    if destination.is_relative_to(root):
        parent = destination.parent
        if parent != backups and not (
                parent.parent == backups and parent.name.startswith('update-')):
            raise BackupError('Use backups or a private update group or external directory')
    else:
        disjoint(root, destination)
    if destination.parent.stat().st_mode & 0o077:
        raise BackupError('Backup parent must be private')
    return destination


@contextmanager
def locked_installation_backup(root, destination, *, include_media=True):
    """Verified backup of a completed installation, with reviewed schema.

    All writers must be stopped by the operator before entry. Keep the
    lock through subsequent offline update checks; no nested queue lock.
    """
    if type(include_media) is not bool:
        raise BackupError('Explicit boolean media selection required')
    from deploy.systemd_unit import installation
    root = installation(root, os.geteuid())
    destination = installation_destination(root, destination)
    with _locked_backup(root / 'config', root / 'data', root / 'media',
                        destination, require_schema=True, include_media=include_media) as counts:
        yield counts


def create_installation_backup(root, destination, *, include_media=True):
    with locked_installation_backup(root, destination, include_media=include_media) as counts:
        return counts


def create_backup(config, state, destination):
    with locked_backup(config, state, destination) as counts:
        return counts


def rehearse(backup, destination):
    backup = directory(backup)
    destination = new_destination(destination)
    disjoint(backup, destination)
    manifest = verify_backup(backup)
    # Do not expose a runnable config, credential file, activation marker or
    # queue at the production path. The DB retains original absolute paths.
    destination.mkdir(mode=0o700)
    copy_file(backup / 'state/events.sqlite3', destination / 'events.sqlite3.inert')
    copy_tree(backup / 'state/media', destination / 'media')
    expected = {'events.sqlite3.inert': manifest['files']['state/events.sqlite3']}
    expected.update({name.removeprefix('state/'): digest
                     for name, digest in manifest['files'].items()
                     if name.startswith('state/media/')})
    if inventory(destination) != expected:
        raise BackupError('Rehearsal copy differs from backup')
    counts = check_state(destination / 'events.sqlite3.inert',
                         destination / 'media', Path(manifest['original_media']))
    if counts != manifest['event_counts']:
        raise BackupError('Rehearsal counts disagree')
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    create = sub.add_parser('create')
    for flag in ('config', 'state', 'destination'):
        create.add_argument('--' + flag, required=True, type=Path)
    installed = sub.add_parser('create-installation', help='Full backup of a completed installation; stop all writers first')
    installed.add_argument('--directory', required=True, type=Path)
    installed.add_argument('--destination', required=True, type=Path)
    installed.add_argument('--without-media', action='store_true', help='Partial backup only; not full recovery')
    verify = sub.add_parser('verify')
    verify.add_argument('--backup', required=True, type=Path)
    verify.add_argument('--allow-without-media', action='store_true', help='Explicitly accept partial backup verification')
    restore = sub.add_parser('rehearse')
    restore.add_argument('--backup', required=True, type=Path)
    restore.add_argument('--destination', required=True, type=Path)
    args = parser.parse_args()
    if os.geteuid() == 0:
        parser.error('Development backup tools must not run as root')
    os.umask(0o077)
    partial = False
    try:
        if args.command == 'create':
            counts = create_backup(args.config, args.state, args.destination)
        elif args.command == 'create-installation':
            partial = args.without_media
            counts = create_installation_backup(args.directory, args.destination,
                                                include_media=not partial)
        elif args.command == 'verify':
            manifest = verify_backup(args.backup, allow_without_media=args.allow_without_media)
            partial = manifest['format'] == 2
            counts = manifest['event_counts']
        else:
            counts = rehearse(args.backup, args.destination)
    except (OSError, ValueError, sqlite3.Error, KeyError, TypeError) as exc:
        print(f'Backup check failed ({type(exc).__name__}); no activation performed.', file=sys.stderr)
        return 1
    prefix = 'Partial backup check passed (media excluded; not full recovery)' if partial else 'Backup check passed'
    print(prefix + '; event counts: ' + json.dumps(counts, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
