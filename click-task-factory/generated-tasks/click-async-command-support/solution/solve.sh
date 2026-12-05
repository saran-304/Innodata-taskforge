#!/bin/bash
set -euo pipefail

python - <<'PY'
from pathlib import Path

path = Path("/app/src/click/core.py")
source = path.read_text(encoding="utf-8")

future = "from __future__ import annotations\n"
if "import asyncio\n" not in source:
    if future not in source:
        raise SystemExit("Could not locate future import")
    source = source.replace(
        future,
        future + "\nimport asyncio\nimport inspect\n",
        1,
    )

old = """        with augment_usage_errors(self), ctx:
            return callback(*args, **kwargs)
"""

new = """        with augment_usage_errors(self), ctx:
            result = callback(*args, **kwargs)

            if inspect.isawaitable(result):
                return asyncio.run(result)

            return result
"""

if source.count(old) != 1:
    raise SystemExit("Expected callback invocation block was not found exactly once")

path.write_text(source.replace(old, new, 1), encoding="utf-8")
print("Async callback support implemented.")
PY
