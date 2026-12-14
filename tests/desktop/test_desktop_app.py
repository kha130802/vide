from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

from src.backend import (
    STANDARD_THRESHOLDS,
    dispatch_assistant_message,
    get_assistant_mount,
    get_bundle_root,
    load_workflow_summary,
    resolve_resource,
    validate_all_fixtures,
    validate_json_text,
)
from src.frontend import TAB_TITLES, DesktopAppController, create_app, main


def test_bundle_path_resolution_supports_source_and_meipass(monkeypatch, tmp_path: Path) -> None:
    source_root = get_bundle_root()
    assert (source_root / "planning" / "contract.md").exists()

    bundled_planning = tmp_path / "planning"
    bundled_planning.mkdir(parents=True)
    bundled_state = bundled_planning / "state.md"
    bundled_state.write_text("# bundled", encoding="utf-8")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)

    assert get_bundle_root() == tmp_path
    assert resolve_resource("planning/state.md") == bundled_state
    # Missing from _MEIPASS falls back to source root
    assert resolve_resource("planning/contract.md") == source_root / "planning" / "contract.md"


def test_bundle_path_resolution_onedir_without_meipass(monkeypatch, tmp_path: Path) -> None:
    fake_exe = tmp_path / "VideDesktopApp" / "VideDesktopApp.exe"
    fake_exe.parent.mkdir(parents=True)
    fake_exe.write_text("", encoding="utf-8")

    bundled_planning = fake_exe.parent / "planning"
    bundled_planning.mkdir(parents=True)
    bundled_state = bundled_planning / "state.md"
    bundled_state.write_text("# onedir bundled", encoding="utf-8")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe), raising=False)

    assert get_bundle_root() == fake_exe.parent
    assert resolve_resource("planning/state.md") == bundled_state


def test_get_writable_data_dir_falls_back_on_permission_error(monkeypatch, tmp_path: Path) -> None:
    from src.backend.paths import get_writable_data_dir

    blocked_local_app_data = tmp_path / "blocked_appdata"
    fake_exe = tmp_path / "dist" / "VideDesktopApp.exe"
    fake_exe.parent.mkdir(parents=True)
    fake_exe.write_text("", encoding="utf-8")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe), raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(blocked_local_app_data))

    original_mkdir = Path.mkdir

    def fake_mkdir(self: Path, mode: int = 0o777, parents: bool = False, exist_ok: bool = False) -> None:
        if blocked_local_app_data in self.parents or self == blocked_local_app_data:
            raise PermissionError("Access is denied")
        original_mkdir(self, mode=mode, parents=parents, exist_ok=exist_ok)

    monkeypatch.setattr(Path, "mkdir", fake_mkdir)

    resolved = get_writable_data_dir("vide_desktop")
    assert resolved == fake_exe.parent / ".vide_data" / "vide_desktop"
    assert resolved.exists()


def test_load_workflow_summary_and_thresholds() -> None:
    summary = load_workflow_summary()
    assert summary["ok"] is True
    assert summary["counts"]["total"] >= 12
    assert summary["thresholds"]["min_chapter_words"] == STANDARD_THRESHOLDS["min_chapter_words"] == 1501
    assert summary["thresholds"]["preview_duration_seconds"] == 30


def test_contract_validation_and_negative_rules() -> None:
    report = validate_all_fixtures()
    assert report["ok"] is True
    assert report["error_count"] == 0
    assert len(report["results"]) == 4

    base_state = json.loads(resolve_resource("tests/contract/project_state.json").read_text(encoding="utf-8"))
    story_bible_raw = resolve_resource("tests/contract/story_bible.json").read_text(encoding="utf-8")

    bad_words = copy.deepcopy(base_state)
    bad_words["wizard"]["min_chapter_words"] = 1500
    res_words = validate_json_text("project_state", json.dumps(bad_words), story_bible_raw=story_bible_raw)
    assert res_words["ok"] is False

    bad_preview = copy.deepcopy(base_state)
    bad_preview["wizard"]["voice"]["preview_duration_seconds"] = 29
    res_preview = validate_json_text("project_state", json.dumps(bad_preview), story_bible_raw=story_bible_raw)
    assert res_preview["ok"] is False

    bad_chapter = copy.deepcopy(base_state)
    bad_chapter["chapters"][0]["word_count"] = 1500
    res_chapter = validate_json_text("project_state", json.dumps(bad_chapter), story_bible_raw=story_bible_raw)
    assert res_chapter["ok"] is False


def test_assistant_service_routing_and_mount(tmp_path: Path) -> None:
    mount = get_assistant_mount("wizard")
    assert mount["visible"] is True
    assert mount["position"] == "floating"
    assert mount["screen"] == "wizard"
    assert mount["model_ref"] == "prov_llm_official:assistant-fast"

    conv_file = tmp_path / "assistant_conv.json"
    result = dispatch_assistant_message(
        "Hãy giúp tôi kiểm tra chương 1",
        intent_type="ask_help",
        confidence=0.92,
        screen="generation_progress",
        conversation_path=conv_file,
    )
    assert result["ok"] is True
    assert result["payload"]["routing"]["dispatched"] is True
    assert result["handled_by"] == ["assistant"]
    assert conv_file.exists()

    low_conf = dispatch_assistant_message(
        "Không rõ yêu cầu",
        intent_type="ask_help",
        confidence=0.3,
        screen="wizard",
        conversation_path=tmp_path / "low_conf.json",
    )
    assert low_conf["ok"] is True
    assert low_conf["payload"]["routing"]["dispatched"] is False
    assert low_conf["payload"]["routing"]["skip_reason"] == "low_confidence"


def test_frontend_controller_and_headless_entrypoint() -> None:
    assert len(TAB_TITLES) == 3
    controller = DesktopAppController()
    assert controller.fetch_project_overview()["ok"] is True
    assert controller.run_all_fixture_checks()["ok"] is True
    assert controller.fetch_assistant_mount("api_config")["screen"] == "api_config"

    shell = create_app(headless=True)
    assert shell.run() == 0
    assert main(["--headless"]) == 0
