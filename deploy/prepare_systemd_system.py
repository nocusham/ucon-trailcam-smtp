"""Derive an inert system-manager probe from a real generated system unit."""
import os
from pathlib import Path
import pwd
import sys


def quote(path):
    value = str(path)
    assert all(c.isprintable() and c not in '%$"\\' for c in value)
    return '"' + value + '"'


def main():
    work, root = (Path(p).resolve(strict=True) for p in sys.argv[1:])
    assert work.name.startswith('ucon-install-check.')
    assert root == work/'install with spaces'
    assert work.stat().st_uid == os.geteuid() != 0
    original = (work/'system.service').read_text().splitlines()
    assert original.count('User='+pwd.getpwuid(os.geteuid()).pw_name) == 1
    assert sum(line.startswith('ExecStart=') for line in original) == 1
    replacement = 'ExecStart='+' '.join((quote(root/'.venv/bin/python'),
        '-I','-B','-u',quote(work/'source/deploy/systemd_probe.py'),quote(work),quote(root)))
    text = '\n'.join(replacement if line.startswith('ExecStart=') else line for line in original)+'\n'
    assert 'ucon_trailcam_smtp.trailcam_service' not in text
    with (work/'system-probe.service').open('x') as stream:
        stream.write(text)
    print('System probe derived; original systemd settings retained.')


if __name__ == '__main__':
    main()
