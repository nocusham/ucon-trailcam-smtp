#!/usr/bin/env bash
# S5.2: actual disposable install/update; no camera, cloud or SMTP calls.
set -euo pipefail
umask 077
if [[ "$(id -u)" == 0 ]]; then
    echo "Run as an ordinary user." >&2
    exit 1
fi
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
REF_PY="${1:?Usage: bash deploy/check-update.sh /absolute/path/to/reference/python [mode [old-sha new-sha]]}"
MODE="${2:-}"
[[ ( "$#" -le 2 || "$#" == 4 ) && ( -z "$MODE" || "$MODE" == --rollback-rotation || "$MODE" == --uninstall || "$MODE" == --recover ) ]]
[[ "$REF_PY" == /* && -x "$REF_PY" ]]
OLD="${3:-$(git -C "$ROOT" log -1 --format=%H --diff-filter=A -- src/ucon_trailcam_smtp/queue_schema.py)}"
INCOMPATIBLE="4058f55f76095ca1211e34807fde7d7a2a63d777"
NEW="${4:-$(git -C "$ROOT" rev-parse HEAD)}"
[[ "$OLD" =~ ^[0-9a-f]{40}$ && "$NEW" =~ ^[0-9a-f]{40}$ && "$OLD" != "$NEW" ]]
WORK="$(mktemp -d "${TMPDIR:-/tmp}/ucon-update-check.XXXXXXXX")"
WORK="$(cd -- "$WORK" && pwd -P)"
finish() {
    result=$?
    if [[ "$result" == 0 ]]; then
        rm -rf -- "$WORK"
    else
        echo "Update check failed; disposable workspace retained: $WORK" >&2
    fi
}
trap finish EXIT
export PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_CONFIG_FILE=/dev/null
unset PYTHONPATH PYTHONHOME VIRTUAL_ENV UCON_SECRETS_FILE PIP_TARGET PIP_PREFIX PIP_USER PIP_REQUIRE_VIRTUALENV
MAINT="$WORK/maintenance"
mkdir "$MAINT" "$WORK/empty"
git -C "$ROOT" archive HEAD | tar -xf - -C "$MAINT"
"$REF_PY" -I -m venv "$WORK/build"
BUILD_PY="$WORK/build/bin/python"
"$BUILD_PY" -I -m pip --isolated install -r "$MAINT/deploy/requirements-build.txt"

build_bundle() {
    local commit="$1" name="$2"
    local source="$WORK/$name-source" wheels="$WORK/$name-wheels"
    local wheel="$wheels/ucon_trailcam_smtp-0.0.0.dev0-py3-none-any.whl"
    mkdir "$source" "$wheels"
    git -C "$ROOT" archive "$commit" | tar -xf - -C "$source"
    "$BUILD_PY" -I -m pip --isolated wheel --no-deps --no-build-isolation --wheel-dir "$wheels" "$source"
    "$BUILD_PY" -I "$source/deploy/check_wheel.py" "$wheel" "$source/src"
    (
        cd "$source"
        "$BUILD_PY" -B -m deploy.release_bundle build --source "$source" --wheel "$wheel" --commit "$commit" --destination "$WORK/$name.zip"
        "$BUILD_PY" -B -m deploy.release_bundle verify --bundle "$WORK/$name.zip" --commit "$commit"
    )
}
echo "=== S5.2 build both committed bundles ==="
build_bundle "$OLD" old
build_bundle "$NEW" new
OLD_SHA="$(sha256sum "$WORK/old.zip" | cut -d ' ' -f 1)"
NEW_SHA="$(sha256sum "$WORK/new.zip" | cut -d ' ' -f 1)"
[[ "$OLD_SHA" != "$NEW_SHA" ]]
TARGET="$WORK/install with spaces"
GROUP="$TARGET/backups/update-S5-2"
echo "=== Install previous program ==="
PYTHON="$REF_PY" bash "$WORK/old-source/install.sh" --directory "$TARGET" --bundle "$WORK/old.zip" --commit "$OLD" --sha256 "$OLD_SHA"
PY="$TARGET/.venv/bin/python"

echo "=== Seed exclusively synthetic state ==="
(
    cd "$WORK/empty"
    "$PY" -I -B "$MAINT/deploy/check_update_fixture.py" seed "$TARGET"
)
sha256sum "$TARGET/config/config.toml" "$TARGET/config/.env" "$TARGET/data/events.sqlite3" "$TARGET/media/first.jpg" "$TARGET/install-info.json" "$TARGET/artifacts/current.zip" > "$WORK/before-prepare.sha256"
# Exercise the last reviewed SDK-free single-route program separately. Check
# its schema reader in isolation so a TOML rejection cannot hide a false pass.
echo "=== Reject the incompatible single-route program before activation ==="
build_bundle "$INCOMPATIBLE" incompatible
(
    cd "$WORK/incompatible-source"
    "$PY" -B - "$TARGET/data/events.sqlite3" <<'PY_CHECK'
from contextlib import closing
from pathlib import Path
import sys
from deploy.state_backup import BackupError, read_db
from deploy.schema_compatibility import check_schema
with closing(read_db(Path(sys.argv[1]))) as db:
    try:
        check_schema(db)
    except BackupError:
        pass
    else:
        raise SystemExit('Single-route schema check unexpectedly passed')
PY_CHECK
)
rejected="$TARGET/backups/update-incompatible"
if PYTHON="$REF_PY" bash "$MAINT/update.sh" --directory "$TARGET" --bundle "$WORK/incompatible.zip" \
        --commit "$INCOMPATIBLE" --sha256 "$(sha256sum "$WORK/incompatible.zip" | cut -d ' ' -f 1)" \
        --destination "$rejected" > "$WORK/incompatible.log" 2>&1; then
    echo "Unexpected acceptance of a single-route program." >&2
    exit 1
fi
grep -q 'Unexpected SQLite schema version' "$WORK/incompatible.log"
[[ ! -e "$rejected/prepared.json" && ! -e "$TARGET/.maintenance-in-progress" ]]
sha256sum -c "$WORK/before-prepare.sha256"
mv -- "$rejected" "$WORK/rejected-incompatible"
echo "=== Prepare actual candidate ==="
PYTHON="$REF_PY" bash "$MAINT/update.sh" --directory "$TARGET" --bundle "$WORK/new.zip" --commit "$NEW" --sha256 "$NEW_SHA" --destination "$GROUP"
sha256sum -c "$WORK/before-prepare.sha256"
[[ -f "$GROUP/prepared.json" && ! -e "$GROUP/applied.json" ]]
echo "=== Simulate one later SMTP acceptance (SQLite only) ==="
(
    cd "$WORK/empty"
    "$PY" -I -B "$MAINT/deploy/check_update_fixture.py" later "$TARGET"
)
sha256sum "$TARGET/config/config.toml" "$TARGET/config/.env" "$TARGET/data/events.sqlite3" "$TARGET/data/events.sqlite3.lock" "$TARGET/media/first.jpg" "$TARGET/media/second.jpg" > "$WORK/before-apply.sha256"
if [[ "$MODE" == --recover ]]; then
    echo "=== Interrupt an actual program exchange after rebuilding its venv ==="
    status=0
    "$REF_PY" -I -B - "$MAINT" "$TARGET" "$GROUP" <<'PY' || status=$?
import os
from pathlib import Path
import signal
import sys

sys.path.insert(0, sys.argv[1])
from deploy.install import build_runtime
from deploy.update_apply import apply

def interrupt(root, work, *, runner):
    build_runtime(root, work, runner=runner)
    os.kill(os.getpid(), signal.SIGKILL)

apply(Path(sys.argv[2]), Path(sys.argv[3]), builder=interrupt)
PY
    [[ "$status" == 137 && -f "$TARGET/.maintenance-in-progress" && ! -e "$TARGET/install-info.json" ]]
    "$PY" -I -B - "$TARGET" <<'PY'
from pathlib import Path
import sys
from ucon_trailcam_smtp.maintenance_guard import MaintenanceBlocked, require_startable
root = Path(sys.argv[1])
try:
    require_startable(root/'config/config.toml', root/'data/events.sqlite3')
except MaintenanceBlocked:
    print('Interrupted installation blocked before opening the worker queue.')
else:
    raise SystemExit('Missing startup interlock')
PY
    PYTHON="$REF_PY" bash "$MAINT/update.sh" --recover --directory "$TARGET" --prepared "$GROUP"
    [[ ! -e "$TARGET/.maintenance-in-progress" && -f "$GROUP/failed.json" ]]
    sha256sum -c "$WORK/before-apply.sha256"
    cmp "$WORK/old.zip" "$TARGET/artifacts/current.zip"
    "$PY" -I -m pip --isolated check
    echo "Interrupted exchange and verified recovery passed. Latest SMTP and media evidence retained."
    exit 0
fi
echo "=== Apply actual candidate at original path ==="
PYTHON="$REF_PY" bash "$MAINT/update.sh" --apply --directory "$TARGET" --prepared "$GROUP"
sha256sum -c "$WORK/before-apply.sha256"
(
    cd "$WORK/empty"
    "$PY" -I -m pip --isolated check
    "$TARGET/.venv/bin/ucon-trailcam-smtp" --help > "$WORK/help.txt"
    grep -q -- '--queue-db' "$WORK/help.txt"
    "$PY" -I -B "$MAINT/deploy/check_update_fixture.py" verify "$TARGET" "$GROUP" "$OLD" "$NEW" "$OLD_SHA" "$NEW_SHA"
)
echo "S5.2 actual update checks passed; latest receipts and original paths preserved; no service started."

if [[ "$MODE" == --uninstall ]]; then
    echo "=== S5.4 prepare retained state and external backup ==="
    printf '%s\n' 'Synthetic local service log' > "$TARGET/logs/service.log"
    (
        cd "$MAINT"
        "$REF_PY" -B -m deploy.state_backup create-installation --directory "$TARGET" --destination "$TARGET/backups/manual-S5-4"
        "$REF_PY" -B -m deploy.state_backup create-installation --directory "$TARGET" --destination "$WORK/external-backup"
    )
    # External files are outside the removal boundary; links must not be followed.
    mkdir -m 700 "$WORK/external"
    printf '%s\n' 'External sentinel' > "$WORK/external/keep.txt"
    ln -s "$WORK/external" "$TARGET/media/external-link"
    cp "$TARGET/install-info.json" "$WORK/original-marker.json"
    snapshot() {
        "$REF_PY" -I -B - "$MAINT" "$TARGET" "$1" <<'PY'
import json
from pathlib import Path
import sys
sys.path.insert(0,sys.argv[1])
from deploy.backup_rotation import tree_digest
root = Path(sys.argv[2])
if sys.argv[3] == 'all':
    print(tree_digest(root))
elif sys.argv[3] == 'preserved':
    print(json.dumps({name:tree_digest(root/name) for name in
                      ('config','data','media','logs','backups','artifacts')},sort_keys=True))
elif sys.argv[3] == 'external':
    print(tree_digest(root.parent/'external-backup'))
else:
    raise ValueError('Unexpected snapshot mode')
PY
    }
    snapshot external > "$WORK/external.digest"
    sha256sum "$WORK/external/keep.txt" > "$WORK/external.sha256"
    snapshot all > "$WORK/preview-before.digest"
    snapshot preserved > "$WORK/preserved-before.digest"

    echo "=== S5.4 preview and rejected unconfirmed purge ==="
    PYTHON="$REF_PY" bash "$MAINT/uninstall.sh" --directory "$TARGET"
    PYTHON="$REF_PY" bash "$MAINT/uninstall.sh" --directory "$TARGET" --purge
    if PYTHON="$REF_PY" bash "$MAINT/uninstall.sh" --directory "$TARGET" --purge --execute; then
        echo "Unexpected unconfirmed purge." >&2
        exit 1
    fi
    if PYTHON="$REF_PY" bash "$MAINT/uninstall.sh" --directory "$TARGET" --purge --execute --confirm-directory "$WORK"; then
        echo "Unexpected purge with wrong confirmation." >&2
        exit 1
    fi
    snapshot all > "$WORK/preview-after.digest"
    cmp "$WORK/preview-before.digest" "$WORK/preview-after.digest"

    echo "=== S5.4 actual keep-data uninstall ==="
    PYTHON="$REF_PY" bash "$MAINT/uninstall.sh" --directory "$TARGET" --execute
    [[ ! -e "$TARGET/.venv" && ! -L "$TARGET/.venv" ]]
    [[ ! -e "$TARGET/install-info.json" && ! -e "$TARGET/.uninstall-venv" ]]
    [[ -f "$TARGET/uninstalled.json" && -f "$TARGET/uninstalling.json" ]]
    cmp "$WORK/original-marker.json" "$TARGET/uninstalled-install-info.json"
    snapshot preserved > "$WORK/preserved-after.digest"
    cmp "$WORK/preserved-before.digest" "$WORK/preserved-after.digest"
    (
        cd "$MAINT"
        "$REF_PY" -B -m deploy.state_backup verify --backup "$TARGET/backups/manual-S5-4"
    )
    echo "Keep-data uninstall verified: config, credentials, queue, media, logs, artifacts and backups unchanged."

    echo "=== S5.4 actual purge after keep-data uninstall ==="
    PYTHON="$REF_PY" bash "$MAINT/uninstall.sh" --directory "$TARGET" --purge
    PYTHON="$REF_PY" bash "$MAINT/uninstall.sh" --directory "$TARGET" --purge --execute --confirm-directory "$TARGET"
    [[ ! -e "$TARGET" && ! -L "$TARGET" ]]
    [[ ! -e "$WORK/.install with spaces.uninstall-purge" && ! -L "$WORK/.install with spaces.uninstall-purge" ]]
    snapshot external > "$WORK/external-after.digest"
    cmp "$WORK/external.digest" "$WORK/external-after.digest"
    sha256sum -c "$WORK/external.sha256"

    echo "=== S5.4 fresh reinstall and direct purge ==="
    PYTHON="$REF_PY" bash "$WORK/new-source/install.sh" --directory "$TARGET" --bundle "$WORK/new.zip" --commit "$NEW" --sha256 "$NEW_SHA"
    (
        cd "$WORK/empty"
        "$PY" -I -B "$MAINT/deploy/check_update_fixture.py" seed "$TARGET"
    )
    ln -s "$WORK/external" "$TARGET/media/external-link"
    PYTHON="$REF_PY" bash "$MAINT/uninstall.sh" --directory "$TARGET" --purge
    PYTHON="$REF_PY" bash "$MAINT/uninstall.sh" --directory "$TARGET" --purge --execute --confirm-directory "$TARGET"
    [[ ! -e "$TARGET" && ! -L "$TARGET" ]]
    [[ ! -e "$WORK/.install with spaces.uninstall-purge" && ! -L "$WORK/.install with spaces.uninstall-purge" ]]
    snapshot external > "$WORK/external-after.digest"
    cmp "$WORK/external.digest" "$WORK/external-after.digest"
    sha256sum -c "$WORK/external.sha256"
    (
        cd "$MAINT"
        "$REF_PY" -B -m deploy.state_backup verify --backup "$WORK/external-backup"
    )
    echo "Both purge paths verified; external backup and symlink target unchanged."
    echo "S5.4 actual uninstall and full purge checks passed; no service started."
    exit 0
fi

if [[ "$MODE" != --rollback-rotation ]]; then
    exit 0
fi

echo "=== S5.3 protect manual and incomplete groups ==="
(
    cd "$MAINT"
    "$REF_PY" -B -m deploy.state_backup create-installation --directory "$TARGET" --destination "$TARGET/backups/manual-S5-3"
)
mkdir -m 700 "$TARGET/backups/update-incomplete"
printf '%s\n' 'Synthetic incomplete group; must not rotate.' > "$TARGET/backups/update-incomplete/keep.txt"
sha256sum "$TARGET/backups/manual-S5-3/manifest.json" "$TARGET/backups/update-incomplete/keep.txt" > "$WORK/protected.sha256"

previous="$GROUP"
active_commit="$NEW"
active_sha="$NEW_SHA"
expected_commit="$OLD"
expected_sha="$OLD_SHA"
for step in 1 2 3; do
    echo "=== S5.3 program exchange $step ==="
    # Add one synthetic acceptance while the current installation is inert.
    (
        cd "$WORK/empty"
        "$PY" -I -B "$MAINT/deploy/check_update_fixture.py" append-next "$TARGET" "$step"
    )
    sha256sum "$TARGET/config/config.toml" "$TARGET/config/.env" "$TARGET/data/events.sqlite3" "$TARGET/data/events.sqlite3.lock" "$TARGET/media/"*.jpg > "$WORK/before-rollback.sha256"
    destination="$TARGET/backups/update-S5-3-$step"
    if [[ "$step" == 2 ]]; then
        # Reapply the same reviewed candidate by the ordinary update path.
        PYTHON="$REF_PY" bash "$MAINT/update.sh" --directory "$TARGET" --bundle "$WORK/new.zip" \
            --commit "$NEW" --sha256 "$NEW_SHA" --destination "$destination" --without-media
        PYTHON="$REF_PY" bash "$MAINT/update.sh" --apply --directory "$TARGET" --prepared "$destination"
    else
        PYTHON="$REF_PY" bash "$MAINT/update.sh" --rollback --directory "$TARGET" \
            --source "$previous" --destination "$destination"
    fi
    sha256sum -c "$WORK/before-rollback.sha256"
    sha256sum -c "$WORK/protected.sha256"
    (
        cd "$WORK/empty"
        "$PY" -I -m pip --isolated check
        "$TARGET/.venv/bin/ucon-trailcam-smtp" --help > "$WORK/rollback-help.txt"
        grep -q -- '--queue-db' "$WORK/rollback-help.txt"
        "$PY" -I -B "$MAINT/deploy/check_update_fixture.py" verify-rollback "$TARGET" "$destination" "$active_commit" "$expected_commit" "$active_sha" "$expected_sha" "$step"
    )
    previous="$destination"
    swap="$active_commit"; active_commit="$expected_commit"; expected_commit="$swap"
    swap="$active_sha"; active_sha="$expected_sha"; expected_sha="$swap"
done

echo "=== S5.3 final rotation and protected backups ==="
[[ ! -e "$GROUP" && ! -L "$GROUP" ]]
for step in 1 2 3; do
    [[ -f "$TARGET/backups/update-S5-3-$step/rotation.json" ]]
done
sha256sum -c "$WORK/protected.sha256"
(
    cd "$WORK/empty"
    "$PY" -I -B "$MAINT/deploy/check_update_fixture.py" verify-rotation "$TARGET"
)
echo "S5.3 actual rollback and backup rotation checks passed; five acceptances and one uncertain receipt preserved; three sealed groups retained; no service started."
