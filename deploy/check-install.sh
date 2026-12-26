#!/usr/bin/env bash
# Disposable local development installation; optional local systemd probe only.
set -euo pipefail
umask 077
if [[ "$(id -u)" == 0 ]]; then
    echo "Run this check as an ordinary user." >&2
    exit 1
fi
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
REF_PY="${1:?Usage: bash deploy/check-install.sh /absolute/path/to/reference/python [--systemd-user|--systemd-system-prepare]}"
MODE="${2:-}"
[[ "$#" -le 2 && ( -z "$MODE" || "$MODE" == --systemd-user || "$MODE" == --systemd-system-prepare ) ]]
[[ "$REF_PY" == /* && -x "$REF_PY" ]]
WORK="$(mktemp -d "${TMPDIR:-/tmp}/ucon-install-check.XXXXXXXX")"
WORK="$(cd -- "$WORK" && pwd -P)"
# Preserve only this disposable workspace on failure, for inspection.
finish() {
    result=$?
    if [[ "$result" == 0 && "$MODE" == --systemd-system-prepare ]]; then
        echo "S5.5c.2 prepared workspace retained: $WORK"
    elif [[ "$result" == 0 ]]; then
        rm -rf -- "$WORK"
    else
        echo "Test failed; disposable workspace retained: $WORK" >&2
    fi
}
trap finish EXIT
export PYTHONDONTWRITEBYTECODE=1
export PIP_DISABLE_PIP_VERSION_CHECK=1
export PIP_CONFIG_FILE=/dev/null
unset PYTHONPATH PYTHONHOME VIRTUAL_ENV UCON_SECRETS_FILE PIP_TARGET PIP_PREFIX PIP_USER PIP_REQUIRE_VIRTUALENV

echo "=== Committed source ==="
COMMIT="$(git -C "$ROOT" rev-parse HEAD)"
echo "$COMMIT"
SOURCE="$WORK/source"
mkdir "$SOURCE" "$WORK/empty"
git -C "$ROOT" archive "$COMMIT" | tar -xf - -C "$SOURCE"

echo "=== Private source build ==="
BUNDLE="$WORK/local application.zip"
cmp "$SOURCE/deploy/build-local.sh" "$ROOT/deploy/build-local.sh"
DIGEST="$(bash "$ROOT/deploy/build-local.sh" "$REF_PY" "$BUNDLE")"
[[ "$DIGEST" =~ ^[0-9a-f]{64}$ && "$DIGEST" == "$(sha256sum < "$BUNDLE" | cut -d ' ' -f 1)" ]]
[[ "$(stat -c %a "$BUNDLE")" == 600 ]]
(
    cd "$SOURCE"
    "$REF_PY" -B -m deploy.release_bundle verify --bundle "$BUNDLE" --commit "$COMMIT"
)
# Reject both an existing ZIP and a dangling symlink before another build.
ln -s "$WORK/absent" "$WORK/link.zip"
for taken in "$BUNDLE" "$WORK/link.zip"; do
    if bash "$ROOT/deploy/build-local.sh" "$REF_PY" "$taken" > "$WORK/refusal.out" 2> "$WORK/refusal.err"; then
        echo "Unexpected acceptance of an existing output path." >&2
        exit 1
    fi
    [[ ! -s "$WORK/refusal.out" ]]
    grep -q 'unused ZIP path' "$WORK/refusal.err"
done
[[ -L "$WORK/link.zip" && ! -e "$WORK/absent" ]]

echo "=== Actual fresh installation ==="
TARGET="$WORK/install with spaces"
PYTHON="$REF_PY" bash "$SOURCE/install.sh" --bundle "$BUNDLE" --commit "$COMMIT" --sha256 "$DIGEST" --directory "$TARGET"
PY="$TARGET/.venv/bin/python"
(
    cd "$SOURCE"
    "$REF_PY" -m deploy.program_backup inspect-fresh --directory "$TARGET"
)

echo "=== Installed layout, metadata and runtime ==="
(
    cd "$WORK/empty"
    "$PY" -I - "$TARGET" "$SOURCE" "$COMMIT" "$DIGEST" "$BUNDLE" <<'PY'
from importlib import import_module, metadata, util
from pathlib import Path
import hashlib
import json
import os
import pkgutil
import stat
import sys
import zipfile
import ucon_trailcam_smtp as package
from ucon_trailcam_smtp.local_credentials import _default_secret_path, read_secret_values

target, source = map(Path, sys.argv[1:3])
commit, digest = sys.argv[3:5]
bundle = Path(sys.argv[5])
for path in [target, *(target / name for name in ('config','data','media','logs','backups','artifacts'))]:
    assert path.is_dir() and not path.is_symlink(), path.name
    assert stat.S_IMODE(path.stat().st_mode) == 0o700, path.name
    assert path.stat().st_uid == os.geteuid(), path.name
for path in [target/'config/config.toml',target/'config/.env',target/'install-info.json']:
    assert path.is_file() and not path.is_symlink(), path.name
    assert stat.S_IMODE(path.stat().st_mode) == 0o600, path.name
    assert path.stat().st_uid == os.geteuid(), path.name
assert (target/'config/config.toml').read_bytes() == (source/'config/config.example.toml').read_bytes()
assert (target/'config/.env').read_bytes() == (source/'config/.env.example').read_bytes()
info = json.loads((target/'install-info.json').read_text())
assert info['format'] == 1 and info['status'] == 'development-only'
assert info['source_commit'] == commit and info['bundle_sha256'] == digest
with zipfile.ZipFile(bundle) as archive:
    wheel, = [name for name in archive.namelist() if name.endswith('.whl')]
    assert info['wheel_sha256'] == hashlib.sha256(archive.read(wheel)).hexdigest()
assert info['directory'] == str(target)
artifact = target/'artifacts/current.zip'
assert artifact.stat().st_mode & 0o777 == 0o600
assert hashlib.sha256(artifact.read_bytes()).hexdigest() == digest
assert info['project_version'] == metadata.version('ucon-trailcam-smtp')
assert not (target/'.install-info.pending').exists()
assert Path(sys.prefix) == target/'.venv' and sys.prefix != sys.base_prefix
path = Path(package.__file__).resolve()
assert path.is_relative_to(Path(sys.prefix).resolve()) and 'site-packages' in path.parts
assert _default_secret_path() is None
values = read_secret_values(environ={}, path=target/'config/.env')
assert values['UCON_ACCOUNT'] == values['UCON_PASSWORD'] == values['SMTP_PASSWORD'] == ''
assert util.find_spec('p4p_camera_sdk') is None
try:
    metadata.distribution('p4p-camera-sdk')
except metadata.PackageNotFoundError:
    print('SDK_ABSENT=OK')
else:
    raise SystemExit('Retired SDK distribution found')
modules = list(pkgutil.walk_packages(package.__path__,package.__name__+'.'))
for module in modules:
    import_module(module.name)
print(f'Installed layout, permissions, metadata, empty credentials and {len(modules)} module imports OK.')
PY
    "$PY" -I -m pip --isolated check
    "$TARGET/.venv/bin/ucon-trailcam-smtp" --help > "$WORK/help.txt"
    grep -q -- '--config' "$WORK/help.txt"
    grep -q -- '--queue-db' "$WORK/help.txt"
    "$TARGET/.venv/bin/ucon-trailcam-smtp" history --help > "$WORK/history-help.txt"
    grep -q -- '--batch-limit' "$WORK/history-help.txt"
    "$TARGET/.venv/bin/ucon-trailcam-smtp" resolve --help > "$WORK/resolve-help.txt"
    grep -q -- '--message-id' "$WORK/resolve-help.txt"
)

echo "=== Existing installation must be refused ==="
sha256sum "$TARGET/config/config.toml" "$TARGET/config/.env" "$TARGET/install-info.json" > "$WORK/unchanged.sha256"
if PYTHON="$REF_PY" bash "$SOURCE/install.sh" --bundle "$BUNDLE" --commit "$COMMIT" --sha256 "$DIGEST" --directory "$TARGET" > "$WORK/reinstall.log" 2>&1; then
    echo "Unexpected successful reinstall." >&2
    exit 1
fi
grep -q 'FileExistsError' "$WORK/reinstall.log"
sha256sum -c "$WORK/unchanged.sha256"

echo "=== Rejected bundle must not create a directory ==="
BAD_DIGEST="$(printf '%064d' 0)"
if PYTHON="$REF_PY" bash "$SOURCE/install.sh" --bundle "$BUNDLE" --commit "$COMMIT" --sha256 "$BAD_DIGEST" --directory "$WORK/rejected" > "$WORK/rejected.log" 2>&1; then
    echo "Unexpected successful installation with wrong digest." >&2
    exit 1
fi
grep -q 'ValueError' "$WORK/rejected.log"
[[ ! -e "$WORK/rejected" && ! -L "$WORK/rejected" ]]

echo "=== No service activation or state ==="
"$PY" -I - "$TARGET" <<'PY'
from pathlib import Path
import sys
target = Path(sys.argv[1])
for name in ('data','media','logs','backups'):
    assert not any((target/name).iterdir()), name
print('No queue, media, logs or backups created.')
PY
echo "S2.2 disposable installation checks passed."

echo "=== S3 installed configuration and local logging ==="
(
    cd "$WORK/empty"
    "$PY" -I - "$TARGET" "$WORK" <<'PY'
from pathlib import Path
import os
import sys
import tomllib
from ucon_trailcam_smtp.camera_smtp import load_profiles
from ucon_trailcam_smtp.local_logging import LogSettings, local_logging, parse_logging

target, work = map(Path, sys.argv[1:])
config = target/'config/config.toml'
profiles = load_profiles(config)
assert len(profiles) == 3 and [p.enabled for p in profiles] == [True, False, False]
assert profiles[0].provider == 'ucon' and profiles[0].uid == 'REPLACE_WITH_CAMERA_UID'
with config.open('rb') as source:
    settings = parse_logging(tomllib.load(source)['logging'])
assert settings == LogSettings()
# Exercise the installed logger with synthetic records only, outside install.
logs = work/'synthetic-logs'
logs.mkdir(mode=0o700)
log = logs/'service.log'
with local_logging(log, settings=LogSettings(max_mib=1, backups=1, retention_days=2)):
    print('Synthetic S3 logging check')
assert ' INFO Synthetic S3 logging check\n' in log.read_text()
assert log.stat().st_mode & 0o777 == 0o600
print('Installed configuration and local logging OK.')
PY
    grep -q -- '--log-file' "$WORK/help.txt"
    grep -q -- '--log-level' "$WORK/help.txt"
)

echo "=== S3 unit generation for actual installation ==="
(
    cd "$SOURCE"
    "$REF_PY" -m deploy.systemd_unit --directory "$TARGET" --mode user > "$WORK/user.service"
    "$REF_PY" -m deploy.systemd_unit --directory "$TARGET" --mode system --user "$(id -un)" > "$WORK/system.service"
)
grep -Fx "WorkingDirectory=$TARGET" "$WORK/user.service"
grep -Fx "WorkingDirectory=$TARGET" "$WORK/system.service"
grep -Fx "User=$(id -un)" "$WORK/system.service"
grep -Fx 'WantedBy=default.target' "$WORK/user.service"
grep -Fx 'WantedBy=multi-user.target' "$WORK/system.service"
for unit in "$WORK/user.service" "$WORK/system.service"; do
    grep -Fx 'StandardOutput=journal' "$unit"
    grep -Fx 'StandardError=journal' "$unit"
    if grep -Eq -- '--log-file|--download|--send|^EnvironmentFile=' "$unit"; then
        echo "Unexpected opt-in action or file logging in default unit." >&2
        exit 1
    fi
done
echo "Both units rendered; no daemon contacted and no unit installed."
# Assert the installation is still inert after S3 checks.
"$PY" -I - "$TARGET" <<'PY'
from pathlib import Path
import sys
target = Path(sys.argv[1])
for name in ('data','media','logs','backups'):
    assert not any((target/name).iterdir()), name
PY
echo "S3.4 installed configuration, logging and unit generation checks passed."

echo "=== S4.2a retained program artifact ==="
(
    cd "$SOURCE"
    "$REF_PY" -m deploy.program_backup save --directory "$TARGET" --destination "$TARGET/backups/program-check"
    "$REF_PY" -m deploy.program_backup verify --backup "$TARGET/backups/program-check"
)
echo "S4.2a program artifact checks passed."

echo "=== S5.1 isolated maintenance entry points (help only) ==="
(
    cd "$WORK/empty"
    export PYTHON="$PY"
    bash -n "$SOURCE/install.sh"
    bash -n "$SOURCE/update.sh"
    bash -n "$SOURCE/uninstall.sh"
    bash "$SOURCE/install.sh" --help > "$WORK/install-help.txt"
    bash "$SOURCE/update.sh" --help > "$WORK/update-help.txt"
    bash "$SOURCE/update.sh" --apply --help > "$WORK/apply-help.txt"
    bash "$SOURCE/update.sh" --rollback --help > "$WORK/rollback-help.txt"
    bash "$SOURCE/uninstall.sh" --help > "$WORK/uninstall-help.txt"
    grep -q -- '--sha256' "$WORK/install-help.txt"
    grep -q -- '--without-media' "$WORK/update-help.txt"
    grep -q -- '--prepared' "$WORK/apply-help.txt"
    grep -q -- '--source' "$WORK/rollback-help.txt"
    grep -q -- '--purge' "$WORK/uninstall-help.txt"
    grep -q -- '--confirm-directory' "$WORK/uninstall-help.txt"
)
sha256sum -c "$WORK/unchanged.sha256"
"$PY" -I - "$TARGET" "$DIGEST" <<'PY'
from pathlib import Path
import hashlib
import sys
target = Path(sys.argv[1])
assert hashlib.sha256((target/'artifacts/current.zip').read_bytes()).hexdigest() == sys.argv[2]
for name in ('data','media','logs'):
    assert not any((target/name).iterdir()), name
assert {p.name for p in (target/'backups').iterdir()} == {'program-check'}
assert not (target/'uninstalling.json').exists()
assert not (target/'uninstalled.json').exists()
PY
echo "S5.1 disposable installation and maintenance entry-point checks passed."

if [[ -z "$MODE" ]]; then
    echo "=== Installed worker, SMTP, restart and history with synthetic peers only ==="
    (
        cd "$WORK/empty"
        "$PY" -I -B "$SOURCE/tests/s56_installed_check.py"
    )
fi

if [[ "$MODE" == --systemd-user ]]; then
    bash "$SOURCE/deploy/check-systemd-user.sh" "$WORK" "$TARGET"
    sha256sum -c "$WORK/unchanged.sha256"
    "$PY" -I -B - "$TARGET" <<'PYTHON'
from pathlib import Path
import sys
root = Path(sys.argv[1])
for name in ('data','media','logs'):
    assert not any((root/name).iterdir()), name
assert {p.name for p in (root/'backups').iterdir()} == {'program-check'}
PYTHON
    echo "S5.5c.1 user systemd lifecycle checks passed; no camera worker started."
fi

if [[ "$MODE" == --systemd-system-prepare ]]; then
    "$PY" -I -B "$SOURCE/deploy/prepare_systemd_system.py" "$WORK" "$TARGET"
    systemd-analyze verify --man=no "$WORK/system-probe.service"
    echo "S5.5c.2 system probe prepared; no service started."
fi
