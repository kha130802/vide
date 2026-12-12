#!/usr/bin/env python3
"""Chặn commit/diff chứa API key/token/secret thô."""
from __future__ import annotations

import os
import re
import subprocess
import sys

PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9]{10,}"),
    re.compile(r"api[_-]?key\s*[:=]\s*['\"][^'\"]{8,}['\"]", re.I),
    re.compile(r"Bearer\s+[A-Za-z0-9._\-]{12,}"),
    re.compile(r"BEGIN PRIVATE KEY"),
    re.compile(r"['\"]xox[baprs]-"),
]

SECRET_REF_OK = re.compile(r"^(env:[A-Z][A-Z0-9_]*|secretstore:[A-Za-z0-9._-]+)$")


def diff_added_lines() -> list[str]:
    try:
        out = subprocess.check_output(
            ["git", "diff", "--cached", "-U0"],
            stderr=subprocess.DEVNULL,
            text=True,
            errors="replace",
        )
        return [
            line[1:]
            for line in out.splitlines()
            if line.startswith("+") and not line.startswith("+++")
        ]
    except (subprocess.CalledProcessError, FileNotFoundError):
        raw = os.environ.get("DSH_DIFF_ADDED", "")
        return raw.splitlines()


def main() -> int:
    blocked = False
    for line in diff_added_lines():
        if "secret_ref" in line or "credentials_ref" in line:
            m = re.search(r'"(?:secret_ref|credentials_ref)"\s*:\s*"([^"]*)"', line)
            if m and not SECRET_REF_OK.match(m.group(1)):
                print("HOOK_LEAK: secret_ref/credentials_ref không hợp lệ:", line, file=sys.stderr)
                blocked = True
        for pat in PATTERNS:
            if pat.search(line):
                print("HOOK_LEAK: pattern secret trong diff:", pat.pattern, file=sys.stderr)
                blocked = True
                break
    return 3 if blocked else 0


if __name__ == "__main__":
    raise SystemExit(main())
