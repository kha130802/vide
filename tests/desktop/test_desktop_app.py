from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

from src.backend import (
    STANDARD_THRESHOLDS,
    SCREEN_LABELS,
    dispatch_assistant_message,
    dispatch_no_code_assistant,
    explain_validation,
    get_sample_scenarios,
    infer_assistant_intent,
    normalize_overview,
    run_sample_scenario,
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
    no_code = normalize_overview(summary)
    assert "> 1.500 từ" in no_code["kpis"][0]["value"]
    assert "30 giây" in no_code["kpis"][1]["value"]
    assert "3 lần" in no_code["kpis"][2]["value"]
    assert no_code["progress"]["done"] == summary["counts"]["done"]
    assert all("status_label" in task and "badge" in task for task in no_code["tasks"])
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
    assert mount["model_ref"] == "prov_llm_official:gpt-6-luna"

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


def test_one_click_sample_scenarios_and_friendly_validation() -> None:
    scenarios = get_sample_scenarios()
    assert {item["id"] for item in scenarios} == {"valid", "short_chapter", "wrong_preview", "completed_short"}
    assert run_sample_scenario("valid")["passed"] is True
    short = run_sample_scenario("short_chapter")
    assert short["passed"] is True  # This scenario is correctly detected as needing repair.
    assert "1.500 từ" in short["guidance"]
    preview = run_sample_scenario("wrong_preview")
    assert preview["passed"] is True
    assert "30 giây" in preview["guidance"]
    completed_short = run_sample_scenario("completed_short")
    assert completed_short["passed"] is True
    assert "1.501 từ" in completed_short["guidance"]
    bad = explain_validation({"ok": False, "errors": ["$.wizard.voice.preview_duration_seconds: const mismatch"]})
    assert bad["title"] == "Cần sửa" and "30 giây" in bad["guidance"]
    assert "technical" in bad


def test_assistant_quick_requests_and_automatic_intent_mapping(tmp_path: Path) -> None:
    assert SCREEN_LABELS["wizard"] == "Thiết lập dự án"
    assert infer_assistant_intent("Tôi muốn đổi giọng đọc")[0] == "change_voice"
    assert infer_assistant_intent("Mở rộng chương 2")[0] == "expand_chapter"
    outcome = dispatch_no_code_assistant("Tôi muốn đổi giọng đọc", screen="wizard", conversation_path=str(tmp_path / "voice.json"))
    assert outcome["ok"] is True
    assert outcome["payload"]["intent"]["intent_type"] == "change_voice"
    assert outcome["payload"]["intent"]["target_module"] == "tts"
    assert "summary_card" in outcome


def test_frontend_controller_and_headless_entrypoint() -> None:
    assert len(TAB_TITLES) == 3
    controller = DesktopAppController()
    overview = controller.fetch_project_overview()
    assert overview["ok"] is True and len(overview["kpis"]) == 4
    assert controller.run_all_fixture_checks()["ok"] is True
    assert controller.fetch_assistant_mount("api_config")["screen"] == "api_config"
    assert len(controller.fetch_sample_scenarios()) == 4
    assert controller.run_sample_check("valid")["passed"] is True
    quick = controller.send_quick_request("Đổi giọng đọc", screen="wizard")
    assert quick["ok"] is True
    assert quick["payload"]["routing"]["dispatched"] is True
    natural = controller.send_natural_request("Mở rộng chương 1", screen="generation_progress")
    assert natural["payload"]["intent"]["intent_type"] == "expand_chapter"

    shell = create_app(headless=True)
    assert shell.run() == 0
    assert len(shell.last_sample_scenarios) == 4
    assert main(["--headless"]) == 0


def test_no_code_screen_navigation_and_genre_model_preview_state() -> None:
    controller = DesktopAppController()
    assert controller.screen == "dashboard"
    assert controller.navigate("settings") == "settings"
    assert controller.add_genre("  Drama  ") == ["Drama"]
    assert controller.add_genre("Drama") == ["Drama"]
    assert controller.select_genre("Kinh dị") == ["Drama", "Kinh dị"]
    assert controller.select_genre("Drama", selected=False) == ["Kinh dị"]
    controller.set_model("third_party_gateway", url="https://gateway.example/v1", model="story-model", secret_ref="env:VIDE_API_KEY")
    assert controller.gateway_secret_ref == "env:VIDE_API_KEY"
    controller.set_model("third_party_gateway", url="https://gateway.example/v1", model="story-model", secret_ref="pasted-credential")
    assert controller.gateway_secret_ref == "pasted-credential"  # held only in memory until OS-store migration
    assert controller.set_preview_state("playing") == "playing"
    assert controller.set_preview_state("paused") == "paused"
    assert controller.navigate("channel") == "channel"
    try:
        controller.navigate("unknown")
    except ValueError:
        pass
    else:
        raise AssertionError("invalid screen should be rejected")


def test_official_llm_selection_filter_and_safe_api_save(tmp_path: Path) -> None:
    controller = DesktopAppController()
    assert controller.select_official_llm("Gemini") == list(__import__("src.backend.api_config_service", fromlist=["official_llms"]).official_llms()["Gemini"]["models"])
    current_gemini = controller.official_catalog["Gemini"]["models"]
    assert current_gemini and not any(model in {"gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.0-flash"} for model in current_gemini)
    fast_model = next(model for model in current_gemini if "flash" in model or "luna" in model or "terra" in model)
    controller.set_official_model(fast_model, filter_type="Fast")
    assert controller.official_model == fast_model
    assert controller.official_filter == "Fast"

    rejected = controller.save_official_api("", config_path=tmp_path / "api_config.json")
    assert rejected["ok"] is False
    assert not (tmp_path / "api_config.json").exists()

    path = tmp_path / "api_config.json"
    saved = controller.save_official_api("env:GEMINI_API_KEY", config_path=path)
    assert saved["ok"] is True and controller.official_configured is True
    contents = path.read_text(encoding="utf-8")
    data = json.loads(contents)
    assert data["providers"][0]["auth"]["secret_ref"] == "env:GEMINI_API_KEY"
    assert "raw" not in contents.lower()


def test_gemini_api_key_uses_google_header_only_and_strips_whitespace(monkeypatch):
    from src.backend.audio_generation_service import _request_json
    seen = {}
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self): return b'{"ok": true}'
    def fake_open(request, timeout):
        seen["url"] = request.full_url
        seen["headers"] = {key.lower(): value for key, value in request.header_items()}
        seen["timeout"] = timeout
        return Response()
    monkeypatch.setattr("urllib.request.urlopen", fake_open)
    result = _request_json("https://generativelanguage.googleapis.com/v1beta/models/gemini-test:generateContent/", {}, "  unit-test-google-key  ", headers={"x-goog-api-key": "unit-test-google-key"})
    assert result == {"ok": True}
    assert seen["url"].endswith(":generateContent")
    assert seen["headers"]["x-goog-api-key"] == "unit-test-google-key"
    assert "authorization" not in seen["headers"]
    assert seen["timeout"] == 20


