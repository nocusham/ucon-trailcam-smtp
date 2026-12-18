#!/usr/bin/env bash
# Local development verification only. Never install into the reference venv.
set -euo pipefail
umask 077
if [[ "$(id -u)" == 0 ]]; then
    echo "Run this check as an ordinary user." >&2
    exit 1
fi

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
REF_PY="${1:?Usage: bash deploy/check-package.sh /path/to/reference/python [absolute-report.json]}"
REPORT="${2:-}"
[[ "$#" -le 2 && ( -z "$REPORT" || "$REPORT" == /* ) ]]
[[ "$REF_PY" == /* && -x "$REF_PY" ]]
WORK="$(mktemp -d "${TMPDIR:-/tmp}/ucon-package-check.XXXXXXXX")"
WORK="$(cd -- "$WORK" && pwd -P)"
finish() {
    result=$?
    if [[ "$result" == 0 ]]; then
        rm -rf -- "$WORK"
    else
        echo "Package check failed; disposable workspace retained: $WORK" >&2
    fi
}
trap finish EXIT
export PYTHONDONTWRITEBYTECODE=1
export PIP_DISABLE_PIP_VERSION_CHECK=1
export PIP_CONFIG_FILE=/dev/null
unset PYTHONPATH PYTHONHOME VIRTUAL_ENV UCON_SECRETS_FILE PIP_TARGET PIP_PREFIX PIP_USER PIP_REQUIRE_VIRTUALENV

echo "=== Committed source ==="
COMMIT=$(git -C "$ROOT" rev-parse HEAD)
echo "${COMMIT:0:12}"
mkdir "$WORK/source" "$WORK/wheels" "$WORK/empty"
git -C "$ROOT" archive "$COMMIT" | tar -xf - -C "$WORK/source"
SOURCE="$WORK/source"

echo "=== Separate Python environment ==="
"$REF_PY" -I -m venv "$WORK/venv"
PY="$WORK/venv/bin/python"
"$PY" -c 'import sys, platform; assert sys.prefix != sys.base_prefix; print(sys.version.split()[0], platform.machine())'
if [[ -n "$REPORT" ]]; then
    # A venv can already contain the pinned pip. Include its artifact in this run.
    "$PY" -I -m pip --isolated install --no-cache-dir --force-reinstall --report "$WORK/build.json" \
        -r "$SOURCE/deploy/requirements-build.txt"
    # Resolve the optional recorder separately. Keep it out of the installation.
    "$PY" -I -m pip --isolated install --no-cache-dir --dry-run --ignore-installed --only-binary=:all: \
        --report "$WORK/capture.json" -r "$SOURCE/tools/requirements-capture.txt"
    "$PY" -I -m pip --isolated install --no-cache-dir --verbose --report "$WORK/runtime.json" \
        -r "$SOURCE/deploy/requirements-reference.txt" 2>&1 | tee "$WORK/runtime.log"
else
    "$PY" -I -m pip --isolated install --no-cache-dir -r "$SOURCE/deploy/requirements-build.txt"
    "$PY" -I -m pip --isolated install --no-cache-dir -r "$SOURCE/deploy/requirements-reference.txt"
fi
"$PY" -I -m pip --isolated check

echo "=== Exact reference versions ==="
"$PY" - "$SOURCE/deploy/requirements-reference.txt" "$SOURCE/deploy/requirements-build.txt" <<'PYTHON'
from importlib.metadata import version
from pathlib import Path
import sys

for filename in sys.argv[1:]:
    for line in Path(filename).read_text(encoding='utf-8').splitlines():
        if not line.strip() or line.startswith('#'):
            continue
        name, expected = line.split('==')
        actual = version(name)
        if actual != expected:
            raise SystemExit(f'Unexpected version: {name}={actual}; expected {expected}')
print('All reference versions match.')
PYTHON

echo "=== Build and inspect development wheel ==="
"$PY" -I -m pip --isolated wheel --no-cache-dir --no-deps --no-build-isolation --wheel-dir "$WORK/wheels" "$SOURCE"
shopt -s nullglob
wheels=("$WORK/wheels/"*.whl)
[[ "${#wheels[@]}" -eq 1 ]]
"$PY" "$SOURCE/deploy/check_wheel.py" "${wheels[0]}" "$SOURCE/src"

echo "=== Build and verify local development release bundle ==="
BUNDLE="$WORK/ucon-trailcam-smtp-dev-${COMMIT:0:12}.zip"
(
    cd "$SOURCE"
    "$PY" -m deploy.release_bundle build --source "$SOURCE" --wheel "${wheels[0]}" \
        --commit "$COMMIT" --destination "$BUNDLE"
    "$PY" -m deploy.release_bundle verify --bundle "$BUNDLE" --commit "$COMMIT"
)
# Exact allowlist, regular file attributes and every digest were verified.
mkdir "$WORK/bundle"
"$PY" -m zipfile -e "$BUNDLE" "$WORK/bundle"
echo "Development bundle extracted to temporary directory."
echo "=== Install only the project wheel ==="
"$PY" -I -m pip --isolated install --no-cache-dir --no-deps "$WORK/bundle/dist/$(basename "${wheels[0]}")"
"$PY" -I -m pip --isolated check

echo "=== Installed package smoke test outside checkout ==="
(
    cd "$WORK/empty"
    "$PY" -I - <<'PYTHON'
from importlib import import_module, metadata, util
from pathlib import Path
import pkgutil
import sys
import ucon_trailcam_smtp as package
from ucon_trailcam_smtp.local_credentials import _default_secret_path

path = Path(package.__file__).resolve()
if not path.is_relative_to(Path(sys.prefix).resolve()) or 'site-packages' not in path.parts:
    raise SystemExit('Runtime was not imported from the isolated installation')
if _default_secret_path() is not None:
    raise SystemExit('Installed runtime must not search an implicit .env')
if metadata.version('ucon-trailcam-smtp') != '0.0.0.dev0':
    raise SystemExit('Unexpected installed project version')
assert util.find_spec('p4p_camera_sdk') is None
try:
    metadata.distribution('p4p-camera-sdk')
except metadata.PackageNotFoundError:
    print('SDK_ABSENT=OK')
else:
    raise SystemExit('Retired SDK distribution found')
modules = list(pkgutil.walk_packages(package.__path__, package.__name__ + '.'))
for module in modules:
    import_module(module.name)
print(f'Installed package imports OK: {len(modules)} modules')
PYTHON
    "$WORK/venv/bin/ucon-trailcam-smtp" --help > "$WORK/help.txt"
    grep -q -- '--queue-db' "$WORK/help.txt"
    grep -q -- '--config' "$WORK/help.txt"
    echo "Installed console command OK"
)

echo "=== Full source regression using freshly installed dependencies ==="
(
    cd "$SOURCE"
    "$PY" -m unittest discover -s tests -t . -v
)
if [[ -n "$REPORT" ]]; then
    "$PY" -I "$SOURCE/deploy/dependency_evidence.py" --output "$REPORT" --commit "$COMMIT" \
        --bundle "$BUNDLE" --native-log "$WORK/runtime.log" --capture-report "$WORK/capture.json" \
        "$WORK/build.json" "$WORK/runtime.json"
fi
echo "Package and development bundle checks passed."
