"""Opt-in private local service log; library diagnostics stay suppressed.

Only the existing service stdout is mirrored. No stderr, library debug,
raw library output, credentials, or exception text is intentionally replayed.
"""
from contextlib import contextmanager, redirect_stdout
import datetime as dt
from dataclasses import dataclass
import fcntl
import os
from pathlib import Path
import stat
import sys
import time

MAX_BYTES = 5 * 1024 * 1024
BACKUPS = 5
MAX_AGE = 30 * 86400
MAX_BACKUPS = 20


@dataclass(frozen=True)
class LogSettings:
    max_mib: int = 5
    backups: int = BACKUPS
    retention_days: int = 30

    @property
    def max_bytes(self):
        return self.max_mib * 1024 * 1024

    @property
    def max_age(self):
        return self.retention_days * 86400


def parse_logging(raw):
    if raw is None:
        return LogSettings()
    limits = {'max_mib': (1, 100), 'backups': (0, MAX_BACKUPS), 'retention_days': (1, 3650)}
    if not isinstance(raw, dict) or set(raw) - limits.keys():
        raise ValueError('Invalid logging configuration')
    for key, value in raw.items():
        low, high = limits[key]
        if type(value) is not int or not low <= value <= high:
            raise ValueError('Invalid logging configuration')
    return LogSettings(**raw)


def private_file(path):
    """Check only known log paths; refuse links and non-private files."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
        raise ValueError('Unsafe local log file')
    return info


def open_private(path):
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT |
                 os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
            raise ValueError('Unsafe local log file')
        return fd
    except BaseException:
        os.close(fd)
        raise


class LocalLog:
    def __init__(self, path, *, max_bytes=MAX_BYTES, backups=BACKUPS, max_age=MAX_AGE):
        self.path = Path(path).absolute()
        if self.path.name != 'service.log':
            raise ValueError('Local log must be named service.log')
        parent = self.path.parent
        info = parent.lstat()
        if (parent.resolve() != parent or not stat.S_ISDIR(info.st_mode)
                or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700):
            raise ValueError('Local log directory must be private and owned by the process user')
        if (type(backups) is not int or not 0 <= backups <= MAX_BACKUPS
                or type(max_bytes) is not int or max_bytes < 1
                or type(max_age) is not int or max_age < 1):
            raise ValueError('Invalid local log limits')
        self.max_bytes, self.backups, self.max_age = max_bytes, backups, max_age
        self.paths = [self.path] + [self.path.with_name(f'service.log.{i}')
                                  for i in range(1, backups+1)]
        self.lock = None
        self.next_prune = 0

    def __enter__(self):
        lock_path = self.path.with_name('service.log.lock')
        private_file(lock_path)
        self.lock = open_private(lock_path)
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.prune(time.time())
            return self
        except BaseException:
            self.__exit__(None,None,None)
            raise

    def __exit__(self, *exc):
        if self.lock is not None:
            os.close(self.lock)
            self.lock = None

    def prune(self, now):
        # Check every recognized path before deleting anything.
        recognized = [self.path] + [self.path.with_name(f'service.log.{i}')
                                    for i in range(1, MAX_BACKUPS+1)]
        files = [(path,private_file(path)) for path in recognized]
        for i, (path, info) in enumerate(files):
            if info is not None and (i > self.backups or now-info.st_mtime >= self.max_age):
                path.unlink()
        self.next_prune = now+3600

    def rotate(self):
        files = [private_file(path) for path in self.paths]
        if files[-1] is not None:
            self.paths[-1].unlink()
        for i in range(len(self.paths)-2,-1,-1):
            if files[i] is not None:
                self.paths[i].rename(self.paths[i+1])

    def emit(self, line, level='INFO'):
        now = time.time()
        if now >= self.next_prune:
            self.prune(now)
        stamp = dt.datetime.fromtimestamp(now,dt.timezone.utc).isoformat(timespec='seconds')
        # One line per record, with control characters escaped.
        safe = ''.join(ch if ch.isprintable() else repr(ch)[1:-1] for ch in line)
        data = f'{stamp} {level} {safe}\n'.encode('utf-8')
        if len(data) > self.max_bytes:
            raise ValueError('Local log record exceeds file size limit')
        info = private_file(self.path)
        if info is not None and info.st_size+len(data) > self.max_bytes:
            self.rotate()
        fd = open_private(self.path)
        with os.fdopen(fd,'ab') as stream:
            stream.write(data)


class LineMirror:
    """Sequential stdout mirror, including fragmented print() writes."""
    def __init__(self, console, log):
        self.console, self.log = console, log
        self.pending = ''

    def write(self, text):
        self.pending += text
        while '\n' in self.pending:
            line, self.pending = self.pending.split('\n',1)
            self.log.emit(line)
            self.console.write(line+'\n')
            self.console.flush()
        return len(text)

    def flush(self):
        self.console.flush()

    def finish(self):
        if self.pending:
            self.log.emit(self.pending)
            self.console.write(self.pending)
            self.console.flush()
            self.pending = ''


@contextmanager
def local_logging(path, level='INFO', *, settings=None):
    if path is None:
        yield
        return
    settings = LogSettings() if settings is None else settings
    with LocalLog(path, max_bytes=settings.max_bytes, backups=settings.backups,
                  max_age=settings.max_age) as log:
        if level == 'DEBUG':
            log.emit('Local file logging enabled; library diagnostics suppressed.','DEBUG')
        mirror = LineMirror(sys.stdout,log)
        with redirect_stdout(mirror):
            try:
                yield
            finally:
                mirror.finish()