def test_api_http_errors_are_classified_and_secret_free(monkeypatch):
    import urllib.error
    from src.backend.audio_generation_service import _request_json
    for code, expected in [(401, "401/403"), (404, "404"), (429, "429")]:
        calls = {"n": 0}
        def fake_open(*args, _code=code, **kwargs):
            calls["n"] += 1
            raise urllib.error.HTTPError("https://api.example/v1", _code, "", {}, None)
        monkeypatch.setattr("urllib.request.urlopen", fake_open)
        try:
            _request_json("https://api.example/v1", {}, "unit-test-secret")
        except RuntimeError as exc:
            assert expected in str(exc)
            assert "unit-test-secret" not in str(exc)
        else:
            raise AssertionError("HTTP failures must be classified")
        assert calls["n"] == (2 if code == 429 else 1)


def test_invalid_gateway_url_and_api_timeout_are_safe(monkeypatch, tmp_path):
    from src.backend.audio_generation_service import _request_json
    controller = DesktopAppController()
    controller.set_model("third_party_gateway", url="not-a-url", model="m1", secret_ref="env:UNIT_TEST_KEY")
    rejected = controller.save_gateway_api(config_path=tmp_path / "invalid.json")
    assert rejected["ok"] is False and "URL" in rejected["error"]
    assert not (tmp_path / "invalid.json").exists()

    def timeout(*args, **kwargs): raise TimeoutError("sensitive-value")
    monkeypatch.setattr("urllib.request.urlopen", timeout)
    try:
        _request_json("https://api.example/v1", {}, "unit-test-secret")
    except RuntimeError as exc:
        assert "timeout" in str(exc).lower()
        assert "sensitive-value" not in str(exc)
        assert "unit-test-secret" not in str(exc)
    else:
        raise AssertionError("timeout must be reported")


