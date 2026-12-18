#!/usr/bin/env bash
# Build the application from the trusted checkout. Only the ZIP digest goes to stdout.
set -euo pipefail
umask 077

print_build_usage() {
    echo 'Usage: bash deploy/build-local.sh /absolute/path/to/python /new/path/application.zip' >&2
}
if [[ $# == 1 && $1 == --help ]]; then print_build_usage; exit 0; fi
if [[ $# != 2 || $1 != /* || ! -f $1 || ! -x $1 || $2 != /*.zip ]]; then print_build_usage; exit 2; fi
REF_PY="$1"
BUNDLE="$2"
if [[ $EUID == 0 ]]; then
    echo 'Build as an ordinary user.' >&2
    exit 1
fi
if [[ -e "$BUNDLE" || -L "$BUNDLE" || ! -d "$(dirname -- "$BUNDLE")" ]]; then
    echo 'Choose an unused ZIP path in an existing private directory.' >&2
    exit 1
fi

"$REF_PY" -I -B -c 'import sys
if sys.platform != "linux" or sys.version_info < (3, 12):
    raise SystemExit("Use Linux with Python 3.12 or newer.")'
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
if [[ "$(git -C "$ROOT" rev-parse --show-toplevel)" != "$ROOT" ]]; then
    echo 'Run the builder from its own trusted Git checkout.' >&2
    exit 1
fi
COMMIT="$(git -C "$ROOT" rev-parse --verify 'HEAD^{commit}')"
export PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_CONFIG_FILE=/dev/null
unset PYTHONPATH PYTHONHOME VIRTUAL_ENV UCON_SECRETS_FILE PIP_TARGET PIP_PREFIX PIP_USER PIP_REQUIRE_VIRTUALENV
# Use the commit time for wheel member timestamps on repeated local builds.
SOURCE_DATE_EPOCH="$(git -C "$ROOT" show -s --format=%ct "$COMMIT")"
export SOURCE_DATE_EPOCH

WORK="$(mktemp -d "${TMPDIR:-/tmp}/ucon-local-build.XXXXXXXX")"
WORK="$(cd -- "$WORK" && pwd -P)"
trap 'rm -rf -- "$WORK"' EXIT
SOURCE="$WORK/source"
(
    echo "Building committed source $COMMIT"
    mkdir "$SOURCE" "$WORK/wheels"
    git -C "$ROOT" archive --format=tar "$COMMIT" | tar -xf - -C "$SOURCE"
    "$REF_PY" -I -m venv "$WORK/build"
    PY="$WORK/build/bin/python"
    "$PY" -I -m pip --isolated install -r "$SOURCE/deploy/requirements-build.txt"
    "$PY" -I -m pip --isolated check
    "$PY" -I -m pip --isolated wheel --no-deps --no-build-isolation --wheel-dir "$WORK/wheels" "$SOURCE"
    shopt -s nullglob
    wheels=("$WORK/wheels/"*.whl)
    [[ ${#wheels[@]} == 1 ]]
    # The bundle builder checks the wheel against the export and refuses replacement.
    cd "$SOURCE"
    "$PY" -B -m deploy.release_bundle build --source "$SOURCE" --wheel "${wheels[0]}" \
        --commit "$COMMIT" --destination "$BUNDLE"
    "$PY" -B -m deploy.release_bundle verify --bundle "$BUNDLE" --commit "$COMMIT"
) >&2
sha256sum < "$BUNDLE" | cut -d ' ' -f 1
