#!/usr/bin/env python3
"""Chặn Code/Test sửa planning/spec.md và planning/contract.md."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

PROTECTED = {
    Path("planning/spec.md").as_posix(),
    Path("planning/contract.md").as_posix(),
    Path("planning/task.md").as_posix(),
}

BLOCKED_ROLES = {"Code", "Test"}


def changed_files() -> list[str]:
    args = ["git", "diff", "--name-only", "--cached"]
    try:
        out = subprocess.check_output(args, stderr=subprocess.DEVNULL, text=True)
        files = [line.strip().replace("\\", "/") for line in out.splitlines() if line.strip()]
        if files:
            return files
    except (subprocess.CalledProcessError, FileNotFoundError):
        pass
    extra = os.environ.get("DSH_CHANGED_FILES", "")
    return [p.strip().replace("\\", "/") for p in extra.split(os.pathsep) if p.strip()]


def main() -> int:
    role = os.environ.get("DSH_ROLE", "Code")
    files = changed_files()
    hits = [f for f in files if f in PROTECTED]
    if role in BLOCKED_ROLES and hits:
        print("HOOK_BLOCK: role %s không được sửa: %s" % (role, ", ".join(hits)), file=sys.stderr)
        print("Chỉ Plan được ghi planning/spec.md, planning/contract.md, planning/task.md.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
