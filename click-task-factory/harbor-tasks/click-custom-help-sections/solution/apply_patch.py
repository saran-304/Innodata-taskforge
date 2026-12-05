#!/usr/bin/env python3
"""Apply a git-style unified diff with the Python standard library only.

Used inside task containers (which ship without git) by ``solution/solve.sh``.
Context lines must match exactly; a hunk may be found at an offset from its
recorded position. Any mismatch aborts before a single file is written.

Usage: apply_patch.py PATCH_FILE TARGET_DIR [--check]
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


class PatchError(Exception):
    pass


def parse(text: str) -> list[dict]:
    files: list[dict] = []
    lines = text.splitlines(keepends=True)
    i = 0
    current: dict | None = None
    while i < len(lines):
        line = lines[i]
        if line.startswith("diff --git "):
            current = {"old": None, "new": None, "hunks": []}
            files.append(current)
        elif line.startswith("--- ") and current is not None and current["old"] is None:
            current["old"] = _path(line[4:])
        elif line.startswith("+++ ") and current is not None and current["new"] is None:
            current["new"] = _path(line[4:])
        elif line.startswith("@@") and current is not None:
            m = HUNK.match(line)
            if not m:
                raise PatchError(f"bad hunk header: {line!r}")
            old_len = int(m.group(2) or "1")
            new_len = int(m.group(4) or "1")
            hunk = {"start": int(m.group(1)), "old": [], "new": []}
            i += 1
            seen_old = seen_new = 0
            while i < len(lines) and (seen_old < old_len or seen_new < new_len):
                body = lines[i]
                tag, content = body[:1], body[1:]
                if body.startswith("\\"):
                    i += 1
                    continue
                if tag == " ":
                    hunk["old"].append(content)
                    hunk["new"].append(content)
                    seen_old += 1
                    seen_new += 1
                elif tag == "-":
                    hunk["old"].append(content)
                    seen_old += 1
                elif tag == "+":
                    hunk["new"].append(content)
                    seen_new += 1
                elif body in ("\n", "\r\n"):
                    hunk["old"].append(body)
                    hunk["new"].append(body)
                    seen_old += 1
                    seen_new += 1
                else:
                    raise PatchError(f"unexpected line in hunk: {body!r}")
                i += 1
                if i < len(lines) and lines[i].startswith("\\"):
                    _strip_newline(hunk, tag)
                    i += 1
            current["hunks"].append(hunk)
            continue
        i += 1
    if not files:
        raise PatchError("no file sections found in patch")
    return files


def _strip_newline(hunk: dict, tag: str) -> None:
    targets = {" ": ("old", "new"), "-": ("old",), "+": ("new",)}.get(tag, ())
    for key in targets:
        if hunk[key] and hunk[key][-1].endswith("\n"):
            hunk[key][-1] = hunk[key][-1][:-1]


def _path(raw: str) -> str | None:
    raw = raw.strip().split("\t")[0]
    if raw == "/dev/null":
        return None
    if raw[:2] in ("a/", "b/"):
        raw = raw[2:]
    return raw


def apply_file(original: list[str], hunks: list[dict]) -> list[str]:
    result = list(original)
    delta = 0
    for hunk in hunks:
        expected = hunk["start"] - 1 + delta if hunk["old"] else hunk["start"] + delta
        if not hunk["old"]:
            pos = max(0, min(expected, len(result)))
        else:
            pos = _find(result, hunk["old"], max(expected, 0))
        result[pos : pos + len(hunk["old"])] = hunk["new"]
        delta += len(hunk["new"]) - len(hunk["old"])
    return result


def _find(lines: list[str], block: list[str], expected: int) -> int:
    n = len(block)
    for offset in range(0, len(lines) + 1):
        for pos in (expected - offset, expected + offset):
            if 0 <= pos <= len(lines) - n and lines[pos : pos + n] == block:
                return pos
    raise PatchError("hunk context does not match the target file")


def apply(patch_text: str, root: Path, check: bool = False) -> list[str]:
    plan: list[tuple[Path, list[str] | None]] = []
    for entry in parse(patch_text):
        old, new = entry["old"], entry["new"]
        rel = new or old
        if rel is None or rel.startswith("/") or ".." in Path(rel).parts:
            raise PatchError(f"unsafe path in patch: {rel!r}")
        target = root / rel
        if old is None:
            if target.exists():
                raise PatchError(f"{rel}: file already exists")
            original: list[str] = []
        else:
            if not (root / old).is_file():
                raise PatchError(f"{old}: file not found")
            original = (root / old).read_text(encoding="utf-8").splitlines(keepends=True)
        try:
            updated = apply_file(original, entry["hunks"])
        except PatchError as exc:
            raise PatchError(f"{rel}: {exc}") from None
        plan.append((target, None if new is None else updated))
    if not check:
        for target, content in plan:
            if content is None:
                target.unlink()
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("".join(content), encoding="utf-8")
    return [str(t.relative_to(root)) for t, _ in plan]


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    patch, root = Path(argv[0]), Path(argv[1])
    check = "--check" in argv[2:]
    try:
        changed = apply(patch.read_text(encoding="utf-8"), root, check=check)
    except PatchError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    verb = "would patch" if check else "patched"
    for path in changed:
        print(f"{verb} {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
