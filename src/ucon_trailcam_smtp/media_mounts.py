"""Keep file-descriptor based media operations inside the chosen mount."""
import os
from pathlib import Path


def mount_id(fd):
    for line in Path(f'/proc/self/fdinfo/{fd}').read_text().splitlines():
        if line.startswith('mnt_id:'):
            return int(line.split(':', 1)[1])
    raise ValueError('Unable to verify media mount')


def require_same_mount(root_fd, fd):
    if os.fstat(root_fd).st_dev != os.fstat(fd).st_dev or mount_id(root_fd) != mount_id(fd):
        raise ValueError('Managed media path crosses a mount boundary')
