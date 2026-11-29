#!/usr/bin/env bash
# Prepare only; never activate or start the candidate.
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec "${PYTHON:-python3}" -I -B "$ROOT/deploy/update_prepare.py" "$@"
