"""Exclusive queue access and durable storage for verified originals."""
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
from ucon_trailcam_smtp.route_state import create_event, needed, refresh
from ucon_trailcam_smtp.queue_schema import validate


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


def record_download(path, uid, ident, stamp, sd, dest, details, *, attempt=None, new_event=None):
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        validate(db)
        db.execute('PRAGMA synchronous=FULL')
        db.execute('BEGIN IMMEDIATE')
        # An automatic clip has no pre-existing cloud event. Publish its plan
        # and receipt together so a failed write cannot suppress a later retry.
        if new_event is not None:
            raw, targets = new_event
            create_event(db, uid, ident, stamp, raw, targets)
        if not needed(db, uid, ident):
            raise ValueError('Queue entry changed or no route needs this download')
        if db.execute('SELECT et_utc FROM events WHERE camera_uid=? AND itemid=?',
                      (uid, ident)).fetchone() != (stamp,):
            raise ValueError('Queue entry changed during download')
        db.execute('INSERT INTO downloads VALUES (?,?,?,?,?,?,?,?)',
                   (uid, ident, sd, str(dest.resolve()), *details))
        refresh(db, uid, ident)
        if attempt is not None:
            if dest.resolve().parent != attempt:
                raise ValueError('Original is outside its registered attempt')
            cur = db.execute('DELETE FROM download_attempts WHERE path=? AND camera_uid=? AND itemid=?',
                             (str(attempt), uid, ident))
            if cur.rowcount != 1:
                raise ValueError('Missing registered download attempt')


def store_download(path, uid, ident, stamp, sd, output, write, validate, *, expected, new_event=None):
    """Commit the receipt only after synchronizing and rechecking the verified bytes."""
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
    if details != expected:
        raise ValueError('Stored bytes differ from the verified original')
    sync_directories(attempt, anchor)
    record_download(path, uid, ident, stamp, sd, dest, details, attempt=attempt, new_event=new_event)
    return details
