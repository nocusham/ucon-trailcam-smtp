"""Check the managed-installation interlock before opening a worker queue."""
from pathlib import Path
import sys


class MaintenanceBlocked(ValueError):
    pass


def require_startable(config, queue):
    roots = set()
    for path, directory in ((config, 'config'), (queue, 'data')):
        if path is None:
            continue
        parent = Path(path).resolve().parent
        if parent.name == directory:
            roots.add(parent.parent)
    prefix = Path(sys.prefix).resolve()
    if prefix.name == '.venv':
        roots.add(prefix.parent)
    # This on-disk contract is also checked by the generated systemd units.
    for root in roots:
        for name in ('.maintenance-in-progress', '.maintenance-in-progress.pending'):
            try:
                (root / name).lstat()
            except FileNotFoundError:
                continue
            raise MaintenanceBlocked('Installation is blocked pending verified maintenance recovery')
