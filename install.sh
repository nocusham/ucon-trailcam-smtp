#!/usr/bin/env bash
# Run from a trusted source checkout. Never run with sudo.
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec "${PYTHON:-python3}" -I -B "$ROOT/deploy/install.py" "$@"