def test_legacy_official_models_are_removed_when_loading_saved_config(tmp_path):
    from src.backend.api_config_service import official_llms

    config_path = tmp_path / "legacy-api.json"
    config_path.write_text(json.dumps({"providers": [{
        "provider_id": "official_google", "vendor": "google", "auth": {"secret_ref": "env:GEMINI_API_KEY"},
        "models": [
            {"model_id": "gemini-2.5-pro"},
            {"model_id": "gemini-2.5-flash"},
            {"model_id": "unrecognized-legacy-name"},
        ],
    }]}), encoding="utf-8")
    controller = DesktopAppController(api_config_path=config_path)
    supported = list(official_llms()["Gemini"]["models"])
    assert controller.official_catalog["Gemini"]["models"] == supported
    assert controller.official_model == supported[0]
    assert "gemini-2.5-pro" not in controller.official_catalog["Gemini"]["models"]
    assert "gemini-2.5-flash" not in controller.official_catalog["Gemini"]["models"]
    assert "unrecognized-legacy-name" not in controller.official_catalog["Gemini"]["models"]


def test_api_sections_collapse_exclusively_and_gateway_fields_stay_in_api_cluster():
    controller = DesktopAppController()
    assert controller.api_section is None
    assert controller.select_api_section("official") == "official"
    # Selecting an already-current/default choice remains expanded.
    assert controller.select_api_section("official") == "official"
    assert controller.select_api_section("gateway") == "gateway"
    assert controller.model_type == "third_party_gateway"
    assert controller.select_api_section("gateway") == "gateway"
    assert controller.select_api_section(None) is None

    source = (Path(__file__).parents[2] / "src" / "frontend" / "app.py").read_text(encoding="utf-8")
    settings_body = source[source.index("def _settings(self):"):source.index("def _render_model_picker(self, parent):")]
    model_cluster = source[source.index("def _render_model_picker(self, parent):"):source.index("def _filtered_models(self):")]
    assert 'self._label(right, "Voice / TTS · độc lập với LLM")' in settings_body
    assert 'values=["Dùng nguồn mặc định khả dụng", "TTS free (cục bộ)", "Endpoint riêng /audio/speech"]' in settings_body
    assert "self.tts_url_entry =" in settings_body and "self.tts_secret_entry =" in settings_body
    assert 'self._label(parent, "Viết kịch bản (LLM)")' in model_cluster
    assert all(token in model_cluster for token in ("self.url =", "self.model_name =", "self.secret_ref =", 'text="Lưu API bên thứ 3"'))
    assert "self.gateway.pack" not in settings_body
    assert 'after=self.official_toggle' in model_cluster
    assert 'after=self.gateway_toggle' in model_cluster


