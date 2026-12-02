"""Recover the verified previous program after an interrupted apply or rollback."""
import argparse
from contextlib import closing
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

from deploy import maintenance
from deploy.install import REQUIREMENTS, run_command
from deploy.program_backup import verify_program
from deploy.release_bundle import WHEEL
from deploy.schema_compatibility import check_schema
from deploy.state_backup import BackupError, check_state, queue_lock, read_db
from deploy.systemd_unit import private, safe_path
from deploy.update_apply import publish, read_prepared, restore_previous


VERIFY_RUNTIME = """from importlib.metadata import version
from importlib.util import find_spec
from io import BytesIO
from pathlib import Path
import sys
from zipfile import ZipFile

package = Path(find_spec('ucon_trailcam_smtp').origin).parent
if sys.prefix == sys.base_prefix or not package.is_relative_to(Path(sys.prefix).resolve()):
    raise SystemExit('Previous virtual environment is unavailable')
with ZipFile(sys.argv[1]) as bundle, ZipFile(BytesIO(bundle.read(sys.argv[2]))) as wheel:
    for name in wheel.namelist():
        if name.startswith('ucon_trailcam_smtp/') and not name.endswith('/'):
            if (package.parent / name).read_bytes() != wheel.read(name):
                raise SystemExit('Previous runtime differs from its verified wheel')
    for line in bundle.read(sys.argv[3]).decode().splitlines():
        if line.strip() and not line.startswith('#'):
            name, expected = line.split('==')
            if version(name) != expected:
                raise SystemExit('Previous runtime dependency differs from its pin')
"""


def _interrupted_group(root, group):
    prepared = read_prepared(group, root)
    marker = root / maintenance.MARKER
    if maintenance.present(marker):
        if private(marker, os.geteuid()).st_size > 65536:
            raise BackupError('Invalid maintenance interlock')
        expected = {'format': 1, 'directory': str(root), 'group': group.name}
        if json.loads(marker.read_text(encoding='utf-8')) != expected:
            raise BackupError('Select the update group recorded by the interlock')
    elif maintenance.present(root / maintenance.PENDING):
        private(root / maintenance.PENDING, os.geteuid())
        # A pending interlock precedes all changes to program paths.
        if any(maintenance.present(group / name) for name in
               ('previous-venv', 'previous-install-info.json', 'previous-bundle.zip', 'applied.json')):
            raise BackupError('Unexpected program changes before maintenance interlock publication')
    else:
        raise BackupError('No interrupted program exchange recorded')
    applying = group / 'applying.json'
    if private(applying, os.geteuid()).st_size > 65536:
        raise BackupError('Invalid applying marker')
    report = json.loads(applying.read_text(encoding='utf-8'))
    if (report.get('status') != 'applying' or report.get('directory') != str(root)
            or report.get('previous_commit') != prepared['previous_commit']
            or report.get('source_commit') != prepared['candidate_commit']
            or report.get('bundle_sha256') != prepared['candidate_sha256']):
        raise BackupError('Applying marker differs from reviewed update')
    return prepared, report


def recover(directory, group, *, runner=run_command):
    if os.geteuid() == 0:
        raise BackupError('Run recovery as the non-root installation owner')
    root = safe_path(directory)
    if Path(sys.prefix).absolute().is_relative_to(root):
        raise BackupError('Use a maintenance interpreter outside the installation')
    uid = os.geteuid()
    for path in (root, *(root / name for name in ('config','data','media','logs','backups','artifacts'))):
        private(path, uid, directory=True, modes=(0o700,))
    group = safe_path(group)
    if group.parent != root / 'backups' or not re.fullmatch(r'update-[A-Za-z0-9_-]{1,64}', group.name):
        raise BackupError('Invalid recovery update group')
    queue = root / 'data/events.sqlite3'
    with queue_lock(queue):
        prepared, report = _interrupted_group(root, group)
        previous = verify_program(group / 'program-backup')
        if (previous['directory'] != str(root) or
                (previous['source_commit'], previous['bundle_sha256']) !=
                (prepared['previous_commit'], prepared['previous_sha256'])):
            raise BackupError('Previous program backup differs from reviewed update')
        check_state(queue, root / 'media', root / 'media')
        with closing(read_db(queue)) as db:
            check_schema(db)
        restore_previous(root, group, previous)
        artifact = root / 'artifacts/current.zip'
        runner([root / '.venv/bin/python', '-I', '-B', '-c', VERIFY_RUNTIME,
                artifact, WHEEL, REQUIREMENTS], cwd=root)
        failed_pending = group / '.failed.json.pending'
        if maintenance.present(failed_pending):
            private(failed_pending, uid)
            failed_pending.unlink()
        (group / 'applied.json').unlink(missing_ok=True)
        publish(group / 'failed.json', dict(report, status='previous-program-restored'))
        maintenance.finish(root, group)
    return previous


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--directory', required=True, type=Path)
    parser.add_argument('--prepared', required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        previous = recover(args.directory, args.prepared)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, sqlite3.Error,
            zipfile.BadZipFile, subprocess.CalledProcessError) as exc:
        print(f'Recovery stopped ({type(exc).__name__}); keep the installation inactive.', file=sys.stderr)
        return 1
    print(f'Previous program verified: {previous["source_commit"]}. Current state retained.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
