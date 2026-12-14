from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "hooks" / "scripts"
FIXTURE = ROOT / "tests" / "hooks" / "state_fixture.md"
PYTHON = sys.executable


def run_script(script: str, *, env: dict[str, str] | None = None, args: list[str] | None = None) -> subprocess.CompletedProcess[str]:
    merged = os.environ.copy()
    merged.pop("DSH_CHANGED_FILES", None)
    merged.pop("DSH_DIFF_ADDED", None)
    if env:
        merged.update(env)
    return subprocess.run(
        [PYTHON, str(SCRIPTS / script), *(args or [])],
        cwd=ROOT,
        env=merged,
        text=True,
        capture_output=True,
        check=False,
    )


def test_protect_planning_role_matrix() -> None:
    protected = ["planning/contract.md", "planning/spec.md", "planning/task.md"]
    for role in ("Code", "Test"):
        for path in protected:
            result = run_script("protect_planning.py", env={"DSH_ROLE": role, "DSH_CHANGED_FILES": path})
            assert result.returncode == 2
    for path in protected:
        result = run_script("protect_planning.py", env={"DSH_ROLE": "Plan", "DSH_CHANGED_FILES": path})
        assert result.returncode == 0
    result = run_script("protect_planning.py", env={"DSH_ROLE": "Review", "DSH_CHANGED_FILES": "./planning/task.md"})
    assert result.returncode == 2


def test_leak_hunter_blocks_patterns_without_echoing_secret() -> None:
    secret_cases = [
        "value = 'sk-" + "A" * 18 + "'",
        'api_key="' + "S" * 20 + '"',
        "Authorization: Bearer " + "B" * 20,
        "-----BEGIN PRIVATE KEY-----",
        'token = "xoxb-' + "C" * 18 + '"',
        '"auth": { "api_key": "' + "D" * 20 + '" }',
        '"secret_ref": "' + "E" * 20 + '"',
    ]
    for added in secret_cases:
        result = run_script("leak_hunter.py", env={"DSH_DIFF_ADDED": added})
        assert result.returncode == 3
        assert "HOOK_LEAK" in result.stderr
        assert added not in result.stdout + result.stderr


def test_leak_hunter_allows_valid_references() -> None:
    for added in (
        '"secret_ref": "env:LLM_API_KEY"',
        '"credentials_ref": "secretstore:youtube_channel_1"',
    ):
        result = run_script("leak_hunter.py", env={"DSH_DIFF_ADDED": added})
        assert result.returncode == 0
        assert result.stdout == ""
        assert result.stderr == ""


def test_update_state_valid_transition_and_iso_log() -> None:
    original = FIXTURE.read_text(encoding="utf-8")
    try:
        result = run_script(
            "update_state.py",
            args=["--task", "TASK-11", "--from", "in_progress", "--to", "code_done", "--role", "Code", "--note", "done", "--state-file", str(FIXTURE)],
        )
        assert result.returncode == 0, result.stderr
        text = FIXTURE.read_text(encoding="utf-8")
        assert "| TASK-11 | Hooks | code_done | Code | done |" in text
        logs = [line for line in text.splitlines() if "| TASK-11 | in_progress | code_done | Code |" in line]
        assert len(logs) == 1
        timestamp = logs[0].split("|")[1].strip()
        assert timestamp.endswith("Z") and "T" in timestamp
    finally:
        FIXTURE.write_text(original, encoding="utf-8")


def test_update_state_rejects_jump_and_wrong_role_without_write() -> None:
    original = FIXTURE.read_text(encoding="utf-8")
    for to_status, role in (("done", "Code"), ("code_done", "Test")):
        result = run_script(
            "update_state.py",
            args=["--task", "TASK-11", "--from", "in_progress", "--to", to_status, "--role", role, "--state-file", str(FIXTURE)],
        )
        assert result.returncode == 4
        assert FIXTURE.read_text(encoding="utf-8") == original
