"""Durable startup interlock outside the program paths exchanged by apply."""
import json
import os

from deploy.state_backup import BackupError


MARKER = '.maintenance-in-progress'
PENDING = MARKER + '.pending'


def present(path):
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def require_idle(root):
    if present(root / MARKER) or present(root / PENDING):
        raise BackupError('Maintenance is incomplete; recover the previous program first')


def sync_path(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def begin(root, group):
    require_idle(root)
    pending = root / PENDING
    fd = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        json.dump({'format': 1, 'directory': str(root), 'group': group.name}, stream)
        stream.flush()
        os.fsync(stream.fileno())
    pending.rename(root / MARKER)
    sync_path(root)


def finish(root, group):
    for path in (root / 'artifacts', group, root):
        sync_path(path)
    (root / MARKER).unlink(missing_ok=True)
    (root / PENDING).unlink(missing_ok=True)
    sync_path(root)
