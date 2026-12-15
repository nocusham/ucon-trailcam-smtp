"""Explicit, bounded original-photo batch test; no SMTP or automatic retries."""
import fcntl
import hashlib
import json
import os
import sqlite3
import stat
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4

from ucon_trailcam_smtp.cloud_image import MAX_ORIGINAL_BYTES
from ucon_trailcam_smtp.download_attempts import register_attempt
from ucon_trailcam_smtp.event_match import match_events
from ucon_trailcam_smtp.history_receipts import observations, protected


@contextmanager
def batch_lock(path, *, create=False):
    path = Path(path).resolve()
    if create:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    elif not path.is_file():
        raise FileNotFoundError('Test queue does not exist')
    flags = os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(str(path) + '.lock', flags, 0o600), 'r+') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def load_rows(path, uid, begin, end):
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)) as db:
        rows = db.execute('SELECT itemid,et_utc,state,metadata_json FROM events '
                          'WHERE camera_uid=? AND et_utc>=? AND et_utc<? ORDER BY et_utc,itemid',
                          (uid, begin - 4, end + 4)).fetchall()
        stamps = {r[0]: r[1] for r in rows}
        for ident, (stamp, state, raw) in observations(db, uid, begin - 4, end + 4).items():
            if ident not in stamps:
                rows.append((ident, stamp, state, raw))
            elif stamps[ident] != stamp:
                raise ValueError('Conflicting cloud capture identity')
        return rows


def eligible(row, begin, end):
    _, stamp, state, raw = row
    kind = json.loads(raw).get('type')
    return begin <= stamp < end and state == 'pending' and type(kind) is int and kind == 1


def digest_file(path, validate, *, synchronize=False):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1:
            raise ValueError('Unsafe original identity')
        data = source.read(MAX_ORIGINAL_BYTES + 1)
        if len(data) > MAX_ORIGINAL_BYTES:
            raise ValueError('Original exceeds size limit')
        ext, width, height = validate(data)
        if ext != 'jpg':
            raise ValueError('Original is not a JPEG')
        if synchronize:
            os.fsync(source.fileno())
    return hashlib.sha256(data).hexdigest(), len(data), width, height


def sync_directories(directory, through):
    for path in (directory, *directory.parents):
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        if path == through:
            break


def check_existing(path, uid, rows, begin, end, validate):
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)) as db:
        for ident, stamp, state, _ in rows:
            if begin <= stamp < end and state == 'downloaded':
                receipt = db.execute('SELECT path,sha256,size,width,height FROM downloads '
                                     'WHERE camera_uid=? AND itemid=?', (uid, ident)).fetchone()
                if receipt is None or digest_file(receipt[0], validate) != tuple(receipt[1:]):
                    raise ValueError('Stored original missing or changed; manual repair required')


def record_download(path, uid, ident, stamp, sd, dest, details, *, attempt=None):
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.execute('PRAGMA synchronous=FULL')
        db.execute('BEGIN IMMEDIATE')
        if protected(db,uid,ident):
            raise ValueError('Historical receipt blocks automatic download')
        db.execute('''CREATE TABLE IF NOT EXISTS downloads (
            camera_uid TEXT NOT NULL, itemid TEXT NOT NULL, sd_time INTEGER NOT NULL,
            path TEXT NOT NULL, sha256 TEXT NOT NULL, size INTEGER NOT NULL,
            width INTEGER NOT NULL, height INTEGER NOT NULL,
            PRIMARY KEY(camera_uid,itemid), UNIQUE(camera_uid,sd_time))''')
        cur = db.execute("UPDATE events SET state='downloaded' WHERE camera_uid=? "
                         "AND itemid=? AND et_utc=? AND state='pending'", (uid, ident, stamp))
        if cur.rowcount != 1:
            raise ValueError('Queue entry changed during download')
        db.execute('INSERT INTO downloads VALUES (?,?,?,?,?,?,?,?)',
                   (uid, ident, sd, str(dest.resolve()), *details))
        if attempt is not None:
            if dest.resolve().parent != attempt:
                raise ValueError('Original is outside its registered attempt')
            cur = db.execute('DELETE FROM download_attempts WHERE path=? AND camera_uid=? AND itemid=?',
                             (str(attempt), uid, ident))
            if cur.rowcount != 1:
                raise ValueError('Missing registered download attempt')


def store_download(path, uid, ident, stamp, sd, output, write, validate, *, expected=None):
    """Use the same attempt, fsync and atomic receipt protocol for both readers."""
    root = Path(output).resolve()
    anchor = root.parent
    while not anchor.exists():
        anchor = anchor.parent
    key = hashlib.sha256(json.dumps([uid, ident]).encode()).hexdigest()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder = root / key
    attempt = folder / ('attempt-' + uuid4().hex)
    # Register intent before creating the attempt directory.
    register_attempt(path, uid, ident, attempt)
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder.is_symlink():
        raise ValueError('Unsafe original directory')
    attempt.mkdir(mode=0o700)
    dest = write(attempt)
    dest = Path(dest).absolute()
    if dest.parent != attempt or dest.resolve() != dest:
        raise ValueError('Original is outside its registered attempt')
    details = digest_file(dest, validate, synchronize=True)
    if expected is not None and details != expected:
        raise ValueError('Stored bytes differ from the verified original')
    sync_directories(attempt, anchor)
    record_download(path, uid, ident, stamp, sd, dest, details, attempt=attempt)
    return details


def download_batch(session, path, uid, rows, begin, end, events, output, limit, download, validate,
                   *, retry_ids=None, on_failure=None):
    results = match_events([r[1] for r in rows], events)
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)) as db:
        pending = [(r, m) for r, m in zip(rows, results) if eligible(r, begin, end)
                   and not protected(db,uid,r[0])]
    if retry_ids is not None:
        rank = {ident: i for i, ident in enumerate(retry_ids)}
        pending = sorted(((r, m) for r, m in pending if r[0] in rank), key=lambda pair: rank[pair[0][0]])
    if on_failure is not None:
        for r, m in pending:
            if m[1] != 'matched':
                on_failure(r[0], m[1])
    selected = [(r, m) for r, m in pending if m[1] == 'matched'][:limit]
    missing = sum(m[1] != 'matched' for r, m in pending)
    completed = 0
    for (ident, stamp, _, _), (_, _, sd) in selected:
        event, = [e for e in events if e.start_time == sd and e.event_type == 4 and e.length == 65535]
        def write(attempt, event=event, sd=sd, ident=ident):
            try:
                return download(session, event, 3, attempt / f'event4_{sd}_original.jpg',
                                preserve_filename=True)
            except TimeoutError:
                if on_failure is not None:
                    on_failure(ident, 'download_timeout')
                raise
        details = store_download(path, uid, ident, stamp, sd, output, write, validate)
        completed += 1
        session.stage_notes.append(f'Queue original committed: cloud={stamp}, SD={sd}, '
                                   f'{details[2]}x{details[3]}, {details[1]} bytes')
    session.stage_notes.append(f'Batch: downloaded={completed}, unmatched={missing}, '
                               f'deferred={len(pending)-missing-completed}; no SMTP.')
    return missing