def test_api_click_handlers_expand_panels_even_when_selection_matches_default():
    from src.frontend.app import VideDesktopApp

    class FakeWidget:
        def __init__(self):
            self.packed = False
            self.options = {}
        def pack_forget(self): self.packed = False
        def pack(self, **kwargs): self.packed = True; self.options = kwargs
        def configure(self, **kwargs): self.options.update(kwargs)

    class FakeVar:
        def set(self, value): self.value = value

    app = VideDesktopApp.__new__(VideDesktopApp)
    app.controller = DesktopAppController()
    app.model_type_var = FakeVar()
    app.official_panel = FakeWidget()
    app.gateway = FakeWidget()
    app.official_toggle = FakeWidget()
    app.gateway_toggle = FakeWidget()

    # First click explicitly selects official while model_type is already the
    # official default; content must still pack immediately below its header.
    app._toggle_api_section("official")
    assert app.controller.api_section == "official"
    assert app.official_panel.packed is True
    assert app.official_panel.options["after"] is app.official_toggle
    assert app.gateway.packed is False
    app._toggle_api_section("gateway")
    assert app.controller.api_section == "gateway"
    assert app.gateway.packed is True
    assert app.gateway.options["after"] is app.gateway_toggle
    assert app.official_panel.packed is False

    source = (Path(__file__).parents[2] / "src" / "frontend" / "app.py").read_text(encoding="utf-8")
    official_ui = source[source.index("def _render_official_fields(self, parent):"):source.index("def _toggle_api_section(self, section):")]
    assert 'values=list(self.controller.official_catalog)' in official_ui
    assert '"+ Thêm model..."' in source
    assert "self.add_model_button" not in source
    assert 'values=["All models", "Pro", "Fast"]' in official_ui
    assert all(token in source for token in ("def _llm_changed", "def _filter_changed", "def _add_official_model"))
    assert "pack_propagate(False)" not in source
    assert 'text="Chạy thử"' in source
    assert 'command=self._run_configuration_test' in source
    assert "Bước 1: Viết kịch bản (LLM)" in source
    assert "Bước 2: Tạo voice (TTS)" in source
    assert 'text="Tiếp tục →"' in source
    assert "self._footer(self._dashboard, self._continue); self._bubble()" in source


def test_pasted_api_credentials_use_os_store_and_only_safe_reference_is_persisted(tmp_path: Path, monkeypatch):
    from src.backend import api_config_service

    secret_value = "paste-only-credential-value"
    seen = {}
    def fake_os_store(value, *, service="vide.desktop.api"):
        seen["value"] = value
        return "secretstore:opaque-test-alias"

    monkeypatch.setattr(api_config_service, "_put_credential_in_os_store", fake_os_store)
    controller = DesktopAppController()
    result = controller.save_official_api(secret_value, config_path=tmp_path / "api_config.json")
    assert result["ok"] is True
    assert seen["value"] == secret_value
    saved_text = (tmp_path / "api_config.json").read_text(encoding="utf-8")
    assert secret_value not in saved_text
    assert "secretstore:opaque-test-alias" in saved_text
    assert result["secret_ref"] == "secretstore:opaque-test-alias"

    controller.set_model("third_party_gateway", url="https://gateway.example/v1", model="m1", secret_ref=secret_value)
    gateway_result = controller.save_gateway_api(config_path=tmp_path / "gateway.json")
    assert gateway_result["ok"] is True
    gateway_text = (tmp_path / "gateway.json").read_text(encoding="utf-8")
    assert secret_value not in gateway_text
    assert "secretstore:opaque-test-alias" in gateway_text


def test_add_model_action_is_only_inside_model_dropdown():
    source = (Path(__file__).parents[2] / "src" / "frontend" / "app.py").read_text(encoding="utf-8")
    official_fields = source[source.index("def _render_official_fields(self, parent):"):source.index("def _toggle_api_section(self, section):")]
    assert '"+ Thêm model..."' in source
    assert "self.add_model_button" not in source
    assert "＋ Thêm model..." not in official_fields


