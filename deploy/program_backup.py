"""Offline, code-artifact-only snapshot for a later rollback.

Stop all service writers and other maintenance operations first.
No package installation, service activation, data restore or rotation.
The retained project bundle is not a dependency wheelhouse.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import zipfile

from deploy.install import copy_verified, write_private
from deploy.maintenance import require_idle
from deploy.release_bundle import WHEEL, verify_bundle
from deploy.state_backup import BackupError, directory, installation_destination
from deploy.systemd_unit import installation, private


def read_info(path):
    info = private(path, os.geteuid())
    if info.st_size > 65536:
        raise BackupError('Invalid installation marker')
    raw = path.read_bytes()
    data = json.loads(raw)
    if (not isinstance(data, dict) or type(data.get('format')) is not int
            or data['format'] != 1 or data.get('status') != 'development-only'
            or data.get('project_version') != '0.0.0.dev0'):
        raise BackupError('Invalid installation marker')
    for key, length in (('source_commit',40), ('bundle_sha256',64), ('wheel_sha256',64)):
        if not isinstance(data.get(key),str) or not re.fullmatch(r'[0-9a-f]{'+str(length)+'}',data[key]):
            raise BackupError('Invalid installation artifact metadata')
    if not isinstance(data.get('directory'),str) or not Path(data['directory']).is_absolute():
        raise BackupError('Invalid original installation directory')
    return raw, data


def check_artifact(path, info):
    private(path,os.geteuid())
    # Bounded read and validation of the same immutable private copy.
    from deploy.install import MAX_ARCHIVE
    if path.stat().st_size > MAX_ARCHIVE:
        raise BackupError('Artifact exceeds size limit')
    if hashlib.sha256(path.read_bytes()).hexdigest() != info['bundle_sha256']:
        raise BackupError('Program bundle SHA-256 mismatch')
    manifest = verify_bundle(path,info['source_commit'])
    if manifest['files'][WHEEL]['sha256'] != info['wheel_sha256']:
        raise BackupError('Program wheel SHA-256 mismatch')


def verify_program(backup):
    root = directory(backup)
    private(root,os.geteuid(),directory=True,modes=(0o700,))
    if {path.name for path in root.iterdir()} != {'install-info.json','bundle.zip'}:
        raise BackupError('Unexpected program backup layout')
    _, info = read_info(root/'install-info.json')
    check_artifact(root/'bundle.zip',info)
    return info


def save_program(root, destination, *, bundle=None):
    root = installation(root,os.geteuid())
    raw, info = read_info(root/'install-info.json')
    if info['directory'] != str(root):
        raise BackupError('Installation marker mismatch')
    destination = installation_destination(root,destination)
    private(destination.parent,os.geteuid(),directory=True,modes=(0o700,))
    if bundle is None:
        private(root/'artifacts',os.geteuid(),directory=True,modes=(0o700,))
        bundle = root/'artifacts/current.zip'
        private(bundle,os.geteuid())
    # A legacy install may supply the original independently retained ZIP.
    # Never infer provenance from the version string or rebuild another ZIP.
    previous_umask = os.umask(0o077)
    try:
        with tempfile.TemporaryDirectory(prefix='.program-',dir=destination.parent) as tmp:
            stage = Path(tmp)
            manifest = copy_verified(bundle,stage/'bundle.zip',
                                     info['bundle_sha256'],info['source_commit'])
            if manifest['files'][WHEEL]['sha256'] != info['wheel_sha256']:
                raise BackupError('Program wheel SHA-256 mismatch')
            write_private(stage/'install-info.json',raw)
            verify_program(stage)
            # Reserve the target without replacing any existing path.
            destination.mkdir(mode=0o700)
            try:
                os.link(stage/'bundle.zip',destination/'bundle.zip')
                os.link(stage/'install-info.json',destination/'install-info.json')
            finally:
                # Remove stage hardlinks before final regular-file checks.
                (stage/'bundle.zip').unlink(missing_ok=True)
                (stage/'install-info.json').unlink(missing_ok=True)
            return verify_program(destination)
    finally:
        os.umask(previous_umask)


def inspect_fresh(root):
    """Verify the complete installation before a side-by-side first-start update."""
    root = installation(root, os.geteuid())
    require_idle(root)
    _, info = read_info(root/'install-info.json')
    private(root/'artifacts', os.geteuid(), directory=True, modes=(0o700,))
    check_artifact(root/'artifacts/current.zip', info)
    if any(any((root / name).iterdir()) for name in ('data', 'media', 'logs', 'backups')):
        raise BackupError('Installation contains state or remnants. Use ordinary maintenance or inspect it.')
    return info


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    sub = parser.add_subparsers(dest='command',required=True)
    save = sub.add_parser('save')
    save.add_argument('--directory',required=True,type=Path)
    save.add_argument('--destination',required=True,type=Path)
    save.add_argument('--bundle',type=Path,help='Exact original ZIP for older installations')
    verify = sub.add_parser('verify')
    verify.add_argument('--backup',required=True,type=Path)
    fresh = sub.add_parser('inspect-fresh', help='Verify an installed program with empty runtime directories')
    fresh.add_argument('--directory', required=True, type=Path)
    args = parser.parse_args(argv)
    if os.geteuid() == 0:
        parser.error('Run as the non-root installation owner')
    try:
        if args.command == 'inspect-fresh':
            info = inspect_fresh(args.directory)
            print(f'Complete fresh installation verified: {info["source_commit"]}. Use a new target for the update.')
            return 0
        info = (save_program(args.directory,args.destination,bundle=args.bundle)
                if args.command == 'save' else verify_program(args.backup))
    except (OSError,ValueError,TypeError,KeyError,zipfile.BadZipFile) as exc:
        print(f'Program backup failed ({type(exc).__name__}); no activation performed.',file=sys.stderr)
        return 1
    print('Program artifact verified; source='+info['source_commit'][:12]+'; no state restored.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
