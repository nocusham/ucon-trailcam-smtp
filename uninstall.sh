#!/usr/bin/env bash
# Preview by default; explicit confirmed purge removes the target. No systemd actions.
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec "${PYTHON:-python3}" -I -B "$ROOT/deploy/uninstall.py" "$@"