def test_add_official_model_updates_selected_llm_and_persisted_catalog(tmp_path: Path):
    controller = DesktopAppController()
    controller.select_official_llm("GPT")
    models = controller.add_official_model("gpt-custom-test")
    assert "gpt-custom-test" in models
    assert controller.official_model == "gpt-custom-test"
    assert controller.add_official_model(" gpt-custom-test ").count("gpt-custom-test") == 1
    saved = controller.save_official_api("env:GPT_API_KEY", config_path=tmp_path / "api_config.json")
    assert saved["ok"] is True
    data = json.loads((tmp_path / "api_config.json").read_text(encoding="utf-8"))
    provider = next(item for item in data["providers"] if item["provider_id"] == "official_openai")
    assert "gpt-custom-test" in [model["model_id"] for model in provider["models"]]


def test_voice_preview_single_icon_pause_continue_controller() -> None:
    controller = DesktopAppController()
    assert controller.preview_duration_seconds == 30
    assert controller.toggle_preview() == "playing"
    controller.preview_position_seconds = 12
    assert controller.toggle_preview() == "paused"
    assert controller.preview_position_seconds == 12
    assert controller.toggle_preview() == "resumed"
    controller.preview_position_seconds = 30
    assert controller.toggle_preview() == "playing"
    assert controller.preview_position_seconds == 0


def test_dark_mode_toggle_is_stable_across_headless_navigation() -> None:
    shell = create_app(headless=True)
    controller = shell.controller
    assert controller.dark_mode is False
    assert controller.set_dark_mode() is True
    assert controller.navigate("settings") == "settings"
    assert controller.dark_mode is True
    assert controller.set_dark_mode(False) is False
    assert controller.navigate("channel") == "channel"
    assert controller.dark_mode is False
    assert shell.run() == 0


def test_configuration_test_reports_incomplete_then_valid_local_preview(tmp_path: Path):
    controller = DesktopAppController()
    incomplete = controller.test_audio_configuration(genres=[], chapter_count="bad", voice="")
    assert incomplete["ok"] is False
    assert incomplete["mode"] == "local_preview"
    assert incomplete["issues"]
    assert "Chọn ít nhất một thể loại." in incomplete["issues"]

    controller.add_genre("Kinh dị")
    saved = controller.save_official_api("env:CLAUDE_API_KEY", config_path=tmp_path / "api.json")
    assert saved["ok"] is True
    valid = controller.test_audio_configuration(genres=controller.genres, character="Nam", ending="Good Ending", chapter_count="10", voice="Nữ")
    assert valid["ok"] is True
    assert valid["mode"] == "local_preview"
    assert valid["issues"] == []
    assert valid["summary"]["genre_count"] == 1
    assert controller.last_configuration_test == valid


def test_run_test_button_handler_updates_visible_status_and_continue_still_works():
    from src.frontend.app import VideDesktopApp

    class FakeInput:
        def __init__(self, value): self.value = value
        def get(self): return self.value

    class FakeStatus:
        def __init__(self): self.options = {}
        def configure(self, **kwargs): self.options.update(kwargs)

    app = VideDesktopApp.__new__(VideDesktopApp)
    app.controller = DesktopAppController()
    app.controller.add_genre("Phiêu lưu")
    app.chapter = FakeInput("8")
    app.character = FakeInput("Nam")
    app.ending = FakeInput("Good Ending")
    app.voice = FakeInput("Nữ")
    app.config_test_status = FakeStatus()
    app.model_type_var = FakeInput("official")
    app.official_ref_entry = FakeInput("")
    result = app._run_configuration_test()
    assert result["ok"] is False  # No API has been configured yet.
    assert "Bước 1:" in result["error"] and "API chính hãng chưa được lưu cấu hình." in result["error"]
    assert "Bước 1:" in app.config_test_status.options["text"]
    assert app.controller.script_step_status == "Thất bại"
    assert app.controller.tts_step_status == "Chờ bước 1"
    assert app.config_test_status.options["text_color"] == "#d34b52"

    app.model_type_var = FakeInput("official")
    app._channel_called = False
    app._channel = lambda: setattr(app, "_channel_called", True)
    app.preview_label = FakeStatus()
    app._continue()
    assert app._channel_called is True


