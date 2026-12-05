#!/bin/bash
# Oracle: apply the reference implementation to the baseline checkout in /app.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
python "$HERE/apply_patch.py" "$HERE/solution.patch" /app --check
python "$HERE/apply_patch.py" "$HERE/solution.patch" /app
echo "Reference solution applied."
