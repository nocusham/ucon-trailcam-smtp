#!/usr/bin/env bash
# Prepare by default; explicit --apply uses a prepared group. Never start a service.
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
if [[ "${1:-}" == --rollback ]]; then
    shift
    exec "${PYTHON:-python3}" -I -B "$ROOT/deploy/rollback.py" "$@"
fi
if [[ "${1:-}" == --apply ]]; then
    shift
    exec "${PYTHON:-python3}" -I -B "$ROOT/deploy/update_apply.py" "$@"
fi
if [[ "${1:-}" == --recover ]]; then
    shift
    exec "${PYTHON:-python3}" -I -B "$ROOT/deploy/recover.py" "$@"
fi
exec "${PYTHON:-python3}" -I -B "$ROOT/deploy/update_prepare.py" "$@"
