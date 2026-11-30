#!/usr/bin/env bash
# S5.5a/b/c.1/c.2: target acceptance; optional local systemd probe only.
set -euo pipefail
umask 077
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
if [[ "$(id -u)" == 0 ]]; then
    echo "Run as the ordinary test account inside the disposable LXC." >&2
    exit 1
fi
PY=/usr/bin/python3
MODE="${1:-}"
[[ "$#" -le 1 && ( -z "$MODE" || "$MODE" == --maintenance || "$MODE" == --systemd-user || "$MODE" == --systemd-system-prepare ) && -x "$PY" ]]
"$PY" -I -B - <<'PYTHON'
import platform
import sys
os_info = platform.freedesktop_os_release()
if os_info.get('ID') != 'debian' or os_info.get('VERSION_ID') != '13':
    raise SystemExit('Expected Debian 13')
if sys.version_info[:2] != (3,13):
    raise SystemExit('Expected Debian Python 3.13')
if platform.machine() != 'x86_64':
    raise SystemExit('Expected x86_64 for this target acceptance')
print(os_info['PRETTY_NAME'])
print('Python',sys.version.split()[0],platform.machine())
PYTHON
[[ "$(systemd-detect-virt --container)" == lxc ]]
[[ "$(cat /proc/1/comm)" == systemd ]]
echo "=== Target metadata ==="
git -C "$ROOT" rev-parse HEAD
uname -sr
systemctl --version
dpkg-query -W python3 python3-venv
if [[ "$MODE" == --systemd-system-prepare ]]; then
    bash "$ROOT/deploy/check-install.sh" "$PY" --systemd-system-prepare
    exit 0
fi
if [[ "$MODE" == --systemd-user ]]; then
    echo "=== S5.5c.1 user manager preflight ==="
    [[ "${XDG_RUNTIME_DIR:-}" == "/run/user/$(id -u)" ]]
    systemctl --user show-environment >/dev/null
    bash "$ROOT/deploy/check-install.sh" "$PY" --systemd-user
    exit 0
fi
if [[ "$MODE" == --maintenance ]]; then
    echo "=== S5.5b actual update, rollback and rotation ==="
    bash "$ROOT/deploy/check-update.sh" "$PY" --rollback-rotation
    echo "=== S5.5b actual uninstall and full purge ==="
    bash "$ROOT/deploy/check-update.sh" "$PY" --uninstall
    echo "S5.5b Debian 13 Python 3.13 LXC maintenance checks passed; no service started."
    exit 0
fi
echo "=== S5.5a cache-free package verification ==="
bash "$ROOT/deploy/check-package.sh" "$PY"
echo "=== S5.5a disposable actual installation ==="
bash "$ROOT/deploy/check-install.sh" "$PY"
echo "S5.5a Debian 13 Python 3.13 LXC package and installation checks passed; no service started."
