"""Apply a prepared development update, with all writers stopped.

Never start the service or restore an older runtime database. Interrupted
program exchanges leave the startup interlock until verified recovery.
"""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
import platform
import re
import sqlite3
import subprocess
import sys
import tempfile
import zipfile

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from deploy.install import (build_runtime, copy_verified, run_command,
                            write_private, REQUIREMENTS, VERSION)
from deploy import maintenance
from deploy.program_backup import read_info, check_artifact, verify_program
from deploy.release_bundle import WHEEL
from deploy.state_backup import BackupError, locked_installation_backup, verify_backup
from deploy.systemd_unit import installation, private
from deploy.update_prepare import HELPERS, CHECK


def read_prepared(group, root):
    private(group,os.geteuid(),directory=True,modes=(0o700,))
    marker = group/'prepared.json'
    if private(marker,os.geteuid()).st_size > 65536:
        raise BackupError('Invalid preparation marker')
    data = json.loads(marker.read_text())
    if (not isinstance(data,dict) or type(data.get('format')) is not int
            or data['format'] != 1 or data.get('status') != 'prepared-only'
            or data.get('directory') != str(root)
            or type(data.get('media_included')) is not bool):
        raise BackupError('Invalid preparation marker')
    for key,length in (('previous_commit',40),('candidate_commit',40),
                       ('previous_sha256',64),('candidate_sha256',64)):
        if not isinstance(data.get(key),str) or not re.fullmatch('[0-9a-f]{'+str(length)+'}',data[key]):
            raise BackupError('Invalid preparation marker')
    return data


def publish(path, data):
    pending = path.with_name('.'+path.name+'.pending')
    write_private(pending,(json.dumps(data,sort_keys=True,indent=2)+'\n').encode())
    maintenance.sync_path(pending)
    os.replace(pending,path)
    maintenance.sync_path(path.parent)


def restore_previous(root, group, previous):
    """Restore only program paths. Repeating after an interrupted rename is safe."""
    marker, venv, artifact = root/'install-info.json', root/'.venv', root/'artifacts/current.zip'
    old_marker, old_venv = group/'previous-install-info.json', group/'previous-venv'
    old_artifact = group/'previous-bundle.zip'
    if maintenance.present(old_artifact):
        check_artifact(old_artifact, previous)
        os.replace(old_artifact, artifact)
    if maintenance.present(old_venv):
        private(old_venv, os.geteuid(), directory=True, modes=(0o700,))
        if maintenance.present(venv):
            failed = group/'failed-venv'
            if maintenance.present(failed):
                raise BackupError('Multiple program remnants; preserve for inspection')
            venv.rename(failed)
        old_venv.rename(venv)
    if maintenance.present(old_marker):
        if read_info(old_marker)[1] != previous:
            raise BackupError('Previous program marker changed')
        os.replace(old_marker, marker)
    installation(root, os.geteuid())
    if read_info(marker)[1] != previous:
        raise BackupError('Restored program marker mismatch')
    check_artifact(artifact, previous)


