"""Remove only the dedicated application venv from a development install.

Stop all writers, disable any installed service unit and stop other
maintenance first. Preview by default. No data purge or systemctl actions.
Use an interpreter outside the target. Interrupted removal needs inspection.
"""
import argparse
from contextlib import contextmanager
import datetime as dt
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import zipfile

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from deploy.backup_rotation import mount_paths
from deploy.program_backup import read_info, check_artifact
from deploy.state_backup import BackupError, queue_lock, regular
from deploy.systemd_unit import installation, private
from deploy.update_apply import publish

PRESERVE = ('config','data','media','logs','backups','artifacts')
RESERVED = ('uninstalling.json','uninstalled.json','uninstalled-install-info.json',
            '.uninstalling.json.pending','.uninstalled.json.pending','.uninstall-venv')


@contextmanager
def stopped_queue(root):
    data = root/'data'
    db = data/'events.sqlite3'
    lock = data/'events.sqlite3.lock'
    # Never initialize a queue just to remove a never-started installation.
    if not any(data.iterdir()):
        yield
    else:
        if db.exists() or db.is_symlink():
            regular(db)
        elif set(p.name for p in data.iterdir()) != {lock.name}:
            raise BackupError('Unexpected state without queue; inspect manually')
        with queue_lock(db):
            yield


def check_venv(venv):
    """Inspect only the dedicated venv; links are unlinked, never followed."""
    if venv.resolve() != venv:
        raise BackupError('Noncanonical virtual environment')
    info = private(venv,os.geteuid(),directory=True,modes=(0o700,))
    mounts = mount_paths()
    if any(p.is_relative_to(venv) for p in mounts):
        raise BackupError('Mount inside virtual environment')
    if not shutil.rmtree.avoids_symlink_attacks:
        raise BackupError('Safe recursive removal unavailable')

    def walk(folder):
        for path in folder.iterdir():
            entry = path.lstat()
            if entry.st_uid != os.geteuid() or entry.st_dev != info.st_dev:
                raise BackupError('Foreign virtual environment entry')
            if stat.S_ISLNK(entry.st_mode):
                continue
            if entry.st_mode & 0o022:
                raise BackupError('Unsafe virtual environment permissions')
            if stat.S_ISDIR(entry.st_mode):
                walk(path)
            elif not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1:
                raise BackupError('Unsafe virtual environment file')
    walk(venv)


def uninstall(root, *, execute=False):
    if os.geteuid() == 0:
        raise BackupError('Run as non-root installation owner')
    if sys.platform != 'linux':
        raise BackupError('Linux required')
    if type(execute) is not bool:
        raise BackupError('Explicit boolean execution selection required')
    root = installation(root,os.geteuid())
    if Path(sys.prefix).absolute().is_relative_to(root):
        raise BackupError('Use a maintenance interpreter outside the installation')
    with stopped_queue(root):
        if any((root/name).exists() or (root/name).is_symlink() for name in RESERVED):
            raise BackupError('Prior uninstall or interruption; inspect manually')
        _, info = read_info(root/'install-info.json')
        private(root/'artifacts',os.geteuid(),directory=True,modes=(0o700,))
        check_artifact(root/'artifacts/current.zip',info)
        venv = root/'.venv'
        check_venv(venv)
        plan = {'format':1,'status':'preview','directory':str(root),
                'source_commit':info['source_commit'],
                'bundle_sha256':info['bundle_sha256'],
                'remove':['.venv'],'preserve':list(PRESERVE),
                'archive_marker':'uninstalled-install-info.json'}
        if not execute:
            return plan
        previous_umask = os.umask(0o077)
        try:
            record = dict(plan,status='uninstalling',
                          started_utc=dt.datetime.now(dt.timezone.utc).isoformat())
            publish(root/'uninstalling.json',record)
            # Remove completion marker from its active path before deleting code.
            (root/'install-info.json').rename(root/'uninstalled-install-info.json')
            quarantine = root/'.uninstall-venv'
            venv.rename(quarantine)
            check_venv(quarantine)
            shutil.rmtree(quarantine)
            result = dict(record,status='uninstalled',
                          completed_utc=dt.datetime.now(dt.timezone.utc).isoformat())
            publish(root/'uninstalled.json',result)
            return result
        finally:
            os.umask(previous_umask)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    parser.add_argument('--directory',required=True,type=Path)
    parser.add_argument('--execute',action='store_true',
                        help='Remove dedicated venv; all writers and units must be stopped/disabled')
    args = parser.parse_args(argv)
    try:
        result = uninstall(args.directory,execute=args.execute)
    except (OSError,ValueError,KeyError,TypeError,RecursionError,zipfile.BadZipFile) as exc:
        print(f'Uninstall check failed ({type(exc).__name__}); inspect installation before any restart.',
              file=sys.stderr)
        return 1
    print(json.dumps(result,sort_keys=True))
    if args.execute:
        print('Application removed; data and retained artifact preserved. No service manager changes.')
    else:
        print('Preview only. Stop/disable all units and writers before using --execute.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
