#!/usr/bin/env python3
"""Cập nhật task_status trong planning/state.md theo chuyển trạng thái hợp lệ."""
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

STATE_PATH = Path("planning/state.md")
TASK_RE = re.compile(
    r"^\|\s*(TASK-\d+)\s*\|\s*([^|]*)\|\s*([a-z_]+)\s*\|\s*([^|]*)\|\s*([^|]*)\|"
)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--task", required=True)
    p.add_argument("--from", dest="from_status", required=True)
    p.add_argument("--to", dest="to_status", required=True)
    p.add_argument("--role", required=True)
    p.add_argument("--note", default="")
    args = p.parse_args()

    key = (args.from_status, args.to_status, args.role)
    if key not in ALLOWED:
        print(
            "HOOK_STATE: không hợp lệ %s --%s--> %s (role %s)"
            % (args.from_status, args.task, args.to_status, args.role),
            file=sys.stderr,
        )
        return 4

    text = STATE_PATH.read_text(encoding="utf-8")
    lines = text.splitlines()
    found = False
    new_lines = []
    for line in lines:
        m = TASK_RE.match(line)
        if m and m.group(1) == args.task:
            if m.group(3).strip() != args.from_status:
                print(
                    "HOOK_STATE: %s đang '%s', không phải '%s'"
                    % (args.task, m.group(3).strip(), args.from_status),
                    file=sys.stderr,
                )
                return 4
            found = True
            goal = m.group(2).strip()
            note = args.note.strip() or m.group(5).strip()
            line = "| %s | %s | %s | %s | %s |" % (
                args.task,
                goal,
                args.to_status,
                args.role,
                note,
            )
        new_lines.append(line)

    if not found:
        print("HOOK_STATE: không thấy", args.task, file=sys.stderr)
        return 4

    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    log = "| %s | %s | %s | %s | %s | %s |" % (
        now,
        args.task,
        args.from_status,
        args.to_status,
        args.role,
        args.note.replace("|", "/"),
    )
    # chèn trước hết file: tìm bảng nhật ký cuối
    out = "\n".join(new_lines)
    if "| Thời điểm (ISO) |" in out:
        out = out.rstrip() + "\n" + log + "\n"
    STATE_PATH.write_text(out if out.endswith("\n") else out + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