def apply(root, group, *, builder=build_runtime, runner=run_command):
    if os.geteuid() == 0:
        raise BackupError('Run as non-root installation owner')
    if sys.platform != 'linux' or sys.version_info < (3,12):
        raise BackupError('Linux and Python 3.12 or newer required')
    root = installation(root,os.geteuid())
    maintenance.require_idle(root)
    # The maintenance interpreter must survive temporarily moving .venv.
    if Path(sys.prefix).absolute().is_relative_to(root):
        raise BackupError('Use a maintenance interpreter outside the installation')
    group = Path(group).absolute()
    if (group.parent != root/'backups' or group.resolve() != group
            or not re.fullmatch(r'update-[A-Za-z0-9_-]{1,64}',group.name)):
        raise BackupError('Invalid update group')
    prepared = read_prepared(group,root)
    reserved = ('apply-state','applying.json','applied.json','failed.json',
                'previous-venv','failed-venv','previous-install-info.json',
                'previous-bundle.zip','next-bundle.zip','next-install-info.json',
                '.applying.json.pending','.applied.json.pending','.failed.json.pending')
    if any((group/name).exists() or (group/name).is_symlink() for name in reserved):
        raise BackupError('Update group already used or interrupted; inspect manually')
    _, previous = read_info(root/'install-info.json')
    if (previous['source_commit'],previous['bundle_sha256']) != (
            prepared['previous_commit'],prepared['previous_sha256']):
        raise BackupError('Stale prepared program')
    if verify_program(group/'program-backup') != previous:
        raise BackupError('Prepared program backup differs from current marker')
    saved = verify_backup(group/'state-backup',allow_without_media=not prepared['media_included'])
    if saved['format'] != (1 if prepared['media_included'] else 2):
        raise BackupError('Prepared backup type mismatch')
    private(root/'artifacts',os.geteuid(),directory=True,modes=(0o700,))
    check_artifact(root/'artifacts/current.zip',previous)
    candidate = installation(group/'candidate',os.geteuid())
    _, new = read_info(candidate/'install-info.json')
    if (new['source_commit'],new['bundle_sha256']) != (
            prepared['candidate_commit'],prepared['candidate_sha256']):
        raise BackupError('Prepared candidate mismatch')
    check_artifact(candidate/'artifacts/current.zip',new)
    old_umask = os.umask(0o077)
    try:
        with tempfile.TemporaryDirectory(prefix='ucon-apply-') as tmp:
            work = Path(tmp)
            snapshot = work/'candidate.zip'
            manifest = copy_verified(candidate/'artifacts/current.zip',snapshot,
                                     new['bundle_sha256'],new['source_commit'])
            if manifest['files'][WHEEL]['sha256'] != new['wheel_sha256']:
                raise BackupError('Candidate wheel mismatch')
            with zipfile.ZipFile(snapshot) as archive:
                for name in (WHEEL,REQUIREMENTS,*HELPERS):
                    path = work/name
                    path.parent.mkdir(mode=0o700,exist_ok=True)
                    write_private(path,archive.read(name))
            # Reacquire lock and take a fresh snapshot; later receipts are never rewound.
            with locked_installation_backup(root,group/'apply-state',
                                            include_media=prepared['media_included']) as counts:
                maintenance.require_idle(root)
                if read_info(root/'install-info.json')[1] != previous:
                    raise BackupError('Current program changed before apply')
                check_artifact(root/'artifacts/current.zip',previous)
                runner([candidate/'.venv/bin/python','-I','-B','-c',CHECK,
                        work,group/'apply-state'],cwd=work)
                result = {'format':1,'status':'applied','directory':str(root),
                          'previous_commit':previous['source_commit'],
                          'source_commit':new['source_commit'],
                          'bundle_sha256':new['bundle_sha256'],
                          'event_counts':counts,
                          'applied_utc':dt.datetime.now(dt.timezone.utc).isoformat()}
                updated = dict(new,directory=str(root),python=platform.python_version(),
                               installed_utc=result['applied_utc'])
                write_private(group/'next-bundle.zip',snapshot.read_bytes())
                write_private(group/'next-install-info.json',
                              (json.dumps(updated,sort_keys=True,indent=2)+'\n').encode())
                maintenance.sync_path(group/'next-bundle.zip')
                maintenance.sync_path(group/'next-install-info.json')
                publish(group/'applying.json',dict(result,status='applying'))
                maintenance.begin(root, group)
                marker, venv, artifact = (root/'install-info.json',root/'.venv',
                                          root/'artifacts/current.zip')
                old_marker = group/'previous-install-info.json'
                old_venv = group/'previous-venv'
                old_artifact = group/'previous-bundle.zip'
                # Original venv is not run at the moved path. It is retained until
                # a later rotation or restored at its original path on failure.
                try:
                    marker.rename(old_marker)
                    venv.rename(old_venv)
                    builder(root,work,runner=runner)
                    runner([venv/'bin/python','-I','-B','-c',CHECK,
                            work,group/'apply-state'],cwd=work)
                    artifact.rename(old_artifact)
                    (group/'next-bundle.zip').rename(artifact)
                    (group/'next-install-info.json').rename(marker)
                    installation(root,os.geteuid())
                    check_artifact(artifact,updated)
                    publish(group/'applied.json',result)
                except BaseException:
                    restore_previous(root, group, previous)
                    # A signal may arrive immediately after the success marker rename.
                    # Never leave a success marker for a restored old program.
                    (group/'applied.json').unlink(missing_ok=True)
                    publish(group/'failed.json',dict(result,status='previous-program-restored'))
                    maintenance.finish(root, group)
                    raise
                maintenance.finish(root, group)
                # Rotation is post-commit, under the same queue lock. A
                # maintenance failure must never revert a successful update.
                try:
                    from deploy.backup_rotation import rotate
                    removed,retained = rotate(root,group)
                    print(f'Update backup rotation: removed={removed}; unverified groups retained={retained}.')
                except Exception as exc:
                    print(f'Update applied; backup rotation incomplete ({type(exc).__name__}). Inspect backups.',
                          file=sys.stderr)
                return result
    finally:
        os.umask(old_umask)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    parser.add_argument('--directory',required=True,type=Path)
    parser.add_argument('--prepared',required=True,type=Path)
    args = parser.parse_args(argv)
    try:
        apply(args.directory,args.prepared)
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error,zipfile.BadZipFile,
            subprocess.CalledProcessError) as exc:
        print(f'Update apply failed ({type(exc).__name__}); inspect update group before starting.',file=sys.stderr)
        return 1
    print('Update applied; latest state retained. No service started.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