def test_settings_navigation_and_assistant_bubble_have_fixed_footer_layout():
    source = (Path(__file__).parents[2] / "src" / "frontend" / "app.py").read_text(encoding="utf-8")
    settings = source[source.index("def _settings(self):"):source.index("def _render_model_picker(self, parent):")]
    footer = source[source.index("def _footer(self, back, forward):"):source.index("def _continue(self):")]
    bubble = source[source.index("def _bubble(self):"):source.index("def _toggle_chat(self):")]
    assert "self._footer(self._dashboard, self._continue); self._bubble()" in settings
    assert 'text="Tiếp tục →"' in footer
    assert 'width=150, height=38' in bubble
    assert 'rely=1, anchor="se", x=-8, y=-66' in bubble


def test_support_bubble_open_close_and_send_in_headless_controller():
    controller = DesktopAppController()
    assert controller.assistant_open is False
    assert controller.toggle_assistant() is True
    assert controller.assistant_open is True

    # Sending a message routes through the assistant service and keeps the
    # confirmation transparent: it acknowledges dispatch rather than claiming
    # a generated model response.
    outcome = controller.send_support_message("Tôi muốn đổi giọng đọc", screen="wizard")
    assert outcome["user"] == "Tôi muốn đổi giọng đọc"
    assert outcome["assistant"]
    assert controller.assistant_messages[-2:] == [
        {"role": "user", "text": "Tôi muốn đổi giọng đọc"},
        {"role": "assistant", "text": outcome["assistant"]},
    ]
    assert controller.toggle_assistant(False) is False
    assert controller.assistant_open is False
    empty = controller.send_support_message("   ")
    assert empty["user"] == ""
    assert "nhập" in empty["assistant"]

    shell = create_app(headless=True)
    assert shell.run() == 0
    assert shell.controller.toggle_assistant(True) is True
    assert shell.controller.send_support_message("Kiểm tra tiến độ") ["assistant"]
    assert shell.controller.toggle_assistant(False) is False


def test_account_profiles_persist_between_controller_sessions(tmp_path, monkeypatch):
    from src.backend.account_service import load_accounts
    monkeypatch.setattr("src.frontend.app.get_writable_config_path", lambda: tmp_path / "missing-api.json")
    source = (Path(__file__).parents[2] / "src" / "frontend" / "app.py").read_text(encoding="utf-8")
    heading = source[source.index("def _heading(self, title, subtitle):"):source.index("def _account_changed(self, value):")]
    assert "self.account_menu" not in heading and 'text="Account"' not in heading
    assert "☀ Sáng" in heading and "☾ Tối" in heading
    first = DesktopAppController()
    first.account_config_path = tmp_path / "accounts.json"
    first.select_account("Studio A")
    first.save_gateway_account("Gateway Team")
    loaded = load_accounts(path=tmp_path / "accounts.json")
    assert loaded == {"accounts": ["Default", "Studio A", "Gateway Team"], "current": "Studio A"}
    assert "secret" not in (tmp_path / "accounts.json").read_text(encoding="utf-8").lower()

    second_session = DesktopAppController(account_config_path=tmp_path / "accounts.json")
    assert second_session.account_name == "Studio A"
    assert second_session.account_names == ["Default", "Studio A", "Gateway Team"]
    second_session.select_account("Gateway Team")
    third_session = DesktopAppController(account_config_path=tmp_path / "accounts.json")
    assert third_session.account_name == "Gateway Team"
    assert third_session.select_account("Studio Renamed") == "Studio Renamed"
    reopened = DesktopAppController(account_config_path=tmp_path / "accounts.json")
    assert reopened.account_name == "Studio Renamed"
    assert "Studio Renamed" in reopened.account_names
    reopened.rename_account("Studio Renamed", "Studio Final")
    assert DesktopAppController(account_config_path=tmp_path / "accounts.json").account_name == "Studio Final"


