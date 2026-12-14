#!/usr/bin/env python3
"""Scan added diff lines for secrets without echoing sensitive content."""
from __future__ import annotations

import os
import re
import subprocess
import sys

PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9]{10,}"),
    re.compile(r"api[_-]key\s*(?:=|:)\s*(?:['\"]\s*[^'\"]+['\"]|[^\s,;}]+)", re.I),
    re.compile(r"\bBearer\s+\S+", re.I),
    re.compile(r"BEGIN PRIVATE KEY", re.I),
    re.compile(r"xox[baprs]-", re.I),
    re.compile(r'"auth"\s*:\s*\{[^}]*"api_key"\s*:', re.I),
)
SECRET_REF_OK = re.compile(r"^(env:[A-Z][A-Z0-9_]*|secretstore:[A-Za-z0-9._-]+)$")
REF_ASSIGN = re.compile(r'"(secret_ref|credentials_ref)"\s*:\s*"([^"]*)"')


def diff_added_lines() -> list[str]:
    supplied = os.environ.get("DSH_DIFF_ADDED")
    if supplied is not None:
        return supplied.splitlines()
    try:
        out = subprocess.check_output(
            ["git", "diff", "--cached", "-U0"],
            stderr=subprocess.DEVNULL,
            text=True,
            errors="replace",
        )
    except (subprocess.CalledProcessError, FileNotFoundError):
        return []
    return [
        line[1:]
        for line in out.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    ]


def _unsafe_reference(line: str) -> bool:
    for match in REF_ASSIGN.finditer(line):
        if not SECRET_REF_OK.fullmatch(match.group(2)):
            return True
    # Also catch common unquoted YAML / assignment forms.
    if re.search(r"\b(?:secret_ref|credentials_ref)\s*[:=]\s*([^\s,;}]+)", line):
        match = re.search(r"\b(?:secret_ref|credentials_ref)\s*[:=]\s*([^\s,;}]+)", line)
        if match and not SECRET_REF_OK.fullmatch(match.group(1).strip("'\"")):
            return True
    return False


def main() -> int:
    blocked = False
    for line in diff_added_lines():
        pattern_kind = None
        if _unsafe_reference(line):
            pattern_kind = "invalid secret reference"
        else:
            for pattern in PATTERNS:
                if pattern.search(line):
                    pattern_kind = "secret/token pattern"
                    break
        if pattern_kind:
            # Never include the source line, match, or pattern contents in output.
            print("HOOK_LEAK: added line blocked (%s)" % pattern_kind, file=sys.stderr)
            blocked = True
    return 3 if blocked else 0


if __name__ == "__main__":
    raise SystemExit(main())
