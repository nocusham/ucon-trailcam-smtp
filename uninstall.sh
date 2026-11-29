#!/usr/bin/env bash
# Preview by default. No data purge or service manager actions.
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec "${PYTHON:-python3}" -I -B "$ROOT/deploy/uninstall.py" "$@"