def test_generator_calls_injected_real_pipeline_and_reports_failure(tmp_path):
    controller = DesktopAppController()
    controller.add_genre("Phiêu lưu")
    controller.api_config_path = tmp_path / "api.json"
    controller.api_config_path.write_text(json.dumps({"providers": [{"provider_id": "official_anthropic", "base_url": "https://api.example/v1", "vendor": "openai", "source_type": "official", "auth": {"secret_ref": "env:UNIT_TEST_KEY"}, "models": []}]}), encoding="utf-8")
    controller.official_configured = True
    calls = {}
    def fake_generator(config, request, *, tts_config=None, stage_callback=None, output_dir=None):
        calls["config"] = config; calls["request"] = request; calls["tts_config"] = tts_config
        if stage_callback:
            stage_callback("script", "complete"); stage_callback("tts", "complete")
        return {"ok": True, "audio_path": str(tmp_path / "voice.mp3"), "duration_seconds": 30, "text": "demo"}
    result = controller.generate_audio(character="Nữ", ending="Open Ending", chapter_count=2, voice="Nam", service=fake_generator)
    assert result["ok"] is True
    assert calls["request"]["genres"] == ["Phiêu lưu"]
    assert calls["request"]["character"] == "Nữ"
    assert calls["request"]["ending"] == "Open Ending"
    assert calls["request"]["chapter_count"] == 1  # Chạy thử luôn giới hạn một chương mẫu.
    assert calls["request"]["voice"] == "Nam"
    assert calls["tts_config"]["provider"]["vendor"] == "openai"  # an available default TTS source is selected
    assert calls["tts_config"]["mode"] == "default"
    assert controller.script_step_status == "Hoàn tất"
    assert controller.tts_step_status == "Hoàn tất"
    assert "token" not in calls["config"]
    def fail(*args, **kwargs): raise RuntimeError("Kết nối bị từ chối.")
    try:
        controller.generate_audio(service=fail)
    except RuntimeError as exc:
        assert str(exc) == "Kết nối bị từ chối."
    else:
        raise AssertionError("generation errors must be visible")


def test_free_tts_mode_is_passed_to_trial_generation_and_uses_local_engine(monkeypatch, tmp_path):
    from src.backend import audio_generation_service

    controller = DesktopAppController(api_config_path=tmp_path / "api.json")
    controller.add_genre("Kinh dị")
    controller.api_config_path.write_text(json.dumps({"providers": [{
        "provider_id": "official_anthropic", "base_url": "https://api.example/v1", "vendor": "anthropic",
        "source_type": "official", "auth": {"secret_ref": "env:UNIT_TEST_KEY"}, "models": []
    }]}), encoding="utf-8")
    controller.official_configured = True
    controller.tts_mode = "free"
    calls = {}
    def fake_generator(config, request, *, tts_config=None, stage_callback=None, output_dir=None):
        calls["tts_config"] = tts_config
        if stage_callback:
            stage_callback("script", "complete"); stage_callback("tts", "complete")
        return {"ok": True, "audio_path": "preview.wav", "duration_seconds": 30, "tts_source": "free"}
    result = controller.generate_audio(service=fake_generator, output_dir=tmp_path)
    assert result["ok"] is True and calls["tts_config"]["mode"] == "free"

    monkeypatch.setattr(audio_generation_service, "_synthesize_free", lambda text, voice, output_dir=None: (b"local-audio", "edge-tts · test"))
    monkeypatch.setattr(audio_generation_service, "_trim_audio_to_preview", lambda path: 30.0)
    monkeypatch.setattr(audio_generation_service, "resolve_secret_ref", lambda _ref: "in-memory-test-value")
    def llm_call(*args, **kwargs):
        return {"choices": [{"message": {"content": "A short test story."}}]}
    stages = []
    actual = audio_generation_service.generate_audio_preview(
        {"provider": {"vendor": "openai", "base_url": "https://api.example/v1", "auth": {"secret_ref": "env:UNIT_TEST_KEY"}}, "model": "test-model"},
        {"voice": "Nữ"}, tts_config={"mode": "free"}, llm_call=llm_call,
        stage_callback=lambda stage, status: stages.append((stage, status)), output_dir=tmp_path)
    assert actual["ok"] and actual["tts_source"] == "free"
    assert actual["tts_model"].startswith("edge-tts")
    assert actual["duration_seconds"] == 30
    assert stages[-1] == ("tts", "complete")


