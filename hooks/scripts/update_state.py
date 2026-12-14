#!/usr/bin/env python3
"""Update one task status only for transitions authorized by state.md section 2."""
from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from pathlib import Path

ALLOWED = {
    ("todo", "in_progress", "Code"),
    ("in_progress", "code_done", "Code"),
    ("code_done", "testing", "Test"),
    ("testing", "test_passed", "Test"),
    ("testing", "test_failed", "Test"),
    ("test_failed", "in_progress", "Code"),
    ("test_passed", "in_review", "Review"),
    ("in_review", "changes_requested", "Review"),
    ("changes_requested", "in_progress", "Code"),
    ("in_review", "approved", "Review"),
    ("approved", "done", "Plan"),
    ("test_failed", "blocked", "Test"),
    ("test_failed", "blocked", "Plan"),
    ("changes_requested", "blocked", "Plan"),
    ("changes_requested", "blocked", "Test"),
}
TASK_RE = re.compile(
    r"^\|\s*(TASK-\d+)\s*\|\s*([^|]*)\|\s*([a-z_]+)\s*\|\s*([^|]*)\|\s*([^|]*)\|"
)
LOG_HEADER = "| Thời điểm (ISO) | Task | Từ | Đến | Role | Ghi chú |"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task", required=True)
    parser.add_argument("--from", dest="from_status", required=True)
    parser.add_argument("--to", dest="to_status", required=True)
    parser.add_argument("--role", required=True)
    parser.add_argument("--note", default="")
    parser.add_argument("--state-file", type=Path, default=Path("planning/state.md"))
    args = parser.parse_args()

    if (args.from_status, args.to_status, args.role) not in ALLOWED:
        print("HOOK_STATE: transition/role không được phép", file=sys.stderr)
        return 4
    try:
        text = args.state_file.read_text(encoding="utf-8")
    except OSError:
        print("HOOK_STATE: không đọc được state file", file=sys.stderr)
        return 4

    lines = text.splitlines()
    found = False
    for index, line in enumerate(lines):
        match = TASK_RE.match(line)
        if match and match.group(1) == args.task:
            if found or match.group(3).strip() != args.from_status:
                print("HOOK_STATE: task không ở trạng thái from được yêu cầu", file=sys.stderr)
                return 4
            found = True
            note = (args.note.strip() or match.group(5).strip()).replace("|", "/").replace("\r", " ").replace("\n", " ")
            lines[index] = "| %s | %s | %s | %s | %s |" % (
                args.task, match.group(2).strip(), args.to_status, args.role, note
            )
    if not found:
        print("HOOK_STATE: không thấy task", file=sys.stderr)
        return 4

    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    log = "| %s | %s | %s | %s | %s | %s |" % (
        now, args.task, args.from_status, args.to_status, args.role,
        args.note.replace("|", "/").replace("\r", " ").replace("\n", " "),
    )
    try:
        # Keep the state update atomic and never write outside the requested state file.
        content = "\n".join(lines).rstrip() + "\n"
        if LOG_HEADER in content:
            content += log + "\n"
        tmp = args.state_file.with_name(args.state_file.name + ".tmp")
        tmp.write_text(content, encoding="utf-8", newline="\n")
        tmp.replace(args.state_file)
    except OSError:
        print("HOOK_STATE: không thể ghi state file", file=sys.stderr)
        return 4
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
