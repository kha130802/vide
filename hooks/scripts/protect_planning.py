#!/usr/bin/env python3
"""Fail closed when a non-Plan role changes workflow planning documents."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path, PurePosixPath

PROTECTED = {
    "planning/spec.md",
    "planning/contract.md",
    "planning/task.md",
}


def _normalize(path: str) -> str:
    return PurePosixPath(path.strip().replace("\\", "/")).as_posix().removeprefix("./")


def changed_files() -> list[str]:
    supplied = os.environ.get("DSH_CHANGED_FILES")
    if supplied is not None:
        # Accept newline, comma, semicolon, and platform path-list separators.
        raw = supplied.replace(",", "\n").replace(";", "\n")
        return [_normalize(item) for item in raw.splitlines() if item.strip()]
    try:
        out = subprocess.check_output(
            ["git", "diff", "--name-only", "--cached"],
            stderr=subprocess.DEVNULL,
            text=True,
        )
    except (subprocess.CalledProcessError, FileNotFoundError):
        return []
    return [_normalize(line) for line in out.splitlines() if line.strip()]


def main() -> int:
    role = os.environ.get("DSH_ROLE", "Code")
    hits = sorted(set(changed_files()) & PROTECTED)
    if role != "Plan" and hits:
        print(
            "HOOK_BLOCK: role %s không được sửa file planning được bảo vệ: %s"
            % (role, ", ".join(hits)),
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
