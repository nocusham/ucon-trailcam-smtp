"""Explicit rollback of the immediately preceding completed update.

Reuse preparation and apply for the saved project bundle, never for an old
database, config or media. All writers and other maintenance must be stopped.
No service start, automatic rotation or crash-recovery guarantee.
"""
import argparse
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import zipfile

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from deploy.install import install, build_runtime, run_command
from deploy.program_backup import read_info, verify_program
from deploy.state_backup import BackupError
from deploy.systemd_unit import installation, private
from deploy.update_prepare import prepare
from deploy.update_apply import apply, read_prepared


def rollback_target(root, group):
    """Require a completed update of this exact current installation."""
    group = Path(group).absolute()
    if (group.parent != root/'backups' or group.resolve() != group
            or not re.fullmatch(r'update-[A-Za-z0-9_-]{1,64}',group.name)):
        raise BackupError('Invalid rollback source group')
    prepared = read_prepared(group,root)
    if any((group/name).exists() or (group/name).is_symlink() for name in
           ('failed.json','.failed.json.pending','.applied.json.pending','.applying.json.pending')):
        raise BackupError('Rollback source is failed or interrupted')
    marker = group/'applied.json'
    if private(marker,os.geteuid()).st_size > 65536:
        raise BackupError('Invalid applied marker')
    applied = json.loads(marker.read_text())
    if (not isinstance(applied,dict) or type(applied.get('format')) is not int
            or applied['format'] != 1 or applied.get('status') != 'applied'
            or applied.get('directory') != str(root)
            or applied.get('previous_commit') != prepared['previous_commit']
            or applied.get('source_commit') != prepared['candidate_commit']
            or applied.get('bundle_sha256') != prepared['candidate_sha256']):
        raise BackupError('Invalid applied marker')
    _, current = read_info(root/'install-info.json')
    if ((current['source_commit'],current['bundle_sha256']) !=
            (applied['source_commit'],applied['bundle_sha256'])
            or not isinstance(applied.get('applied_utc'),str)
            or current.get('installed_utc') != applied['applied_utc']):
        raise BackupError('Rollback source is not the immediately preceding update')
    old = verify_program(group/'program-backup')
    if (old['directory'] != str(root)
            or (old['source_commit'],old['bundle_sha256']) !=
               (prepared['previous_commit'],prepared['previous_sha256'])):
        raise BackupError('Rollback program backup mismatch')
    return group/'program-backup/bundle.zip', old, current


def rollback(root, source, destination, *, include_media=True,
             installer=install, builder=build_runtime, runner=run_command):
    if os.geteuid() == 0:
        raise BackupError('Run as non-root installation owner')
    if sys.platform != 'linux' or sys.version_info < (3,12):
        raise BackupError('Linux and Python 3.12 or newer required')
    root = installation(root,os.geteuid())
    if Path(sys.prefix).absolute().is_relative_to(root):
        raise BackupError('Use a maintenance interpreter outside the installation')
    bundle, old, current = rollback_target(root,source)
    # prepare validates the original artifact against its recorded digest,
    # creates new state/program backups and checks the older runtime against
    # CURRENT state. apply repeats state backup and compatibility checks.
    prepared = prepare(root,bundle,old['source_commit'],old['bundle_sha256'],
                       destination,include_media=include_media,
                       installer=installer,runner=runner)
    if ((prepared['previous_commit'],prepared['previous_sha256']) !=
            (current['source_commit'],current['bundle_sha256'])
            or read_info(root/'install-info.json')[1] != current):
        raise BackupError('Current program changed during rollback preparation')
    return apply(root,destination,builder=builder,runner=runner)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    for name in ('directory','source','destination'):
        parser.add_argument('--'+name,required=True,type=Path)
    parser.add_argument('--without-media',action='store_true')
    args = parser.parse_args(argv)
    try:
        rollback(args.directory,args.source,args.destination,
                 include_media=not args.without_media)
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error,zipfile.BadZipFile,
            subprocess.CalledProcessError) as exc:
        print(f'Rollback failed ({type(exc).__name__}); inspect update groups before starting.',
              file=sys.stderr)
        return 1
    print('Software rollback applied; latest state retained. No service started.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