def test_render_model_picker_initializes_model_type_var_and_expands_on_click(monkeypatch) -> None:
    import types
    import src.frontend.app as app_module
    from src.frontend.app import VideDesktopApp

    class FakeVar:
        def __init__(self, value=""):
            self.value = value
        def set(self, value):
            self.value = value
        def get(self):
            return self.value

    class FakeWidget:
        def __init__(self, master=None, **kwargs):
            self.master = master
            self.options = dict(kwargs)
            self.packed = False
            self.pack_options = {}
            self.children = []
            if hasattr(master, "children"):
                master.children.append(self)
        def pack(self, **kwargs):
            self.packed = True
            self.pack_options = kwargs
        def pack_forget(self):
            self.packed = False
        def configure(self, **kwargs):
            self.options.update(kwargs)

    fake_ctk = types.SimpleNamespace(
        StringVar=FakeVar,
        CTkLabel=FakeWidget,
        CTkButton=FakeWidget,
        CTkFrame=FakeWidget,
        CTkEntry=FakeWidget,
        CTkSegmentedButton=FakeWidget,
        CTkOptionMenu=FakeWidget,
        CTkFont=lambda **kwargs: kwargs,
    )
    monkeypatch.setattr(app_module, "ctk", fake_ctk)

    app = VideDesktopApp.__new__(VideDesktopApp)
    app.controller = DesktopAppController()
    parent = FakeWidget()
    app._render_model_picker(parent)

    assert hasattr(app, "model_type_var")
    assert app.model_type_var.get() == "official"
    assert app.official_panel.packed is False
    assert app.gateway.packed is False

    # Click "API chính hãng": must expand official_panel immediately below official_toggle
    app.official_toggle.options["command"]()
    assert app.controller.api_section == "official"
    assert app.official_panel.packed is True
    assert app.official_panel.pack_options["after"] is app.official_toggle
    assert app.official_toggle.options["text"].startswith("－ ")
    assert app.gateway.packed is False
    assert app.gateway_toggle.options["text"].startswith("＋ ")

    # LLM selector, filter dropdown, and model dropdown contain the add action;
    # there is no redundant standalone add-model row.
    assert "+ Thêm model..." in app.model_menu.options["values"]
    assert not hasattr(app, "add_model_button")

    # Click "API chính hãng" again: must collapse it and restore "＋"
    app.official_toggle.options["command"]()
    assert app.controller.api_section is None
    assert app.official_panel.packed is False
    assert app.official_toggle.options["text"].startswith("＋ ")

    # Click "API bên thứ 3": must collapse official_panel and expand gateway below gateway_toggle
    app.gateway_toggle.options["command"]()
    assert app.controller.api_section == "gateway"
    assert app.controller.model_type == "third_party_gateway"
    assert app.model_type_var.get() == "third_party_gateway"
    assert app.gateway.packed is True
    assert app.gateway.pack_options["after"] is app.gateway_toggle
    assert app.gateway_toggle.options["text"].startswith("－ ")
    assert app.official_panel.packed is False
    assert app.official_toggle.options["text"].startswith("＋ ")

    # Click "API bên thứ 3" again: must collapse gateway and restore "＋"
    app.gateway_toggle.options["command"]()
    assert app.controller.api_section is None
    assert app.gateway.packed is False
    assert app.gateway_toggle.options["text"].startswith("＋ ")

