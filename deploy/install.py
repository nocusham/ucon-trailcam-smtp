"""Install a trusted development bundle into a fresh private Linux directory.

Run from the matching trusted checkout. No activation, migration or updates.
The SHA-256 must come from an independently trusted copy of the artifact.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import stat
import subprocess
import sys
import tempfile
import zipfile

# Also support the isolated Python invocation in install.sh.
if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from deploy.release_bundle import verify_bundle, commit_id, WHEEL

MAX_ARCHIVE = 64 * 1024 * 1024
DIRECTORIES = ('config', 'data', 'media', 'logs', 'backups', 'artifacts')
VERSION = '0.0.0.dev0'
REQUIREMENTS = 'deploy/requirements-reference.txt'


def target_path(value):
    path = Path(value).expanduser().absolute()
    # No existing directory (including an empty directory), no symlink.
    if path.exists() or path.is_symlink():
        raise FileExistsError('Installation target already exists')
    parent = path.parent.resolve(strict=True)
    if not parent.is_dir():
        raise ValueError('Installation parent must be an existing directory')
    return parent / path.name


def copy_verified(bundle, destination, digest, commit):
    commit_id(commit)
    if not re.fullmatch(r'[0-9a-f]{64}', digest):
        raise ValueError('Expected lowercase SHA-256 of trusted bundle')
    # Snapshot once before verifying or extracting. Do not re-open the source.
    fd = os.open(bundle, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as source, destination.open('xb') as out:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_ARCHIVE:
            raise ValueError('Expected bounded regular bundle file')
        data = source.read(MAX_ARCHIVE + 1)
        if len(data) > MAX_ARCHIVE or hashlib.sha256(data).hexdigest() != digest:
            raise ValueError('Bundle SHA-256 mismatch')
        out.write(data)
    return verify_bundle(destination, commit)


def write_private(path, data):
    with path.open('xb') as stream:
        stream.write(data)
    path.chmod(0o600)


def run_command(argv, *, cwd):
    env = dict(os.environ)
    for key in ('PYTHONPATH','PYTHONHOME','VIRTUAL_ENV','UCON_SECRETS_FILE',
                'PIP_TARGET','PIP_PREFIX','PIP_USER','PIP_REQUIRE_VIRTUALENV'):
        env.pop(key,None)
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    env['PIP_DISABLE_PIP_VERSION_CHECK'] = '1'
    env['PIP_CONFIG_FILE'] = os.devnull
    subprocess.run([str(arg) for arg in argv], cwd=cwd, env=env, check=True)


def build_runtime(target, work, *, runner=run_command):
    """Create the venv at its final path; work contains verified wheel and pins."""
    py = target/'.venv/bin/python'
    runner([sys.executable,'-I','-m','venv',target/'.venv'],cwd=work)
    runner([py,'-I','-m','pip','--isolated','install','-r',work/REQUIREMENTS],cwd=work)
    runner([py,'-I','-m','pip','--isolated','install','--no-deps',work/WHEEL],cwd=work)
    runner([py,'-I','-m','pip','--isolated','check'],cwd=work)
    # Verify installed versions, import location and lack of implicit secrets.
    code = """from importlib.metadata import version
from pathlib import Path
import sys
import ucon_trailcam_smtp as package
from ucon_trailcam_smtp.local_credentials import _default_secret_path
assert sys.prefix != sys.base_prefix
assert Path(package.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
assert version('ucon-trailcam-smtp') == '0.0.0.dev0'
assert _default_secret_path() is None
for line in Path(sys.argv[1]).read_text().splitlines():
    if line.strip() and not line.startswith('#'):
        name, expected = line.split('==')
        assert version(name) == expected, name
"""
    runner([py,'-I','-c',code,work/REQUIREMENTS],cwd=work)
    runner([target/'.venv/bin/ucon-trailcam-smtp','--help'],cwd=work)


def install(bundle, target, commit, digest, *, runner=run_command):
    if os.geteuid() == 0:
        raise ValueError('Run application installation as a non-root user')
    if sys.platform != 'linux' or sys.version_info < (3,12):
        raise ValueError('Linux and Python 3.12 or newer required')
    target = target_path(target)
    previous_umask = os.umask(0o077)
    try:
        with tempfile.TemporaryDirectory(prefix='ucon-install-') as tmp:
            work = Path(tmp)
            snapshot = work/'bundle.zip'
            manifest = copy_verified(bundle,snapshot,digest,commit)
            # Only exact verified manifest paths, never arbitrary extraction.
            with zipfile.ZipFile(snapshot) as archive:
                for name in (WHEEL, REQUIREMENTS, 'config/config.example.toml', 'config/.env.example'):
                    path = work/name
                    path.parent.mkdir(mode=0o700,exist_ok=True)
                    write_private(path,archive.read(name))
            # Atomic mkdir refuses replacement even after preflight.
            target.mkdir(mode=0o700)
            for name in DIRECTORIES:
                (target/name).mkdir(mode=0o700)
            write_private(target/'config/config.toml',(work/'config/config.example.toml').read_bytes())
            write_private(target/'config/.env',(work/'config/.env.example').read_bytes())
            build_runtime(target,work,runner=runner)
            info = {'format':1,'status':'development-only','source_commit':manifest['source_commit'],
                    'bundle_sha256':digest,'wheel_sha256':manifest['files'][WHEEL]['sha256'],
                    'project_version':VERSION,'python':platform.python_version(),
                    'installed_utc':dt.datetime.now(dt.timezone.utc).isoformat(),
                    'directory':str(target)}
            # Retain the exact verified input, not a reconstructed wheel.
            write_private(target/'artifacts/current.zip',snapshot.read_bytes())
            # Publish the completion marker only after its full contents exist.
            # A failed install can leave files, but has no verified marker.
            marker = target/'.install-info.pending'
            write_private(marker,(json.dumps(info,sort_keys=True,indent=2)+'\n').encode())
            os.link(marker,target/'install-info.json')
            marker.unlink()
            return info
    finally:
        os.umask(previous_umask)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    parser.add_argument('--bundle',required=True,type=Path)
    parser.add_argument('--commit',required=True)
    parser.add_argument('--sha256',required=True,help='Trusted full bundle SHA-256')
    parser.add_argument('--directory',type=Path,default=Path.home()/'ucon-trailcam-smtp')
    args = parser.parse_args(argv)
    try:
        info = install(args.bundle,args.directory,args.commit,args.sha256)
    except (OSError,ValueError,TypeError,KeyError,zipfile.BadZipFile,subprocess.CalledProcessError) as exc:
        print(f'Installation failed ({type(exc).__name__}). Existing files are never overwritten. '
              'Inspect any partial new directory; do not start it.',file=sys.stderr)
        return 1
    print('Development installation complete:',info['directory'])
    print('Edit config/config.toml and config/.env privately. No service started.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
