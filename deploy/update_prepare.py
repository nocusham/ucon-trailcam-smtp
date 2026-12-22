"""Prepare a development update without changing the active program or state.

Use a trusted matching checkout and independently trusted bundle SHA-256.
Stop ALL writers and other maintenance first. A prepared candidate is not
an active installation; never start it. No activation, rollback or rotation.
"""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import zipfile

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from deploy.install import install, copy_verified, run_command, write_private
from deploy.maintenance import require_idle
from deploy.program_backup import save_program, read_info, check_artifact
from deploy.release_bundle import WHEEL
from deploy.state_backup import BackupError, locked_installation_backup, new_destination
from deploy.systemd_unit import installation, private

HELPERS = ('deploy/__init__.py', 'deploy/config_compatibility.py',
           'deploy/schema_compatibility.py', 'deploy/state_backup.py')
CHECK = """import sys
from pathlib import Path
from contextlib import closing
sys.path.insert(0, sys.argv[1])
from deploy.config_compatibility import check_config
from deploy.schema_compatibility import check_schema
from deploy.state_backup import read_db
saved = Path(sys.argv[2])
with closing(read_db(saved/'state/events.sqlite3')) as db:
    check_schema(db)
    check_config(saved/'config/config.toml', saved/'config/.env')
    from ucon_trailcam_smtp.camera_smtp import load_profiles
    from ucon_trailcam_smtp.route_state import check_bindings
    check_bindings(db, load_profiles(saved/'config/config.toml'))
print('Candidate configuration and reviewed SQLite schema OK.')
"""


def prepare(root, bundle, commit, digest, destination, *, include_media=True,
            installer=install, runner=run_command):
    if os.geteuid() == 0:
        raise BackupError('Run as non-root installation owner')
    if type(include_media) is not bool:
        raise BackupError('Explicit boolean media selection required')
    root = installation(root, os.geteuid())
    require_idle(root)
    _, previous = read_info(root/'install-info.json')
    private(root/'artifacts',os.geteuid(),directory=True,modes=(0o700,))
    check_artifact(root/'artifacts/current.zip',previous)
    destination = new_destination(destination)
    if (destination.parent != root/'backups'
            or not re.fullmatch(r'update-[A-Za-z0-9_-]{1,64}',destination.name)):
        raise BackupError('Use a fresh update-NAME directory directly under backups')
    if digest == previous['bundle_sha256'] or commit == previous['source_commit']:
        raise BackupError('Candidate must be a different reviewed commit and bundle')
    old_umask = os.umask(0o077)
    try:
        with tempfile.TemporaryDirectory(prefix='ucon-update-') as tmp:
            work = Path(tmp)
            artifact = work/'candidate.zip'
            manifest = copy_verified(bundle,artifact,digest,commit)
            # Exact allowlist from verified candidate bundle; no arbitrary extraction.
            helpers = work/'helpers'
            (helpers/'deploy').mkdir(mode=0o700,parents=True)
            with zipfile.ZipFile(artifact) as archive:
                for name in HELPERS:
                    write_private(helpers/name,archive.read(name))
            destination.mkdir(mode=0o700)
            # State backup holds the same queue lock throughout staging and checks.
            with locked_installation_backup(root,destination/'state-backup',
                                            include_media=include_media) as counts:
                require_idle(root)
                old = save_program(root,destination/'program-backup')
                if old != previous:
                    raise BackupError('Installation changed during preparation')
                candidate = destination/'candidate'
                installer(artifact,candidate,commit,digest)
                installation(candidate,os.geteuid())
                _, new = read_info(candidate/'install-info.json')
                if (new['source_commit'] != commit or new['bundle_sha256'] != digest
                        or new['wheel_sha256'] != manifest['files'][WHEEL]['sha256']
                        or new['directory'] != str(candidate)):
                    raise BackupError('Candidate marker mismatch')
                check_artifact(candidate/'artifacts/current.zip',new)
                runner([candidate/'.venv/bin/python','-I','-B','-c',CHECK,
                        helpers,destination/'state-backup'],cwd=work)
                # No active installation file is replaced. Publish completion last.
                result = {'format':1,'status':'prepared-only','directory':str(root),
                          'previous_commit':previous['source_commit'],
                          'previous_sha256':previous['bundle_sha256'],
                          'candidate_commit':commit,'candidate_sha256':digest,
                          'media_included':include_media,'event_counts':counts,
                          'prepared_utc':dt.datetime.now(dt.timezone.utc).isoformat()}
                pending = destination/'.prepared.pending'
                write_private(pending,(json.dumps(result,sort_keys=True,indent=2)+'\n').encode())
                os.replace(pending,destination/'prepared.json')
                return result
    finally:
        os.umask(old_umask)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    for name in ('directory','bundle','destination'):
        parser.add_argument('--'+name,required=True,type=Path)
    parser.add_argument('--commit',required=True)
    parser.add_argument('--sha256',required=True)
    parser.add_argument('--without-media',action='store_true')
    args = parser.parse_args(argv)
    try:
        prepare(args.directory,args.bundle,args.commit,args.sha256,args.destination,
                include_media=not args.without_media)
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error,zipfile.BadZipFile,
            subprocess.CalledProcessError) as exc:
        print(f'Update preparation failed ({type(exc).__name__}); do not activate candidate.',
              file=sys.stderr)
        return 1
    print('Update prepared only; active program and state not replaced. No service started.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
