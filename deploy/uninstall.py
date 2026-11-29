"""Preview or remove a development installation, optionally including all data.

Stop all writers, disable any installed service unit and stop other
maintenance first. Preview by default; purge requires exact path confirmation.
No systemctl actions or removal of external files.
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
from deploy.systemd_unit import installation, private, safe_path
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
    """Inspect a private deletion tree; links are unlinked, never followed."""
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


def exists(path):
    return path.exists() or path.is_symlink()


def purge_info(root):
    """Accept a complete install or a fully completed keep-data uninstall."""
    if exists(root/'install-info.json'):
        installation(root,os.geteuid())
        if any(exists(root/name) for name in RESERVED):
            raise BackupError('Prior uninstall or interruption; inspect manually')
        return read_info(root/'install-info.json')[1]
    # Only accept the explicit successful uninstall record, never a partial one.
    private(root,os.geteuid(),directory=True,modes=(0o700,))
    if any(exists(root/name) for name in ('.venv','.uninstall-venv',
           '.uninstalling.json.pending','.uninstalled.json.pending')):
        raise BackupError('Prior uninstall or interruption; inspect manually')
    for name in PRESERVE:
        private(root/name,os.geteuid(),directory=True,modes=(0o700,))
    private(root/'config/config.toml',os.geteuid())
    private(root/'config/.env',os.geteuid(),modes=(0o400,0o600))
    _, info = read_info(root/'uninstalled-install-info.json')
    records = []
    for name in ('uninstalling.json','uninstalled.json'):
        path = root/name
        if private(path,os.geteuid()).st_size > 65536:
            raise BackupError('Invalid uninstall record')
        records.append(json.loads(path.read_text()))
    started, completed = records
    if (not isinstance(started,dict) or not isinstance(completed,dict)
            or type(started.get('format')) is not int or started['format'] != 1
            or started.get('status') != 'uninstalling'
            or not isinstance(completed.get('completed_utc'),str)
            or not isinstance(started.get('started_utc'),str)
            or completed != dict(started,status='uninstalled',
                                 completed_utc=completed['completed_utc'])
            or started.get('directory') != str(root)
            or started.get('source_commit') != info['source_commit']
            or started.get('bundle_sha256') != info['bundle_sha256']
            or started.get('remove') != ['.venv']
            or started.get('preserve') != list(PRESERVE)
            or info['directory'] != str(root)):
        raise BackupError('Invalid completed uninstall record')
    return info


def purge_installation(root, *, execute, confirm_directory):
    root = safe_path(root)
    # Never remove home, a parent of home, a maintenance checkout or cwd.
    if (root == Path('/') or Path.home().resolve().is_relative_to(root)
            or Path.cwd().resolve().is_relative_to(root)
            or Path(__file__).resolve().is_relative_to(root)
            or Path(sys.prefix).resolve().is_relative_to(root)):
        raise BackupError('Use a dedicated target and maintenance interpreter outside it')
    if execute and confirm_directory != str(root):
        raise BackupError('Full deletion requires exact absolute --confirm-directory')
    if not execute and confirm_directory is not None:
        raise BackupError('Confirmation is only used with --purge --execute')
    info = purge_info(root)
    quarantine = root.with_name('.'+root.name+'.uninstall-purge')
    if exists(quarantine):
        raise BackupError('Prior purge quarantine exists; inspect manually')
    # Validate the entire tree BEFORE opening the lock, including mounts.
    check_venv(root)
    with stopped_queue(root):
        if purge_info(root) != info:
            raise BackupError('Installation changed before purge')
        check_artifact(root/'artifacts/current.zip',info)
        plan = {'format':1,'status':'preview','directory':str(root),
                'source_commit':info['source_commit'],
                'bundle_sha256':info['bundle_sha256'],
                'remove':[str(root)],'preserve':[],
                'purge':True,'quarantine':str(quarantine)}
        if not execute:
            return plan
        # Atomic reservation; rename the installation within the same filesystem.
        # No external links followed. On interruption do not retry automatically.
        quarantine.mkdir(mode=0o700)
        target = quarantine/'installation'
        root.rename(target)
        print('Full removal quarantine: '+str(quarantine),file=sys.stderr)
        check_venv(target)
        shutil.rmtree(target)
        quarantine.rmdir()
        return dict(plan,status='purged')


def uninstall(root, *, execute=False, purge=False, confirm_directory=None):
    if os.geteuid() == 0:
        raise BackupError('Run as non-root installation owner')
    if sys.platform != 'linux':
        raise BackupError('Linux required')
    if type(execute) is not bool or type(purge) is not bool:
        raise BackupError('Explicit boolean execution selection required')
    if purge:
        return purge_installation(root,execute=execute,confirm_directory=confirm_directory)
    if confirm_directory is not None:
        raise BackupError('Confirmation is only used with --purge --execute')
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
                        help='Execute removal; all writers and units must be stopped/disabled')
    parser.add_argument('--purge',action='store_true',help='Remove entire installation, including all local backups and secrets')
    parser.add_argument('--confirm-directory',help='Exact canonical absolute target path, required for --purge --execute')
    args = parser.parse_args(argv)
    try:
        result = uninstall(args.directory,execute=args.execute,purge=args.purge,
                           confirm_directory=args.confirm_directory)
    except (OSError,ValueError,KeyError,TypeError,RecursionError,zipfile.BadZipFile) as exc:
        print(f'Uninstall check failed ({type(exc).__name__}); inspect installation before any restart.',
              file=sys.stderr)
        return 1
    print(json.dumps(result,sort_keys=True))
    if args.execute and args.purge:
        print('Entire installation removed, including local backups. External files and service units unchanged.')
    elif args.execute:
        print('Application removed; data and retained artifact preserved. No service manager changes.')
    else:
        if args.purge:
            print('WARNING: purge permanently removes all files and backups inside the target.')
        print('Preview only. Stop/disable all units and writers before using --execute.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
