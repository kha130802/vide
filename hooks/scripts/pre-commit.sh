#!/usr/bin/env bash
set -euo pipefail
export DSH_ROLE="${DSH_ROLE:-Code}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
python hooks/scripts/protect_planning.py
python hooks/scripts/leak_hunter.py
