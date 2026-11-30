#!/usr/bin/env bash
# Only invoked by check-install.sh in a fresh disposable workspace.
set -euo pipefail
umask 077
WORK="${1:?Expected disposable workspace}"
TARGET="${2:?Expected disposable installation}"
[[ "$#" == 2 && "$(id -u)" != 0 ]]
[[ "$WORK" == "$(realpath -e -- "$WORK")" && "$(basename "$WORK")" == ucon-install-check.* ]]
[[ "$TARGET" == "$WORK/install with spaces" && -f "$TARGET/install-info.json" ]]
[[ "${XDG_RUNTIME_DIR:-}" == "/run/user/$(id -u)" ]]
systemctl --user show-environment >/dev/null
PY="$TARGET/.venv/bin/python"
UNIT="ucon-s55c-$(basename "$WORK" | sed 's/[^A-Za-z0-9-]/-/g').service"
UNITDIR="$XDG_RUNTIME_DIR/systemd/user"
UNITFILE="$UNITDIR/$UNIT"
[[ ! -e "$UNITFILE" && ! -L "$UNITFILE" ]]
[[ "$(systemctl --user show "$UNIT" -p LoadState --value)" == not-found ]]
mkdir -p -- "$UNITDIR"
[[ "$(stat -c %u "$UNITDIR")" == "$(id -u)" && "$(realpath -e "$UNITDIR")" == "$UNITDIR" ]]

# Verify original generated user/system definitions without installing them.
echo "=== S5.5c.1 verify generated definitions ==="
systemd-analyze --user verify --man=no "$WORK/user.service"
systemd-analyze verify --man=no "$WORK/system.service"

# Replace exactly the generated ExecStart; keep actual RestartSec, start limit,
# SIGINT, UMask, NoNewPrivileges, working directory and journal directives.
"$PY" -I -B - "$WORK" "$TARGET" "$UNIT" <<'PYTHON'
from pathlib import Path
import sys
work, root = map(Path,sys.argv[1:3])
unit = sys.argv[3]
original = (work/'user.service').read_text()
lines = original.splitlines()
assert sum(line.startswith('ExecStart=') for line in lines) == 1
probe = work/'source/deploy/systemd_probe.py'
def quote(path):
    value = str(path)
    assert all(c.isprintable() and c not in '%$"\\' for c in value)
    return '"' + value + '"'
replacement = 'ExecStart=' + ' '.join((quote(root/'.venv/bin/python'),
    '-I','-B','-u',quote(probe),quote(work),quote(root)))
text = '\n'.join(replacement if line.startswith('ExecStart=') else line for line in lines)+'\n'
assert 'ucon_trailcam_smtp.trailcam_service' not in text
(work/unit).write_text(text)
PYTHON
systemd-analyze --user verify --man=no "$WORK/$UNIT"

created=0
cleanup() {
    local result=$?
    trap - EXIT
    set +e
    if [[ "$created" == 1 ]]; then
        journalctl --user -b -u "$UNIT" --no-pager -o cat > "$WORK/user-journal.txt" 2>&1
        if systemctl --user stop "$UNIT"; then
            systemctl --user reset-failed "$UNIT" >/dev/null 2>&1
            rm -- "$UNITFILE" || result=1
            systemctl --user daemon-reload || result=1
        else
            echo "Cleanup failed; stop $UNIT in the user manager before removing $WORK." >&2
            result=1
        fi
    fi
    if [[ "$result" != 0 ]]; then
        echo "User systemd check failed: $UNIT; inspect $WORK" >&2
    fi
    exit "$result"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
# noclobber refuses replacement; cleanup owns only this exact runtime unit.
(set -o noclobber; cat "$WORK/$UNIT" > "$UNITFILE")
created=1
systemctl --user daemon-reload
[[ "$(systemctl --user show "$UNIT" -p FragmentPath --value)" == "$UNITFILE" ]]
echo "S5.5c.1 test unit: $UNIT"

wait_ready() {
    local previous="${1:-0}" limit="${2:-20}" pid
    local deadline=$((SECONDS+limit))
    while (( SECONDS < deadline )); do
        pid="$(systemctl --user show "$UNIT" -p MainPID --value)"
        if [[ "$pid" =~ ^[1-9][0-9]*$ && "$pid" != "$previous" && -f "$WORK/probe-ready" ]]; then
            if [[ "$(cat "$WORK/probe-ready")" == "$pid" ]] && systemctl --user is-active --quiet "$UNIT"; then
                READY_PID="$pid"
                return 0
            fi
        fi
        sleep 0.5
    done
    systemctl --user status "$UNIT" --no-pager >&2 || true
    echo "Probe did not become ready." >&2
    return 1
}

echo "=== S5.5c.1 start and explicit restart ==="
systemctl --user start "$UNIT"
wait_ready
first="$READY_PID"
systemctl --user restart "$UNIT"
wait_ready "$first"
second="$READY_PID"
grep -Fx "stopped $first" "$WORK/probe-stops"

echo "=== S5.5c.1 failure and actual automatic restart (RestartSec=60s) ==="
: > "$WORK/probe-fail"
wait_ready "$second" 100
third="$READY_PID"
[[ "$third" != "$first" ]]
[[ "$(systemctl --user show "$UNIT" -p NRestarts --value)" -ge 1 ]]
grep -Fx "failed $second" "$WORK/probe-failures"

echo "=== S5.5c.1 graceful stop ==="
systemctl --user stop "$UNIT"
[[ "$(systemctl --user show "$UNIT" -p ActiveState --value)" == inactive ]]
[[ "$(systemctl --user show "$UNIT" -p MainPID --value)" == 0 ]]
grep -Fx "stopped $third" "$WORK/probe-stops"
[[ "$(systemctl --user show "$UNIT" -p Result --value)" == success ]]

# Journald may not expose a private user journal on volatile-only systems.
# Never silently count this as a pass: provide a separate admin evidence path.
if journalctl --user -b -u "$UNIT" --no-pager -o cat > "$WORK/user-journal.txt" 2>&1 &&
   grep -Fxq "S55C READY $first" "$WORK/user-journal.txt" &&
   grep -Fxq "S55C FAIL $second" "$WORK/user-journal.txt" &&
   grep -Fxq "S55C READY $third" "$WORK/user-journal.txt" &&
   grep -Fxq "S55C STOP $third" "$WORK/user-journal.txt"; then
    echo "S5.5c.1 user journal evidence verified."
else
    echo "S5.5c.1 user journal evidence pending; inspect as root inside the test LXC:"
    echo "journalctl -b _SYSTEMD_USER_UNIT=$UNIT _UID=$(id -u) --no-pager -o cat"
    echo "Expected: S55C READY $first; S55C FAIL $second; S55C READY $third; S55C STOP $third"
fi
echo "Local probe start, restart, failure recovery and graceful SIGINT stop verified."
# EXIT trap stops and removes only our runtime unit before parent cleans work.
