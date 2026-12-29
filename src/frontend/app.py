"""Three-screen No-Code Audio desktop application."""
from __future__ import annotations

import logging
import re
import shutil
import sys
import time
import uuid
import threading
from pathlib import Path
from typing import Any

try:
    import customtkinter as ctk
except ImportError:  # pragma: no cover
    ctk = None

from src.backend import (
    DEFAULT_SCREENS, SCREEN_LABELS, dispatch_assistant_message, dispatch_no_code_assistant,
    explain_validation, get_assistant_mount, get_sample_scenarios, load_workflow_summary,
    normalize_overview, resolve_resource, run_sample_scenario, validate_all_fixtures,
    validate_json_text, get_save_root, get_writable_data_dir,
)
from src.backend.api_config_service import (load_provider_ui_meta, official_llms, normalize_official_model_ids,
    save_api_provider, save_api_selection, get_llm_settings, save_llm_settings,
    load_image_api_configs, save_image_api_config as persist_image_api_config,
    set_active_image_api_mode, check_image_api_connection)
from src.backend.account_service import account_key, load_accounts, save_accounts
from src.backend.audio_generation_service import generate_audio_preview, generate_genre_profile, effective_llm_timeouts
from src.backend.creative_support_service import CREATIVE_AGENT_METADATA, analyze_consistency_review, build_creative_guidance
from src.agents.writer.genres.profiles import merge_genre_profiles, resolve_genre_profile
from src.backend.social_post_service import (PLATFORMS, build_post, post_preview, save_draft, transition_post,
    load_social_accounts, save_social_account, select_social_account, delete_social_account,
    suggested_title, default_schedule, validate_post)
from src.backend.image_clip_service import IMAGE_MODES, load_image_config, save_image_config, validate_image, make_default_image, generate_image_from_story, build_final_clip
from src.backend.visual_generation_service import (
    build_visual_plan, generate_scene_images, get_visual_output_paths,
    render_static_video_ffmpeg, save_visual_plan,
)
from src.ui.theme import (DEFAULT_THEME_MODE, PALETTES, LAYOUT, TYPOGRAPHY_SCALE, make_font,
    get_font_spec, resolve_font_family, apply_appearance_mode, style_card, style_button,
    style_entry, style_textbox, style_checkbox, mask_secret_preview)

TAB_TITLES = ("Chọn dạng", "Thiết lập & Nghe thử", "Channel")
BASIC_GENRES = ("Phiêu lưu", "Kinh dị", "Tình cảm", "Hài hước", "Khoa học viễn tưởng", "Trinh thám")
QUICK_REQUESTS = (
    {"label": "Kiểm tra tiến độ", "message": "Giúp tôi xem tiến độ dự án"},
    {"label": "Mở rộng chương ngắn", "message": "Hãy giúp tôi mở rộng chương 1"},
    {"label": "Đổi giọng đọc", "message": "Tôi muốn đổi giọng đọc"},
    {"label": "Kiểm tra cấu hình AI", "message": "Hãy giúp tôi kiểm tra cấu hình AI"},
)
SECRET_REF_RE = re.compile(r"(?:env:[A-Z][A-Z0-9_]*|secretstore:[A-Za-z0-9._-]+)\Z")
# Tắt tạm thời các điều khiển tạo ảnh GenAI trên giao diện.
IMAGE_AGENT_UI_ENABLED = False
_logger = logging.getLogger(__name__)


def parse_auto_chapter_batches(value: str | int | None, chapter_count: int) -> list[list[int]]:
    """Parse an automatic batch size into sequential chapter groups."""
    if isinstance(chapter_count, bool):
        raise ValueError("Số chương phải là số nguyên không âm.")
    try:
        total = int(chapter_count)
    except (TypeError, ValueError) as exc:
        raise ValueError("Số chương phải là số nguyên không âm.") from exc
    if total < 0 or str(total) != str(chapter_count).strip():
        raise ValueError("Số chương phải là số nguyên không âm.")
    if total == 0:
        return []

    raw = "" if value is None else str(value).strip()
    if not raw:
        batch_size = total
    elif re.fullmatch(r"[0-9]+", raw):
        batch_size = int(raw)
        if batch_size < 1:
            raise ValueError("Kích thước lô phải là số nguyên dương.")
    else:
        raise ValueError("Kích thước lô phải là số nguyên dương.")

    chapters = list(range(1, total + 1))
    if batch_size >= total:
        return [chapters]
    return [chapters[index:index + batch_size] for index in range(0, total, batch_size)]


def parse_manual_chapter_selection(value: str, scripted_chapter_count: int) -> list[int]:
    """Parse comma-separated chapter numbers/ranges bounded by available scripts."""
    if isinstance(scripted_chapter_count, bool):
        raise ValueError("Số chương có kịch bản không hợp lệ.")
    try:
        total = int(scripted_chapter_count)
    except (TypeError, ValueError) as exc:
        raise ValueError("Số chương có kịch bản không hợp lệ.") from exc
    if total < 0 or str(total) != str(scripted_chapter_count).strip():
        raise ValueError("Số chương có kịch bản không hợp lệ.")

    raw = str(value or "").strip()
    if not raw:
        return []
    selected: set[int] = set()
    for token in raw.split(","):
        part = token.strip()
        match = re.fullmatch(r"([0-9]+)(?:\s*-\s*([0-9]+))?", part)
        if not match:
            raise ValueError(f"Định dạng chương không hợp lệ: {part or '(trống)'}.")
        start = int(match.group(1))
        end = int(match.group(2)) if match.group(2) is not None else start
        if start < 1 or end < 1 or start > end:
            raise ValueError(f"Khoảng chương không hợp lệ: {part}.")
        if end > total:
            raise ValueError(f"Chương {end} vượt số chương có kịch bản ({total}).")
        selected.update(range(start, end + 1))
    return sorted(selected)


def get_writable_config_path():
    return get_writable_data_dir() / "api_config.json"


def get_audio_preferences_path():
    return get_writable_data_dir() / "audio_preferences.json"


class DesktopAppController:
    """Framework-neutral state/controller; safe for headless interaction tests."""
    def __init__(self, *, account_config_path=None, api_config_path=None, social_accounts_path=None, social_posts_path=None, image_config_path=None, audio_preferences_path=None, draft_path=None) -> None:
        self.screen = "dashboard"
        self.genres: list[str] = []
        self.main_genre: str | None = None
        self.main_character = "Nam"
        self.ending = "Good Ending"
        self.chapter_count = 10
        self.model_type = "official"
        self.official_catalog = {name: {**meta, "models": list(meta["models"])} for name, meta in official_llms().items()}
        self.official_llm = "Claude"
        self.official_filter = "All models"
        self.official_model = self.official_catalog["Claude"]["models"][0]
        self.api_section: str | None = None
        self.official_secret_ref = ""
        self.official_configured = False
        self.gateway_url = ""
        self.gateway_model = ""
        self.gateway_protocol = "openai_chat_completions"
        self.gateway_secret_ref = ""
        self.gateway_configured = False
        self.voice_gender = "Nữ"
        self.audio_role_mode = "multi"
        self.narrative_style = "third_person"
        self.project_idea = ""
        self.llm_effort = ""
        self.llm_connect_timeout = 20
        self.llm_read_timeout_override: int | None = None
        self.llm_max_tokens_override: int | None = None
        self.llm_stream = True
        self.llm_progress = {"substep": "", "elapsed_seconds": 0.0, "received_characters": 0, "model": ""}
        self._llm_cancel_event = None
        self.voice_map = {}
        self.tts_provider_id = ""
        self.tts_secret_ref = ""
        self.tts_url = "http://localhost:8000"
        self.vieneu_url = "http://localhost:8000"
        self.tts_custom_url = ""
        self.vieneu_voice_map = {}
        self.vieneu_default_voice = ""
        self.vieneu_preset = ""
        self.vieneu_model = "vieneu-tts"
        self.tts_model = "tts-1"
        self.tts_custom_model = "tts-1"
        self.tts_configured = False
        self.tts_mode = "vieneu"
        self.tts_language = "vi"
        self.script_step_status = "Chưa chạy"
        self.tts_step_status = "Chưa chạy"
        self.tts_progress = 0.0
        self.outline_agent_enabled = True
        self.context_agent_enabled = True
        self.psychology_agent_enabled = True
        self.consistency_agent_enabled = False
        self.summary_agent_enabled = True
        self.last_creative_guidance = {"agents": [], "guidance": ""}
        self.creative_brief = ""
        self.preview_state = "paused"
        self.preview_position_seconds = 0
        self.preview_duration_seconds = 30
        self.dark_mode = False
        self.assistant_open = False
        self.assistant_messages: list[dict[str, str]] = []
        self.last_configuration_test: dict[str, Any] | None = None
        self.account_config_path = account_config_path
        self.api_config_path = api_config_path
        self.image_api_configs = load_image_api_configs(config_path=api_config_path)
        self.social_accounts_path = social_accounts_path
        self.social_posts_path = social_posts_path
        self.image_config_path = image_config_path
        self.audio_preferences_path = audio_preferences_path
        data_root = get_writable_data_dir()
        self._projects_root = data_root / "projects"
        self._active_project_pointer = self._projects_root / "active_project.json"
        self._implicit_project = draft_path is None
        if draft_path is not None:
            self.project_id = Path(draft_path).parent.name
            self.draft_path = Path(draft_path)
        else:
            self.project_id = ""
            try:
                pointer = __import__("json").loads(self._active_project_pointer.read_text(encoding="utf-8"))
                candidate = str(pointer.get("project_id", "")) if isinstance(pointer, dict) else ""
                if candidate and candidate not in {".", ".."} and Path(candidate).name == candidate:
                    self.project_id = candidate
            except (OSError, ValueError, TypeError):
                pass
            if not self.project_id:
                self.project_id = uuid.uuid4().hex
                self._projects_root.mkdir(parents=True, exist_ok=True)
                self._active_project_pointer.write_text(
                    __import__("json").dumps({"project_id": self.project_id}), encoding="utf-8")
            self.draft_path = self._projects_root / self.project_id / "chapters.json"
        # Never import a global legacy draft into the active project. Historical
        # files remain untouched under their old project/draft directories.
        self.legacy_draft_path = None
        self.audio_preferences = self._load_audio_preferences()
        self.audio_role_mode = str(self.audio_preferences.get("audio_role_mode", "multi"))
        if self.audio_role_mode not in {"single", "multi"}:
            self.audio_role_mode = "multi"
        self.tts_url = str(self.audio_preferences.get("vieneu_base_url", "http://localhost:8000"))
        self.vieneu_voice_map = dict(self.audio_preferences.get("vieneu_voice_map", {}))
        self.vieneu_default_voice = str(self.audio_preferences.get("vieneu_default_voice", ""))
        self.vieneu_preset = str(self.audio_preferences.get("vieneu_preset", ""))
        saved_genres = self.audio_preferences.get("genres")
        genre_source = saved_genres if isinstance(saved_genres, list) else BASIC_GENRES
        self.available_genres = []
        known_genres = set()
        for saved_genre in genre_source:
            if isinstance(saved_genre, str) and saved_genre.strip():
                name = saved_genre.strip()
                if name.casefold() not in known_genres:
                    self.available_genres.append(name)
                    known_genres.add(name.casefold())
        self.main_genre = next((name for name in self.available_genres if name.casefold() == str(self.audio_preferences.get("main_genre", "")).casefold()), None)
        saved_secondary = self.audio_preferences.get("selected_secondary_genres", [])
        self.genres = [self.main_genre] if self.main_genre else []
        if isinstance(saved_secondary, list) and "main_genre" in self.audio_preferences:
            for saved_name in saved_secondary:
                if not isinstance(saved_name, str) or not saved_name.strip():
                    continue
                canonical = next((name for name in self.available_genres if name.casefold() == saved_name.casefold()), None)
                if canonical and canonical.casefold() != (self.main_genre or "").casefold() and not any(item.casefold() == canonical.casefold() for item in self.genres):
                    self.genres.append(canonical)
        if "main_genre" not in self.audio_preferences:
            # Legacy preferences held available genres only; no genre was selected yet.
            self.genres = []
        self.image_config = load_image_config(image_config_path)
        self.voice_gender = str(self.audio_preferences.get("voice", "Nữ"))
        self.tts_language = str(self.audio_preferences.get("language", "vi"))
        self.vieneu_url = str(self.audio_preferences.get("vieneu_base_url", "http://localhost:8000"))
        self.tts_url = self.vieneu_url
        self.vieneu_model = str(self.audio_preferences.get("vieneu_model", "vieneu-tts"))
        self.tts_custom_model = "tts-1"
        self.tts_mode = str(self.audio_preferences.get("mode", "vieneu"))
        if self.tts_mode not in {"vieneu", "gtts", "custom"}:
            self.tts_mode = "vieneu"
        self.tts_url = self.vieneu_url if self.tts_mode != "custom" else self.tts_url
        self.tts_model = self.vieneu_model if self.tts_mode != "custom" else self.tts_custom_model
        self.image_mode = self.image_config["image_mode"]
        self.static_image_path = self.image_config["static_image_path"]
        self.generated_image_path = self.image_config["generated_image_path"]
        default_clip = get_writable_data_dir() / "final_story_clip.mp4"
        self.generated_clip_path = str(default_clip) if default_clip.is_file() and default_clip.stat().st_size > 0 else ""
        self.clip_status = "Đã dựng clip" if self.generated_clip_path else "Chưa dựng clip"
        self.api_config_state = {}
        self.account_state = load_accounts(path=account_config_path)
        self.account_name = self.account_state["current"]
        self.account_names = self.account_state["accounts"]
        self.gateway_account_name = self.account_name
        self.gateway_provider_id = "gateway_" + account_key(self.account_name)
        self.voice_output_path = ""
        self.last_tts_config: dict[str, Any] | None = None
        self.last_tts_output_dir = None
        self.generated_script_text = ""
        self.chapters: list[dict[str, Any]] = []
        self._foreign_project_chapters: list[dict[str, Any]] = []
        self._project_identity_mismatch = False
        self._active_project_source_path: Path | None = None
        self.selected_chapter_index = 0
        self.selected_chapter_number = 1
        self.selected_multi_chapter_indices: list[int] = []
        self.legacy_draft_directory: str = ""
        self.legacy_drafts: list[dict[str, Any]] = []
        self._chapter_render_lock = threading.Lock()
        self._stop_chapter_batch = threading.Event()
        self.last_generation_request: dict[str, Any] | None = None
        self.last_tts_config: dict[str, Any] | None = None
        self.preview_remainder_text = ""
        self.preview_audio_path = ""
        self.preview_tts_mode: str | None = None
        self.preview_voice_signature: dict[str, Any] | None = None
        self.voice_preview_approved = False
        self.generation_status = ""
        self._load_script_draft()
        if self._project_identity_mismatch:
            # A project folder carrying another ID is historical data. Start an
            # isolated project folder and keep the old files exactly where they are.
            import json
            import hashlib
            digest = hashlib.sha256(str(self.draft_path).encode("utf-8")).hexdigest()[:10]
            self.project_id = f"new_{digest}"
            self.draft_path = self._projects_root / self.project_id / "chapters.json"
            self.project_idea = ""
            self._active_project_pointer.parent.mkdir(parents=True, exist_ok=True)
            self._active_project_pointer.write_text(
                __import__("json").dumps({"project_id": self.project_id}), encoding="utf-8")
            self.chapters = []
            self.selected_chapter_index = 0
            self.selected_chapter_number = 1
            self.selected_multi_chapter_indices = []
            self.generated_script_text = ""
            self.last_generation_request = None
            self.last_tts_config = None
            self.voice_output_path = ""
            self.narrative_style = "third_person"
            self._project_identity_mismatch = False
        else:
            self._load_project_narrative_style()
        self.generation_service = generate_audio_preview
        self.voice_player = None
        self.social_platform = PLATFORMS[0]
        self.social_title = ""
        self.social_content = ""
        self.social_status = "Chưa chuẩn bị"
        self.social_post: dict[str, Any] | None = None
        self.social_draft_path = None
        self.social_accounts_state = load_social_accounts(self.social_accounts_path)
        self.social_account_id = self.social_accounts_state["current"]
        self.social_check_result: dict[str, Any] | None = None
        self._social_checked_signature = ""
        self.social_schedule = default_schedule()
        self.social_config_path = None
        try:
            import json
            config_file = self.api_config_path or get_writable_config_path()
            configured = json.loads(config_file.read_text(encoding="utf-8"))
            ui_meta = load_provider_ui_meta(config_file)
            selected_models = ui_meta.get("selected_models", {})
            custom_by_vendor = ui_meta.get("custom_models", {})
            llm_protocols = ui_meta.get("llm_protocols", {})
            defaults = configured.get("group_defaults", {}) if isinstance(configured.get("group_defaults"), dict) else {}
            llm_default = defaults.get("llm", {}) if isinstance(defaults.get("llm"), dict) else {}
            active_llm_pid = str(llm_default.get("active_provider_id") or "")
            providers = configured.get("providers", [])
            for provider in providers:
                pid = str(provider.get("provider_id", ""))
                default_sel = llm_default.get("active_model_id") if active_llm_pid == pid else None
                persisted_sel = provider.get("selected_model_id") or selected_models.get(pid) or default_sel
                if (
                    pid == "gateway_" + account_key(self.account_name)
                    or (self.account_name == "Default" and pid == "third_party_gateway")
                ):
                    self._apply_loaded_gateway_provider(provider, persisted_sel, llm_protocols)
                elif pid.startswith("official_"):
                    vendor = provider.get("vendor")
                    llm_name = next((name for name, meta in official_llms().items() if meta["vendor"] == vendor), None)
                    account_suffix = "" if self.account_name == "Default" else "_" + account_key(self.account_name)
                    if llm_name and pid == f"official_{vendor}{account_suffix}":
                        self.official_configured = True
                        self.official_secret_ref = provider.get("auth", {}).get("secret_ref", "")
                        self.official_llm = llm_name
                        self.official_model = self.official_catalog[llm_name]["models"][0]
                        models = list(provider.get("models", []))
                        custom_set = set(custom_by_vendor.get(vendor, []))
                        annotated_models = [
                            {**m, "is_custom": True} if isinstance(m, dict) and str(m.get("model_id") or "") in custom_set else m
                            for m in models
                        ]
                        model_ids = normalize_official_model_ids(vendor, annotated_models)
                        if model_ids:
                            known = self.official_catalog[llm_name]["models"]
                            known.extend(model for model in model_ids if model not in known)
                            self.official_model = str(persisted_sel or model_ids[0])
                            if self.official_model not in known: self.official_model = model_ids[0]
                if pid == "desktop_tts_custom" and "tts" in provider.get("capability_groups", []):
                    self.tts_configured = True
                    self.tts_provider_id = pid
                    self.tts_custom_url = provider.get("base_url", "")
                    auth = provider.get("auth", {})
                    self.tts_secret_ref = auth.get("secret_ref", "") if isinstance(auth, dict) else ""
                    models = provider.get("models", [])
                    self.tts_custom_model = models[0].get("model_id", "tts-1") if models else "tts-1"
                    self.tts_provider_id = pid
                    if self.tts_mode == "custom":
                        self.tts_url = self.tts_custom_url
                        self.tts_model = self.tts_custom_model
            active_provider = next(
                (item for item in providers if isinstance(item, dict) and str(item.get("provider_id", "")) == active_llm_pid),
                None,
            )
            selected_for_settings = str((active_provider or {}).get("selected_model_id") or
                                        selected_models.get(active_llm_pid) or llm_default.get("active_model_id") or "")
            saved_llm_settings = get_llm_settings(active_llm_pid, selected_for_settings, config_path=config_file) if active_llm_pid else {}
            if active_llm_pid:
                self.llm_effort = str(saved_llm_settings.get("effort", "") or "")
                self.llm_connect_timeout = int(saved_llm_settings.get("connect_timeout", 20) or 20)
                self.llm_read_timeout_override = saved_llm_settings.get("read_timeout")
                self.llm_max_tokens_override = saved_llm_settings.get("max_tokens")
                self.llm_stream = bool(saved_llm_settings.get("stream", True))
            if active_provider is not None and (
                active_provider.get("source_type") == "third_party_gateway"
                or active_llm_pid == "third_party_gateway"
                or active_llm_pid.startswith("gateway_")
            ) and "llm" in active_provider.get("capability_groups", ["llm"]):
                persisted_sel = (
                    active_provider.get("selected_model_id")
                    or selected_models.get(active_llm_pid)
                    or llm_default.get("active_model_id")
                )
                self._apply_loaded_gateway_provider(active_provider, persisted_sel, llm_protocols)
                self.model_type = "third_party_gateway"
                self.api_section = None
            elif not self.gateway_configured:
                fallback_gateway = next(
                    (
                        item for item in providers
                        if isinstance(item, dict)
                        and (
                            item.get("source_type") == "third_party_gateway"
                            or str(item.get("provider_id", "")) == "third_party_gateway"
                            or str(item.get("provider_id", "")).startswith("gateway_")
                        )
                        and "llm" in item.get("capability_groups", [])
                    ),
                    None,
                )
                if fallback_gateway is not None:
                    fb_pid = str(fallback_gateway.get("provider_id", ""))
                    persisted_sel = fallback_gateway.get("selected_model_id") or selected_models.get(fb_pid)
                    self._apply_loaded_gateway_provider(fallback_gateway, persisted_sel, llm_protocols)
        except (OSError, ValueError, TypeError):
            pass
        self.social_accounts_state = load_social_accounts(self.social_accounts_path)
        self.social_account_id = self.social_accounts_state["current"]
        try:
            import json
            posts_path = self.social_posts_path
            if posts_path is None:
                posts_path = get_writable_data_dir() / "social_drafts" / "latest.json"
            saved_post = json.loads(posts_path.read_text(encoding="utf-8"))
            self.social_post = saved_post if isinstance(saved_post, dict) else None
            if self.social_post:
                self.social_platform = self.social_post.get("platform", self.social_platform)
                self.social_title = self.social_post.get("title", "")
                self.social_content = self.social_post.get("content", "")
                self.social_schedule = self.social_post.get("scheduled_at", self.social_schedule)
                self.social_account_id = self.social_post.get("account_id", self.social_account_id)
        except (OSError, ValueError, TypeError):
            pass

    def _load_project_narrative_style(self):
        import json
        try:
            data = json.loads(self.draft_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        self.main_character = data.get("main_character") if data.get("main_character") in {"Nam", "Nữ"} else "Nam"
        self.ending = data.get("ending") if data.get("ending") in {"Bad Ending", "Open Ending", "Good Ending"} else "Good Ending"
        try:
            saved_count = data.get("chapter_count", 10)
            self.chapter_count = int(saved_count) if not isinstance(saved_count, bool) and int(saved_count) >= 1 else 10
        except (TypeError, ValueError):
            self.chapter_count = 10
        saved_style = str(data.get("narrative_style", "third_person"))
        self.narrative_style = saved_style if saved_style in {"third_person", "first_person_healing"} else "third_person"
        saved_audio_mode = data.get("audio_role_mode")
        self.audio_role_mode = saved_audio_mode if saved_audio_mode in {"single", "multi"} else "multi"
        self.project_idea = str(data.get("project_idea", "") or "").strip()

    def save_project_idea(self, idea: str):
        self.project_idea = str(idea or "").strip()
        self._persist_script_draft()
        return self.project_idea

    def save_narrative_style(self, style: str):
        style = str(style or "").strip()
        if style not in {"third_person", "first_person_healing"}:
            style = "third_person"
        self.narrative_style = style
        self._persist_script_draft()
        return style

    def save_project_setting(self, key: str, value: Any):
        choices = {
            "main_character": {"Nam", "Nữ"},
            "ending": {"Bad Ending", "Open Ending", "Good Ending"},
            "audio_role_mode": {"single", "multi"},
        }
        if key in choices:
            value = value if value in choices[key] else {
                "main_character": "Nam", "ending": "Good Ending", "audio_role_mode": "multi"
            }[key]
        elif key == "chapter_count":
            try:
                value = int(value)
            except (TypeError, ValueError):
                value = 10
            if value < 1:
                value = 10
        else:
            raise ValueError(f"Cấu hình dự án không hỗ trợ: {key}")
        setattr(self, key, value)
        self._persist_script_draft()
        return value

    def _load_script_draft(self):
        import json
        source_path = self.draft_path
        try:
            data = json.loads(source_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            # A malformed implicit-project file is historical data: switch to a
            # fresh path instead of overwriting it when the user later saves.
            if self._implicit_project and source_path.exists():
                self._project_identity_mismatch = True
            return False
        if not isinstance(data, dict):
            if self._implicit_project:
                self._project_identity_mismatch = True
            return False
        saved_project_id = data.get("project_id")
        if ((saved_project_id and str(saved_project_id) != str(self.project_id))
                or (self._implicit_project and not saved_project_id)):
            # Legacy or mismatched chapter data is historical; never import it into
            # the active project or overwrite it when the new project is saved.
            self._foreign_project_chapters = [dict(chapter) for chapter in data.get("chapters", [])
                                              if isinstance(chapter, dict)]
            self._project_identity_mismatch = True
            return False
        saved_chapters = data.get("chapters")
        if isinstance(saved_chapters, list):
            self.chapters = []
            for chapter in saved_chapters:
                if not isinstance(chapter, dict) or not isinstance(chapter.get("script_text"), str):
                    continue
                normalized = dict(chapter)
                if self._is_placeholder_script(normalized.get("script_text")):
                    normalized["script_text"] = ""
                if self._chapter_has_generated_content(normalized) and not normalized.get("status"):
                    normalized["status"] = "draft"
                self.chapters.append(normalized)
        legacy_script = data.get("script_text")
        if isinstance(legacy_script, str) and legacy_script.strip().casefold() == "kịch bản mới":
            legacy_script = ""
        if not self.chapters and isinstance(legacy_script, str) and legacy_script:
            self.chapters = [{
                "chapter_index": 1, "script_text": legacy_script,
                "generation_request": data.get("generation_request", {}),
                "tts_config": data.get("tts_config", {}), "audio_path": data.get("audio_path", ""),
            }]
        self._active_project_source_path = source_path
        if not self.chapters:
            self._restore_preview_state(data)
            return False
        saved_number = data.get("selected_chapter_number")
        try:
            saved_number = int(saved_number) if saved_number is not None else None
        except (TypeError, ValueError):
            saved_number = None
        if saved_number is not None:
            match = next((index for index, item in enumerate(self.chapters)
                          if int(item.get("chapter_index", -1)) == saved_number), None)
            if match is None:
                self.selected_chapter_index = len(self.chapters)
                self.selected_chapter_number = saved_number
                self.generated_script_text = ""
                self.last_generation_request = {}
                self.last_tts_config = None
                self.voice_output_path = ""
                self._restore_preview_state(data)
                return True
            self.selected_chapter_index = match
            self.selected_chapter_number = saved_number
        else:
            self.selected_chapter_index = min(max(0, int(data.get("selected_chapter_index", 0))), len(self.chapters) - 1)
            chapter = self.chapters[self.selected_chapter_index]
            self.selected_chapter_number = int(chapter.get("chapter_index", self.selected_chapter_index + 1))
        chapter = self.chapters[self.selected_chapter_index]
        preview_chapter = data.get("preview_chapter_number")
        preview_data = chapter if preview_chapter is None or int(preview_chapter) == self.selected_chapter_number else {}
        if not preview_data:
            preview_data = data
        self._restore_preview_state(preview_data)
        self.generated_script_text = str(chapter.get("script_text", ""))
        request = chapter.get("generation_request", data.get("generation_request"))
        self.last_generation_request = request if isinstance(request, dict) else {"voice": self.voice_gender}
        config = chapter.get("tts_config", data.get("tts_config"))
        self.last_tts_config = config if isinstance(config, dict) else None
        self.voice_output_path = str(chapter.get("audio_path") or "")
        self.generation_status = f"Đã khôi phục {len(self.chapters)} chương từ ổ đĩa."
        self.script_step_status = "Hoàn tất"
        return True

    def _restore_preview_state(self, data: dict[str, Any]) -> None:
        self.preview_audio_path = ""
        self.preview_tts_mode = None
        self.preview_voice_signature = None
        self.preview_remainder_text = ""
        preview_path = Path(str(data.get("preview_audio_path") or "")).expanduser()
        try:
            valid = preview_path.is_file() and preview_path.stat().st_size > 0
        except OSError:
            valid = False
        if not valid:
            return
        self.preview_audio_path = str(preview_path.resolve())
        self.preview_tts_mode = data.get("preview_tts_mode")
        signature = data.get("preview_voice_signature")
        self.preview_voice_signature = signature if isinstance(signature, dict) else None
        self.preview_remainder_text = str(data.get("preview_remainder_text") or "")
        self.voice_preview_approved = False

    @staticmethod
    def _is_placeholder_script(text: Any) -> bool:
        normalized = str(text or "").strip().casefold()
        return not normalized or normalized == "kịch bản mới"

    @classmethod
    def _chapter_has_generated_content(cls, chapter: dict[str, Any]) -> bool:
        # Audio metadata cannot make an empty/placeholder chapter a generated
        # chapter. Step 1 must reuse that chapter's slot instead of skipping it.
        return not cls._is_placeholder_script(chapter.get("script_text"))

    @staticmethod
    def _safe_project_slug(value: Any) -> str:
        raw = str(value or "project").strip()
        slug = re.sub(r"[^A-Za-z0-9._-]+", "_", raw).strip("._-")
        return slug or "project"

    @staticmethod
    def _atomic_mirror_write(path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with temporary.open("wb") as handle:
                handle.write(data)
                handle.flush()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)

    def _mirror_chapter_text(self, chapter_number: int, text: str) -> None:
        try:
            target = (get_save_root() / self._safe_project_slug(self.project_id) / "chapters"
                      / f"chuong_{int(chapter_number):02d}.txt")
            self._atomic_mirror_write(target, str(text or "").encode("utf-8"))
        except (OSError, ValueError) as exc:
            _logger.warning("Không thể đồng bộ bản thảo Chương %s vào save/: %s", chapter_number, exc)

    def _mirror_voice_file(self, source: str | Path, chapter_number: int | None = None,
                           *, full_story: bool = False) -> Path | None:
        try:
            source_path = Path(source).expanduser()
            if not source_path.is_file() or source_path.stat().st_size <= 0:
                return None
            filename = "full_story.mp3" if full_story else f"chuong_{int(chapter_number):02d}.mp3"
            target = get_save_root() / self._safe_project_slug(self.project_id) / "voice" / filename
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
            try:
                with source_path.open("rb") as source_handle, temporary.open("wb") as target_handle:
                    shutil.copyfileobj(source_handle, target_handle)
                    target_handle.flush()
                temporary.replace(target)
            finally:
                temporary.unlink(missing_ok=True)
            return target
        except (OSError, ValueError) as exc:
            _logger.warning("Không thể đồng bộ voice vào save/: %s", exc)
            return None

    def _persist_script_draft(self):
        from src.backend.api_config_service import _atomic_write_json
        self.draft_path.parent.mkdir(parents=True, exist_ok=True)
        if not self._is_placeholder_script(self.generated_script_text):
            chapter_number = int(getattr(
                self, "selected_chapter_number", self.selected_chapter_index + 1
            ))
            # Resolve the record by its one-based chapter number, never by a
            # positional index that can drift when chapters have gaps/reordering.
            chapter_position = next(
                (position for position, item in enumerate(self.chapters)
                 if int(item.get("chapter_index", -1)) == chapter_number),
                None,
            )
            current = dict(self.chapters[chapter_position]) if chapter_position is not None else {}
            current.update({
                "chapter_index": chapter_number,
                "script_text": self.generated_script_text,
                "generation_request": self.last_generation_request or {},
                "tts_config": self.last_tts_config or {},
                "audio_path": current.get("audio_path", self.voice_output_path),
            })
            if self.preview_audio_path:
                current.update({
                    "preview_audio_path": self.preview_audio_path,
                    "preview_tts_mode": self.preview_tts_mode,
                    "preview_voice_signature": self.preview_voice_signature,
                    "preview_remainder_text": self.preview_remainder_text,
                })
            if chapter_position is None:
                self.chapters.append(current)
                chapter_position = len(self.chapters) - 1
            else:
                self.chapters[chapter_position] = current
            self.selected_chapter_index = chapter_position
            self._mirror_chapter_text(chapter_number, self.generated_script_text)
        _atomic_write_json(self.draft_path, {
            "project_id": self.project_id,
            "chapters": self.chapters,
            "selected_chapter_index": self.selected_chapter_index,
            "selected_chapter_number": getattr(self, "selected_chapter_number", self.selected_chapter_index + 1),
            # Legacy fields keep older builds and integrations able to reopen the active draft.
            "script_text": self.generated_script_text,
            "generation_request": self.last_generation_request or {},
            "tts_config": self.last_tts_config or {},
            "audio_path": self.voice_output_path,
            "preview_audio_path": self.preview_audio_path,
            "preview_chapter_number": getattr(self, "selected_chapter_number", 1),
            "preview_tts_mode": self.preview_tts_mode,
            "preview_voice_signature": self.preview_voice_signature,
            "preview_remainder_text": self.preview_remainder_text,
            "preview_chapter_number": getattr(self, "selected_chapter_number", 1),
            "main_character": self.main_character,
            "ending": self.ending,
            "chapter_count": self.chapter_count,
            "narrative_style": self.narrative_style,
            "audio_role_mode": self.audio_role_mode,
            "project_idea": self.project_idea,
        })
        return self.draft_path

    def create_new_project(self, project_id: str | None = None) -> Path:
        """Switch to an isolated empty project without altering historical files."""
        candidate = str(project_id or uuid.uuid4().hex).strip()
        if not candidate or Path(candidate).name != candidate or candidate in {".", ".."}:
            raise ValueError("Mã dự án không hợp lệ.")
        project_dir = self._projects_root / candidate
        if project_dir.exists() and any(project_dir.iterdir()):
            raise FileExistsError(f"Dự án {candidate} đã có dữ liệu; không ghi đè.")
        self._projects_root.mkdir(parents=True, exist_ok=True)
        self._active_project_pointer.write_text(
            __import__("json").dumps({"project_id": candidate}), encoding="utf-8")
        self._implicit_project = True
        self.project_id = candidate
        self.draft_path = project_dir / "chapters.json"
        self.main_character = "Nam"
        self.ending = "Good Ending"
        self.chapter_count = 10
        self.audio_role_mode = "multi"
        self.narrative_style = "third_person"
        self.project_idea = ""
        self.chapters = []
        self.selected_chapter_index = 0
        self.selected_chapter_number = 1
        self.selected_multi_chapter_indices = []
        self.generated_script_text = ""
        self.last_generation_request = None
        self.last_tts_config = None
        self.narrative_style = "third_person"
        self.voice_output_path = ""
        self.generation_status = "Dự án mới · chưa có chương nào được tạo."
        self.script_step_status = "Chưa chạy"
        self.tts_step_status = "Chưa chạy"
        self._active_project_source_path = None
        return self.draft_path

    def select_chapter(self, chapter_index: int) -> dict[str, Any]:
        if isinstance(chapter_index, bool) or not isinstance(chapter_index, int):
            raise ValueError("Chỉ số chương phải là số nguyên.")
        match = next((i for i, chapter in enumerate(self.chapters)
                      if int(chapter.get("chapter_index", -1)) == chapter_index), None)
        if match is None:
            if chapter_index < 1 or chapter_index > max(1, int(self.chapter_count)):
                raise ValueError(f"Không tìm thấy chương {chapter_index}.")
            if self.generated_script_text:
                current = next((chapter for chapter in self.chapters
                                if int(chapter.get("chapter_index", -1)) == self.selected_chapter_number), None)
                if current is not None:
                    current.update({"script_text": self.generated_script_text,
                                    "generation_request": self.last_generation_request or {},
                                    "tts_config": self.last_tts_config or {}})
            self.selected_chapter_number = chapter_index
            self.selected_chapter_index = sum(
                1 for chapter in self.chapters
                if int(chapter.get("chapter_index", 0)) < chapter_index
            )
            self.generated_script_text = ""
            self.last_generation_request = {}
            self.last_tts_config = None
            self.voice_output_path = ""
            self._restore_preview_state({})
            self.generation_status = f"Chương {chapter_index} chưa được tạo."
            self._persist_script_draft()
            return {"chapter_index": chapter_index, "script_text": "", "audio_path": ""}
        if self.generated_script_text:
            current = next((chapter for chapter in self.chapters
                            if int(chapter.get("chapter_index", -1)) == int(
                                getattr(self, "selected_chapter_number", self.selected_chapter_index + 1)
                            )), None)
            if current is not None:
                current.update({"script_text": self.generated_script_text,
                                "generation_request": self.last_generation_request or {},
                                "tts_config": self.last_tts_config or {},
                                "preview_audio_path": self.preview_audio_path,
                                "preview_tts_mode": self.preview_tts_mode,
                                "preview_voice_signature": self.preview_voice_signature,
                                "preview_remainder_text": self.preview_remainder_text})
        self.selected_chapter_index = match
        self.selected_chapter_number = chapter_index
        chapter = self.chapters[match]
        self._restore_preview_state(chapter)
        self.generated_script_text = str(chapter.get("script_text", ""))
        request = chapter.get("generation_request")
        self.last_generation_request = request if isinstance(request, dict) else {}
        config = chapter.get("tts_config")
        self.last_tts_config = config if isinstance(config, dict) else None
        self.voice_output_path = str(chapter.get("audio_path") or "")
        self.voice_preview_approved = False
        self.generation_status = f"Đang xem chương {chapter_index} / {len(self.chapters)}."
        self._persist_script_draft()
        return chapter

    def save_selected_chapter_text(self, text: str) -> None:
        if not (0 <= self.selected_chapter_index < len(self.chapters)):
            raise ValueError("Chưa chọn chương cần lưu.")
        self.generated_script_text = str(text or "")
        self._persist_script_draft()

    def chapter_selector_items(self, chapter_count: int | None = None) -> list[dict[str, Any]]:
        """Return exactly the configured chapter slots, annotating saved script/voice state."""
        count = int(self.chapter_count if chapter_count is None else chapter_count)
        if count < 1:
            return []
        by_number = {int(chapter.get("chapter_index", index + 1)): chapter
                     for index, chapter in enumerate(self.chapters)}
        items = []
        for number in range(1, count + 1):
            chapter = by_number.get(number, {})
            audio = Path(str(chapter.get("audio_path") or "")).expanduser()
            has_voice = audio.is_file() and audio.stat().st_size > 0
            has_script = self._chapter_has_generated_content(chapter)
            status = "Đã có voice" if has_voice else "Đã tạo" if has_script else "Chưa tạo"
            items.append({"chapter_index": number, "status": status, "chapter": chapter})
        return items

    def render_selected_chapter(self, *, service=None, output_dir=None):
        if not self._chapter_render_lock.acquire(blocking=False):
            raise RuntimeError("Một lượt render chương khác đang chạy; concurrency luôn bằng 1.")
        try:
            return self._render_selected_chapter_unlocked(service=service, output_dir=output_dir)
        finally:
            self._chapter_render_lock.release()

    def _render_selected_chapter_unlocked(self, *, service=None, output_dir=None):
        if not self.generated_script_text or not self.last_generation_request:
            raise RuntimeError("Chưa có kịch bản chương đang chọn để render.")
        if not (0 <= self.selected_chapter_index < len(self.chapters)):
            raise RuntimeError("Chương đang chọn chưa được tạo; không thể render voice.")
        self.last_tts_output_dir = output_dir if output_dir is not None else self.last_tts_output_dir
        chapter = self.chapters[self.selected_chapter_index]
        script = self.generated_script_text
        chapter_number = int(chapter.get("chapter_index", self.selected_chapter_index + 1))
        # Re-render the full active chapter directly; do not delete the previous audio file.
        config, _tts_provider = self._generation_config()
        request = {**self.last_generation_request, "_step": "voice", "script_text": script,
                   "chapter_index": chapter_number, "audio_mode": self.audio_role_mode}
        tts_config = dict(self.last_tts_config or {})
        tts_config.update({"mode": self.tts_mode, "language": self.tts_language,
                           "model": self.tts_model, "base_url": self.tts_url or "http://localhost:8000",
                           "default_voice": self.vieneu_default_voice,
                           "voice_map": dict(self.vieneu_voice_map), "role_mode": self.audio_role_mode,
                           "postprocess_preset": self.vieneu_preset})
        result = (service or self.generation_service)(config, request, tts_config=tts_config,
                                                       output_dir=output_dir or self.last_tts_output_dir)
        if not result.get("ok", True) or not result.get("audio_path"):
            raise RuntimeError(f"Render chương {chapter_number} không hoàn tất.")
        audio_path = Path(result["audio_path"]).expanduser().resolve()
        if not audio_path.is_file() or audio_path.stat().st_size <= 0:
            raise RuntimeError(f"Render chương {chapter_number} không tạo được file audio.")
        chapter["audio_path"] = str(audio_path)
        self.voice_output_path = str(audio_path)
        self._mirror_voice_file(audio_path, chapter_number)
        self._persist_script_draft()
        return {**result, "audio_path": str(audio_path), "chapter_index": chapter_number}

    def request_stop_after_current_chapter(self) -> None:
        """Finish the in-flight chapter and stop before starting another one."""
        self._stop_chapter_batch.set()

    def render_chapters(self, chapter_indices: list[int] | None = None, *, service=None,
                        output_dir=None, combine: bool = False, skip_rendered: bool = False,
                        progress_callback=None):
        """Render at most one chapter at a time and persist each completed file immediately."""
        if not self._chapter_render_lock.acquire(blocking=False):
            raise RuntimeError("Đang có một lượt render chương khác; concurrency luôn bằng 1.")
        stop_requested_before_start = self._stop_chapter_batch.is_set()
        self._stop_chapter_batch = threading.Event()
        if stop_requested_before_start:
            self._stop_chapter_batch.set()
        try:
            selected = sorted(set(chapter_indices if chapter_indices is not None else [
                item["chapter_index"] for item in self.chapter_selector_items(self.chapter_count)
                if item["chapter"].get("script_text")
            ]))
            results, errors, skipped = [], [], []
            old_number = getattr(self, "selected_chapter_number", None)
            if old_number is None and 0 <= self.selected_chapter_index < len(self.chapters):
                old_number = int(self.chapters[self.selected_chapter_index].get("chapter_index", self.selected_chapter_index + 1))
            for position, chapter_number in enumerate(selected, start=1):
                chapter = next((item for item in self.chapters
                                if int(item.get("chapter_index", -1)) == chapter_number), None)
                if chapter is None or not chapter.get("script_text"):
                    errors.append({"chapter_index": chapter_number, "error": "Chưa có bản thảo chương."})
                    continue
                existing = Path(str(chapter.get("audio_path") or "")).expanduser()
                if self._stop_chapter_batch.is_set():
                    break
                has_valid_audio = existing.is_file() and existing.stat().st_size > 0
                already_rendered = has_valid_audio or str(chapter.get("status", "")).strip().casefold() == "rendered"
                if skip_rendered and already_rendered:
                    skipped.append(chapter_number)
                    skip_reason = "đã có file render hợp lệ" if has_valid_audio else "status=rendered"
                    _logger.info("Bỏ qua Chương %d (%s)", chapter_number, skip_reason)
                    if progress_callback:
                        progress_callback({"chapter_index": chapter_number, "position": position, "total": len(selected),
                                           "completed": len(results), "errors": len(errors), "skipped": len(skipped),
                                           "skip_reason": skip_reason, "state": "skipped"})
                    continue
                if self._stop_chapter_batch.is_set():
                    break
                chapter_started = time.monotonic()
                char_count = len(str(chapter.get("script_text") or ""))
                chapter_error = None
                if progress_callback:
                    progress_callback({"chapter_index": chapter_number, "position": position, "total": len(selected),
                                       "completed": len(results), "errors": len(errors), "skipped": len(skipped),
                                       "char_count": char_count, "state": "running"})
                _logger.info("Render tuần tự chương %d/%d (concurrency=1)", position, len(selected))
                try:
                    self.select_chapter(chapter_number)
                    rendered = self._render_selected_chapter_unlocked(service=service, output_dir=output_dir)
                    results.append(rendered)
                except Exception as exc:
                    chapter_error = str(exc)
                    errors.append({"chapter_index": chapter_number, "error": chapter_error})
                    _logger.exception("Render chương %d thất bại", chapter_number)
                finally:
                    if old_number is not None:
                        try:
                            self.select_chapter(int(old_number))
                        except ValueError:
                            pass
                elapsed = time.monotonic() - chapter_started
                # The generator has already closed chunk files. Release per-chapter objects before continuing.
                import gc
                gc.collect()
                if progress_callback:
                    progress_callback({"chapter_index": chapter_number, "position": position, "total": len(selected),
                                       "completed": len(results), "errors": len(errors), "skipped": len(skipped),
                                       "char_count": char_count, "elapsed_seconds": elapsed,
                                       "error": chapter_error,
                                       "state": "stopped" if self._stop_chapter_batch.is_set() else "complete"})
                if self._stop_chapter_batch.is_set():
                    break
            combined_path = None
            if combine:
                all_audio = []
                combined_chapters = []
                for chapter_number in selected:
                    chapter = next((item for item in self.chapters
                                    if int(item.get("chapter_index", -1)) == chapter_number), None)
                    path = Path(str((chapter or {}).get("audio_path") or "")).expanduser()
                    if path.is_file() and path.stat().st_size > 0:
                        all_audio.append(path.resolve())
                        combined_chapters.append(chapter_number)
                if all_audio:
                    from src.backend.audio_generation_service import _concat_chapter_audio_paths
                    destination = Path(output_dir or self.last_tts_output_dir or get_writable_data_dir() / "audio")
                    destination.mkdir(parents=True, exist_ok=True)
                    if len(combined_chapters) == 1:
                        chapter_group = f"ch{combined_chapters[0]}"
                    elif combined_chapters == list(range(combined_chapters[0], combined_chapters[-1] + 1)):
                        chapter_group = f"ch{combined_chapters[0]}-{combined_chapters[-1]}"
                    else:
                        chapter_group = "_".join(f"{number}" for number in combined_chapters)
                        chapter_group = f"ch{chapter_group}"
                    combined_path = destination / f"full_story_{chapter_group}_{uuid.uuid4().hex}.mp3"
                    _concat_chapter_audio_paths(all_audio, combined_path)
                    self._mirror_voice_file(combined_path, full_story=True)
            return {"ok": not errors, "chapters": results, "skipped": skipped, "errors": errors,
                    "stopped": self._stop_chapter_batch.is_set(),
                    "combined_audio_path": str(combined_path) if combined_path else None}
        finally:
            self._stop_chapter_batch.clear()
            self._chapter_render_lock.release()

    def scan_legacy_drafts(self, folder: str | Path) -> list[dict[str, Any]]:
        """Read supported old draft files without copying, renaming, or modifying them."""
        root = Path(folder).expanduser().resolve()
        if not root.is_dir():
            raise ValueError("Thư mục bản thảo không tồn tại hoặc không thể truy cập.")
        entries: list[dict[str, Any]] = []
        for path in sorted(root.iterdir(), key=lambda item: item.name.casefold()):
            if not path.is_file() or path.suffix.casefold() not in {".txt", ".md", ".json"}:
                continue
            try:
                raw = path.read_text(encoding="utf-8")
                payloads: list[tuple[str, str, int | None]] = []
                if path.suffix.casefold() == ".json":
                    data = __import__("json").loads(raw)
                    chapters = data.get("chapters") if isinstance(data, dict) else data if isinstance(data, list) else None
                    if isinstance(chapters, list):
                        for position, chapter in enumerate(chapters, 1):
                            if isinstance(chapter, dict):
                                text = str(chapter.get("script_text") or chapter.get("text") or "").strip()
                                if text:
                                    chapter_number = chapter.get("chapter_index", position)
                                    payloads.append((str(chapter_number), text, position))
                    if not payloads and isinstance(data, dict):
                        text = str(data.get("script_text") or data.get("text") or "").strip()
                        if text:
                            payloads.append((path.name, text, None))
                else:
                    text = raw.strip()
                    if text:
                        payloads.append((path.name, text, None))
                for label, text, chapter_index in payloads:
                    item_id = f"{path.resolve()}::{chapter_index if chapter_index is not None else 'file'}"
                    display_name = f"{path.name} · Chương {label}" if chapter_index is not None else path.name
                    entries.append({"id": item_id, "path": str(path), "name": display_name,
                                    "text": text, "chapter_index": chapter_index})
            except (OSError, ValueError, TypeError, UnicodeError):
                _logger.warning("Bỏ qua bản thảo cũ không đọc được: %s", path.name)
        self.legacy_draft_directory = str(root)
        self.legacy_drafts = entries
        return entries

    @staticmethod
    def split_legacy_draft_by_chapter(entry: dict[str, Any]) -> list[dict[str, Any]]:
        """Split a text draft only at standalone 'Chương X' / 'Chapter X' headings."""
        text = str(entry.get("text", ""))
        heading = re.compile(r"(?im)^\s*(?:#{1,6}\s*)?(?:chương|chapter)\s+([0-9]+|[ivxlcdm]+)\b[^\r\n]*$")
        matches = list(heading.finditer(text))
        if len(matches) < 2:
            return [dict(entry)]
        pieces = []
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
            content_start = match.start()
            if index == 0 and text[:match.start()].strip():
                content_start = 0
            content = text[content_start:end].strip()
            if not content:
                continue
            chapter_label = match.group(1)
            pieces.append({**entry, "id": f"{entry.get('id', entry.get('path'))}::split-{index + 1}",
                           "name": f"{Path(entry['path']).name} · Chương {chapter_label}",
                           "text": content, "chapter_index": index + 1})
        return pieces or [dict(entry)]

    def legacy_draft_render_items(self, *, split_by_chapter: bool = False) -> list[dict[str, Any]]:
        items = []
        for entry in self.legacy_drafts:
            if split_by_chapter and entry.get("chapter_index") is None:
                items.extend(self.split_legacy_draft_by_chapter(entry))
            else:
                items.append(dict(entry))
        return items

    def render_legacy_drafts(self, paths: list[str | Path], *, service=None, output_dir=None,
                             split_by_chapter: bool = False) -> list[dict[str, Any]]:
        """Serialize legacy rendering with active-project TTS requests."""
        if not self._chapter_render_lock.acquire(blocking=False):
            raise RuntimeError("Một lượt render khác đang chạy; concurrency luôn bằng 1.")
        try:
            return self._render_legacy_drafts_unlocked(
                paths, service=service, output_dir=output_dir, split_by_chapter=split_by_chapter)
        finally:
            self._chapter_render_lock.release()

    def _render_legacy_drafts_unlocked(self, paths: list[str | Path], *, service=None, output_dir=None,
                                       split_by_chapter: bool = False) -> list[dict[str, Any]]:
        """Render selected legacy file/chapter IDs to an independent output folder."""
        selected = {str(path) for path in paths}
        entries = [item for item in self.legacy_draft_render_items(split_by_chapter=split_by_chapter)
                   if str(item.get("id")) in selected]
        selected_paths = {str(Path(path).expanduser().resolve()) for path in paths
                          if "::" not in str(path)}
        entries.extend(item for item in self.legacy_draft_render_items(split_by_chapter=split_by_chapter)
                       if str(Path(item["path"]).resolve()) in selected_paths
                       and str(item.get("id")) not in {str(chosen.get("id")) for chosen in entries})
        if not entries:
            raise ValueError("Hãy quét thư mục và chọn ít nhất một bản thảo hợp lệ.")
        config, provider = self._generation_config()
        destination = Path(output_dir or get_writable_data_dir() / "legacy_voice").expanduser().resolve()
        source_roots = [Path(item["path"]).resolve().parent for item in entries]
        if any(destination == root or destination.is_relative_to(root) or root.is_relative_to(destination)
               for root in source_roots):
            raise ValueError("Thư mục xuất voice phải tách biệt với thư mục bản thảo gốc.")
        destination.mkdir(parents=True, exist_ok=True)
        rendered = []
        for index, item in enumerate(entries, 1):
            chapter_number = index
            result = (service or self.generation_service)(
                config, {"_step": "voice", "script_text": item["text"], "chapter_index": chapter_number,
                         "voice": self.voice_gender},
                tts_config={"provider": provider, "mode": self.tts_mode, "language": self.tts_language,
                            "model": self.tts_model, "base_url": self.tts_url or "http://localhost:8000",
                            "default_voice": self.vieneu_default_voice, "voice_map": dict(self.vieneu_voice_map),
                            "postprocess_preset": self.vieneu_preset}, output_dir=destination)
            audio_path = Path(result.get("audio_path", "")).expanduser().resolve()
            if not result.get("ok", True) or not audio_path.is_file() or audio_path.stat().st_size <= 0:
                raise RuntimeError(f"Không tạo được voice cho {item['name']}.")
            if audio_path == Path(item["path"]).resolve():
                raise RuntimeError("Đường dẫn audio không được trùng với bản thảo gốc.")
            rendered.append({"source_path": item["path"], "audio_path": str(audio_path), "name": item["name"]})
        return rendered

    def _load_audio_preferences(self):
        import json
        path = self.audio_preferences_path or get_audio_preferences_path()
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError, TypeError):
            return {}

    def save_audio_preferences(self, *, voice=None, language=None, mode=None, audio_role_mode=None,
                               vieneu_base_url=None, vieneu_voice_map=None, vieneu_default_voice=None, vieneu_preset=None, vieneu_model=None):
        import json
        from src.backend.api_config_service import _atomic_write_json
        if voice is not None: self.voice_gender = str(voice)
        if audio_role_mode is not None:
            self.audio_role_mode = str(audio_role_mode) if str(audio_role_mode) in {"single", "multi"} else "multi"
            self._persist_script_draft()
        if language is not None: self.tts_language = str(language)
        if vieneu_base_url is not None:
            self.vieneu_url = str(vieneu_base_url).strip() or "http://localhost:8000"
            if mode == "vieneu" or self.tts_mode == "vieneu":
                self.tts_url = self.vieneu_url
        if vieneu_model is not None:
            self.vieneu_model = str(vieneu_model).strip() or "vieneu-tts"
        if mode == "custom" and self.tts_mode != "custom" and not self.tts_provider_id:
            self.tts_custom_url = ""
            self.tts_custom_model = "tts-1"
        if mode is not None:
            self.tts_mode = str(mode) if str(mode) in {"vieneu", "gtts", "custom"} else "vieneu"
            if self.tts_mode in {"vieneu", "gtts"}:
                self.tts_url = self.vieneu_url
                self.tts_model = self.vieneu_model
            elif self.tts_mode == "custom":
                self.tts_url = self.tts_custom_url
                self.tts_model = self.tts_custom_model
        # Keep a saved custom provider available for switching back later.
        self.tts_configured = bool(self.vieneu_url) if self.tts_mode == "vieneu" else bool(self.tts_provider_id)
        if vieneu_voice_map is not None: self.vieneu_voice_map = dict(vieneu_voice_map)
        if vieneu_default_voice is not None: self.vieneu_default_voice = str(vieneu_default_voice)
        if vieneu_preset is not None: self.vieneu_preset = str(vieneu_preset)
        path = Path(self.audio_preferences_path or get_audio_preferences_path())
        data = {"voice": self.voice_gender, "language": self.tts_language, "mode": self.tts_mode,
                "vieneu_base_url": self.vieneu_url, "vieneu_voice_map": self.vieneu_voice_map,
                "vieneu_default_voice": self.vieneu_default_voice, "vieneu_preset": self.vieneu_preset,
                "vieneu_model": self.vieneu_model, "audio_role_mode": self.audio_role_mode,
                "genres": list(self.available_genres),
                "main_genre": self.main_genre,
                "selected_secondary_genres": [name for name in self.genres if name.casefold() != (self.main_genre or "").casefold()]}
        _atomic_write_json(path, data)
        self.audio_preferences = data
        return data

    def save_image_api_settings(self, mode, *, provider, base_url, api_key, model, aspect_ratio, size=""):
        """Save an image API profile outside the shared LLM/TTS provider contract."""
        result = persist_image_api_config(
            mode, provider=provider, base_url=base_url, api_key=api_key, model=model,
            aspect_ratio=aspect_ratio, size=size, config_path=self.api_config_path,
        )
        if result.get("ok"):
            self.image_api_configs = load_image_api_configs(config_path=self.api_config_path)
        return result

    def select_image_api_mode(self, mode):
        """Persist the active image provider mode without changing LLM selection."""
        if not set_active_image_api_mode(mode, config_path=self.api_config_path):
            return False
        self.image_api_configs = load_image_api_configs(config_path=self.api_config_path)
        return True

    def save_aux_api(self, kind, *, url, model, secret_ref, config_path=None):
        """Persist social metadata separately and route legacy image calls to image namespace."""
        if kind == "image":
            result = persist_image_api_config(
                "third_party", provider="openai_compatible", base_url=str(url).strip(),
                api_key=str(secret_ref).strip(), model=str(model).strip(), aspect_ratio="16:9",
                config_path=config_path or self.api_config_path,
            )
            if result.get("ok"):
                self.image_api_configs = load_image_api_configs(config_path=config_path or self.api_config_path)
            return result
        from src.backend.api_config_service import save_api_provider
        groups = {"social": "assistant_chat"}
        if kind not in groups: raise ValueError("Nhóm API không hợp lệ.")
        group = groups[kind]
        provider_id = "desktop_social_api"
        label = "MXH · đăng bài"
        result = save_api_provider({"provider_id": provider_id, "display_name": label,
            "vendor": "custom_social", "source_type": "third_party_gateway", "base_url": str(url).strip(),
            "capability_groups": [group], "auth": {"secret_ref": str(secret_ref).strip(), "auth_scheme": "bearer"},
            "models": [{"model_id": str(model).strip(), "capability_group": group, "roles": ["assistant"]}],
            "priority": 3, "enabled": True}, config_path=config_path or self.api_config_path)
        if not result.get("ok"):
            return {"ok": False, "error": result.get("error", "Không lưu được cấu hình API.")}
        return result

    def select_account(self, name, *, path=None):
        value = str(name).strip()
        if not value: raise ValueError("Tên account không được để trống")
        if value not in self.account_names: self.account_names.append(value)
        self.account_name = value
        self.account_state = save_accounts(self.account_names, value, path=path or self.account_config_path)
        self.gateway_account_name = value
        self.gateway_provider_id = "gateway_" + account_key(value)
        self._load_account_api_settings()
        return value

    def _load_account_api_settings(self):
        """Reload the selected account's provider metadata from durable config."""
        import json
        self.official_configured = False
        self.gateway_configured = False
        self.official_secret_ref = ""
        self.gateway_secret_ref = ""
        self.gateway_url = self.gateway_model = ""
        try:
            config_file = self.api_config_path or get_writable_config_path()
            configured = json.loads(config_file.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return
        ui_meta = load_provider_ui_meta(config_file)
        selected_models = ui_meta.get("selected_models", {})
        custom_by_vendor = ui_meta.get("custom_models", {})
        llm_protocols = ui_meta.get("llm_protocols", {})
        defaults = configured.get("group_defaults", {}) if isinstance(configured.get("group_defaults"), dict) else {}
        llm_default = defaults.get("llm", {}) if isinstance(defaults.get("llm"), dict) else {}
        for provider in configured.get("providers", []):
            pid = str(provider.get("provider_id", ""))
            default_sel = llm_default.get("active_model_id") if llm_default.get("active_provider_id") == pid else None
            persisted_sel = provider.get("selected_model_id") or selected_models.get(pid) or default_sel
            if (
                pid == self.gateway_provider_id
                or (self.account_name == "Default" and pid == "third_party_gateway")
            ):
                self.gateway_configured = True
                self.gateway_provider_id = pid
                self.gateway_secret_ref = provider.get("auth", {}).get("secret_ref", "")
                self.gateway_url = provider.get("base_url", "")
                self.gateway_protocol = llm_protocols.get(pid, "anthropic_messages" if str(self.gateway_url).rstrip("/").lower().endswith("/messages") else "openai_chat_completions")
                models = provider.get("models", [])
                self.gateway_model = str(persisted_sel or (models[0].get("model_id", "") if models else ""))
            elif pid.startswith("official_"):
                vendor = provider.get("vendor")
                llm_name = next((name for name, meta in official_llms().items() if meta["vendor"] == vendor), None)
                suffix = "" if self.account_name == "Default" else "_" + account_key(self.account_name)
                if llm_name and pid == f"official_{vendor}{suffix}":
                    self.official_configured = True
                    self.official_secret_ref = provider.get("auth", {}).get("secret_ref", "")
                    self.official_llm = llm_name
                    self.official_model = self.official_catalog[llm_name]["models"][0]
                    models = list(provider.get("models", []))
                    custom_set = set(custom_by_vendor.get(vendor, []))
                    annotated_models = [
                        {**m, "is_custom": True} if isinstance(m, dict) and str(m.get("model_id") or "") in custom_set else m
                        for m in models
                    ]
                    model_ids = normalize_official_model_ids(vendor, annotated_models)
                    if model_ids:
                        known = self.official_catalog[llm_name]["models"]
                        known.extend(model for model in model_ids if model not in known)
                        self.official_model = str(persisted_sel or model_ids[0])
                        if self.official_model not in known: self.official_model = model_ids[0]

    def _resolve_gateway_account_name(self, provider: dict[str, Any]) -> str:
        pid = str(provider.get("provider_id", ""))
        if pid == "third_party_gateway":
            return "Default"
        key = pid.removeprefix("gateway_")
        matched = next((name for name in self.account_names if account_key(name) == key), None)
        if matched:
            return matched
        display_name = str(provider.get("display_name") or "").strip()
        if display_name.startswith("Gateway · "):
            candidate = display_name.removeprefix("Gateway · ").strip()
            if candidate:
                if candidate not in self.account_names:
                    self.account_names.append(candidate)
                return candidate
        return self.account_name

    def _apply_loaded_gateway_provider(self, provider: dict[str, Any], persisted_sel: Any, llm_protocols: dict[str, Any]) -> None:
        pid = str(provider.get("provider_id", ""))
        self.gateway_configured = True
        self.gateway_provider_id = pid
        self.gateway_account_name = self._resolve_gateway_account_name(provider)
        auth = provider.get("auth", {})
        self.gateway_secret_ref = auth.get("secret_ref", "") if isinstance(auth, dict) else ""
        self.gateway_url = str(provider.get("base_url", ""))
        self.gateway_protocol = llm_protocols.get(
            pid,
            "anthropic_messages" if self.gateway_url.rstrip("/").lower().endswith("/messages") else "openai_chat_completions",
        )
        models = provider.get("models", [])
        self.gateway_model = str(persisted_sel or (models[0].get("model_id", "") if models and isinstance(models[0], dict) else ""))

    def _load_gateway_provider_settings(self) -> None:
        """Reload only the currently selected gateway account's saved metadata."""
        import json
        self.gateway_configured = False
        self.gateway_secret_ref = ""
        self.gateway_url = ""
        self.gateway_model = ""
        self.gateway_protocol = "openai_chat_completions"
        try:
            config_file = self.api_config_path or get_writable_config_path()
            configured = json.loads(config_file.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return
        ui_meta = load_provider_ui_meta(config_file)
        selected_models = ui_meta.get("selected_models", {})
        llm_protocols = ui_meta.get("llm_protocols", {})
        defaults = configured.get("group_defaults", {}) if isinstance(configured.get("group_defaults"), dict) else {}
        llm_default = defaults.get("llm", {}) if isinstance(defaults.get("llm"), dict) else {}
        target_pid = getattr(self, "gateway_provider_id", "gateway_" + account_key(self.gateway_account_name))
        for provider in configured.get("providers", []):
            if not isinstance(provider, dict):
                continue
            pid = str(provider.get("provider_id", ""))
            if pid == target_pid or (self.gateway_account_name == "Default" and pid == "third_party_gateway"):
                default_sel = llm_default.get("active_model_id") if llm_default.get("active_provider_id") == pid else None
                persisted_sel = provider.get("selected_model_id") or selected_models.get(pid) or default_sel
                self._apply_loaded_gateway_provider(provider, persisted_sel, llm_protocols)
                return

    def save_gateway_account(self, name, *, path=None):
        value = str(name).strip()
        if not value: raise ValueError("Tên account API bên thứ 3 không được để trống")
        self.gateway_account_name = value
        if value not in self.account_names: self.account_names.append(value)
        # Each named gateway account maps to an independent provider id.
        self.gateway_provider_id = "gateway_" + account_key(value)
        self.account_state = save_accounts(self.account_names, self.account_name, path=path or self.account_config_path)
        self.account_state = load_accounts(path=path or self.account_config_path)
        self.account_names = self.account_state["accounts"]
        self._load_gateway_provider_settings()
        return value

    def rename_account(self, old_name, new_name, *, path=None):
        from src.backend.account_service import rename_account
        self.account_state = rename_account(old_name, new_name, path=path or self.account_config_path)
        self.account_names = self.account_state["accounts"]
        self.account_name = self.account_state["current"]
        self.gateway_account_name = self.account_name
        self.gateway_provider_id = "gateway_" + account_key(self.account_name)
        self._load_account_api_settings()
        return self.account_state

    def _generation_config(self):
        import json
        if self.model_type == "official":
            provider_id = "official_" + official_llms()[self.official_llm]["vendor"]
            if self.account_name != "Default": provider_id += "_" + account_key(self.account_name)
            model = self.official_model
        else:
            provider_id, model = getattr(self, "gateway_provider_id", "third_party_gateway"), self.gateway_model
        config_path = self.api_config_path or get_writable_config_path()
        try:
            saved = json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            raise RuntimeError("Không tìm thấy cấu hình API đã lưu; lưu account và API trước khi chạy thử.") from None
        provider = next((dict(item) for item in saved.get("providers", []) if item.get("provider_id") == provider_id), None)
        if provider is None and self.model_type == "official":
            raise RuntimeError(
                f"Bước 1: chưa cấu hình API chính hãng cho {self.official_llm} ({provider_id}) "
                f"trên account '{self.account_name}'. Hãy lưu API key/secret_ref cho {self.official_llm} trước khi chạy."
            )
        if provider is None:
            raise RuntimeError("Bước 1: không tìm thấy provider LLM cho account đang chọn. Lưu API trước khi chạy thử.")
        if self.model_type == "official":
            auth = provider.get("auth") if isinstance(provider.get("auth"), dict) else {}
            if not str(auth.get("secret_ref") or "").strip():
                raise RuntimeError(
                    f"Bước 1: provider chính hãng {self.official_llm} ({provider_id}) "
                    f"chưa có secret_ref hợp lệ trên account '{self.account_name}'."
                )
        from src.backend.api_config_service import get_llm_protocol
        provider["llm_protocol"] = get_llm_protocol(str(provider.get("provider_id", provider_id)), config_path=config_path) or (
            "anthropic_messages" if str(provider.get("base_url", "")).rstrip("/").lower().endswith("/messages")
            else "openai_chat_completions"
        )
        tts_provider = next((item for item in saved.get("providers", []) if item.get("provider_id") == self.tts_provider_id and "tts" in item.get("capability_groups", [])), None) if self.tts_provider_id else None
        settings = get_llm_settings(str(provider.get("provider_id", provider_id)), model, config_path=config_path)
        if settings:
            self.llm_effort = str(settings.get("effort", "") or "")
            self.llm_connect_timeout = int(settings.get("connect_timeout", 20) or 20)
            self.llm_read_timeout_override = settings.get("read_timeout")
            self.llm_max_tokens_override = settings.get("max_tokens")
            self.llm_stream = bool(settings.get("stream", True))
        else:
            self.llm_effort = ""
            self.llm_connect_timeout = 20
            self.llm_read_timeout_override = None
            self.llm_max_tokens_override = None
            self.llm_stream = True
        return {"provider": provider, "model": model, "llm_settings": settings}, tts_provider

    def generate_audio(self, *, genres=None, character=None, ending=None, chapter_count=None, voice=None, service=None, output_dir=None):
        return self.run_script_step(genres=genres, character=character, ending=ending, chapter_count=chapter_count,
                                    voice=voice, service=service, output_dir=output_dir)

    def run_script_batch(self, *, chapter_count=None, genres=None, character=None, ending=None, voice=None,
                         resume=False, service=None, output_dir=None, chapter_completed_callback=None,
                         chapter_started_callback=None):
        """Generate chapters in order, persisting each draft before notifying the UI."""
        total = int(chapter_count if chapter_count is not None else self.chapter_count)
        if total < 1:
            raise ValueError("Số chương phải là số nguyên từ 1 trở lên.")
        self._persist_script_draft()
        completed = []
        skipped = []
        for chapter_number in range(1, total + 1):
            if self._stop_chapter_batch.is_set():
                break
            existing = next((chapter for chapter in self.chapters
                             if int(chapter.get("chapter_index", -1)) == chapter_number), None)
            if resume and existing is not None and self._chapter_has_generated_content(existing):
                skipped.append(chapter_number)
                _logger.info("Bỏ qua Chương %d (đã có kịch bản)", chapter_number)
                if self._stop_chapter_batch.is_set():
                    break
                continue
            self.select_chapter(chapter_number)
            if callable(chapter_started_callback):
                chapter_started_callback({"chapter_index": chapter_number, "total": total})
            chapter_started = time.monotonic()
            try:
                def notify_completed():
                    chapter_text = str(self.generated_script_text or "")
                    chapter_result = {
                        "chapter_index": chapter_number,
                        "script_text": chapter_text,
                        "char_count": len(chapter_text),
                        "elapsed_seconds": time.monotonic() - chapter_started,
                    }
                    completed.append(chapter_result)
                    if callable(chapter_completed_callback):
                        chapter_completed_callback(dict(chapter_result))

                self.run_script_step(
                    genres=genres, character=character, ending=ending,
                    chapter_count=total, voice=voice, service=service, output_dir=output_dir,
                    chapter_completed_callback=notify_completed, batch_stop_event=self._stop_chapter_batch,
                )
            except Exception as exc:
                self.script_step_status = "Thất bại"
                raise RuntimeError(f"Tạo kịch bản Chương {chapter_number} thất bại: {exc}") from exc
            if self._stop_chapter_batch.is_set():
                break
        return {
            "ok": True,
            "chapters": completed,
            "skipped": skipped,
            "stopped": self._stop_chapter_batch.is_set(),
        }

    @staticmethod
    def _chapter_continuity_context(chapters: list[dict[str, Any]], chapter_index: int) -> dict[str, Any]:
        """Freeze chapter 1 as canon and collect every available prior chapter."""
        if chapter_index < 2:
            return {}
        prior = sorted(
            (item for item in chapters
             if isinstance(item, dict)
             and str(item.get("chapter_index", "")).isdigit()
             and 1 <= int(item["chapter_index"]) < chapter_index
             and isinstance(item.get("script_text"), str)
             and item["script_text"].strip()),
            key=lambda item: int(item["chapter_index"]),
        )
        first = next((item for item in prior if int(item.get("chapter_index", 0) or 0) == 1), None)
        if first is None:
            raise RuntimeError("Không thể nối chương: thiếu bản thảo Chương 1 để khóa Story Bible.")
        expected = list(range(1, chapter_index))
        actual = [int(item.get("chapter_index", 0) or 0) for item in prior]
        missing = [index for index in expected if index not in actual]
        if missing:
            raise RuntimeError(
                "Không thể nối chương: cần hoàn tất các chương trước trước khi viết tiếp (thiếu "
                + ", ".join(str(index) for index in missing) + ")."
            )

        def chapter_source(item: dict[str, Any]) -> dict[str, Any]:
            request = item.get("generation_request")
            request = dict(request) if isinstance(request, dict) else {}
            existing_bible = request.get("story_bible")
            return {
                "chapter_index": int(item.get("chapter_index", 0) or 0),
                "generation_request": request,
                "story_bible": existing_bible if isinstance(existing_bible, (dict, list, str)) else None,
                "script_text": item["script_text"],
            }

        locked_first = chapter_source(first)
        story_bible = {
            "locked_from_chapter_1": locked_first,
            "locked_fields": [
                "tên nhân vật", "xưng hô", "địa danh", "mốc thời gian/ngày tháng", "đạo cụ quan trọng",
            ],
        }
        completed_beats = []
        for item in prior:
            request = item.get("generation_request")
            beats = request.get("beats", []) if isinstance(request, dict) else []
            completed_beats.append({
                "chapter_index": int(item.get("chapter_index", 0) or 0),
                "beats": list(beats) if isinstance(beats, (list, tuple)) else [],
                # The complete text is the authoritative record when an outline
                # beat is absent or differs from what the chapter actually did.
                "completed_chapter_text": item["script_text"],
            })
        previous_text = str(prior[-1]["script_text"])
        paragraphs = [part.strip() for part in re.split(r"\n\s*\n", previous_text) if part.strip()]
        hook = paragraphs[-1] if paragraphs else previous_text[-1200:]
        if len(hook) > 2400:
            sentences = [part.strip() for part in re.split(r"(?<=[.!?…])\s+", hook) if part.strip()]
            hook = " ".join(sentences[-3:]) if sentences else hook[-1200:]
        return {
            "story_bible": story_bible,
            "completed_beats": completed_beats,
            "previous_chapter_hook": hook,
        }

    def run_script_step(self, *, genres=None, character=None, ending=None, chapter_count=None, voice=None, service=None, output_dir=None, chapter_completed_callback=None, batch_stop_event=None):
        chosen_genres = list(genres if genres is not None else self.genres)
        unique_genres = []
        seen_genres = set()
        for item in chosen_genres:
            if isinstance(item, str) and item.strip() and item.strip().casefold() not in seen_genres:
                seen_genres.add(item.strip().casefold())
                unique_genres.append(item.strip())
        chosen_genres = unique_genres
        if genres is None and self.main_genre:
            chosen_genres = [self.main_genre] + [item for item in chosen_genres if item.casefold() != self.main_genre.casefold()]
        elif genres is not None and chosen_genres:
            self.main_genre = chosen_genres[0]
            self.genres = list(chosen_genres)
        count = chapter_count if chapter_count is not None else self.chapter_count
        issues = []
        if not chosen_genres: issues.append("Chọn ít nhất một thể loại.")
        try:
            if int(count) < 1: raise ValueError
        except (TypeError, ValueError): issues.append("Số chương phải là số nguyên từ 1 trở lên.")
        if self.model_type == "official":
            if not self.official_configured and not self.official_secret_ref: issues.append("API chính hãng chưa được lưu cấu hình.")
        else:
            if not self.gateway_url or not self.gateway_model: issues.append("API bên thứ 3 cần URL và model.")
            if not self.gateway_configured and not self.gateway_secret_ref: issues.append("API bên thứ 3 chưa được lưu cấu hình.")
        if issues:
            raise RuntimeError("Bước 1: " + " ".join(issues))
        provider_config, tts_provider = self._generation_config()
        provider_id = str(provider_config.get("provider", {}).get("provider_id", ""))
        provider_name = str(provider_config.get("provider", {}).get("display_name") or provider_id)
        model_name = str(provider_config.get("model") or "")
        effort_label = self.llm_effort or "Mặc định"
        log_cb = getattr(self, "log_callback", None)

        def _emit_step1_log(level: str, msg: str) -> None:
            _logger.log(getattr(logging, {"INFO": "INFO", "WARN": "WARNING", "ERROR": "ERROR"}.get(level, "INFO")), "%s", msg)
            if callable(log_cb):
                log_cb(level, msg)

        _emit_step1_log("INFO", f"Bước 1 bắt đầu · provider={provider_name} · model={model_name} · effort={effort_label}")
        provider_config.setdefault("llm_settings", {}).update({
            "effort": self.llm_effort,
            "connect_timeout": self.llm_connect_timeout,
            "read_timeout": self.llm_read_timeout_override,
            "max_tokens": self.llm_max_tokens_override,
            "stream": self.llm_stream,
        })

        def profile_generator(name):
            started = time.monotonic()
            _emit_step1_log("INFO", f"Bước 1: đang tạo hồ sơ thể loại '{name}' · model={model_name} · effort={effort_label}")
            try:
                generated = generate_genre_profile(provider_config, name,
                    settings=provider_config.get("llm_settings"), cancel_event=self._llm_cancel_event)
            except Exception as exc:
                _emit_step1_log("ERROR", f"Bước 1: lỗi tạo hồ sơ thể loại '{name}' sau {time.monotonic() - started:.1f}s: {exc}")
                raise
            _emit_step1_log("INFO", f"Bước 1: xong hồ sơ thể loại '{name}' sau {time.monotonic() - started:.1f}s ({len(str(generated or ''))} ký tự)")
            return generated

        profile_warning_messages = []
        genre_profile = merge_genre_profiles(
            chosen_genres,
            resolver=lambda name: resolve_genre_profile(
                name, generator=profile_generator, on_warning=profile_warning_messages.append,
            ),
        )
        # A fresh-project UI can carry a display-only placeholder.  Never flush
        # that placeholder as a chapter or let it consume chapter 1's slot.
        if self._is_placeholder_script(self.generated_script_text):
            self.generated_script_text = ""
        # Flush the active draft first so edits made since the last UI save survive.
        if self.generated_script_text:
            self._persist_script_draft()
        # Reuse the selected chapter slot when it already exists (especially the
        # first slot of a new project); only append when this is a genuinely new
        # chapter number.  The UI uses one-based chapter numbers but the list is
        # zero-based, so the selected chapter number must never be used as a list
        # index directly.
        previous_script = self.generated_script_text
        previous_request = self.last_generation_request
        previous_config = self.last_tts_config
        selected_number = getattr(self, "selected_chapter_number", None)
        if selected_number is not None:
            # Single-chapter Step 1 always force-rewrites exactly the selected
            # chapter; never silently fall back to another slot when count changed.
            if not 1 <= int(selected_number) <= int(count):
                raise RuntimeError(
                    f"Chương đang chọn ({selected_number}) nằm ngoài tổng số chương ({int(count)})."
                )
            next_chapter_index = int(selected_number)
        else:
            next_chapter_index = next((chapter_number for chapter_number in range(1, int(count) + 1)
                                       if not any(int(chapter.get("chapter_index", -1)) == chapter_number
                                                  and self._chapter_has_generated_content(chapter)
                                                  for chapter in self.chapters)), None)
        if next_chapter_index is None:
            raise RuntimeError(f"Đã tạo đủ {int(count)} chương theo thiết lập hiện tại.")
        existing_chapter_position = next(
            (index for index, chapter in enumerate(self.chapters)
             if int(chapter.get("chapter_index", -1)) == next_chapter_index),
            None,
        )
        is_rewriting_chapter = existing_chapter_position is not None and self._chapter_has_generated_content(
            self.chapters[existing_chapter_position]
        )
        if is_rewriting_chapter:
            _emit_step1_log("INFO", f"Bước 1: viết lại (force rewrite) Chương {next_chapter_index}")
        continuity_context = self._chapter_continuity_context(self.chapters, next_chapter_index)
        request = {"genres": chosen_genres, "character": character or self.main_character,
                   "ending": ending or self.ending, "chapter_count": 1, "chapter_index": next_chapter_index,
                   "total_chapters": int(count), "arc_total_chapters": None, "voice": voice or self.voice_gender,
                   "account": self.account_name, "creative_brief": self.creative_brief,
                   "project_idea": self.project_idea, "_step": "script",
                   "audio_mode": self.audio_role_mode, "narrative_style": self.narrative_style,
                   "effort": self.llm_effort, "genre_profile": genre_profile}
        if continuity_context:
            request.update(continuity_context)
        self.script_step_status, self.tts_step_status = "Đang chạy", "Chờ bước 1"
        self.tts_progress = 0.0
        def update_stage(stage, status):
            value = {"running": "Đang chạy", "complete": "Hoàn tất", "failed": "Thất bại"}.get(status, status)
            if stage == "script": self.script_step_status = value
            else: self.tts_step_status = value
            self.tts_progress = 1.0 if stage == "tts" and status == "complete" else 0.5 if stage == "tts" else 0.0
            callback = getattr(self, "progress_callback", None)
            if callback:
                callback(stage, status, self.tts_progress)

        def update_llm_progress(event):
            self.llm_progress = dict(event)
            callback = getattr(self, "llm_progress_callback", None)
            if callback:
                callback(dict(event))
        # Outline/context/psychology run before the writer. Review and summary
        # run after the generated draft is available (see below).
        guidance = build_creative_guidance(
            request.get("creative_brief", ""), outline_enabled=self.outline_agent_enabled,
            context_enabled=self.context_agent_enabled, psychology_enabled=self.psychology_agent_enabled,
            consistency_enabled=False, summary_enabled=False, genre=", ".join(chosen_genres),
            character=request["character"], scene=request.get("scene", ""), emotion=request.get("emotion", ""),
            chapter_index=next_chapter_index, chapter_count=count, total_chapters=count,
            arc_chapter_index=next_chapter_index, arc_total_chapters=None,
            genre_profile={"chapter_arc": genre_profile["chapter_arc"], "must_have_elements": genre_profile["must_have_elements"]})
        if profile_warning_messages:
            guidance["guidance"] = "\n".join(profile_warning_messages) + "\n" + guidance["guidance"]
        self.last_creative_guidance = guidance
        request["creative_guidance"] = guidance["guidance"]
        outline = next((agent for agent in guidance["agents"] if agent["agent"] == "outline_pacing"), None)
        if outline is not None:
            request["outline_pacing"] = {
                "opening_hook": outline["opening_hook"],
                "climax": outline["climax"],
                "cliffhanger": outline["cliffhanger"],
                "chapter_index": outline["chapter_index"],
                "total_chapters": outline["total_chapters"],
                "arc_chapter_index": outline["arc_chapter_index"],
                "arc_total_chapters": outline["arc_total_chapters"],
                "arc_mode": outline["arc_mode"],
                "chapter_arc": genre_profile["chapter_arc"],
                "must_have_elements": genre_profile["must_have_elements"],
            }
            request["beats"] = outline["beats"]
            request["pacing_modes"] = outline["pacing_modes"]
            request["target_word_range"] = outline["target_word_range"]
            request["arc_mode"] = outline["arc_mode"]
        try:
            generation_service = service or self.generation_service
            generation_kwargs = {
                "tts_config": {"provider": tts_provider, "model": self.tts_model, "mode": self.tts_mode,
                               "language": self.tts_language, "base_url": self.tts_url,
                               "default_voice": self.vieneu_default_voice,
                               "voice_map": dict(self.vieneu_voice_map), "role_mode": self.audio_role_mode,
                               "postprocess_preset": self.vieneu_preset},
                "stage_callback": update_stage, "output_dir": output_dir,
                "llm_progress_callback": update_llm_progress, "cancel_event": self._llm_cancel_event,
                "batch_stop_event": batch_stop_event,
            }
            import inspect
            accepted = inspect.signature(generation_service).parameters
            generation_kwargs = {key: value for key, value in generation_kwargs.items() if key in accepted}
            result = generation_service(provider_config, request, **generation_kwargs)
            if not result.get("ok", True):
                raise RuntimeError("Bước 1: LLM không hoàn tất việc tạo kịch bản.")
        except Exception:
            self.generated_script_text = previous_script
            self.last_generation_request = previous_request
            self.last_tts_config = previous_config
            self.script_step_status = "Thất bại"
            if previous_script:
                self._persist_script_draft()
            raise
        self.generated_script_text = str(result.get("script_text") or result.get("text") or "").strip()
        if not self.generated_script_text:
            self.generated_script_text = previous_script
            self.last_generation_request = previous_request
            self.last_tts_config = previous_config
            self.script_step_status = "Thất bại"
            raise RuntimeError("Bước 1: LLM không trả về nội dung kịch bản.")
        chapter_record = {
            "chapter_index": next_chapter_index,
            "script_text": self.generated_script_text,
            "generation_request": dict(request),
            "tts_config": {},
            "audio_path": "",
            "status": "draft",
        }
        if existing_chapter_position is None:
            self.chapters.append(chapter_record)
            existing_chapter_position = len(self.chapters) - 1
        else:
            # Rewrite replaces only this chapter completely, clearing stale
            # audio/render status and metadata while leaving other chapters intact.
            self.chapters[existing_chapter_position] = chapter_record
        self.selected_chapter_index = existing_chapter_position
        self.selected_chapter_number = next_chapter_index
        # Checkpoint the fresh LLM output before post-write guidance or the next
        # batch chapter can run; _persist_script_draft uses an atomic JSON write.
        self.last_generation_request = dict(request)
        self.last_tts_config = {}
        self.voice_output_path = ""
        self._persist_script_draft()
        if callable(chapter_completed_callback):
            chapter_completed_callback()
        post_write_guidance = build_creative_guidance(
            request.get("creative_brief", ""), outline_enabled=False,
            context_enabled=False, psychology_enabled=False,
            consistency_enabled=self.consistency_agent_enabled,
            summary_enabled=self.summary_agent_enabled, draft=self.generated_script_text,
            genre=", ".join(chosen_genres), character=request["character"],
            scene=request.get("scene", ""), emotion=request.get("emotion", ""),
            planned_beats=outline["beats"] if outline is not None else None,
            story_bible=continuity_context.get("story_bible"),
            chapter_index=next_chapter_index, total_chapters=int(count), ending=request.get("ending", ""),
            completed_beats=continuity_context.get("completed_beats"),
            previous_chapter_hook=continuity_context.get("previous_chapter_hook", ""),
            genre_profile={"forbidden_cliches": genre_profile["forbidden_cliches"], "must_have_elements": genre_profile["must_have_elements"], "tone_and_pacing": genre_profile["tone_and_pacing"]})
        self.last_creative_guidance = {
            "agents": [*guidance["agents"], *post_write_guidance["agents"]],
            "guidance": "\n".join(part for part in (guidance["guidance"], post_write_guidance["guidance"]) if part),
        }
        request["post_write_guidance"] = post_write_guidance["guidance"]
        request["consistency_notes"] = next(
            (agent["notes"] for agent in post_write_guidance["agents"] if agent["agent"] == "consistency_review"), []
        )
        self.last_generation_request = {**request, "creative_guidance": request.get("creative_guidance", "")}
        self.last_tts_config = {
            "provider": tts_provider, "model": self.tts_model, "mode": self.tts_mode,
            "language": self.tts_language,
            "base_url": self.tts_url or "http://localhost:8000", "default_voice": self.vieneu_default_voice,
            "voice_map": dict(self.vieneu_voice_map), "role_mode": self.audio_role_mode,
            "postprocess_preset": self.vieneu_preset,
        }
        chapter_record["generation_request"] = dict(self.last_generation_request) if self.last_generation_request else dict(request)
        chapter_record["tts_config"] = dict(self.last_tts_config)
        self.voice_output_path = ""
        self.last_tts_output_dir = output_dir
        self.preview_remainder_text = ""
        self.preview_audio_path = ""
        self.voice_preview_approved = False
        self._persist_script_draft()
        self.voice_output_path = ""
        self.generation_status = "Đã tạo kịch bản; chờ xuất voice." if self.generated_script_text else "Chưa tạo được kịch bản."
        if not self.generated_script_text:
            self.script_step_status = "Thất bại"
            raise RuntimeError("Bước 1: LLM không trả về nội dung kịch bản.")
        return {**result, "ok": True, "script_text": self.generated_script_text, "script_only": True}

    def preview_voice(self, *, service=None, output_dir=None):
        """Render and return a sentence-boundary voice preview, without losing the draft."""
        if not self.generated_script_text or not self.last_generation_request:
            self.tts_step_status = "Thất bại"
            raise RuntimeError("Bước 2: chưa có kịch bản; chạy Bước 1 trước.")
        config, _tts_provider = self._generation_config()
        tts_config = dict(self.last_tts_config or {})
        self.voice_map = dict(self.vieneu_voice_map)
        selected_voice_map = dict(self.vieneu_voice_map)
        selected_preset = str(self.vieneu_preset or "")
        tts_config.update({"mode": self.tts_mode, "language": self.tts_language, "model": self.tts_model,
                           "base_url": self.tts_url or "http://localhost:8000",
                           "default_voice": self.vieneu_default_voice, "voice_map": selected_voice_map,
                           "role_mode": self.audio_role_mode, "postprocess_preset": selected_preset})
        request = {**self.last_generation_request, "_step": "voice_preview",
                   "script_text": self.generated_script_text,
                   "audio_mode": self.audio_role_mode,
                   "voice": self.voice_gender or self.last_generation_request.get("voice", "Nữ")}
        self.tts_step_status = "Đang chạy"
        self.tts_progress = 0.0
        def update_preview_stage(stage, status):
            if stage != "tts":
                return
            self.tts_step_status = {"running": "Đang chạy", "complete": "Chờ duyệt preview", "failed": "Thất bại"}.get(status, status)
            self.tts_progress = 1.0 if status == "complete" else 0.5 if status == "running" else 0.0
            callback = getattr(self, "progress_callback", None)
            if callback:
                callback(stage, status, self.tts_progress)
        try:
            result = (service or self.generation_service)(config, request, tts_config=tts_config,
                stage_callback=update_preview_stage,
                output_dir=output_dir if output_dir is not None else self.last_tts_output_dir)
            if not result.get("ok", True) or not result.get("audio_path"):
                raise RuntimeError("Bước 2: không tạo được voice preview.")
            preview_path = Path(result["audio_path"]).expanduser().resolve()
            if not preview_path.is_file() or preview_path.stat().st_size <= 0:
                raise RuntimeError("Bước 2: voice preview không được tạo hoàn chỉnh (tệp bị thiếu hoặc 0 byte).")
            previous_preview = self.preview_audio_path
            self.preview_audio_path = str(preview_path)
            if previous_preview and previous_preview != self.preview_audio_path and Path(previous_preview).name.startswith("audio_preview_"):
                try:
                    Path(previous_preview).unlink(missing_ok=True)
                except OSError:
                    pass
            self.preview_tts_mode = self.tts_mode
            self.preview_voice_signature = {
                "mode": self.tts_mode, "language": self.tts_language, "model": self.tts_model,
                "base_url": self.tts_url, "voice_gender": self.voice_gender,
                "voice_map": dict(self.vieneu_voice_map), "postprocess_preset": self.vieneu_preset,
            }
            self.preview_remainder_text = str(result.get("remainder_text") or "")
            self.voice_preview_approved = False
            self.voice_output_path = self.preview_audio_path
            self.tts_step_status = "Chờ duyệt preview"
            self._persist_script_draft()
            return {**result, "audio_path": self.preview_audio_path, "preview_only": True}
        except Exception:
            self.tts_step_status = "Thất bại"
            self._persist_script_draft()
            raise

    def approve_voice_preview(self, *, service=None, output_dir=None):
        """Render remaining script only after explicit approval of the preview."""
        if not self.preview_audio_path:
            raise RuntimeError("Bước 2: hãy tạo voice preview trước khi xác nhận giọng.")
        if self.preview_tts_mode and self.preview_tts_mode != self.tts_mode:
            raise RuntimeError("Bước 2: nguồn TTS đã đổi sau preview; hãy tạo preview mới trước khi chốt giọng.")
        signature = self.preview_voice_signature or {}
        if signature and (signature.get("mode") != self.tts_mode or signature.get("language") != self.tts_language
                or signature.get("model") != self.tts_model or signature.get("base_url") != self.tts_url
                or signature.get("voice_gender") != self.voice_gender
                or signature.get("voice_map") != self.vieneu_voice_map
                or signature.get("postprocess_preset") != self.vieneu_preset):
            raise RuntimeError("Bước 2: cấu hình giọng đổi sau preview; hãy tạo preview mới trước khi chốt.")
        if not self.preview_remainder_text:
            final_audio_path = Path(self.preview_audio_path).expanduser().resolve()
            if not final_audio_path.is_file() or final_audio_path.stat().st_size <= 0:
                raise RuntimeError("Bước 2: tệp voice preview không còn hợp lệ; hãy tạo preview lại.")
            self.voice_output_path = str(final_audio_path)
            chapter = self.chapters[self.selected_chapter_index]
            chapter["audio_path"] = self.voice_output_path
            chapter["status"] = "rendered"
            self._persist_script_draft()
            self._mirror_voice_file(final_audio_path, int(getattr(
                self, "selected_chapter_number", self.selected_chapter_index + 1
            )))
            self.voice_preview_approved = True
            self.tts_step_status = "Hoàn tất"
            return {"ok": True, "audio_path": self.voice_output_path, "preview_only": False}
        if not Path(self.preview_audio_path).is_file():
            raise RuntimeError("Bước 2: tệp voice preview không còn tồn tại; hãy tạo preview lại.")
        config, _tts_provider = self._generation_config()
        full_script = self.generated_script_text
        preview_path_to_remove = Path(self.preview_audio_path)
        from src.backend.vieneu_tts_provider import split_preview_text
        _preview_text, _remainder_check = split_preview_text(full_script)
        request = {**(self.last_generation_request or {}), "_step": "voice", "script_text": _remainder_check or self.preview_remainder_text,
                   "audio_mode": self.audio_role_mode, "voice": self.voice_gender or "Nữ"}
        tts_config = dict(self.last_tts_config or {})
        tts_config.update({"mode": self.tts_mode, "language": self.tts_language, "model": self.tts_model,
                           "base_url": self.tts_url or "http://localhost:8000", "default_voice": self.vieneu_default_voice,
                           "voice_map": dict(self.vieneu_voice_map), "role_mode": self.audio_role_mode,
                           "append_audio_path": self.preview_audio_path, "postprocess_preset": self.vieneu_preset})
        self.tts_step_status = "Đang chạy"
        try:
            result = (service or self.generation_service)(config, request, tts_config=tts_config,
                stage_callback=lambda stage, status: setattr(self, "tts_step_status", {
                    "running": "Đang chạy", "complete": "Hoàn tất", "failed": "Thất bại"}.get(status, status))
                if stage == "tts" else None,
                output_dir=output_dir if output_dir is not None else self.last_tts_output_dir)
            if not result.get("ok", True) or not result.get("audio_path"):
                raise RuntimeError("Bước 2: không hoàn tất phần voice còn lại.")
            final_audio_path = Path(result["audio_path"]).expanduser().resolve()
            self.voice_output_path = str(final_audio_path)
            chapter = self.chapters[self.selected_chapter_index]
            chapter["audio_path"] = self.voice_output_path
            chapter["status"] = "rendered"
            self._persist_script_draft()
            self._mirror_voice_file(final_audio_path, int(getattr(
                self, "selected_chapter_number", self.selected_chapter_index + 1
            )))
            self.preview_audio_path = self.voice_output_path
            try:
                if preview_path_to_remove.resolve() != final_audio_path:
                    preview_path_to_remove.unlink(missing_ok=True)
            except OSError:
                pass
            self.preview_remainder_text = ""
            self.voice_preview_approved = True
            self.tts_step_status = "Hoàn tất"
            return {**result, "audio_path": self.voice_output_path, "ok": True}
        except Exception:
            self.generated_script_text = full_script
            self._persist_script_draft()
            self.tts_step_status = "Thất bại"
            raise

    def export_voice(self, *, service=None, output_dir=None):
        """Compatibility entry point: exporting always begins with a preview gate."""
        return self.preview_voice(service=service, output_dir=output_dir)

    def set_image_mode(self, mode, *, static_image_path=None):
        if mode not in IMAGE_MODES:
            raise ValueError("Chế độ ảnh không hợp lệ.")
        if static_image_path is not None:
            self.static_image_path = str(static_image_path or "")
        self.image_mode = mode
        self.image_config = save_image_config(image_mode=mode, static_image_path=self.static_image_path,
            generated_image_path=self.generated_image_path, path=self.image_config_path)
        return self.image_config

    def choose_static_image(self, path):
        image = validate_image(path)
        self.static_image_path = str(image)
        self.image_mode = "Ảnh tĩnh"
        self.image_config = save_image_config(image_mode=self.image_mode, static_image_path=self.static_image_path,
            generated_image_path=self.generated_image_path, path=self.image_config_path)
        return self.static_image_path

    def _selected_image_path(self):
        if self.image_mode == "Ảnh tĩnh":
            if not self.static_image_path:
                from src.backend.paths import get_writable_data_dir
                self.static_image_path = str(make_default_image(get_writable_data_dir() / "default_story_background.bmp"))
                self.image_config = save_image_config(image_mode=self.image_mode, static_image_path=self.static_image_path,
                    generated_image_path=self.generated_image_path, path=self.image_config_path)
            return str(validate_image(self.static_image_path))
        if self.generated_image_path and Path(self.generated_image_path).is_file() and Path(self.generated_image_path).stat().st_size > 0:
            return str(validate_image(self.generated_image_path))
        provider_config, _ = self._generation_config()
        from src.backend.paths import get_writable_data_dir
        target = get_writable_data_dir() / "generated_story_image.png"
        result = generate_image_from_story(provider=provider_config["provider"], model=provider_config["model"],
            script=self.generated_script_text, prompt=self.image_config.get("image_prompt", ""), output_path=target)
        self.generated_image_path = str(result)
        self.image_config = save_image_config(image_mode=self.image_mode, generated_image_path=self.generated_image_path,
            path=self.image_config_path)
        return self.generated_image_path

    def build_clip(self, *, service=None, output_path=None):
        if not self.voice_output_path:
            self.clip_status = "Thất bại"
            raise RuntimeError("Chưa có voice hợp lệ; hãy xuất voice trước khi dựng clip.")
        try:
            image_path = self._selected_image_path()
            if output_path is None:
                from src.backend.paths import get_writable_data_dir
                output_path = get_writable_data_dir() / "final_story_clip.mp4"
            result = (service or build_final_clip)(voice_path=self.voice_output_path, image_path=image_path, output_path=output_path)
            clip = Path(result).expanduser().resolve()
            if not clip.is_file() or clip.stat().st_size <= 0:
                raise RuntimeError("Clip cuối cùng không tồn tại hoặc có kích thước 0 byte.")
            self.generated_clip_path = str(clip)
            self.clip_status = "Đã dựng clip"
            return self.generated_clip_path
        except Exception as exc:
            self.generated_clip_path = ""
            self.clip_status = "Thất bại"
            message = str(exc)
            safe = message if message.startswith(("Tệp ", "Không ", "Chưa ", "Ảnh GenAI", "Quá thời gian", "ffmpeg")) else "Không thể dựng clip; kiểm tra nguồn ảnh, voice và ffmpeg."
            raise RuntimeError(safe) from None

    def set_social_post(self, platform, title, content, *, scheduled_at=None, account_id=None):
        self.social_platform = str(platform)
        self.social_title = str(title)
        self.social_content = str(content)
        if scheduled_at is not None: self.social_schedule = str(scheduled_at)
        if account_id is not None: self.social_account_id = str(account_id)
        self.social_post = build_post(platform, title, content, script=self.generated_script_text,
            voice_path=self.voice_output_path, clip_path=self.generated_clip_path, account_id=self.social_account_id, scheduled_at=self.social_schedule)
        self.social_status = "Bản nháp · chưa đăng"
        return self.social_post

    def manage_social_account(self, action, *, name="", platform=None, account_id=None, secret_ref="", api_endpoint=""):
        path = self.social_accounts_path
        if action == "save":
            state = save_social_account(name, platform or self.social_platform, account_id=account_id or "", secret_ref=secret_ref, api_endpoint=api_endpoint, path=path)
        elif action == "select":
            state = select_social_account(account_id or "", path=path)
        elif action == "delete":
            state = delete_social_account(account_id or "", path=path)
        else:
            raise ValueError("Thao tác quản lý tài khoản không hợp lệ.")
        self.social_accounts_state = state
        self.social_account_id = state["current"]
        return state

    def _social_signature(self, candidate):
        import json
        return json.dumps({"post": candidate, "script": self.generated_script_text, "voice": self.voice_output_path,
                           "clip": self.generated_clip_path, "image_mode": self.image_mode,
                           "static_image": self.static_image_path, "generated_image": self.generated_image_path,
                           "account_id": self.social_account_id}, ensure_ascii=False, sort_keys=True)

    def check_social_post(self, post=None):
        candidate = post or self.social_post or self.set_social_post(self.social_platform, self.social_title, self.social_content)
        account = next((item for item in self.social_accounts_state["accounts"] if item["id"] == candidate.get("account_id")), None)
        image_path = self.generated_image_path if self.image_mode == "Ảnh GenAI" else self.static_image_path
        result = validate_post(candidate, script=self.generated_script_text, voice_path=self.voice_output_path,
                               clip_path=self.generated_clip_path, image_path=image_path, account=account)
        self.social_check_result = result
        self._social_checked_signature = self._social_signature(candidate) if result["ok"] else ""
        return result

    def social_action(self, action):
        post = self.social_post or self.set_social_post(self.social_platform, self.social_title, self.social_content)
        if action == "publish":
            signature = self._social_signature(post)
            if self._social_checked_signature != signature:
                check = {"ok": False, "issues": ["Hãy chạy kiểm tra nhẹ cho nội dung hiện tại trước khi bấm Đăng."]}
                self.social_check_result = check
                self.social_status = "Chưa đăng · kiểm tra chưa hoàn tất"
                return {**post, "status": self.social_status, "check": check}
            check = self.check_social_post(post)
            if not check["ok"]:
                self.social_status = "Chưa đăng · kiểm tra chưa hoàn tất"
                return {**post, "status": self.social_status, "check": check}
            # Explicit user click is recorded locally. No platform API is called.
            self.social_status = "Người dùng xác nhận đã xuất bản thủ công · chưa tích hợp tải lên nền tảng"
            post = {**post, "status": self.social_status, "check": check}
        elif action == "check":
            post = {**post, "check": self.check_social_post(post)}
        else:
            post = transition_post(post, action)
            self.social_status = post["status"]
        if action in {"draft", "publish"}:
            from src.backend import get_writable_data_dir
            target = self.social_posts_path or (get_writable_data_dir() / "social_drafts" / "latest.json")
            self.social_draft_path = save_draft(post, target)
        self.social_post = post
        return post

    def fetch_project_overview(self): return normalize_overview(load_workflow_summary())
    def run_all_fixture_checks(self): return validate_all_fixtures()
    def fetch_sample_scenarios(self): return get_sample_scenarios()
    def run_sample_check(self, scenario_id): return run_sample_scenario(scenario_id)
    def load_sample_json(self, schema_name):
        path = resolve_resource(f"tests/contract/{schema_name}.json")
        return path.read_text(encoding="utf-8") if path.exists() else "{}"
    def validate_custom_json(self, schema_name, raw_json):
        bible = resolve_resource("tests/contract/story_bible.json") if schema_name == "project_state" else None
        return validate_json_text(schema_name, raw_json, story_bible_raw=bible.read_text(encoding="utf-8") if bible and bible.exists() else None)
    def validate_friendly(self, schema_name, raw_json): return explain_validation(self.validate_custom_json(schema_name, raw_json))
    def fetch_assistant_mount(self, screen): return get_assistant_mount(screen)
    def send_assistant_command(self, *, user_message, intent_type="ask_help", confidence=0.92, screen):
        return dispatch_assistant_message(user_message=user_message, intent_type=intent_type, confidence=confidence, screen=screen)
    def send_quick_request(self, label, *, screen):
        request = next((item for item in QUICK_REQUESTS if item["label"] == label), QUICK_REQUESTS[0])
        return dispatch_no_code_assistant(request["message"], screen=screen)
    def send_natural_request(self, message, *, screen): return dispatch_no_code_assistant(message, screen=screen)

    def test_audio_configuration(self, *, genres=None, character=None, ending=None, chapter_count=None, voice=None, api_credential_present=False):
        """Validate current setup locally; never calls a provider or exposes credentials."""
        issues = []
        if not (genres if genres is not None else self.genres):
            issues.append("Chọn ít nhất một thể loại.")
        if not (character if character is not None else self.main_character):
            issues.append("Chọn nhân vật chính.")
        if not (ending if ending is not None else self.ending):
            issues.append("Chọn ending.")
        count = chapter_count if chapter_count is not None else self.chapter_count
        try:
            if int(count) < 1: raise ValueError
        except (TypeError, ValueError):
            issues.append("Số chương phải là số nguyên từ 1 trở lên.")
        selected_voice = voice if voice is not None else self.voice_gender
        if not selected_voice:
            issues.append("Chọn voice.")
        if self.model_type == "third_party_gateway":
            if not self.gateway_url or not self.gateway_model:
                issues.append("API bên thứ 3 cần URL và model.")
            elif not self.gateway_url.lower().startswith(("https://", "http://")):
                issues.append("URL API cần bắt đầu bằng http:// hoặc https://.")
            if not (self.gateway_configured or self.gateway_secret_ref):
                issues.append("API bên thứ 3 cần API key/secret_ref đã lưu an toàn.")
        elif not self.official_llm or not self.official_model:
            issues.append("Chọn LLM và model.")
        elif not (self.official_configured or api_credential_present):
            issues.append("API chính hãng chưa được lưu cấu hình.")
        result = {
            "ok": not issues,
            "mode": "local_preview",
            "title": "Cấu hình hợp lệ · chạy thử cục bộ, chưa gọi API" if not issues else "Cần hoàn tất cấu hình",
            "issues": issues,
            "summary": {
                "genre_count": len({item.casefold() for item in self.normalized_genres(genres)}),
                "character": character if character is not None else self.main_character,
                "ending": ending if ending is not None else self.ending,
                "chapter_count": count,
                "api_type": self.model_type,
                "model": self.official_model if self.model_type == "official" else self.gateway_model,
                "voice": selected_voice,
            },
        }
        self.last_configuration_test = result
        return result

    def navigate(self, screen):
        if screen not in {"dashboard", "settings", "channel"}: raise ValueError("Màn hình không hợp lệ")
        self.screen = screen
        return screen

    def normalized_genres(self, genres=None):
        values = self.genres if genres is None else genres
        unique = []
        seen = set()
        for value in values:
            if isinstance(value, str) and value.strip() and value.strip().casefold() not in seen:
                seen.add(value.strip().casefold())
                unique.append(value.strip())
        return unique

    @property
    def secondary_genre_options(self):
        main_key = (self.main_genre or "").casefold()
        return [name for name in self.available_genres if name.casefold() != main_key]

    def select_primary_genre(self, genre):
        if not isinstance(genre, str) or not genre.strip():
            self.main_genre = None
            self.genres = []
            self.save_audio_preferences()
            return []
        name = genre.strip()
        canonical = next((item for item in self.available_genres if item.casefold() == name.casefold()), None)
        if canonical is None:
            canonical = name
            self.available_genres.append(canonical)
        old_secondaries = list(self.genres[1:]) if self.genres and self.main_genre else list(self.genres)
        self.main_genre = canonical
        self.genres = [canonical] + [item for item in old_secondaries if item.casefold() != canonical.casefold()]
        self.save_audio_preferences()
        return list(self.genres)

    def select_genre(self, genre, selected=True):
        if not isinstance(genre, str):
            return list(self.genres)
        name = genre.strip()
        if not name or name.casefold() == (self.main_genre or "").casefold():
            return list(self.genres)
        canonical = next((item for item in self.available_genres if item.casefold() == name.casefold()), name)
        if selected:
            if not self.main_genre:
                return self.select_primary_genre(canonical)
            if not any(item.casefold() == canonical.casefold() for item in self.genres):
                self.genres.append(canonical)
        else:
            self.genres = [item for item in self.genres if item.casefold() != canonical.casefold()]
            if self.main_genre and not self.genres:
                self.genres = [self.main_genre]
        self.save_audio_preferences()
        return list(self.genres)

    def add_genre(self, genre):
        if not isinstance(genre, str) or not genre.strip():
            raise ValueError("Thể loại cần có ít nhất một ký tự")
        name = genre.strip()
        existing = next((item for item in self.available_genres if item.casefold() == name.casefold()), None)
        if existing is None:
            self.available_genres.append(name)
            self.save_audio_preferences()
            existing = name
        if not self.main_genre:
            return self.select_primary_genre(existing)
        return self.select_genre(existing)

    def delete_genre(self, genre):
        if not isinstance(genre, str) or not genre.strip():
            raise ValueError("Chọn một thể loại cần xóa.")
        existing = next((item for item in self.available_genres if item.casefold() == genre.strip().casefold()), None)
        if existing is None:
            raise ValueError("Không tìm thấy thể loại cần xóa.")
        old_secondaries = [item for item in self.genres[1:]] if self.main_genre else []
        self.available_genres.remove(existing)
        self.genres = [item for item in self.genres if item.casefold() != existing.casefold()]
        if self.main_genre and existing.casefold() == self.main_genre.casefold():
            old_secondaries = [item for item in old_secondaries if item.casefold() != existing.casefold()]
            self.main_genre = old_secondaries[0] if old_secondaries else next(iter(self.available_genres), None)
            self.genres = ([self.main_genre] if self.main_genre else []) + [item for item in old_secondaries if item.casefold() != (self.main_genre or "").casefold()]
        self.save_audio_preferences()
        return list(self.available_genres)

    def select_api_section(self, section):
        if section not in {None, "official", "gateway"}: raise ValueError("Mục API không hợp lệ")
        # Idempotent selection guarantees that clicking the already-selected
        # default API still opens its panel instead of toggling it closed.
        self.api_section = section
        if section is not None:
            self.model_type = "official" if section == "official" else "third_party_gateway"
        return self.api_section

    def set_model(self, model_type, *, url="", model="", secret_ref="", protocol=None):
        if model_type not in {"official", "third_party_gateway"}: raise ValueError("Loại API không hợp lệ")
        self.model_type = model_type
        self.gateway_url = url.strip()
        self.gateway_model = model.strip()
        if self.gateway_url.rstrip("/").lower().endswith("/messages"):
            self.gateway_protocol = "anthropic_messages"
        elif protocol in {"openai_chat_completions", "anthropic_messages"}:
            self.gateway_protocol = protocol
        # A blank secret field means keep the existing secure reference for a
        # configured provider. New providers still require a secret reference.
        entered_secret_ref = secret_ref.strip()
        if entered_secret_ref or not self.gateway_configured:
            self.gateway_secret_ref = entered_secret_ref

    def select_official_llm(self, llm):
        catalog = self.official_catalog
        if llm not in catalog: raise ValueError("LLM không được hỗ trợ")
        self.official_llm = llm
        available = catalog[llm]["models"]
        if self.official_model not in available: self.official_model = available[0]
        return list(available)

    def _persist_official_selection(self):
        meta = official_llms()[self.official_llm]
        provider_id = f"official_{meta['vendor']}" if self.account_name == "Default" else f"official_{meta['vendor']}_{account_key(self.account_name)}"
        entries = [{"model_id": item, "capability_group": "llm", "roles": ["writer", "memory_summary", "orchestrator"],
                    **({"is_custom": True} if item not in meta["models"] else {})}
                   for item in self.official_catalog[self.official_llm]["models"]]
        return save_api_selection(provider_id, self.official_model, entries, config_path=self.api_config_path)

    def set_official_model(self, model, *, filter_type="All models"):
        available = self.official_catalog.get(self.official_llm, {}).get("models", ())
        if model not in available: raise ValueError("Model không thuộc LLM đã chọn")
        self.official_model, self.official_filter = model, filter_type
        self._persist_official_selection()
        return model

    def add_official_model(self, model):
        name = model.strip()
        if not name: raise ValueError("Tên model không được để trống")
        models = self.official_catalog[self.official_llm]["models"]
        if name not in models: models.append(name)
        self.official_model = name
        self._persist_official_selection()
        return list(models)

    def save_official_api(self, secret_ref, *, config_path=None):
        credential = secret_ref.strip()
        if not credential:
            self.official_configured = False
            return {"ok": False, "error": "Hãy nhập API key hoặc secret_ref hợp lệ."}
        meta = official_llms()[self.official_llm]
        provider_id = f"official_{meta['vendor']}" if self.account_name == "Default" else f"official_{meta['vendor']}_{account_key(self.account_name)}"
        result = save_api_provider({
            "provider_id": provider_id, "display_name": f"{self.official_llm} chính hãng",
            "vendor": meta["vendor"], "source_type": "official", "base_url": meta["base_url"],
            "capability_groups": ["llm"], "auth": {"secret_ref": credential, "auth_scheme": "header_api_key" if meta["vendor"] == "google" else "bearer"},
            "models": [{"model_id": model, "capability_group": "llm", "roles": ["writer", "memory_summary", "orchestrator"],
                        **({"is_custom": True} if model not in meta["models"] else {})}
                       for model in self.official_catalog[self.official_llm]["models"]],
            "selected_model_id": self.official_model,
            "priority": 1, "enabled": True,
        }, config_path=config_path or self.api_config_path)
        if result.get("ok"):
            self.official_secret_ref = result.get("secret_ref", credential)
            self.official_configured = True
        return result

    def save_gateway_api(self, *, config_path=None):
        from src.backend.audio_generation_service import _safe_api_url
        normalized_url = _safe_api_url(self.gateway_url)
        if not normalized_url:
            return {"ok": False, "error": "URL API bên thứ 3 không hợp lệ; cần http:// hoặc https:// và host hợp lệ."}
        self.gateway_url = normalized_url
        config_file = config_path or self.api_config_path or get_writable_config_path()
        if not self.gateway_secret_ref.strip() and self.gateway_configured:
            # Backfill the protected reference from the persisted provider when
            # older controller instances have not loaded it into memory.
            try:
                import json
                saved = json.loads(config_file.read_text(encoding="utf-8"))
                provider_id = getattr(self, "gateway_provider_id", "third_party_gateway")
                provider = next((item for item in saved.get("providers", []) if item.get("provider_id") == provider_id), None)
                auth = provider.get("auth", {}) if isinstance(provider, dict) else {}
                self.gateway_secret_ref = auth.get("secret_ref", "") if isinstance(auth, dict) else ""
            except (OSError, ValueError, TypeError):
                self.gateway_secret_ref = ""
        if not self.gateway_model.strip() or not self.gateway_secret_ref.strip():
            return {"ok": False, "error": "Cần URL, model và secret_ref hợp lệ; nhập secret_ref nếu cấu hình cũ không còn khả dụng."}
        result = save_api_provider({
            "provider_id": getattr(self, "gateway_provider_id", "third_party_gateway"), "display_name": f"Gateway · {self.gateway_account_name}",
            "vendor": "custom_gateway", "source_type": "third_party_gateway", "base_url": self.gateway_url,
            "capability_groups": ["llm"], "auth": {"secret_ref": self.gateway_secret_ref, "auth_scheme": "bearer"},
            "models": [{"model_id": self.gateway_model, "capability_group": "llm", "roles": ["writer", "memory_summary", "orchestrator"]}],
            "selected_model_id": self.gateway_model,
            "priority": 2, "enabled": True,
        }, config_path=config_file)
        if result.get("ok"):
            from src.backend.api_config_service import save_llm_protocol
            self.gateway_protocol = "anthropic_messages" if self.gateway_url.rstrip("/").lower().endswith("/messages") else self.gateway_protocol
            save_llm_protocol(result["provider_id"], self.gateway_protocol, config_path=config_file)
            self.gateway_secret_ref = result.get("secret_ref", self.gateway_secret_ref)
            self.gateway_configured = True
        return result

    def set_preview_state(self, state):
        if state not in {"playing", "paused", "resumed", "finished"}: raise ValueError("Trạng thái nghe thử không hợp lệ")
        self.preview_state = state
        self.preview_position_seconds = 0 if state == "playing" else self.preview_position_seconds
        if state == "finished": self.preview_position_seconds = self.preview_duration_seconds
        return state

    def toggle_preview(self):
        if self.preview_state in {"playing", "resumed"} and self.preview_position_seconds < self.preview_duration_seconds:
            self.preview_state = "paused"
        else:
            if self.preview_position_seconds >= self.preview_duration_seconds: self.preview_position_seconds = 0
            self.preview_state = "playing" if self.preview_position_seconds == 0 else "resumed"
        return self.preview_state

    def set_dark_mode(self, enabled=None):
        self.dark_mode = not self.dark_mode if enabled is None else bool(enabled)
        return self.dark_mode

    def toggle_assistant(self, opened=None):
        self.assistant_open = not self.assistant_open if opened is None else bool(opened)
        return self.assistant_open

    def analyze_support_agent(self, agent, brief):
        if agent not in {"outline_pacing", "context", "psychology", "consistency_review", "summary"}:
            raise ValueError("Sub-agent không hợp lệ")
        result = build_creative_guidance(
            brief, outline_enabled=agent == "outline_pacing", context_enabled=agent == "context",
            psychology_enabled=agent == "psychology", consistency_enabled=agent == "consistency_review",
            summary_enabled=agent == "summary", draft=brief,
            genre=", ".join(self.genres), character=self.main_character)
        self.last_creative_guidance = result
        return result["agents"][0] if result["agents"] else {"guidance": "Chưa có gợi ý."}

    def send_support_message(self, message, *, screen=None):
        text = message.strip()
        if not text: return {"user": "", "assistant": "Bạn hãy nhập nội dung cần hỗ trợ trước nhé."}
        route = screen or ("channels" if self.screen == "channel" else "wizard")
        result = self.send_natural_request(text, screen=route)
        card = result.get("summary_card", {})
        reply = card.get("message") or result.get("error") or "Mình đã nhận được yêu cầu."
        self.assistant_messages.extend(({"role": "user", "text": text}, {"role": "assistant", "text": reply}))
        return {"user": text, "assistant": reply}


class HeadlessDesktopShell:
    def __init__(self, controller=None):
        self.controller = controller or DesktopAppController()
        self.tabs = list(TAB_TITLES)
        self.last_overview = self.controller.fetch_project_overview()
        self.last_contract_report = self.controller.run_all_fixture_checks()
        self.last_assistant_mount = self.controller.fetch_assistant_mount("wizard")
        self.last_sample_scenarios = self.controller.fetch_sample_scenarios()
    def run(self): return 0


class VideDesktopApp:
    """Desktop workspace shell; controller and business callbacks remain framework-neutral."""
    NAV = (("Chọn dạng", "dashboard"), ("Story / Pipeline", "settings"), ("API & Accounts", "api"),
           ("TTS & Audio", "audio"), ("Gateway / Automation", "gateway"), ("Logs", "logs"))
    ROUTE_VIEWS = {
        "dashboard": ("Bạn muốn tạo nội dung gì?", "Chọn dạng nội dung để bắt đầu — có thể thêm các dạng mới sau này.", "_view_dashboard"),
        "settings": ("Story / Pipeline", "Thiết lập ý tưởng, chạy pipeline và theo dõi tiến độ.", "_view_story_pipeline"),
        "api": ("API & Accounts", "Quản lý provider và account; bí mật không được hiển thị.", "_view_api_accounts"),
        "audio": ("TTS & Audio", "Cấu hình giọng đọc, nghe thử và xuất voice.", "_view_tts_audio"),
        "gateway": ("Gateway / Automation", "Cấu hình gateway và các thao tác xuất bản có xác nhận.", "_view_gateway_automation"),
        "logs": ("Logs", "Thông báo thân thiện; traceback thô được ẩn mặc định.", "_view_logs"),
    }

    def __init__(self, controller=None):
        if ctk is None: raise RuntimeError("customtkinter is not installed in this environment")
        self.controller = controller or DesktopAppController()
        self.theme_mode = DEFAULT_THEME_MODE
        self.controller.dark_mode = self.theme_mode == "dark"
        apply_appearance_mode(self.theme_mode)
        ctk.set_default_color_theme("blue")
        self.root = ctk.CTk()
        self.root.title("Vide Desktop · Story workspace")
        self.root.geometry("1280x860")
        self.root.minsize(980, 680)
        self.root.tk.call("tk", "scaling", max(1.0, self.root.winfo_fpixels("1i") / 72.0))
        self.collapsed = False
        self._log_records = getattr(self, "_log_records", [])
        self.ui_font_spec = get_font_spec("body", family=resolve_font_family())
        self.ui_type_scale = TYPOGRAPHY_SCALE
        self._project_idea_save_after_id = None
        if hasattr(self.root, "protocol"):
            self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._build_shell()
        self._navigate("dashboard")
        self.root.after(0, lambda: self._sync_approve_preview_button(
            reason="Chưa có file preview hợp lệ — hãy chọn ‘Tạo preview giọng’."))

    def _on_close(self):
        self._flush_project_idea()
        if hasattr(self, "root") and self.root is not None:
            self.root.destroy()

    @property
    def dark(self): return self.theme_mode == "dark"
    @property
    def colors(self):
        p = PALETTES[getattr(self, "theme_mode", DEFAULT_THEME_MODE)]
        return {"page": p.bg_app, "card": p.bg_surface, "text": p.text_primary,
                "muted": p.text_muted, "soft": p.bg_surface_elevated, "border": p.border}

    def _build_shell(self):
        p, gap = PALETTES[self.theme_mode], LAYOUT.gap
        self.root.configure(fg_color=p.bg_app)
        self.shell = ctk.CTkFrame(self.root, fg_color=p.bg_app, corner_radius=0)
        self.shell.pack(fill="both", expand=True)
        self.sidebar = ctk.CTkFrame(self.shell, width=240, fg_color=p.bg_sidebar, corner_radius=0, border_width=0)
        self.sidebar.pack(side="left", fill="y")
        self.brand = ctk.CTkLabel(self.sidebar, text="VIDE  /  STUDIO", font=make_font("heading"), text_color=p.text_primary)
        self.brand.pack(anchor="w", padx=LAYOUT.pad_md, pady=(LAYOUT.pad_lg, 2))
        self.brand_sub = ctk.CTkLabel(self.sidebar, text="Story & Audio Workspace", font=make_font("small"), text_color=p.text_muted)
        self.brand_sub.pack(anchor="w", padx=LAYOUT.pad_md, pady=(0, LAYOUT.pad_md))
        self.collapse_button = self._button(self.sidebar, "‹  Thu gọn", self._toggle_sidebar, "ghost", anchor="w")
        self.collapse_button.pack(fill="x", padx=LAYOUT.pad_sm, pady=(0, gap))
        self._nav_icons = {"dashboard": "◈", "settings": "◫", "api": "⚿", "audio": "♪", "gateway": "⇄", "logs": "☰"}
        self.nav_buttons = {}
        for label, route in self.NAV:
            icon = self._nav_icons.get(route, "•")
            button = self._button(self.sidebar, f"{icon}   {label}", lambda r=route: self._navigate(r), "ghost", anchor="w", height=38)
            button.pack(fill="x", padx=LAYOUT.pad_sm, pady=3)
            self.nav_buttons[route] = (label, button)
        self.theme_button = self._button(self.sidebar, "☾  Giao diện tối" if self.dark else "☼  Giao diện sáng", self._toggle_theme, "secondary")
        self.theme_button.pack(side="bottom", fill="x", padx=LAYOUT.pad_sm, pady=LAYOUT.pad_md)
        self.right = ctk.CTkFrame(self.shell, fg_color=p.bg_app, corner_radius=0)
        self.right.pack(side="left", fill="both", expand=True)
        self.header = ctk.CTkFrame(self.right, fg_color=p.bg_app, corner_radius=0)
        self.header.pack(fill="x", padx=LAYOUT.pad_lg, pady=(LAYOUT.pad_md, LAYOUT.pad_xs))
        self.heading_label = ctk.CTkLabel(self.header, text="", font=make_font("title"), text_color=p.text_primary)
        self.heading_label.pack(anchor="w")
        self.subtitle_label = ctk.CTkLabel(self.header, text="", font=make_font("body"), text_color=p.text_muted)
        self.subtitle_label.pack(anchor="w", pady=(2, 0))
        self.page_host = ctk.CTkFrame(self.right, fg_color="transparent", corner_radius=0)
        self.page_host.pack(fill="both", expand=True, padx=LAYOUT.pad_lg, pady=LAYOUT.pad_sm)
        self.route_pages = {}
        self.page = None
        self.bottom = ctk.CTkFrame(self.right, fg_color=p.bg_sidebar, corner_radius=0)
        self.bottom.pack(fill="x", side="bottom")
        tools = ctk.CTkFrame(self.bottom, fg_color="transparent")
        tools.pack(fill="x", padx=LAYOUT.pad_sm, pady=(LAYOUT.pad_xs, LAYOUT.pad_xs))
        self.status_label = ctk.CTkLabel(tools, text="Sẵn sàng · nhật ký cục bộ", font=make_font("small"), text_color=p.text_muted)
        self.status_label.pack(side="left", padx=(LAYOUT.pad_xs, LAYOUT.pad_md))
        self._logs_expanded = False
        self.log_toggle_button = self._button(tools, "▴ Hiện log", self._toggle_log_drawer, "ghost", width=96, height=26)
        self.log_toggle_button.pack(side="right", padx=(LAYOUT.pad_xs, 0))
        self._button(tools, "Xóa log", self._clear_logs, "ghost", width=72, height=26).pack(side="right", padx=2)
        self._button(tools, "Sao chép", self._copy_logs, "ghost", width=80, height=26).pack(side="right", padx=2)
        self.log_level = ctk.CTkOptionMenu(tools, values=["Tất cả", "Thông tin", "Cảnh báo", "Lỗi"], command=self._filter_logs, width=106, height=26)
        self.log_level.pack(side="right", padx=(0, LAYOUT.pad_xs))
        self.log_box = ctk.CTkTextbox(self.bottom, height=78, wrap="word")
        style_textbox(self.log_box, mono=True, mode=self.theme_mode)
        self._log("INFO", "Workspace khởi tạo thành công.")

    def _toggle_log_drawer(self):
        self._logs_expanded = not getattr(self, "_logs_expanded", False)
        if self._logs_expanded:
            self.log_box.pack(fill="x", padx=LAYOUT.pad_sm, pady=(0, LAYOUT.pad_sm))
            self.log_toggle_button.configure(text="▾ Ẩn log")
        else:
            self.log_box.pack_forget()
            self.log_toggle_button.configure(text="▴ Hiện log")

    def _card(self, parent, *, elevated=False, corner_radius=16):
        p = PALETTES[self.theme_mode]
        card = ctk.CTkFrame(
            parent,
            fg_color=p.bg_surface_elevated if elevated else p.bg_surface,
            border_color=p.border if elevated else p.border_subtle,
            border_width=LAYOUT.border_width,
            corner_radius=corner_radius,
        )
        card._vide_card = True
        card._vide_elevated = elevated
        return card

    def _status_badge(self, parent, text, tone="muted"):
        p = PALETTES[self.theme_mode]
        color_map = {"success": p.success, "warning": p.warning, "error": p.error, "info": p.info, "muted": p.text_muted}
        badge = ctk.CTkLabel(
            parent,
            text=text,
            font=make_font("small", weight="bold"),
            text_color=color_map.get(tone, p.text_muted),
            fg_color=p.bg_surface_elevated,
            corner_radius=8,
            padx=8,
            pady=2,
        )
        return badge

    def _button(self, parent, text, command, variant="primary", **kwargs):
        button = ctk.CTkButton(parent, text=text, command=command, font=make_font("body"), **kwargs)
        button._vide_variant = variant
        style_button(button, variant, mode=self.theme_mode)
        return button

    def _toggle_sidebar(self):
        self.collapsed = not self.collapsed
        self.sidebar.configure(width=68 if self.collapsed else 240)
        self.brand.configure(text="V" if self.collapsed else "VIDE  /  STUDIO")
        if hasattr(self, "brand_sub"):
            if self.collapsed:
                self.brand_sub.pack_forget()
            else:
                self.brand_sub.pack(anchor="w", padx=LAYOUT.pad_md, pady=(0, LAYOUT.pad_md), after=self.brand)
        for route, (label, button) in self.nav_buttons.items():
            icon = getattr(self, "_nav_icons", {}).get(route, "•")
            button.configure(text=icon if self.collapsed else f"{icon}   {label}", anchor="center" if self.collapsed else "w")
        self.collapse_button.configure(text="›" if self.collapsed else "‹  Thu gọn", anchor="center" if self.collapsed else "w")

    def _navigate(self, route):
        if route not in self.ROUTE_VIEWS:
            raise ValueError(f"Unknown UI route: {route}")
        self._active_route = route
        title, subtitle, view_method = self.ROUTE_VIEWS[route]
        self._heading(title, subtitle)
        self._set_active_nav(route)
        page = self.route_pages.get(route)
        if page is None or not page.winfo_exists():
            page = ctk.CTkFrame(self.page_host, fg_color="transparent", corner_radius=0)
            self.route_pages[route] = page
            view = getattr(self, view_method)
            view(page)
        elif route in {"api", "audio", "gateway"}:
            for child in page.winfo_children():
                child.destroy()
            view = getattr(self, view_method)
            view(page)
        for key, other_page in self.route_pages.items():
            if key == route:
                other_page.pack(fill="both", expand=True)
                other_page.tkraise()
            else:
                other_page.pack_forget()
        self.page = page
        self._heading(title, subtitle)
        self._apply_theme_to_page()

    def _set_active_nav(self, route):
        for key, (_label, button) in self.nav_buttons.items():
            variant = "primary" if key == route else "ghost"
            style_button(button, variant, mode=self.theme_mode)
            button.configure(state="normal")

    def _route_card(self, parent, title, description, action_text=None, command=None):
        card = ctk.CTkFrame(parent, fg_color=self.colors["card"], corner_radius=16)
        style_card(card, mode=self.theme_mode)
        card.pack(fill="x", anchor="n", pady=(0, LAYOUT.pad_md))
        ctk.CTkLabel(card, text=title, font=make_font("heading"), text_color=self.colors["text"]).pack(anchor="w", padx=LAYOUT.pad_md, pady=(LAYOUT.pad_md, LAYOUT.pad_xs))
        ctk.CTkLabel(card, text=description, font=make_font("body"), text_color=self.colors["muted"], wraplength=850, justify="left").pack(anchor="w", padx=LAYOUT.pad_md, pady=(0, LAYOUT.pad_md))
        if action_text and command:
            self._button(card, action_text, command, "secondary").pack(anchor="w", padx=LAYOUT.pad_md, pady=(0, LAYOUT.pad_md))
        return card

    def _view_dashboard(self, page):
        self.page = page
        self.controller.navigate("dashboard")
        grid = ctk.CTkFrame(page, fg_color="transparent")
        grid.pack(fill="x", anchor="n", pady=(LAYOUT.pad_sm, LAYOUT.pad_md))

        # Card 1: Audio (active)
        audio_card = self._card(grid, elevated=True, corner_radius=18)
        audio_card.pack(side="left", fill="both", expand=True, padx=(0, LAYOUT.gap))
        head1 = ctk.CTkFrame(audio_card, fg_color="transparent")
        head1.pack(fill="x", padx=LAYOUT.pad_md, pady=(LAYOUT.pad_md, LAYOUT.pad_xs))
        ctk.CTkLabel(head1, text="♫   Audio", font=make_font("title"), text_color=self.colors["text"]).pack(side="left")
        self._status_badge(head1, "Sẵn sàng", "success").pack(side="right")
        ctk.CTkLabel(
            audio_card,
            text="Tạo truyện audio hoàn chỉnh với kịch bản AI và giọng đọc TTS.",
            font=make_font("body"),
            text_color=self.colors["muted"],
            wraplength=280,
            justify="left",
        ).pack(anchor="w", padx=LAYOUT.pad_md, pady=(4, LAYOUT.pad_md))
        self._button(audio_card, "Bắt đầu tạo Audio →", lambda: self._navigate("settings"), "primary", height=40).pack(
            fill="x", padx=LAYOUT.pad_md, pady=(0, LAYOUT.pad_md)
        )

        # Card 2: Video AI (upcoming)
        video_card = self._card(grid, corner_radius=18)
        video_card.pack(side="left", fill="both", expand=True, padx=(0, LAYOUT.gap))
        head2 = ctk.CTkFrame(video_card, fg_color="transparent")
        head2.pack(fill="x", padx=LAYOUT.pad_md, pady=(LAYOUT.pad_md, LAYOUT.pad_xs))
        ctk.CTkLabel(head2, text="▶   Video AI", font=make_font("title"), text_color=self.colors["text"]).pack(side="left")
        self._status_badge(head2, "Sắp có", "muted").pack(side="right")
        ctk.CTkLabel(
            video_card,
            text="Dựng video minh họa đồng bộ theo từng cảnh truyện với giọng đọc và phụ đề tự động.",
            font=make_font("body"),
            text_color=self.colors["muted"],
            wraplength=280,
            justify="left",
        ).pack(anchor="w", padx=LAYOUT.pad_md, pady=(4, LAYOUT.pad_md))
        self._button(video_card, "Chưa khả dụng", lambda: None, "ghost", state="disabled", height=40).pack(
            fill="x", padx=LAYOUT.pad_md, pady=(0, LAYOUT.pad_md)
        )

        # Card 3: Slide / Comic (upcoming)
        slide_card = self._card(grid, corner_radius=18)
        slide_card.pack(side="left", fill="both", expand=True)
        head3 = ctk.CTkFrame(slide_card, fg_color="transparent")
        head3.pack(fill="x", padx=LAYOUT.pad_md, pady=(LAYOUT.pad_md, LAYOUT.pad_xs))
        ctk.CTkLabel(head3, text="◫   Slide ảnh", font=make_font("title"), text_color=self.colors["text"]).pack(side="left")
        self._status_badge(head3, "Sắp có", "muted").pack(side="right")
        ctk.CTkLabel(
            slide_card,
            text="Xuất bộ ảnh kể chuyện kèm phụ đề ngắn để đăng nhanh lên TikTok, YouTube Shorts.",
            font=make_font("body"),
            text_color=self.colors["muted"],
            wraplength=280,
            justify="left",
        ).pack(anchor="w", padx=LAYOUT.pad_md, pady=(4, LAYOUT.pad_md))
        self._button(slide_card, "Chưa khả dụng", lambda: None, "ghost", state="disabled", height=40).pack(
            fill="x", padx=LAYOUT.pad_md, pady=(0, LAYOUT.pad_md)
        )

        # Quick shortcuts row
        shortcuts = self._card(page, corner_radius=14)
        shortcuts.pack(fill="x", pady=(LAYOUT.pad_xs, 0))
        srow = ctk.CTkFrame(shortcuts, fg_color="transparent")
        srow.pack(fill="x", padx=LAYOUT.pad_md, pady=LAYOUT.pad_sm)
        ctk.CTkLabel(srow, text="Lối tắt nhanh:", font=make_font("small", weight="bold"), text_color=self.colors["muted"]).pack(side="left", padx=(0, LAYOUT.pad_sm))
        self._button(srow, "⚿ API & Accounts", lambda: self._navigate("api"), "ghost", height=30).pack(side="left", padx=2)
        self._button(srow, "♪ TTS & Audio", lambda: self._navigate("audio"), "ghost", height=30).pack(side="left", padx=2)
        self._button(srow, "⇄ Đăng lên MXH", self._channel, "ghost", height=30).pack(side="left", padx=2)
        self._bubble()

    def _view_story_pipeline(self, page):
        self.page = page
        self._settings()

    def _view_api_accounts(self, page):
        scroll = ctk.CTkScrollableFrame(page, fg_color="transparent")
        scroll.pack(fill="both", expand=True)
        acct = self._card(scroll)
        acct.pack(fill="x", pady=(0, LAYOUT.gap))
        row = ctk.CTkFrame(acct, fg_color="transparent")
        row.pack(fill="x", padx=LAYOUT.pad_md, pady=LAYOUT.pad_md)
        ctk.CTkLabel(row, text=f"Account đang dùng: {self.controller.account_name}", font=make_font("heading"), text_color=self.colors["text"]).pack(side="left")
        self._status_badge(row, f"{len(self.controller.account_names)} profile", "info").pack(side="right")
        ctk.CTkLabel(acct, text="Tất cả API key đều được ẩn và lưu dưới dạng tham chiếu an toàn (env: / secretstore:).", font=make_font("small"), text_color=self.colors["muted"]).pack(anchor="w", padx=LAYOUT.pad_md, pady=(0, LAYOUT.pad_md))

        tts_ready = bool(self.controller.tts_url) if self.controller.tts_mode == "vieneu" else bool(self.controller.tts_configured)
        tts_label = {"vieneu": "VieNeu-TTS (Local API)", "gtts": "gTTS (qua Internet)", "custom": "Endpoint riêng /audio/speech"}.get(self.controller.tts_mode, "VieNeu-TTS (Local API)")
        items = [
            ("LLM chính hãng", f"{self.controller.official_llm} · {self.controller.official_model}", self.controller.official_configured, "official"),
            ("Gateway bên thứ ba", self.controller.gateway_url or "Chưa đặt URL", self.controller.gateway_configured, "gateway"),
            ("Nguồn Voice / TTS", f"{tts_label} · {self.controller.tts_url or 'URL chưa đặt'}", tts_ready, None),
        ]
        for title, detail, ready, section in items:
            card = self._card(scroll)
            card.pack(fill="x", pady=(0, LAYOUT.gap))
            head = ctk.CTkFrame(card, fg_color="transparent")
            head.pack(fill="x", padx=LAYOUT.pad_md, pady=(LAYOUT.pad_md, 4))
            ctk.CTkLabel(head, text=title, font=make_font("subheading"), text_color=self.colors["text"]).pack(side="left")
            self._status_badge(head, "Đã cấu hình" if ready else "Chưa cấu hình", "success" if ready else "warning").pack(side="right")
            ctk.CTkLabel(card, text=detail, font=make_font("body"), text_color=self.colors["muted"]).pack(anchor="w", padx=LAYOUT.pad_md, pady=(0, LAYOUT.pad_sm))
            def _open(sec=section):
                if sec:
                    self.controller.select_api_section(sec)
                self._navigate("settings")
            self._button(card, "Chỉnh sửa cấu hình →", _open, "secondary").pack(anchor="w", padx=LAYOUT.pad_md, pady=(0, LAYOUT.pad_md))

    def _view_tts_audio(self, page):
        scroll = ctk.CTkScrollableFrame(page, fg_color="transparent")
        scroll.pack(fill="both", expand=True)
        summary = self._card(scroll)
        summary.pack(fill="x", pady=(0, LAYOUT.gap))
        head = ctk.CTkFrame(summary, fg_color="transparent")
        head.pack(fill="x", padx=LAYOUT.pad_md, pady=(LAYOUT.pad_md, 4))
        ctk.CTkLabel(head, text="Trạng thái giọng đọc & TTS", font=make_font("heading"), text_color=self.colors["text"]).pack(side="left")
        tone = "success" if self.controller.tts_step_status == "Hoàn tất" else "error" if self.controller.tts_step_status == "Thất bại" else "info"
        self._status_badge(head, self.controller.tts_step_status, tone).pack(side="right")
        ctk.CTkLabel(summary, text=f"Engine: {self.controller.tts_mode}  ·  Ngôn ngữ: {self.controller.tts_language}  ·  Giọng: {self.controller.voice_gender}", font=make_font("body"), text_color=self.colors["muted"]).pack(anchor="w", padx=LAYOUT.pad_md, pady=(0, LAYOUT.pad_sm))
        if self.controller.voice_output_path:
            ctk.CTkLabel(summary, text=f"Tệp voice mới nhất: {self.controller.voice_output_path}", font=make_font("small"), text_color=self.colors["muted"], wraplength=820).pack(anchor="w", padx=LAYOUT.pad_md, pady=(0, LAYOUT.pad_md))
        else:
            ctk.CTkLabel(summary, text="Chưa có tệp voice được xuất trong phiên này.", font=make_font("small"), text_color=self.colors["muted"]).pack(anchor="w", padx=LAYOUT.pad_md, pady=(0, LAYOUT.pad_md))

        prefs = self._card(scroll)
        prefs.pack(fill="x", pady=(0, LAYOUT.gap))
        ctk.CTkLabel(prefs, text="Thiết lập nhanh (tự động lưu)", font=make_font("subheading"), text_color=self.colors["text"]).pack(anchor="w", padx=LAYOUT.pad_md, pady=(LAYOUT.pad_md, LAYOUT.pad_xs))
        mode_map = {"vieneu": "VieNeu-TTS (Local API)", "gtts": "gTTS (qua Internet)", "custom": "Endpoint riêng /audio/speech"}
        quick_mode = ctk.StringVar(value=mode_map.get(self.controller.tts_mode, mode_map["vieneu"]))
        ctk.CTkOptionMenu(prefs, values=list(mode_map.values()), variable=quick_mode,
            command=lambda value: self.controller.save_audio_preferences(mode=next(key for key, label in mode_map.items() if label == value))).pack(fill="x", padx=LAYOUT.pad_md, pady=4)
        quick_voice = ctk.StringVar(value=self.controller.voice_gender)
        ctk.CTkSegmentedButton(prefs, values=["Nam", "Nữ"], variable=quick_voice,
            command=lambda value: self.controller.save_audio_preferences(voice=value)).pack(anchor="w", padx=LAYOUT.pad_md, pady=(4, LAYOUT.pad_md))
        self._button(prefs, "Mở trình phát & xuất voice →", lambda: self._navigate("settings"), "primary").pack(anchor="w", padx=LAYOUT.pad_md, pady=(0, LAYOUT.pad_md))

    def _view_gateway_automation(self, page):
        scroll = ctk.CTkScrollableFrame(page, fg_color="transparent")
        scroll.pack(fill="both", expand=True)
        gw = self._card(scroll)
        gw.pack(fill="x", pady=(0, LAYOUT.gap))
        head = ctk.CTkFrame(gw, fg_color="transparent")
        head.pack(fill="x", padx=LAYOUT.pad_md, pady=(LAYOUT.pad_md, 4))
        ctk.CTkLabel(head, text="Gateway bên thứ ba", font=make_font("heading"), text_color=self.colors["text"]).pack(side="left")
        self._status_badge(head, "Sẵn sàng" if self.controller.gateway_configured else "Chưa cấu hình", "success" if self.controller.gateway_configured else "warning").pack(side="right")
        ctk.CTkLabel(gw, text=f"URL: {self.controller.gateway_url or 'Chưa thiết lập'}  ·  Model: {self.controller.gateway_model or 'Chưa chọn'}", font=make_font("body"), text_color=self.colors["muted"]).pack(anchor="w", padx=LAYOUT.pad_md, pady=(0, LAYOUT.pad_sm))
        self._button(gw, "Cấu hình Gateway →", lambda: (self.controller.select_api_section("gateway"), self._navigate("settings")), "secondary").pack(anchor="w", padx=LAYOUT.pad_md, pady=(0, LAYOUT.pad_md))

        mxh = self._card(scroll)
        mxh.pack(fill="x", pady=(0, LAYOUT.gap))
        ctk.CTkLabel(mxh, text="Kênh MXH & Automation an toàn", font=make_font("heading"), text_color=self.colors["text"]).pack(anchor="w", padx=LAYOUT.pad_md, pady=(LAYOUT.pad_md, 4))
        count = len(self.controller.social_accounts_state.get("accounts", []))
        ctk.CTkLabel(mxh, text=f"Đã lưu {count} tài khoản MXH. Mọi thao tác đăng đều yêu cầu xem trước và xác nhận thủ công — không có tải lên tự động.", font=make_font("body"), text_color=self.colors["muted"], wraplength=820, justify="left").pack(anchor="w", padx=LAYOUT.pad_md, pady=(0, LAYOUT.pad_sm))
        self._button(mxh, "Mở màn hình Đăng lên MXH →", self._channel, "primary").pack(anchor="w", padx=LAYOUT.pad_md, pady=(0, LAYOUT.pad_md))

    def _view_logs(self, page):
        card = self._card(page)
        card.pack(fill="both", expand=True)
        head = ctk.CTkFrame(card, fg_color="transparent")
        head.pack(fill="x", padx=LAYOUT.pad_md, pady=(LAYOUT.pad_md, LAYOUT.pad_xs))
        ctk.CTkLabel(head, text="Nhật ký hoạt động an toàn", font=make_font("heading"), text_color=self.colors["text"]).pack(side="left")
        self._button(head, "Sao chép", self._copy_logs, "secondary", width=90).pack(side="right", padx=(LAYOUT.pad_xs, 0))
        self._button(head, "Xóa log", self._clear_logs, "ghost", width=80).pack(side="right")
        ctk.CTkLabel(card, text="Traceback thô và khóa API luôn được lọc khỏi nhật ký.", font=make_font("small"), text_color=self.colors["muted"]).pack(anchor="w", padx=LAYOUT.pad_md, pady=(0, LAYOUT.pad_xs))
        self.full_log_box = ctk.CTkTextbox(card, wrap="word")
        style_textbox(self.full_log_box, mono=True, mode=self.theme_mode)
        self.full_log_box.pack(fill="both", expand=True, padx=LAYOUT.pad_md, pady=(0, LAYOUT.pad_md))
        self._filter_logs()

    def _sync_approve_preview_button(self, *, rendering=False, reason=""):
        button = getattr(self, "approve_preview_button", None)
        if button is None:
            return False
        preview_path = Path(str(getattr(self.controller, "preview_audio_path", "") or "")).expanduser()
        has_preview = preview_path.is_file() and preview_path.stat().st_size > 0
        is_rendering = rendering or getattr(self.controller, "tts_step_status", "") == "Đang chạy"
        enabled = has_preview and not is_rendering
        button.configure(state="normal" if enabled else "disabled")
        if hasattr(self, "approve_preview_hint"):
            if enabled:
                hint = "Preview sẵn sàng — có thể chốt giọng."
            elif is_rendering:
                hint = "Đang render voice; vui lòng chờ hoàn tất."
            else:
                hint = reason or "Chưa có file preview hợp lệ — hãy chọn ‘Tạo preview giọng’."
            self.approve_preview_hint.configure(text=hint)
        return enabled

    def _log(self, level, message):
        logging_method = getattr(logging, {"INFO": "info", "WARN": "warning", "ERROR": "error"}.get(level, "info"))
        logging_method("%s", str(message))
        safe = str(message).split("Traceback (most recent call last):", 1)[0].strip()
        for name in ("secret_ref", "official_ref_entry", "vieneu_secret_entry", "image_api_secret", "social_api_secret"):
            widget = getattr(self, name, None)
            try:
                secret = widget.get().strip()
                if secret: safe = safe.replace(secret, mask_secret_preview(secret))
            except Exception: pass
        if "Traceback" in safe or "API key" in safe or "secret" in safe.lower(): safe = "Đã xảy ra lỗi; hãy kiểm tra cấu hình và thử lại."
        line = f"{level}  {safe}"
        if not hasattr(self, "_log_records"):
            self._log_records = []
        self._log_records.append((level, line))
        if hasattr(self, "log_box"): self._filter_logs()
        if hasattr(self, "status_label"): self.status_label.configure(text=safe[:160])

    def _filter_logs(self, _choice=None):
        choice = self.log_level.get() if hasattr(self, "log_level") else "Tất cả"
        mapping = {"Thông tin": "INFO", "Cảnh báo": "WARN", "Lỗi": "ERROR"}
        rows = [line for level, line in self._log_records if choice == "Tất cả" or level == mapping.get(choice)]
        content = "\n".join(rows[-200:])
        if hasattr(self, "log_box"):
            self.log_box.delete("1.0", "end"); self.log_box.insert("1.0", content)
        if hasattr(self, "full_log_box"):
            try:
                if self.full_log_box.winfo_exists():
                    self.full_log_box.delete("1.0", "end"); self.full_log_box.insert("1.0", content)
            except Exception:
                pass

    def _copy_logs(self):
        self.root.clipboard_clear(); self.root.clipboard_append("\n".join(line for _, line in self._log_records)); return True

    def _clear_logs(self): self._log_records.clear(); self._filter_logs(); self._log("INFO", "Nhật ký đã được xóa.")

    def _clear(self):
        if self.page is None:
            return
        for child in self.page.winfo_children(): child.destroy()
        self.assistant_panel = None

    def _apply_legacy_list_theme(self):
        if not hasattr(self, "legacy_drafts_list"):
            return
        palette = PALETTES[self.theme_mode]
        self.legacy_drafts_list.configure(
            bg=palette.bg_surface_elevated,
            fg=palette.text_primary,
            selectbackground=palette.accent,
            selectforeground=palette.accent_text,
            highlightbackground=palette.border,
        )

    def _apply_theme_to_page(self):
        """Restyle active controls from semantic tokens while preserving button variants."""
        def visit(parent):
            try: children = parent.winfo_children()
            except Exception: return
            for widget in children:
                try:
                    if isinstance(widget, ctk.CTkButton):
                        variant = getattr(widget, "_vide_variant", None)
                        if variant is None:
                            variant = "primary" if getattr(widget, "_vide_primary", False) else "secondary"
                        style_button(widget, variant, mode=self.theme_mode)
                    elif isinstance(widget, ctk.CTkEntry): style_entry(widget, mode=self.theme_mode)
                    elif isinstance(widget, ctk.CTkCheckBox): style_checkbox(widget, mode=self.theme_mode)
                    elif isinstance(widget, ctk.CTkTextbox): style_textbox(widget, mode=self.theme_mode)
                    elif isinstance(widget, ctk.CTkFrame) and getattr(widget, "_vide_card", False):
                        style_card(widget, elevated=bool(getattr(widget, "_vide_elevated", False)), mode=self.theme_mode)
                except Exception: pass
                visit(widget)
        visit(self.page)

    def _heading(self, title, subtitle):
        self.heading_label.configure(text=title); self.subtitle_label.configure(text=subtitle)

    def _toggle_theme(self):
        self.theme_mode = "light" if self.dark else "dark"
        apply_appearance_mode(self.theme_mode)
        self.controller.dark_mode = self.dark
        p = PALETTES[self.theme_mode]
        if hasattr(self, "root"):
            self.root.configure(fg_color=p.bg_app)
        if hasattr(self, "shell"):
            self.shell.configure(fg_color=p.bg_app)
        if hasattr(self, "sidebar"):
            self.sidebar.configure(fg_color=p.bg_sidebar)
        if hasattr(self, "brand"):
            self.brand.configure(text_color=p.text_primary)
        if hasattr(self, "theme_button"):
            self.theme_button.configure(text="☾  Giao diện tối" if self.dark else "☼  Giao diện sáng")
            style_button(self.theme_button, "secondary", mode=self.theme_mode)
        if hasattr(self, "right"):
            self.right.configure(fg_color=p.bg_app)
        if hasattr(self, "header"):
            self.header.configure(fg_color=p.bg_app)
        if hasattr(self, "heading_label"):
            self.heading_label.configure(text_color=p.text_primary)
        if hasattr(self, "subtitle_label"):
            self.subtitle_label.configure(text_color=p.text_muted)
        if hasattr(self, "bottom"):
            self.bottom.configure(fg_color=p.bg_sidebar)
        if hasattr(self, "status_label"):
            self.status_label.configure(text_color=p.text_muted)
        if hasattr(self, "brand_sub"):
            self.brand_sub.configure(text_color=p.text_muted)
        if hasattr(self, "full_log_box"):
            try:
                if self.full_log_box.winfo_exists():
                    style_textbox(self.full_log_box, mono=True, mode=self.theme_mode)
            except Exception:
                pass
        if hasattr(self, "log_box"):
            style_textbox(self.log_box, mono=True, mode=self.theme_mode)
        if hasattr(self, "nav_buttons") and hasattr(self, "_active_route"):
            self._set_active_nav(self._active_route)
        self._apply_theme_to_page()
        self._apply_legacy_list_theme()

    def _dashboard(self):
        self._navigate("dashboard")

    def _label(self, parent, text): ctk.CTkLabel(parent, text=text, font=make_font("subheading"), text_color=self.colors["text"]).pack(anchor="w", padx=LAYOUT.pad_md, pady=(LAYOUT.pad_md, LAYOUT.pad_xs))

    def _settings(self):
        self.controller.navigate("settings"); self._clear()
        self._heading("Thiết lập Audio", "Chọn thể loại, nhân vật, mô hình và giọng đọc.")
        stepper = self._card(self.page, corner_radius=12)
        stepper.pack(fill="x", pady=(0, LAYOUT.gap))
        step_row = ctk.CTkFrame(stepper, fg_color="transparent")
        step_row.pack(fill="x", padx=LAYOUT.pad_md, pady=LAYOUT.pad_sm)
        steps_info = [
            ("① Ý tưởng", "success" if self.controller.genres else "info"),
            (f"② Kịch bản · {self.controller.script_step_status}", "success" if self.controller.script_step_status == "Hoàn tất" else "error" if self.controller.script_step_status == "Thất bại" else "muted"),
            (f"③ Voice · {self.controller.tts_step_status}", "success" if self.controller.tts_step_status == "Hoàn tất" else "error" if self.controller.tts_step_status == "Thất bại" else "muted"),
        ]
        for label, tone in steps_info:
            self._status_badge(step_row, label, tone).pack(side="left", padx=(0, LAYOUT.pad_sm))
        body = ctk.CTkScrollableFrame(self.page, fg_color="transparent"); body.pack(fill="both", expand=True)
        top_row = ctk.CTkFrame(body, fg_color="transparent")
        top_row.pack(fill="x", expand=True)
        left = self._card(top_row); left.pack(side="left", fill="both", expand=True, padx=(0, 8))
        right = self._card(top_row); right.pack(side="left", fill="both", expand=True, padx=(8, 0))
        self._label(left, "Thể loại chính (chọn 1)")
        primary_values = self.controller.available_genres or [""]
        if self.controller.main_genre is None and primary_values[0]:
            self.controller.select_primary_genre(primary_values[0])
        self.primary_genre_var = ctk.StringVar(value=self.controller.main_genre or primary_values[0])
        self.primary_genre_menu = ctk.CTkOptionMenu(
            left, values=primary_values, variable=self.primary_genre_var, width=260,
            command=self._select_primary_genre,
        )
        self.primary_genre_menu.pack(anchor="w", padx=16, pady=(0, 8))
        self._label(left, "Thể loại phụ (tùy chọn, chọn nhiều)")
        checks = ctk.CTkFrame(left, fg_color="transparent"); checks.pack(fill="x", padx=12)
        self.genre_checks = checks
        self.genre_vars = {}
        self.genre_check_widgets = {}
        for i, genre in enumerate(self.controller.available_genres):
            var = ctk.BooleanVar(value=any(item.casefold() == genre.casefold() for item in self.controller.genres[1:]))
            self.genre_vars[genre] = var
            checkbox = ctk.CTkCheckBox(checks, text=genre, variable=var, command=lambda name=genre, value=var: self._select_secondary_genre(name, value))
            self.genre_check_widgets[genre] = checkbox
            if genre.casefold() == (self.controller.main_genre or "").casefold():
                checkbox.grid_remove()
            else:
                secondary_index = len([name for name in self.controller.available_genres[:i] if name.casefold() != (self.controller.main_genre or "").casefold()])
                checkbox.grid(row=secondary_index // 2, column=secondary_index % 2, sticky="w", padx=4, pady=5)
        add = ctk.CTkFrame(left, fg_color="transparent"); add.pack(fill="x", padx=14, pady=7)
        self.genre_entry = ctk.CTkEntry(add, placeholder_text="Thể loại mới"); self.genre_entry.pack(side="left", fill="x", expand=True)
        self._button(add, "+", self._add_genre, "secondary", width=42).pack(side="left", padx=5)
        self.genre_delete_var = ctk.StringVar(value=self.controller.available_genres[0] if self.controller.available_genres else "")
        self.genre_delete_menu = ctk.CTkOptionMenu(add, values=self.controller.available_genres or [""], variable=self.genre_delete_var, width=150)
        self.genre_delete_menu.pack(side="left", padx=5)
        self._button(add, "Xóa", self._delete_genre, "secondary", width=54).pack(side="left", padx=2)
        self.genre_info = ctk.CTkLabel(left, text="", anchor="w", text_color=self.colors["muted"]); self.genre_info.pack(fill="x", padx=16)
        self._label(left, "Mô tả ngắn / Ý tưởng khởi đầu (tùy chọn)")
        self.project_idea_box = ctk.CTkTextbox(left, height=58, wrap="word")
        style_textbox(self.project_idea_box, mode=self.theme_mode)
        self.project_idea_placeholder = "VD: Nam chính và nữ chính gặp nhau qua một sự cố ở bệnh viện..."
        self._set_project_idea_widget(self.controller.project_idea)
        self.project_idea_box.pack(fill="x", padx=16, pady=(0, 8))
        self.project_idea_box.bind("<FocusIn>", self._project_idea_focus_in)
        self.project_idea_box.bind("<FocusOut>", self._project_idea_focus_out)
        self.project_idea_box.bind("<KeyRelease>", self._project_idea_changed)
        self._label(left, "Nhân vật chính"); self.character = ctk.StringVar(value=self.controller.main_character)
        self.character_segmented = ctk.CTkSegmentedButton(left, values=["Nam", "Nữ"], variable=self.character,
            command=lambda value: self.controller.save_project_setting("main_character", value))
        self.character_segmented.pack(anchor="w", padx=16)
        self._label(left, "Ending"); self.ending = ctk.StringVar(value=self.controller.ending)
        self.ending_segmented = ctk.CTkSegmentedButton(left, values=["Bad Ending", "Open Ending", "Good Ending"], variable=self.ending,
            command=lambda value: self.controller.save_project_setting("ending", value))
        self.ending_segmented.pack(fill="x", padx=16)
        self._sync_story_segmented_buttons()
        if getattr(self, "root", None) is not None and hasattr(self.root, "after"):
            self.root.after(0, self._sync_story_segmented_buttons)
        self._label(left, "Số chương"); self.chapter = ctk.CTkEntry(left, width=130); self.chapter.insert(0, str(self.controller.chapter_count)); self.chapter.pack(anchor="w", padx=16, pady=(0, 4))
        self._label(left, "Ngôi kể")
        narrative_style_labels = {
            "first_person_healing": 'Ngôi thứ 1 ("Tôi")',
            "third_person": "Ngôi thứ 3 (Mặc định)",
        }
        narrative_style_values = list(narrative_style_labels.values())
        self.narrative_style_var = ctk.StringVar(value=narrative_style_labels.get(
            self.controller.narrative_style, narrative_style_values[0]))
        ctk.CTkOptionMenu(left, values=narrative_style_values, variable=self.narrative_style_var,
            command=lambda value: self.controller.save_narrative_style(
                next(key for key, label in narrative_style_labels.items() if label == value)
            )).pack(fill="x", padx=16, pady=(0, 6))
        self._label(left, "Chế độ Audio")
        self.audio_role_mode_var = ctk.StringVar(value="Không phân vai (1 giọng)" if self.controller.audio_role_mode == "single" else "Phân vai (nhiều giọng)")
        ctk.CTkOptionMenu(left, values=["Không phân vai (1 giọng)", "Phân vai (nhiều giọng)"],
            variable=self.audio_role_mode_var, command=self._audio_role_mode_changed).pack(fill="x", padx=16, pady=(0, 6))
        self.audio_role_warning = ctk.CTkLabel(left, text="", anchor="w", text_color="#b87919", wraplength=400)
        self.audio_role_warning.pack(fill="x", padx=16, pady=(0, 6))
        self._update_audio_role_status()
        self.chapter.bind("<FocusOut>", lambda _event: self._refresh_chapter_selector_from_count())
        self.chapter.bind("<Return>", lambda _event: self._refresh_chapter_selector_from_count())
        ctk.CTkLabel(left, text="Mỗi chương cần > 1.500 từ trước khi xuất voice / đăng bài.", font=make_font("small"), text_color=self.colors["muted"]).pack(anchor="w", padx=16, pady=(0, 14))
        self._render_script_api_section(right)
        self._render_image_api_section(right)
        ctk.CTkLabel(right, text="Effort cho lượt chạy hiện tại", text_color=self.colors["muted"]).pack(anchor="w", padx=16, pady=(2, 0))
        self.quick_effort_var = ctk.StringVar(value=self._effort_label(self.controller.llm_effort))
        ctk.CTkOptionMenu(right, values=["Mặc định (không gửi)", "minimal", "low", "medium", "high"],
            variable=self.quick_effort_var, command=self._quick_effort_changed).pack(fill="x", padx=16, pady=(2, 4))
        self._render_aux_api_setup(right)
        self.config_test_status = ctk.CTkLabel(right, text="Chạy thử gồm hai bước độc lập.", anchor="w", text_color=self.colors["muted"], wraplength=390)
        self.config_test_status.pack(fill="x", padx=16, pady=(2, 4))
        self.script_step_label = ctk.CTkLabel(right, text="Bước 1: Viết kịch bản (LLM) · Chưa chạy", anchor="w", text_color=self.colors["muted"], wraplength=390)
        self.script_step_label.pack(fill="x", padx=16, pady=2)
        llm_progress_row = ctk.CTkFrame(right, fg_color="transparent")
        llm_progress_row.pack(fill="x", padx=16, pady=(2, 4))
        self.llm_progress_label = ctk.CTkLabel(llm_progress_row, text="LLM: chưa chạy", anchor="w", text_color=self.colors["muted"], wraplength=320)
        self.llm_progress_label.pack(side="left", fill="x", expand=True)
        self._active_llm_cancel_button = self._button(llm_progress_row, "Hủy", self._cancel_llm_request, "danger", state="disabled", width=70)
        self._set_llm_cancel_visible(False)
        self.tts_step_label = ctk.CTkLabel(right, text="Bước 2: Tạo voice (TTS) · Chưa chạy", anchor="w", text_color=self.colors["muted"], wraplength=390)
        self.tts_step_label.pack(fill="x", padx=16, pady=2)
        self._label(right, "Agent hỗ trợ sáng tạo · tùy chọn")
        self.outline_agent_var = ctk.BooleanVar(value=self.controller.outline_agent_enabled)
        self.context_agent_var = ctk.BooleanVar(value=self.controller.context_agent_enabled)
        self.psychology_agent_var = ctk.BooleanVar(value=self.controller.psychology_agent_enabled)
        self.consistency_agent_var = ctk.BooleanVar(value=self.controller.consistency_agent_enabled)
        self.summary_agent_var = ctk.BooleanVar(value=self.controller.summary_agent_enabled)
        agent_row = ctk.CTkFrame(right, fg_color="transparent"); agent_row.pack(fill="x", padx=12)
        agent_controls = (
            ("outline_agent_var", "outline_agent_enabled", "Dàn ý & Nhịp truyện"),
            ("context_agent_var", "context_agent_enabled", "Bối cảnh"),
            ("psychology_agent_var", "psychology_agent_enabled", "Tâm lý"),
            ("consistency_agent_var", "consistency_agent_enabled", "Rà soát nhất quán"),
            ("summary_agent_var", "summary_agent_enabled", "Tóm tắt"),
        )
        for index, (var_name, attr_name, label) in enumerate(agent_controls):
            variable = getattr(self, var_name)
            checkbox = ctk.CTkCheckBox(
                agent_row, text=label, variable=variable,
                command=lambda value=variable, attr=attr_name: setattr(self.controller, attr, bool(value.get())),
            )
            style_checkbox(checkbox, mode=self.theme_mode)
            checkbox.grid(row=index // 2, column=index % 2, sticky="w", padx=4, pady=3)
        agent_description = ctk.CTkLabel(
            agent_row,
            text=(f"{CREATIVE_AGENT_METADATA['outline_pacing']['description']}  "
                  f"{CREATIVE_AGENT_METADATA['consistency_review']['description']}"),
            font=make_font("small"), text_color=PALETTES[self.theme_mode].text_muted,
            wraplength=360, justify="left",
        )
        agent_description.grid(row=3, column=0, columnspan=2, sticky="w", padx=4, pady=(2, 4))
        action_row = ctk.CTkFrame(right, fg_color="transparent")
        action_row.pack(fill="x", padx=16, pady=(6, 4))
        for column in range(3):
            action_row.grid_columnconfigure(column, weight=1, uniform="story_actions")
        self.run_test_button = ctk.CTkButton(
            action_row, text="Chạy thử · Bước 1", command=self._run_configuration_test,
            font=make_font("body"),
        )
        self.run_test_button._vide_variant = "secondary"
        style_button(self.run_test_button, "secondary", mode=self.theme_mode)
        self.run_test_button.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.script_draft_button = self._button(action_row, "Xem bản thảo", self._show_script_draft, "secondary", state="disabled")
        self.script_draft_button.grid(row=0, column=1, sticky="ew", padx=4)
        # One primary full-chapter render action replaces the duplicate "Xuất voice · Bước 2" button.
        self.render_selected_button = self._button(action_row, "Render chương đang chọn", self._render_selected_chapter, "primary", state="disabled")
        self.render_selected_button.grid(row=0, column=2, sticky="ew", padx=(4, 0))
        chapter_row = ctk.CTkFrame(right, fg_color="transparent")
        chapter_row.pack(fill="x", padx=16, pady=(0, 4))
        chapter_items = self.controller.chapter_selector_items()
        chapter_labels = [f"Chương {item['chapter_index']} · {item['status']}" for item in chapter_items] or ["(chưa có chương)"]
        selected_number = getattr(self.controller, "selected_chapter_number", None)
        if selected_number is None and self.controller.chapters:
            selected_number = int(self.controller.chapters[self.controller.selected_chapter_index].get("chapter_index", self.controller.selected_chapter_index + 1))
        selected_chapter = next((label for label in chapter_labels if label.startswith(f"Chương {selected_number} ·")), chapter_labels[0])
        self.chapter_selector_var = ctk.StringVar(value=selected_chapter)
        self.chapter_selector = ctk.CTkOptionMenu(chapter_row, values=chapter_labels,
                                                  variable=self.chapter_selector_var,
                                                  command=self._chapter_selector_changed)
        self.chapter_selector.pack(side="left", fill="x", expand=True, padx=(0, 4))
        self._refresh_chapter_selector()
        self.edit_selected_chapter_button = self._button(
            chapter_row, "Mở / sửa", self._edit_selected_chapter, "secondary")
        self.edit_selected_chapter_button.pack(side="left", padx=(0, 5))
        self.create_new_project_button = self._button(
            chapter_row, "Dự án mới", self._create_new_project, "ghost")
        self.create_new_project_button.pack(side="left")
        render_section = self._card(right, elevated=True, corner_radius=10)
        render_section.pack(fill="x", padx=14, pady=(0, 8))
        self.combine_chapters_var = ctk.BooleanVar(value=False)
        self.skip_rendered_var = ctk.BooleanVar(value=True)
        render_options = ctk.CTkFrame(render_section, fg_color="transparent")
        render_options.pack(fill="x", padx=10, pady=(8, 2))
        self.combine_chapters_check = ctk.CTkCheckBox(render_options, text="Ghép file full sau khi render",
                                                       variable=self.combine_chapters_var)
        self.combine_chapters_check.pack(side="left", padx=(0, 12))
        ctk.CTkCheckBox(render_options, text="Bỏ qua chương đã render (Resume)", variable=self.skip_rendered_var).pack(side="left")
        self.batch_actions = ctk.CTkFrame(render_section, fg_color="transparent")
        self.batch_actions.pack(fill="x", padx=10, pady=(3, 8))
        self.render_all_chapters_button = self._button(
            self.batch_actions, "Render tất cả chương", self._render_all_chapters, "secondary")
        self.render_all_chapters_button.pack(side="left", padx=(0, 6))
        self.multi_select_button = self._button(self.batch_actions, "Chọn nhiều (0)", self._select_and_render_chapters,
                                                "secondary")
        self.multi_select_button.pack(side="left", padx=(0, 6))
        self.resume_script_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(self.batch_actions, text="Resume kịch bản", variable=self.resume_script_var).pack(side="left", padx=(0, 6))
        self.generate_all_scripts_button = self._button(
            self.batch_actions, "Tạo kịch bản tất cả chương", self._generate_all_scripts, "primary"
        )
        self.generate_all_scripts_button.pack(side="left")

        group_render_frame = ctk.CTkFrame(render_section, fg_color="transparent")
        group_render_frame.pack(fill="x", padx=10, pady=(0, 8))
        group_mode_row = ctk.CTkFrame(group_render_frame, fg_color="transparent")
        group_mode_row.pack(fill="x", pady=(0, 4))
        ctk.CTkLabel(
            group_mode_row, text="Render & ghép nhóm:", anchor="w",
            text_color=self.colors["muted"],
        ).pack(side="left", padx=(0, 8))
        self.chapter_group_mode_var = ctk.StringVar(value="Tự chia lô")
        self.chapter_group_mode_menu = ctk.CTkOptionMenu(
            group_mode_row,
            values=["Tự chia lô", "Chọn thủ công"],
            variable=self.chapter_group_mode_var,
            command=self._chapter_group_mode_changed,
            width=130,
        )
        self.chapter_group_mode_menu.pack(side="left", padx=(0, 6))
        self.chapter_group_input = ctk.CTkEntry(
            group_mode_row, width=230,
            placeholder_text="Kích thước lô · trống = tất cả",
        )
        self.chapter_group_input.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.chapter_group_input.bind("<Return>", lambda _event: self._render_chapter_groups())
        self.render_chapter_groups_button = self._button(
            group_mode_row, "Render & ghép nhóm chương", self._render_chapter_groups, "primary",
        )
        self.render_chapter_groups_button.pack(side="left")
        self.chapter_group_status_label = ctk.CTkLabel(
            group_render_frame,
            text="Tự chia lô: để trống sẽ ghép toàn bộ chương có kịch bản.",
            anchor="w", text_color=self.colors["muted"], wraplength=760,
        )
        self.chapter_group_status_label.pack(fill="x")

        self.batch_progress_frame = ctk.CTkFrame(render_section, fg_color="transparent")
        self.batch_progress_frame.pack(fill="x", padx=10, pady=(0, 8))
        self.batch_progress_bar = ctk.CTkProgressBar(self.batch_progress_frame)
        self.batch_progress_bar.pack(fill="x", pady=(0, 4))
        self.batch_progress_bar.set(0)
        batch_status_row = ctk.CTkFrame(self.batch_progress_frame, fg_color="transparent")
        batch_status_row.pack(fill="x")
        self.batch_status_label = ctk.CTkLabel(batch_status_row, text="", anchor="w", text_color=self.colors["muted"])
        self.batch_status_label.pack(side="left", fill="x", expand=True)
        self.stop_batch_button = self._button(batch_status_row, "Dừng sau chương hiện tại",
                                              self._request_batch_stop, "danger", state="disabled",
                                              border_width=2)
        self.stop_batch_button.pack(side="right", padx=(8, 0))
        self.batch_progress_frame.pack_forget()
        self._render_visual_generation_panel(body)
        # Legacy drafts live in their own full-width dark-theme card below current-project rendering.
        self.legacy_card = self._card(body, elevated=True, corner_radius=10)
        self.legacy_card.pack(fill="x", pady=(0, 8))
        ctk.CTkLabel(self.legacy_card, text="Thư mục bản thảo cũ", font=make_font("subheading"),
                     text_color=self.colors["text"]).pack(anchor="w", padx=12, pady=(9, 4))
        legacy_actions = ctk.CTkFrame(self.legacy_card, fg_color="transparent")
        legacy_actions.pack(fill="x", padx=10, pady=(0, 5))
        self._button(legacy_actions, "Mở thư mục…", self._open_legacy_draft_folder, "secondary").pack(side="left", padx=(0, 6))
        self.legacy_preview_button = self._button(legacy_actions, "Xem bản thảo cũ", self._preview_legacy_draft, "ghost", state="disabled")
        self.legacy_preview_button.pack(side="left")
        legacy_list_frame = ctk.CTkFrame(self.legacy_card, fg_color=PALETTES[self.theme_mode].bg_surface_elevated,
                                         corner_radius=8)
        legacy_list_frame.pack(fill="x", padx=10, pady=(0, 6))
        legacy_list_frame._vide_card = True
        self.legacy_checks_frame = ctk.CTkFrame(legacy_list_frame, fg_color="transparent")
        self.legacy_checks_frame.pack(fill="x", padx=4, pady=4)
        self.legacy_selection_actions = ctk.CTkFrame(self.legacy_card, fg_color="transparent")
        self.legacy_selection_actions.pack(fill="x", padx=10, pady=(0, 5))
        self._button(self.legacy_selection_actions, "Chọn tất cả", self._select_all_legacy_drafts, "secondary").pack(side="left", padx=(0, 6))
        self._button(self.legacy_selection_actions, "Bỏ chọn", self._deselect_legacy_drafts, "ghost").pack(side="left", padx=(0, 10))
        self.split_legacy_chapters_var = ctk.BooleanVar(value=False)
        self.split_legacy_chapters_check = ctk.CTkCheckBox(
            self.legacy_selection_actions, text='Tách theo tiêu đề "Chương X"',
            variable=self.split_legacy_chapters_var, command=self._rebuild_legacy_checkboxes)
        self.split_legacy_chapters_check.pack(side="left")
        self.legacy_render_button = self._button(self.legacy_card, "Tạo voice bản cũ (0)", self._render_legacy_drafts,
                                                 "primary", height=38)
        self.legacy_render_button.pack(anchor="w", padx=10, pady=(0, 10))
        self._label(right, "Voice / TTS · độc lập với LLM")
        mode_labels = {"vieneu": "VieNeu-TTS (Local API)", "gtts": "gTTS (qua Internet)", "custom": "Endpoint riêng /audio/speech"}
        self.tts_mode = ctk.StringVar(value=mode_labels.get(self.controller.tts_mode, mode_labels["vieneu"]))
        ctk.CTkOptionMenu(right, values=list(mode_labels.values()), variable=self.tts_mode, command=self._tts_mode_changed).pack(fill="x", padx=16, pady=3)
        language_labels = {"vi": "Tiếng Việt · vi", "en": "English · en", "fr": "Français · fr", "ja": "日本語 · ja", "ko": "한국어 · ko", "zh-CN": "中文 · zh-CN", "es": "Español · es", "de": "Deutsch · de"}
        self.tts_language = ctk.StringVar(value=language_labels.get(self.controller.tts_language, "Tiếng Việt · vi"))
        ctk.CTkOptionMenu(right, values=list(language_labels.values()), variable=self.tts_language, command=self._tts_language_changed).pack(fill="x", padx=16, pady=(2, 4))
        self.tts_config_panel = self._card(right, elevated=True, corner_radius=10)
        ctk.CTkLabel(self.tts_config_panel, text="API URL", text_color=self.colors["muted"]).pack(anchor="w", padx=8, pady=(7, 0))
        self.tts_url_entry = ctk.CTkEntry(self.tts_config_panel, placeholder_text="http://localhost:8000 hoặc URL /audio/speech")
        self.tts_url_entry.insert(0, self.controller.tts_url)
        self.tts_url_entry.pack(fill="x", padx=8, pady=(2, 3))
        self._button(self.tts_config_panel, "Lưu + Tải danh sách giọng", self._save_and_load_tts, "secondary").pack(anchor="w", padx=8, pady=4)
        self.tts_status = ctk.CTkLabel(self.tts_config_panel, text="VieNeu-TTS sẵn sàng · http://localhost:8000" if self.controller.tts_mode == "vieneu" and self.controller.tts_url else "", text_color="#36a269" if self.controller.tts_mode == "vieneu" and self.controller.tts_url else self.colors["muted"])
        self.tts_status.pack(anchor="w", padx=8, pady=(0, 6))
        self.tts_config_panel.pack(fill="x", padx=14, pady=(0, 5))
        self._label(right, "Phân vai VieNeu-TTS")
        self.vieneu_panel = self._card(right, elevated=True, corner_radius=10)
        self.vieneu_voice_options = ["(chưa tải)"]
        self.vieneu_voice_menus = {}
        self.vieneu_voice_rows = {}
        for speaker in ("narrator", "nam", "hanh"):
            row = ctk.CTkFrame(self.vieneu_panel, fg_color="transparent")
            self.vieneu_voice_rows[speaker] = row
            row.pack(fill="x", padx=8, pady=2)
            ctk.CTkLabel(row, text=speaker, width=90, anchor="w", text_color=self.colors["muted"]).pack(side="left")
            var = ctk.StringVar(value=self.controller.vieneu_voice_map.get(speaker, ""))
            menu = ctk.CTkOptionMenu(row, values=self.vieneu_voice_options, variable=var)
            menu.pack(side="left", fill="x", expand=True)
            self.vieneu_voice_menus[speaker] = (var, menu)
        self.vieneu_panel.pack(fill="x", padx=14, pady=4)
        self.vieneu_advanced = ctk.CTkFrame(self.tts_config_panel, fg_color="transparent")
        self.vieneu_advanced_open = False
        self.vieneu_advanced_toggle = self._button(self.tts_config_panel, "▸ Nâng cao", self._toggle_vieneu_advanced, "ghost")
        self.vieneu_advanced_toggle.pack(anchor="w", padx=8, pady=3)
        self.vieneu_default_entry = ctk.CTkEntry(self.vieneu_advanced, placeholder_text="Model · vieneu-tts")
        self.vieneu_default_entry.insert(0, self.controller.vieneu_model if self.controller.tts_mode == "vieneu" else self.controller.tts_custom_model)
        self.vieneu_default_entry.pack(fill="x", padx=8, pady=2)
        self.vieneu_secret_entry = ctk.CTkEntry(self.vieneu_advanced, placeholder_text="API key/secret_ref (tùy chọn)", show="•")
        self.vieneu_secret_entry.pack(fill="x", padx=8, pady=2)
        self.vieneu_add_label = ctk.CTkEntry(self.vieneu_advanced, placeholder_text="Nhãn hiển thị")
        self.vieneu_add_voice_entry = ctk.CTkEntry(self.vieneu_advanced, placeholder_text="Voice ID trên server")
        self.vieneu_add_ref = ctk.CTkEntry(self.vieneu_advanced, placeholder_text="ref_audio tùy chọn (.wav/.mp3)")
        for entry in (self.vieneu_add_label, self.vieneu_add_voice_entry, self.vieneu_add_ref): entry.pack(fill="x", padx=8, pady=2)
        self._button(self.vieneu_advanced, "Thêm giọng", self._vieneu_add_voice, "secondary").pack(anchor="w", padx=8, pady=3)
        if self.controller.tts_mode != "vieneu": self.vieneu_panel.pack_forget()
        self._sync_role_voice_controls()
        self.vieneu_preset_var = ctk.StringVar(value=self.controller.vieneu_preset or "Không hậu kỳ")
        self._label(right, "Hậu kỳ âm thanh (FFmpeg preset)")
        ctk.CTkOptionMenu(right, values=["Không hậu kỳ", "warm", "dark"], variable=self.vieneu_preset_var,
            command=lambda value: self.controller.save_audio_preferences(vieneu_preset="" if value == "Không hậu kỳ" else value)).pack(fill="x", padx=16, pady=3)
        self.voice = ctk.StringVar(value=self.controller.voice_gender)
        ctk.CTkLabel(right, text="Ngôn ngữ TTS và voice được giữ khi chuyển trang / mở lại ứng dụng.", font=make_font("small"), text_color=self.colors["muted"]).pack(anchor="w", padx=16, pady=(0, 3))
        player = self._card(right, elevated=True, corner_radius=14); player.pack(fill="x", padx=14, pady=(6, 10))
        ctk.CTkLabel(player, text="Nghe thử giọng · khoảng 27–30 giây", font=make_font("subheading"), text_color=self.colors["text"]).pack(pady=(10, 2))
        self.progress = ctk.CTkProgressBar(player); self.progress.pack(fill="x", padx=16, pady=7)
        self.progress.set(self.controller.preview_position_seconds / 30)
        player_controls = ctk.CTkFrame(player, fg_color="transparent"); player_controls.pack(pady=4)
        self.preview_button = self._button(player_controls, self._preview_icon(), self._toggle_preview, "primary", width=58, height=44)
        self.preview_button.pack(side="left", padx=4)
        self._button(player_controls, "■ Dừng", self._stop_preview, "secondary", width=86, height=40).pack(side="left", padx=4)
        self._button(player_controls, "Tạo preview giọng", self._export_voice, "secondary").pack(side="left", padx=4)
        self.approve_preview_button = self._button(player_controls, "Chốt giọng & render phần còn lại", self._approve_voice_preview, "primary", state="disabled")
        self.approve_preview_button.pack(side="left", padx=4)
        self.voice_player = None
        self.preview_label = ctk.CTkLabel(player, text=self._preview_text(), text_color=self.colors["muted"]); self.preview_label.pack(pady=(2, 2))
        self.approve_preview_hint = ctk.CTkLabel(player, text="Chưa có file preview", font=make_font("small"), text_color=self.colors["muted"])
        self.approve_preview_hint.pack(pady=(0, 8))
        self._sync_approve_preview_button()
        self.tts_progress_bar = ctk.CTkProgressBar(self.page)
        self.tts_progress_bar.pack(fill="x", side="bottom", pady=(0, 4))
        self.tts_progress_bar.set(self.controller.tts_progress)
        self._footer(self._dashboard, self._continue); self._bubble()

    def _render_visual_generation_panel(self, parent):
        """Render the optional, independent scene-image and static-video workflow."""
        card = self._card(parent, elevated=True, corner_radius=10)
        card.pack(fill="x", pady=(0, 8))
        self.visual_panel_expanded = False
        self.visual_panel_toggle = self._button(
            card, "＋ Hình ảnh & Video tĩnh (16:9)", self._toggle_visual_generation_panel,
            "secondary", anchor="w",
        )
        self.visual_panel_toggle.pack(fill="x", padx=8, pady=6)
        self.visual_panel_content = ctk.CTkFrame(card, fg_color="transparent")
        row = ctk.CTkFrame(self.visual_panel_content, fg_color="transparent")
        row.pack(fill="x", padx=8, pady=(2, 5))
        ctk.CTkLabel(row, text="Số cảnh", text_color=self.colors["muted"]).pack(side="left", padx=(0, 8))
        self.visual_target_scenes_entry = ctk.CTkEntry(row, width=76)
        self.visual_target_scenes_entry.insert(0, "5")
        self.visual_target_scenes_entry.pack(side="left")
        self.visual_generate_button = self._button(
            row, "Tạo kế hoạch & sinh ảnh", self._start_visual_image_generation, "primary")
        self.visual_generate_button.pack(side="left", padx=8)
        self.visual_video_button = self._button(
            row, "Ghép video 16:9 (FFmpeg)", self._start_static_video_render, "secondary")
        self.visual_video_button.pack(side="left")
        self.visual_status_label = ctk.CTkLabel(
            self.visual_panel_content, text="Ảnh/video là tùy chọn, độc lập với Story và TTS.",
            anchor="w", justify="left", wraplength=900, text_color=self.colors["muted"],
        )
        self.visual_status_label.pack(fill="x", padx=8, pady=(0, 5))
        self.visual_thumbnail_frame = ctk.CTkFrame(self.visual_panel_content, fg_color="transparent")
        self.visual_thumbnail_frame.pack(fill="x", padx=8, pady=(0, 8))

    def _toggle_visual_generation_panel(self):
        self.visual_panel_expanded = not getattr(self, "visual_panel_expanded", False)
        if self.visual_panel_expanded:
            self.visual_panel_content.pack(fill="x", padx=8, pady=(0, 6))
            self.visual_panel_toggle.configure(text="－ Hình ảnh & Video tĩnh (16:9)")
            self._refresh_visual_thumbnails()
        else:
            self.visual_panel_content.pack_forget()
            self.visual_panel_toggle.configure(text="＋ Hình ảnh & Video tĩnh (16:9)")

    def _visual_context(self):
        controller = self.controller
        chapters = [item for item in getattr(controller, "chapters", []) if isinstance(item, dict)]
        current = str(getattr(controller, "generated_script_text", "") or "").strip()
        if current:
            selected = getattr(controller, "selected_chapter_number", None)
            found = next((item for item in chapters if item.get("chapter_index") == selected), None)
            if found is None:
                chapters = chapters + [{"chapter_index": selected or 1, "script_text": current}]
            else:
                chapters = [dict(item, script_text=current) if item is found else item for item in chapters]
        chapters = sorted((item for item in chapters if str(item.get("script_text") or "").strip()),
                          key=lambda item: int(item.get("chapter_index", 0) or 0))
        if not chapters:
            raise RuntimeError("Chưa có nội dung kịch bản để lập kế hoạch hình ảnh.")
        texts = [f"Chương {item.get('chapter_index', index + 1)}\\n{item['script_text']}"
                 for index, item in enumerate(chapters)]
        bibles = []
        for item in chapters:
            request = item.get("generation_request")
            bible = request.get("story_bible") if isinstance(request, dict) else None
            if bible and bible not in bibles:
                bibles.append(bible)
        story_bible = bibles[-1] if len(bibles) == 1 else bibles or {}
        slug = controller._safe_project_slug(getattr(controller, "project_id", "project"))
        return "\\n\\n".join(texts), story_bible, get_visual_output_paths(slug)

    def _visual_after(self, callback):
        root = getattr(self, "root", None)
        if root is not None:
            try:
                root.after(0, callback)
            except Exception:
                pass

    def _set_visual_status(self, text, *, error=False):
        widget = getattr(self, "visual_status_label", None)
        if widget is not None:
            try:
                if widget.winfo_exists():
                    widget.configure(text=str(text), text_color="#d34b52" if error else "#36a269" if "hoàn tất" in str(text).lower() else self.colors["muted"])
            except Exception:
                pass

    def _start_visual_image_generation(self):
        if getattr(self, "_visual_job_running", False):
            self._set_visual_status("Đang có tác vụ hình ảnh/video chạy.", error=True)
            return
        try:
            target_scenes = int(self.visual_target_scenes_entry.get().strip())
            if not 1 <= target_scenes <= 30:
                raise ValueError("Số cảnh phải từ 1 đến 30.")
            chapters_text, story_bible, paths = self._visual_context()
        except Exception as exc:
            self._set_visual_status(str(exc), error=True)
            return
        self._visual_job_running = True
        self.visual_generate_button.configure(state="disabled")
        self.visual_video_button.configure(state="disabled")
        self._set_visual_status("Đang lập kế hoạch và gọi API tạo ảnh…")

        def worker():
            try:
                plan = build_visual_plan(chapters_text, story_bible, target_scenes=target_scenes)
                save_visual_plan(plan, paths["visual_plan_path"])
                images = generate_scene_images(plan, paths["visuals_dir"])
                result = (plan, images, paths)
                error = None
            except Exception as exc:
                result, error = None, str(exc)

            def finish():
                self._visual_job_running = False
                if hasattr(self, "visual_generate_button"):
                    self.visual_generate_button.configure(state="normal")
                if hasattr(self, "visual_video_button"):
                    self.visual_video_button.configure(state="normal")
                if error:
                    self._set_visual_status(f"Lỗi tạo ảnh: {error}", error=True)
                else:
                    plan, images, out_paths = result
                    self._set_visual_status(f"Tạo ảnh hoàn tất: {len(images)} scene · {out_paths['visuals_dir']}")
                    self._refresh_visual_thumbnails(images)
            self._visual_after(finish)

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "mode": "async_started"}

    def _refresh_visual_thumbnails(self, images=None):
        frame = getattr(self, "visual_thumbnail_frame", None)
        if frame is None:
            return
        try:
            for child in frame.winfo_children():
                child.destroy()
            if images is None:
                _text, _bible, paths = self._visual_context()
                images = sorted(paths["visuals_dir"].glob("scene_*.png")) if paths["visuals_dir"].is_dir() else []
            from PIL import Image
            for image_path in images:
                if not Path(image_path).is_file():
                    continue
                image = Image.open(image_path)
                image.thumbnail((150, 84))
                photo = ctk.CTkImage(light_image=image, dark_image=image, size=image.size)
                tile = ctk.CTkFrame(frame, fg_color="transparent")
                tile.pack(side="left", padx=4)
                label = ctk.CTkLabel(tile, text="", image=photo)
                label.image = photo
                label.pack()
                ctk.CTkLabel(tile, text=Path(image_path).name, font=make_font("small")).pack()
        except Exception as exc:
            self._set_visual_status(f"Không tải được thumbnail: {exc}", error=True)

    def _start_static_video_render(self):
        if getattr(self, "_visual_job_running", False):
            self._set_visual_status("Đang có tác vụ hình ảnh/video chạy.", error=True)
            return
        try:
            _text, _bible, paths = self._visual_context()
            plan_path = paths["visual_plan_path"]
            plan = __import__("json").loads(plan_path.read_text(encoding="utf-8"))
            scene_count = len(plan.get("scenes", []))
            images = [paths["visuals_dir"] / f"scene_{int(item['scene_index']):02d}.png" for item in plan["scenes"]]
            if scene_count < 1 or any(not path.is_file() or path.stat().st_size <= 0 for path in images):
                raise RuntimeError("Chưa có đủ ảnh scene theo visual_plan.json; hãy tạo ảnh trước.")
            audio_candidates = []
            selected_audio = Path(getattr(self.controller, "voice_output_path", ""))
            if selected_audio.is_file() and selected_audio.suffix.lower() == ".mp3":
                audio_candidates.append(selected_audio)
            audio_candidates.extend([paths["project_dir"] / "voice" / "full_story.mp3"])
            audio_candidates.extend(sorted((paths["project_dir"] / "voice").glob("chuong_*.mp3"))
                                    if (paths["project_dir"] / "voice").is_dir() else [])
            audio_path = next((path for path in audio_candidates if path.is_file() and path.stat().st_size > 0), None)
            if audio_path is None:
                raise RuntimeError("Cần file audio .mp3 đã render trong voice/ trước khi ghép video.")
        except Exception as exc:
            self._set_visual_status(str(exc), error=True)
            return {"ok": False, "error": str(exc)}
        self._visual_job_running = True
        self.visual_generate_button.configure(state="disabled")
        self.visual_video_button.configure(state="disabled")
        self._set_visual_status(f"Đang ghép video từ {audio_path.name} bằng FFmpeg…")

        def worker():
            try:
                output = render_static_video_ffmpeg(paths["visuals_dir"], audio_path,
                    paths["video_path"], plan_path)
                error = None
            except Exception as exc:
                output, error = None, str(exc)

            def finish():
                self._visual_job_running = False
                if hasattr(self, "visual_generate_button"):
                    self.visual_generate_button.configure(state="normal")
                if hasattr(self, "visual_video_button"):
                    self.visual_video_button.configure(state="normal")
                self._set_visual_status(f"Video hoàn tất: {output}" if not error else f"Lỗi FFmpeg: {error}", error=bool(error))
            self._visual_after(finish)

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "mode": "async_started"}

    def _render_script_api_section(self, parent):
        """Wrap the existing official/gateway LLM controls in a collapsed parent."""
        # Explicit navigation from API & Accounts may open the requested section;
        # otherwise no saved/current section is expanded by default.
        self.script_api_expanded = self.controller.api_section is not None
        self.model_type_var = ctk.StringVar(value=self.controller.model_type)
        card = self._card(parent, elevated=True, corner_radius=10)
        card.pack(fill="x", padx=12, pady=(4, 6))
        header = ctk.CTkFrame(card, fg_color="transparent")
        header.pack(fill="x", padx=8, pady=6)
        self.script_api_toggle = ctk.CTkButton(
            header, text=("－ " if self.script_api_expanded else "＋ ") + "API kịch bản (LLM)", anchor="w",
            command=self._toggle_script_api_section,
        )
        self.script_api_toggle.pack(side="left", fill="x", expand=True)
        self.script_api_active_label = ctk.CTkLabel(
            header, text="", font=make_font("small"), text_color=self.colors["muted"],
        )
        self.script_api_active_label.pack(side="right", padx=(8, 4))
        self.script_api_content = ctk.CTkFrame(card, fg_color="transparent")
        self._render_model_picker(self.script_api_content)
        if self.script_api_expanded:
            self.script_api_content.pack(fill="x", padx=4, pady=(0, 8))
        self.script_api_toggle.configure(text=("－ " if self.script_api_expanded else "＋ ") + "API kịch bản (LLM)")
        self._refresh_script_api_active_label()

    def _refresh_script_api_active_label(self):
        if not hasattr(self, "script_api_active_label"):
            return
        mode = "Bên thứ 3" if self.controller.model_type == "third_party_gateway" else "Chính hãng"
        self.script_api_active_label.configure(text=f"Đang dùng: {mode}")

    def _toggle_script_api_section(self):
        self.script_api_expanded = not self.script_api_expanded
        if self.script_api_expanded:
            self.script_api_content.pack(fill="x", padx=4, pady=(0, 8))
        else:
            self.script_api_content.pack_forget()
        self.script_api_toggle.configure(text=("－ " if self.script_api_expanded else "＋ ") + "API kịch bản (LLM)")
        self._refresh_script_api_active_label()

    def _render_image_api_section(self, parent):
        """Render separate official and third-party image API profiles."""
        configs = self.controller.image_api_configs
        self.image_api_active_mode = configs.get("active_mode", "official")
        self.image_api_section_open = {"official": False, "third_party": False}
        self.image_api_expanded = False
        card = self._card(parent, elevated=True, corner_radius=10)
        card.pack(fill="x", padx=12, pady=(0, 6))
        header = ctk.CTkFrame(card, fg_color="transparent")
        header.pack(fill="x", padx=8, pady=6)
        self.image_api_toggle = ctk.CTkButton(
            header, text="＋ API ảnh", anchor="w", command=self._toggle_image_api_section,
        )
        self.image_api_toggle.pack(side="left", fill="x", expand=True)
        self.image_api_active_label = ctk.CTkLabel(
            header, text="", font=make_font("small"), text_color=self.colors["muted"],
        )
        self.image_api_active_label.pack(side="right", padx=(8, 4))
        self.image_api_content = ctk.CTkFrame(card, fg_color="transparent")
        active = "Chính hãng" if self.image_api_active_mode == "official" else "Bên thứ 3"
        self.image_api_mode_var = ctk.StringVar(value=active)
        mode_row = ctk.CTkFrame(self.image_api_content, fg_color="transparent")
        mode_row.pack(fill="x", padx=10, pady=(4, 2))
        ctk.CTkLabel(mode_row, text="Chế độ đang dùng", text_color=self.colors["muted"]).pack(side="left", padx=(4, 8))
        self.image_api_mode_toggle = ctk.CTkSegmentedButton(
            mode_row, values=["Chính hãng", "Bên thứ 3"], variable=self.image_api_mode_var,
            command=self._image_api_active_mode_changed,
        )
        self.image_api_mode_toggle.pack(side="left", fill="x", expand=True)
        self.image_api_status = ctk.CTkLabel(self.image_api_content, text="", anchor="w", text_color=self.colors["muted"])
        self.image_api_status.pack(fill="x", padx=14, pady=(2, 4))
        self.image_api_profiles = {}
        self.image_api_expanded = False
        for mode, title in (("official", "API chính hãng"), ("third_party", "API bên thứ 3")):
            panel = ctk.CTkFrame(self.image_api_content, fg_color="transparent")
            toggle = ctk.CTkButton(
                self.image_api_content, text="＋ " + title, anchor="w",
                command=lambda selected=mode: self._toggle_image_api_profile(selected),
            )
            toggle.pack(fill="x", padx=12, pady=2)
            self.image_api_profiles[mode] = {"panel": panel, "toggle": toggle, "title": title}
            saved = configs.get(mode, {})
            if mode == "official":
                provider_ids_by_label = {
                    "OpenAI": "openai", "Fal.ai": "fal_ai", "Replicate": "replicate",
                    "Gemini / Imagen": "gemini_imagen",
                }
                provider_labels_by_id = {value: key for key, value in provider_ids_by_label.items()}
                provider_var = ctk.StringVar(value=provider_labels_by_id.get(saved.get("provider", "openai"), "OpenAI"))
                ctk.CTkLabel(panel, text="Provider", anchor="w").pack(fill="x", padx=8, pady=(6, 1))
                provider_menu = ctk.CTkOptionMenu(
                    panel, values=list(provider_ids_by_label), variable=provider_var,
                    command=lambda value: self._image_provider_changed("official", value),
                )
                provider_menu.pack(fill="x", padx=8, pady=2)
                controls = {
                    "provider_var": provider_var, "provider_menu": provider_menu,
                    "provider_ids_by_label": provider_ids_by_label,
                }
                model_entry = ctk.CTkEntry(panel, placeholder_text="Model name")
                model_entry.pack(fill="x", padx=8, pady=2)
            else:
                saved_provider = saved.get("provider", "openai_compatible")
                if saved_provider not in {"openai_compatible", "custom_endpoint"}:
                    saved_provider = "openai_compatible"
                provider_var = ctk.StringVar(value=(
                    "OpenAI-compatible images" if saved_provider == "openai_compatible" else "Custom endpoint"
                ))
                ctk.CTkLabel(panel, text="Kiểu endpoint", anchor="w").pack(fill="x", padx=8, pady=(6, 1))
                provider_menu = ctk.CTkOptionMenu(
                    panel, values=["OpenAI-compatible images", "Custom endpoint"], variable=provider_var,
                )
                provider_menu.pack(fill="x", padx=8, pady=2)
                controls = {"provider_var": provider_var, "provider_menu": provider_menu}
                base_url_entry = ctk.CTkEntry(panel, placeholder_text="Base URL / Endpoint · https://…")
                if saved.get("base_url"):
                    base_url_entry.insert(0, saved["base_url"])
                base_url_entry.pack(fill="x", padx=8, pady=2)
                controls["base_url_entry"] = base_url_entry
                model_entry = ctk.CTkEntry(panel, placeholder_text="Model ID")
                model_entry.pack(fill="x", padx=8, pady=2)
            if saved.get("model"):
                model_entry.insert(0, saved["model"])
            controls["model_entry"] = model_entry
            secret_entry = ctk.CTkEntry(panel, placeholder_text="API Key · để trống nếu giữ key đã lưu", show="•")
            secret_entry.pack(fill="x", padx=8, pady=2)
            controls["secret_entry"] = secret_entry
            controls["secret_visible"] = False
            visibility_button = ctk.CTkButton(
                panel, text="Hiện API Key", command=lambda selected=mode: self._toggle_image_api_key_visibility(selected),
            )
            visibility_button._image_api_visibility_control = True
            visibility_button.pack(anchor="w", padx=8, pady=2)
            ratio_var = ctk.StringVar(value=saved.get("aspect_ratio", "16:9"))
            ctk.CTkOptionMenu(panel, values=["16:9", "9:16", "1:1", "4:3", "3:4"], variable=ratio_var).pack(fill="x", padx=8, pady=2)
            controls["ratio_var"] = ratio_var
            if mode == "third_party":
                size_entry = ctk.CTkEntry(panel, placeholder_text="Kích thước ảnh (ví dụ 1024x1024, tùy chọn)")
                if saved.get("size"):
                    size_entry.insert(0, saved["size"])
                size_entry.pack(fill="x", padx=8, pady=2)
                controls["size_entry"] = size_entry
            actions = ctk.CTkFrame(panel, fg_color="transparent")
            actions.pack(fill="x", padx=8, pady=(4, 2))
            ctk.CTkButton(actions, text="Lưu", command=lambda selected=mode: self._save_image_api_profile(selected)).pack(side="left", padx=(0, 6))
            ctk.CTkButton(actions, text="Kiểm tra kết nối nhẹ", command=lambda selected=mode: self._check_image_api_profile(selected)).pack(side="left")
            controls["actions"] = actions
            self.image_api_profiles[mode].update(controls)
        self._refresh_image_api_active_label()

    def _toggle_image_api_section(self):
        expanded = not getattr(self, "image_api_expanded", False)
        self.image_api_expanded = expanded
        if expanded:
            self.image_api_content.pack(fill="x", padx=4, pady=(0, 8))
        else:
            self.image_api_content.pack_forget()
        self.image_api_toggle.configure(text=("－ " if expanded else "＋ ") + "API ảnh")

    def _refresh_image_api_active_label(self):
        if hasattr(self, "image_api_active_label"):
            title = "Chính hãng" if self.image_api_active_mode == "official" else "Bên thứ 3"
            self.image_api_active_label.configure(text=f"Đang dùng: {title}")

    def _image_api_active_mode_changed(self, selected):
        mode_label = str(selected or self.image_api_mode_var.get())
        mode = {"Chính hãng": "official", "Bên thứ 3": "third_party"}.get(mode_label, mode_label)
        if mode not in {"official", "third_party"}:
            return False
        if not self.controller.select_image_api_mode(mode):
            self.image_api_status.configure(text="Không lưu được chế độ API ảnh.", text_color="#d34b52")
            self.image_api_mode_var.set("Chính hãng" if self.image_api_active_mode == "official" else "Bên thứ 3")
            return False
        self.image_api_active_mode = mode
        self._refresh_image_api_active_label()
        return True

    def _image_provider_changed(self, mode, value):
        if mode == "official":
            from src.backend.api_config_service import _OFFICIAL_IMAGE_PROVIDERS
            profile = self.image_api_profiles[mode]
            provider = profile["provider_ids_by_label"].get(value, "openai")
            profile["provider_value"] = provider
            profile["base_url"] = _OFFICIAL_IMAGE_PROVIDERS.get(provider, "")

    def _toggle_image_api_profile(self, mode):
        profile = self.image_api_profiles[mode]
        expanded = not self.image_api_section_open[mode]
        self.image_api_section_open[mode] = expanded
        if expanded:
            profile["panel"].pack(fill="x", padx=16, pady=(0, 4), after=profile["toggle"])
        else:
            profile["panel"].pack_forget()
        profile["toggle"].configure(text=("－ " if expanded else "＋ ") + profile["title"])

    def _toggle_image_api_key_visibility(self, mode):
        profile = self.image_api_profiles[mode]
        visible = not profile["secret_visible"]
        profile["secret_visible"] = visible
        profile["secret_entry"].configure(show="" if visible else "•")
        controls = profile["panel"].winfo_children()
        for widget in controls:
            if getattr(widget, "_image_api_visibility_control", False):
                widget.configure(text="Ẩn API Key" if visible else "Hiện API Key")
                break

    def _save_image_api_profile(self, mode):
        profile = self.image_api_profiles[mode]
        base_url = profile.get("base_url_entry")
        provider = profile["provider_var"].get()
        if mode == "official":
            provider = profile["provider_ids_by_label"].get(provider, "openai")
        else:
            provider = {
                "OpenAI-compatible images": "openai_compatible",
                "Custom endpoint": "custom_endpoint",
            }.get(provider, provider)
        result = self.controller.save_image_api_settings(
            mode, provider=provider,
            base_url=base_url.get() if base_url else "",
            api_key=profile["secret_entry"].get(), model=profile["model_entry"].get(),
            aspect_ratio=profile["ratio_var"].get(),
            size=profile["size_entry"].get() if profile.get("size_entry") else "",
        )
        if result.get("ok"):
            profile["secret_entry"].delete(0, "end")
            self.image_api_mode_var.set("Chính hãng" if mode == "official" else "Bên thứ 3")
            self.controller.select_image_api_mode(mode)
            self.image_api_active_mode = mode
            self._refresh_image_api_active_label()
            self.image_api_status.configure(text="Đã lưu an toàn · API key được giữ ẩn", text_color="#36a269")
        else:
            self.image_api_status.configure(text=result.get("error", "Không lưu được cấu hình API ảnh."), text_color="#d34b52")
        return result

    def _check_image_api_profile(self, mode):
        profile = self.image_api_profiles[mode]
        base_url = profile.get("base_url_entry")
        key_value = profile["secret_entry"].get()
        if not key_value:
            key_value = self.controller.image_api_configs.get(mode, {}).get("api_key_ref", "")
        provider = profile["provider_var"].get()
        if mode == "official":
            provider = profile["provider_ids_by_label"].get(provider, "openai")
        else:
            provider = {
                "OpenAI-compatible images": "openai_compatible",
                "Custom endpoint": "custom_endpoint",
            }.get(provider, provider)
        result = check_image_api_connection(
            mode, provider=provider,
            base_url=base_url.get() if base_url else "", api_key=key_value,
        )
        self.image_api_status.configure(
            text="Kết nối API ảnh thành công." if result.get("ok") else result.get("error", "Không kết nối được API ảnh."),
            text_color="#36a269" if result.get("ok") else "#d34b52",
        )
        return result

    def _render_aux_api_setup(self, parent):
        self._label(parent, "Setup API · MXH (tuỳ chọn)")
        self.aux_api_status = ctk.CTkLabel(parent, text="Cấu hình được lưu riêng theo từng thành phần.", text_color=self.colors["muted"])
        self.aux_api_status.pack(anchor="w", padx=16, pady=(0, 3))
        self.social_api_url = ctk.CTkEntry(parent, placeholder_text="URL API MXH / đăng bài (tuỳ chọn)"); self.social_api_url.pack(fill="x", padx=16, pady=2)
        self.social_api_model = ctk.CTkEntry(parent, placeholder_text="Model / phiên bản API MXH"); self.social_api_model.pack(fill="x", padx=16, pady=2)
        self.social_api_secret = ctk.CTkEntry(parent, placeholder_text="Secret ref MXH (env:... / secretstore:...)", show="•"); self.social_api_secret.pack(fill="x", padx=16, pady=2)
        ctk.CTkButton(parent, text="Lưu API MXH", command=lambda: self._save_aux_api("social")).pack(anchor="w", padx=16, pady=(2, 8))

    def _save_aux_api(self, kind):
        url_entry, model_entry, secret_entry = ((self.image_api_url, self.image_api_model, self.image_api_secret) if kind == "image" else (self.social_api_url, self.social_api_model, self.social_api_secret))
        from tkinter import messagebox
        if not messagebox.askyesno("Lưu cấu hình API", f"Ghi cấu hình {kind} vào api_config.json?", parent=self.root): return False
        result = self.controller.save_aux_api(kind, url=url_entry.get(), model=model_entry.get(), secret_ref=secret_entry.get())
        if result.get("ok"):
            secret_entry.delete(0, "end")
            self.aux_api_status.configure(text="Đã lưu an toàn; secret không hiển thị.", text_color="#36a269")
        else:
            self.aux_api_status.configure(text=result.get("error", "Không lưu được cấu hình."), text_color="#d34b52")
        return result

    def _render_model_picker(self, parent):
        self.model_type_var = ctk.StringVar(value=self.controller.model_type)
        if self.controller.model_type == "third_party_gateway" and not self.controller.api_section:
            self.model_type_var.set("third_party_gateway")
        self.official_toggle = ctk.CTkButton(parent, text="＋ API chính hãng", anchor="w", command=lambda: self._toggle_api_section("official"))
        self.official_toggle.pack(fill="x", padx=14, pady=(4, 2))
        self.official_panel = ctk.CTkFrame(parent, fg_color=self.colors["soft"], corner_radius=10)
        self._render_official_fields(self.official_panel)
        self.gateway_toggle = ctk.CTkButton(parent, text="＋ API bên thứ 3", anchor="w", command=lambda: self._toggle_api_section("gateway"))
        self.gateway_toggle.pack(fill="x", padx=14, pady=(2, 4))
        self.gateway = ctk.CTkFrame(parent, fg_color=self.colors["soft"], corner_radius=10)
        self.gateway_account_var = ctk.StringVar(value=self.controller.gateway_account_name)
        gateway_account_row = ctk.CTkFrame(self.gateway, fg_color="transparent"); gateway_account_row.pack(fill="x", padx=8, pady=(8, 4))
        ctk.CTkLabel(gateway_account_row, text="Account").pack(side="left", padx=(0, 8))
        self.gateway_account_menu = ctk.CTkOptionMenu(gateway_account_row, values=[*self.controller.account_names, "+ Account mới..."], variable=self.gateway_account_var, command=self._gateway_account_changed, width=180)
        self.gateway_account_menu.pack(side="left")
        self.url = ctk.CTkEntry(self.gateway, placeholder_text="URL API (https://…)"); self.url.pack(fill="x", padx=8, pady=(2, 4))
        if self.controller.gateway_url and hasattr(self.url, "insert"): self.url.insert(0, self.controller.gateway_url)
        self.protocol_var = ctk.StringVar(value="Messages API (/messages)" if self.controller.gateway_protocol == "anthropic_messages" else "OpenAI Chat Completions")
        ctk.CTkOptionMenu(self.gateway, values=["OpenAI Chat Completions", "Messages API (/messages)"], variable=self.protocol_var,
                          command=self._gateway_protocol_changed).pack(fill="x", padx=8, pady=4)
        self.model_name = ctk.CTkEntry(self.gateway, placeholder_text="Model"); self.model_name.pack(fill="x", padx=8, pady=4)
        if self.controller.gateway_model and hasattr(self.model_name, "insert"): self.model_name.insert(0, self.controller.gateway_model)
        self.gateway_effort_var = ctk.StringVar(value=self._effort_label(self.controller.llm_effort))
        ctk.CTkOptionMenu(self.gateway, values=["Mặc định (không gửi)", "minimal", "low", "medium", "high"],
            variable=self.gateway_effort_var, command=lambda value: self._save_llm_effort(value, provider_id=self._current_provider_id())).pack(fill="x", padx=8, pady=4)
        self.llm_advanced_frame = ctk.CTkFrame(self.gateway, fg_color="transparent")
        boolean_var = getattr(ctk, "BooleanVar", ctk.StringVar)
        self.llm_stream_var = boolean_var(value=self.controller.llm_stream)
        checkbox_cls = getattr(ctk, "CTkCheckBox", ctk.CTkButton)
        checkbox_cls(self.llm_advanced_frame, text="Bật streaming (SSE) khi hỗ trợ", variable=self.llm_stream_var,
            command=lambda: self._save_llm_transport(stream=bool(self.llm_stream_var.get()))).pack(anchor="w", padx=8, pady=2)
        timeout_row = ctk.CTkFrame(self.llm_advanced_frame, fg_color="transparent")
        timeout_row.pack(fill="x", padx=8, pady=2)
        ctk.CTkLabel(timeout_row, text="Connect (15–30s)").pack(side="left")
        self.connect_timeout_entry = ctk.CTkEntry(timeout_row, width=64)
        self.connect_timeout_entry.insert(0, str(self.controller.llm_connect_timeout))
        self.connect_timeout_entry.pack(side="left", padx=5)
        ctk.CTkLabel(timeout_row, text="Read (≥300s; trống = tự chọn)").pack(side="left", padx=(8, 3))
        self.read_timeout_entry = ctk.CTkEntry(timeout_row, width=72, placeholder_text="300 / 600")
        if self.controller.llm_read_timeout_override is not None:
            self.read_timeout_entry.insert(0, str(self.controller.llm_read_timeout_override))
        self.read_timeout_entry.pack(side="left")
        tokens_row = ctk.CTkFrame(self.llm_advanced_frame, fg_color="transparent")
        tokens_row.pack(fill="x", padx=8, pady=2)
        ctk.CTkLabel(tokens_row, text="Max tokens (trống = 12000 / 24000 khi high)").pack(side="left")
        self.max_tokens_entry = ctk.CTkEntry(tokens_row, width=80, placeholder_text="auto")
        if self.controller.llm_max_tokens_override is not None:
            self.max_tokens_entry.insert(0, str(self.controller.llm_max_tokens_override))
        self.max_tokens_entry.pack(side="left", padx=5)
        save_transport_button = getattr(ctk, "CTkButton", None)(self.llm_advanced_frame, text="Lưu timeout / streaming", command=self._save_llm_transport)
        save_transport_button.pack(anchor="w", padx=8, pady=3)
        self.llm_timeout_status = ctk.CTkLabel(self.llm_advanced_frame, text="", text_color=getattr(self, "colors", {}).get("muted", "gray"))
        self.llm_timeout_status.pack(anchor="w", padx=8, pady=2)
        self.secret_ref = ctk.CTkEntry(self.gateway, placeholder_text="API key/secret_ref (để trống nếu chỉ sửa URL/model)", show="•"); self.secret_ref.pack(fill="x", padx=8, pady=4)
        ctk.CTkButton(self.gateway, text="Lưu API bên thứ 3", command=self._save_gateway).pack(anchor="w", padx=8, pady=(2, 4))
        gateway_status_text = "Đã cấu hình; secret được giữ an toàn." if self.controller.gateway_configured else ""
        gateway_status_color = "#36a269" if self.controller.gateway_configured else self.colors["muted"]
        self.gateway_status = ctk.CTkLabel(self.gateway, text=gateway_status_text, text_color=gateway_status_color); self.gateway_status.pack(anchor="w", padx=8, pady=(0, 7))
        if self.controller.api_section is not None:
            self._apply_api_section()
        else:
            self.official_panel.pack_forget()
            self.gateway.pack_forget()
            self.official_toggle.configure(text="＋ API chính hãng")
            self.gateway_toggle.configure(text="＋ API bên thứ 3")

    def _render_official_fields(self, parent):
        self._label(parent, "Bước 1: chọn LLM")
        self.llm_var = ctk.StringVar(value=self.controller.official_llm)
        ctk.CTkSegmentedButton(parent, values=list(self.controller.official_catalog), variable=self.llm_var, command=self._llm_changed).pack(fill="x", padx=16)
        self._label(parent, "Bước 2: lọc và chọn model")
        row = ctk.CTkFrame(parent, fg_color="transparent"); row.pack(fill="x", padx=16)
        self.filter_var = ctk.StringVar(value=self.controller.official_filter)
        ctk.CTkOptionMenu(row, values=["All models", "Pro", "Fast"], variable=self.filter_var, command=self._filter_changed, width=120).pack(side="left", padx=(0, 6))
        self.model_var = ctk.StringVar(value=self.controller.official_model)
        self.model_menu = ctk.CTkOptionMenu(row, values=self._model_choices(), variable=self.model_var, command=self._official_model_changed)
        self.model_menu.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.official_account_var = ctk.StringVar(value=self.controller.account_name)
        self.official_account_menu = ctk.CTkOptionMenu(row, values=[*self.controller.account_names, "+ Account mới..."], variable=self.official_account_var, command=self._official_account_changed, width=130)
        self.official_account_menu.pack(side="left")
        self._label(parent, "Effort · lưu theo profile/model")
        self.official_effort_var = ctk.StringVar(value=self._effort_label(self.controller.llm_effort))
        ctk.CTkOptionMenu(parent, values=["Mặc định (không gửi)", "minimal", "low", "medium", "high"],
            variable=self.official_effort_var, command=lambda value: self._save_llm_effort(value, provider_id=self._current_provider_id())).pack(fill="x", padx=16, pady=(0, 5))
        self._label(parent, "Lưu tham chiếu an toàn")
        ref_row = ctk.CTkFrame(parent, fg_color="transparent"); ref_row.pack(fill="x", padx=16)
        self.official_ref_entry = ctk.CTkEntry(ref_row, placeholder_text="Dán API key hoặc nhập secret_ref (env:... / secretstore:...)", show="•")
        self.official_ref_entry.pack(side="left", fill="x", expand=True)
        self.official_status = ctk.CTkLabel(parent, text="Đã cấu hình" if self.controller.official_configured else "Chưa cấu hình · không nhập API key tại đây", text_color="#36a269" if self.controller.official_configured else self.colors["muted"])
        self.official_status.pack(anchor="w", padx=16, pady=3)
        ctk.CTkButton(parent, text="Lưu API chính hãng", command=self._save_official).pack(anchor="w", padx=16, pady=(2, 8))

    @staticmethod
    def _effort_label(value):
        return str(value or "Mặc định (không gửi)")

    def _current_provider_id(self):
        if self.controller.model_type == "official":
            return "official_" + official_llms()[self.controller.official_llm]["vendor"] + (
                "_" + account_key(self.controller.account_name) if self.controller.account_name != "Default" else "")
        return getattr(self.controller, "gateway_provider_id", "third_party_gateway")

    def _current_model_id(self):
        if self.controller.model_type == "official":
            return self.controller.official_model
        return self.model_name.get().strip() if hasattr(self, "model_name") else self.controller.gateway_model

    def _load_llm_settings_for_selection(self):
        settings = get_llm_settings(self._current_provider_id(), self._current_model_id(),
                                    config_path=self.controller.api_config_path)
        self.controller.llm_effort = str(settings.get("effort", "") or "")
        self.controller.llm_connect_timeout = int(settings.get("connect_timeout", 20) or 20)
        self.controller.llm_read_timeout_override = settings.get("read_timeout")
        self.controller.llm_max_tokens_override = settings.get("max_tokens")
        self.controller.llm_stream = bool(settings.get("stream", True))
        for attr in ("official_effort_var", "gateway_effort_var", "quick_effort_var"):
            variable = getattr(self, attr, None)
            if variable is not None:
                variable.set(self._effort_label(self.controller.llm_effort))
        if hasattr(self, "connect_timeout_entry"):
            self.connect_timeout_entry.delete(0, "end")
            self.connect_timeout_entry.insert(0, str(self.controller.llm_connect_timeout))
            self.read_timeout_entry.delete(0, "end")
            if self.controller.llm_read_timeout_override is not None:
                self.read_timeout_entry.insert(0, str(self.controller.llm_read_timeout_override))
        if hasattr(self, "max_tokens_entry"):
            self.max_tokens_entry.delete(0, "end")
            if self.controller.llm_max_tokens_override is not None:
                self.max_tokens_entry.insert(0, str(self.controller.llm_max_tokens_override))
        if hasattr(self, "llm_stream_var"):
            self.llm_stream_var.set(self.controller.llm_stream)
        return settings

    def _save_llm_effort(self, value, *, provider_id=None):
        effort = "" if str(value).startswith("Mặc định") else str(value).strip().casefold()
        self.controller.llm_effort = effort
        pid = provider_id or self._current_provider_id()
        model = self._current_model_id()
        saved = save_llm_settings(pid, {
            "effort": effort,
            "connect_timeout": self.controller.llm_connect_timeout,
            "read_timeout": self.controller.llm_read_timeout_override,
            "max_tokens": self.controller.llm_max_tokens_override,
            "stream": self.controller.llm_stream,
        }, model_id=model, config_path=self.controller.api_config_path)
        for attr in ("official_effort_var", "gateway_effort_var", "quick_effort_var"):
            variable = getattr(self, attr, None)
            if variable is not None:
                variable.set(self._effort_label(effort))
        if hasattr(self, "llm_timeout_status"):
            self.llm_timeout_status.configure(text=("Đã lưu theo model." if saved else "Chưa lưu được cấu hình effort."),
                                              text_color="#36a269" if saved else "#d34b52")
        return saved

    def _quick_effort_changed(self, value):
        return self._save_llm_effort(value)

    def _save_llm_transport(self, stream=None):
        if stream is not None:
            self.controller.llm_stream = bool(stream)
        try:
            if hasattr(self, "connect_timeout_entry"):
                self.controller.llm_connect_timeout = max(15, min(30, int(self.connect_timeout_entry.get().strip() or "20")))
            raw_read = self.read_timeout_entry.get().strip() if hasattr(self, "read_timeout_entry") else ""
            self.controller.llm_read_timeout_override = max(300, min(3600, int(raw_read))) if raw_read else None
            raw_tokens = self.max_tokens_entry.get().strip() if hasattr(self, "max_tokens_entry") else ""
            self.controller.llm_max_tokens_override = max(1024, min(128000, int(raw_tokens))) if raw_tokens else None
        except (TypeError, ValueError):
            if hasattr(self, "llm_timeout_status"):
                self.llm_timeout_status.configure(text="Connect: 15–30; Read: ≥300; Max tokens: 1024–128000 hoặc trống.", text_color="#d34b52")
            return False
        saved = save_llm_settings(self._current_provider_id(), {
            "effort": self.controller.llm_effort,
            "connect_timeout": self.controller.llm_connect_timeout,
            "read_timeout": self.controller.llm_read_timeout_override,
            "max_tokens": self.controller.llm_max_tokens_override,
            "stream": self.controller.llm_stream,
        }, model_id=self._current_model_id(), config_path=self.controller.api_config_path)
        if hasattr(self, "llm_timeout_status"):
            effective = self.controller.llm_read_timeout_override or (600 if self.controller.llm_effort == "high" else 300)
            eff_tokens = self.controller.llm_max_tokens_override or (24000 if self.controller.llm_effort == "high" else 12000)
            self.llm_timeout_status.configure(
                text=f"Đã lưu · connect {self.controller.llm_connect_timeout}s · read {effective}s · max_tokens {eff_tokens} · SSE {self.controller.llm_stream}",
                text_color="#36a269" if saved else "#d34b52",
            )
        return saved

    def _audio_role_mode_changed(self, value):
        mode = "single" if str(value).startswith("Không phân vai") else "multi"
        # Persist settings only; draft file/body is never touched or rewritten.
        self.controller.save_audio_preferences(audio_role_mode=mode)
        self._update_audio_role_status()
        self._sync_role_voice_controls()
        return mode

    def _update_audio_role_status(self):
        from src.backend.vieneu_tts_provider import role_segment_counts
        counts = role_segment_counts(self.controller.generated_script_text or "")
        text = (f"narrator: {counts['narrator']} đoạn | nam: {counts['nam']} đoạn | hanh: {counts['hanh']} đoạn")
        if self.controller.audio_role_mode == "multi" and (counts["nam"] == 0 or counts["hanh"] == 0) and self.controller.generated_script_text:
            missing = ", ".join(f"[{role}]" for role in ("nam", "hanh") if counts[role] == 0)
            text += f" · Cảnh báo: thiếu thẻ {missing}; gắn thẻ hoặc chuyển sang Không phân vai."
        if hasattr(self, "audio_role_warning"):
            self.audio_role_warning.configure(text=text)
        return counts

    def _sync_role_voice_controls(self):
        if not hasattr(self, "vieneu_voice_rows"):
            return
        single = self.controller.audio_role_mode == "single"
        for role, row in self.vieneu_voice_rows.items():
            if role == "narrator" or not single:
                row.pack(fill="x", padx=8, pady=2)
            else:
                row.pack_forget()

    def _voice_changed(self, value):
        self.controller.save_audio_preferences(voice=value)
        return value

    def _tts_language_changed(self, value):
        self.controller.save_audio_preferences(language=str(value).rsplit("·", 1)[-1].strip())

    def _tts_mode_changed(self, value):
        labels = {"VieNeu-TTS (Local API)": "vieneu", "gTTS (qua Internet)": "gtts", "Endpoint riêng /audio/speech": "custom"}
        mode = labels.get(value, "vieneu")
        self.controller.save_audio_preferences(mode=mode)
        if mode == "gtts":
            self.controller.save_audio_preferences(language=self.tts_language.get().rsplit("·", 1)[-1].strip())
        if mode == "vieneu":
            self.tts_status.configure(text=f"VieNeu-TTS được chọn · {self.controller.tts_url or 'http://localhost:8000'}", text_color="#36a269")
        elif mode == "gtts":
            self.tts_status.configure(text="gTTS cần kết nối Internet.", text_color=self.colors["muted"])
            self.tts_url_entry.delete(0, "end")
            self.tts_url_entry.insert(0, self.controller.vieneu_url or "http://localhost:8000")
        else:
            self.tts_status.configure(text="Endpoint riêng yêu cầu URL, model và secret_ref đã lưu.", text_color=self.colors["muted"])
        if mode == "vieneu":
            self.tts_url_entry.delete(0, "end")
            self.tts_url_entry.insert(0, self.controller.vieneu_url or "http://localhost:8000")
            self.vieneu_panel.pack(fill="x", padx=14, pady=4)
        elif mode == "custom":
            self.tts_url_entry.delete(0, "end")
            self.tts_url_entry.insert(0, self.controller.tts_custom_url or "")
            self.vieneu_panel.pack_forget()
        else:
            self.vieneu_panel.pack_forget()

    def _toggle_vieneu_advanced(self):
        self.vieneu_advanced_open = not self.vieneu_advanced_open
        if self.vieneu_advanced_open:
            self.vieneu_advanced.pack(fill="x", padx=4, pady=3)
            self.vieneu_advanced_toggle.configure(text="▾ Nâng cao")
        else:
            self.vieneu_advanced.pack_forget()
            self.vieneu_advanced_toggle.configure(text="▸ Nâng cao")
        return self.vieneu_advanced_open

    def _save_and_load_tts(self):
        entered_url = self.tts_url_entry.get().strip()
        if self.controller.tts_mode == "vieneu":
            entered_url = entered_url or "http://localhost:8000"
            self.controller.vieneu_url = entered_url
            model_widget = getattr(self, "vieneu_default_entry", None)
            self.controller.vieneu_model = (model_widget.get().strip() if model_widget is not None else self.controller.vieneu_model) or "vieneu-tts"
            self.controller.tts_model = self.controller.vieneu_model
            self.controller.tts_url = entered_url
            self.controller.save_audio_preferences(mode="vieneu", vieneu_base_url=self.controller.tts_url, vieneu_model=self.controller.tts_model,
                vieneu_voice_map={key: pair[0].get() for key, pair in self.vieneu_voice_menus.items()},
                vieneu_default_voice=self.controller.vieneu_default_voice,
                vieneu_preset="" if self.vieneu_preset_var.get() == "Không hậu kỳ" else self.vieneu_preset_var.get())
            self.tts_status.configure(text=f"VieNeu-TTS đã lưu · {self.controller.tts_url}", text_color="#36a269")
            try:
                self._vieneu_load_voices()
            except Exception:
                self.tts_status.configure(text=f"URL đã lưu; server chưa trả danh sách giọng · {self.controller.tts_url}", text_color=self.colors["muted"])
            return True
        if self.controller.tts_mode == "gtts":
            self.controller.save_audio_preferences(mode="gtts", language=self.tts_language.get().rsplit("·", 1)[-1].strip())
            self.tts_status.configure(text="gTTS preferences đã lưu; không cần API key riêng.", text_color="#36a269")
            return True
        if self.controller.tts_mode == "custom":
            if entered_url:
                self.controller.tts_custom_url = entered_url
            self.controller.tts_url = self.controller.tts_custom_url
            custom_model_widget = getattr(self, "vieneu_default_entry", None)
            self.controller.tts_custom_model = (custom_model_widget.get().strip() if custom_model_widget is not None else self.controller.tts_custom_model) or "tts-1"
            self.controller.tts_model = self.controller.tts_custom_model
            return self._save_tts()
        return False

    def _vieneu_load_voices(self):
        from src.backend.vieneu_tts_provider import list_voices
        base = self.tts_url_entry.get().strip() or "http://localhost:8000"
        voices = list_voices(base)
        options = [str(item.get("id", item.get("voice", ""))) for item in voices if item.get("id") or item.get("voice")]
        self.vieneu_voice_options = options or ["(chưa có giọng)"]
        for speaker, (var, menu) in self.vieneu_voice_menus.items():
            menu.configure(values=self.vieneu_voice_options)
            if var.get() not in self.vieneu_voice_options: var.set(self.vieneu_voice_options[0])
        self.controller.save_audio_preferences(vieneu_base_url=base, vieneu_voice_map={k: v[0].get() for k, v in self.vieneu_voice_menus.items()})
        return voices

    def _vieneu_add_voice(self):
        from src.backend.vieneu_tts_provider import add_voice
        label = self.vieneu_add_label.get().strip()
        voice = self.vieneu_add_voice_entry.get().strip()
        ref_audio = self.vieneu_add_ref.get().strip() or None
        if not label or not voice:
            self.tts_status.configure(text="Nhập nhãn và Voice ID trước khi thêm.", text_color="#d34b52")
            return False
        add_voice(re.sub(r"[^a-zA-Z0-9_.-]+", "_", label).strip("_").lower(), voice, label, ref_audio)
        self._vieneu_load_voices()
        self.tts_status.configure(text=f"Đã thêm giọng: {label}", text_color="#36a269")
        return True

    def _save_tts(self):
        entered_url = self.tts_url_entry.get().strip()
        if self.controller.tts_mode == "vieneu":
            entered_url = entered_url or "http://localhost:8000"
            model_widget = getattr(self, "vieneu_default_entry", None)
            vieneu_model = (model_widget.get().strip() if model_widget is not None else self.controller.vieneu_model) or "vieneu-tts"
            self.controller.vieneu_model = vieneu_model
            self.controller.tts_model = vieneu_model
            self.controller.save_audio_preferences(
                mode="vieneu", vieneu_base_url=entered_url or "http://localhost:8000", vieneu_model=vieneu_model,
                vieneu_voice_map={key: value[0].get() for key, value in self.vieneu_voice_menus.items()},
                vieneu_default_voice=self.controller.vieneu_default_voice,
                vieneu_preset="" if self.vieneu_preset_var.get() == "Không hậu kỳ" else self.vieneu_preset_var.get())
            self.tts_status.configure(text=f"Đã lưu cấu hình VieNeu-TTS · {self.controller.tts_url}", text_color="#36a269")
            return True
        if not self.controller.tts_custom_url:
            self.controller.tts_custom_url = entered_url
        else:
            self.controller.tts_custom_url = entered_url or self.controller.tts_custom_url
        self.controller.tts_url = self.controller.tts_custom_url
        model_widget = getattr(self, "vieneu_default_entry", None)
        self.controller.tts_custom_model = (model_widget.get().strip() if model_widget is not None else self.controller.tts_custom_model) or "tts-1"
        self.controller.tts_model = self.controller.tts_custom_model
        entered_secret_ref = self.vieneu_secret_entry.get().strip()
        # Keep the saved secret reference when the user only edits URL/model.
        if entered_secret_ref:
            self.controller.tts_secret_ref = entered_secret_ref
        elif not self.controller.tts_configured:
            self.controller.tts_secret_ref = ""
        if not self.controller.tts_url:
            self.tts_status.configure(text="Cần URL endpoint hợp lệ.", text_color="#d34b52")
            return
        if not self.controller.tts_secret_ref and self.controller.tts_provider_id:
            try:
                import json
                config_path = self.controller.api_config_path or get_writable_config_path()
                saved_config = json.loads(config_path.read_text(encoding="utf-8"))
                saved_provider = next((item for item in saved_config.get("providers", []) if item.get("provider_id") == self.controller.tts_provider_id), None)
                auth = saved_provider.get("auth", {}) if isinstance(saved_provider, dict) else {}
                self.controller.tts_secret_ref = str(auth.get("secret_ref", "")) if isinstance(auth, dict) else ""
            except (OSError, ValueError, TypeError):
                self.controller.tts_secret_ref = ""
        if not self.controller.tts_secret_ref:
            self.tts_status.configure(text="Cần API key/secret_ref đã lưu cho Endpoint riêng.", text_color="#d34b52")
            return
        from tkinter import messagebox
        if self.controller.tts_configured and not messagebox.askyesno("Ghi đè cấu hình", "Thay thế cấu hình TTS đã lưu?", parent=self.root): return False
        from src.backend.api_config_service import save_api_provider
        result = save_api_provider({
            "provider_id": "desktop_tts_custom", "display_name": "Voice TTS riêng", "vendor": "custom_tts",
            "source_type": "third_party_gateway", "base_url": self.controller.tts_url,
            "capability_groups": ["tts"], "auth": {"secret_ref": self.controller.tts_secret_ref, "auth_scheme": "bearer"},
            "models": [{"model_id": self.controller.tts_model, "capability_group": "tts", "roles": ["tts_preview", "tts_full"]}],
            "priority": 1, "enabled": True,
        }, config_path=self.controller.api_config_path)
        self.controller.tts_configured = bool(result.get("ok"))
        self.controller.tts_provider_id = result.get("provider_id", "") if result.get("ok") else ""
        if result.get("ok"):
            self.controller.tts_custom_model = self.controller.tts_model
            self.controller.tts_custom_url = self.controller.tts_url
            self.controller.tts_secret_ref = result.get("secret_ref", self.controller.tts_secret_ref)
            self.vieneu_secret_entry.delete(0, "end")
            self.tts_status.configure(text="Đã lưu nguồn TTS an toàn; secret không hiển thị.", text_color="#36a269")
        else:
            self.tts_status.configure(text=result.get("error", "Không lưu được cấu hình TTS."), text_color="#d34b52")

    def _gateway_protocol_changed(self, value):
        self.controller.gateway_protocol = (
            "anthropic_messages" if value == "Messages API (/messages)" else "openai_chat_completions"
        )
        return self.controller.gateway_protocol

    def _gateway_account_changed(self, value):
        if value == "+ Account mới...":
            import tkinter.simpledialog as simpledialog
            value = simpledialog.askstring("Account API bên thứ 3", "Tên account gateway mới:", parent=self.root)
            if not value or not value.strip():
                self.gateway_account_var.set(self.controller.gateway_account_name)
                return
        self.controller.save_gateway_account(value)
        self.gateway_account_var.set(self.controller.gateway_account_name)
        account_values = [*self.controller.account_names, "+ Account mới..."]
        self.gateway_account_menu.configure(values=account_values)
        if hasattr(self, "official_account_menu"):
            self.official_account_menu.configure(values=account_values)
        if hasattr(self, "url"):
            self.url.delete(0, "end")
            if self.controller.gateway_url:
                self.url.insert(0, self.controller.gateway_url)
        if hasattr(self, "model_name"):
            self.model_name.delete(0, "end")
            if self.controller.gateway_model:
                self.model_name.insert(0, self.controller.gateway_model)
        if hasattr(self, "protocol_var"):
            self.protocol_var.set(
                "Messages API (/messages)"
                if self.controller.gateway_protocol == "anthropic_messages"
                else "OpenAI Chat Completions"
            )
        if hasattr(self, "secret_ref"):
            self.secret_ref.delete(0, "end")
        if hasattr(self, "gateway_status"):
            self.gateway_status.configure(
                text="Đã cấu hình; secret được giữ an toàn." if self.controller.gateway_configured else "",
                text_color="#36a269" if self.controller.gateway_configured else self.colors["muted"],
            )
        self._load_llm_settings_for_selection()

    def _official_account_changed(self, value):
        if value == "+ Account mới...":
            import tkinter.simpledialog as simpledialog
            value = simpledialog.askstring("Account API chính hãng", "Tên account mới:", parent=self.root)
            if not value: return
        self.controller.select_account(value)
        self.official_account_var.set(value)
        self.official_account_menu.configure(values=[*self.controller.account_names, "+ Account mới..."])
        self._load_llm_settings_for_selection()

    def _toggle_api_section(self, section):
        was_open = self.controller.api_section == section
        self.controller.select_api_section(None if was_open else section)
        if hasattr(self, "model_type_var"):
            self.model_type_var.set(self.controller.model_type)
        self._apply_api_section()

    def _apply_api_section(self):
        if not hasattr(self, "official_panel"): return
        self.official_panel.pack_forget(); self.gateway.pack_forget()
        # These widgets are created before Voice, but pack() called from a
        # click handler appends them after already-packed Voice widgets. Place
        # expanded content explicitly between its toggle and the next section.
        if self.controller.api_section == "official":
            self.official_panel.pack(fill="x", padx=14, pady=(0, 5), after=self.official_toggle)
        elif self.controller.api_section == "gateway":
            self.gateway.pack(fill="x", padx=14, pady=(0, 5), after=self.gateway_toggle)
        self.official_toggle.configure(text=("－ " if self.controller.api_section == "official" else "＋ ") + "API chính hãng")
        self.gateway_toggle.configure(text=("－ " if self.controller.api_section == "gateway" else "＋ ") + "API bên thứ 3")
        self._refresh_script_api_active_label()
        if hasattr(self, "page") and hasattr(self.page, "update_idletasks"):
            self.page.update_idletasks()

    def _add_official_model(self):
        import tkinter.simpledialog as simpledialog
        name = simpledialog.askstring("Thêm model", f"Tên model mới cho {self.controller.official_llm}:", parent=self.root)
        if not name or not name.strip():
            self.model_var.set(self.controller.official_model)
            return
        try:
            self.controller.add_official_model(name)
            self.controller.official_filter = "All models"; self.filter_var.set("All models")
            self._refresh_models()
        except ValueError as exc:
            self.official_status.configure(text=str(exc), text_color="#d34b52")

    def _model_choices(self):
        return [*self._filtered_models(), "+ Thêm model..."]

    def _filtered_models(self):
        models = list(self.controller.official_catalog[self.controller.official_llm]["models"])
        filter_type = self.controller.official_filter
        if filter_type == "Pro": models = [model for model in models if any(key in model.lower() for key in ("opus", "pro", "astra", "sol", "fable"))]
        elif filter_type == "Fast": models = [model for model in models if any(key in model.lower() for key in ("haiku", "flash", "mini", "luna", "terra"))]
        return models or list(self.controller.official_catalog[self.controller.official_llm]["models"])

    def _llm_changed(self, value):
        self.controller.select_official_llm(value); self.controller.official_configured = False
        self.model_var.set(self.controller.official_model); self._refresh_models(); self.official_status.configure(text="Chưa cấu hình LLM này", text_color=self.colors["muted"])

    def _filter_changed(self, value):
        self.controller.official_filter = value; self._refresh_models()

    def _refresh_models(self):
        choices = self._model_choices(); selected = self.controller.official_model
        if selected not in choices: selected = next(item for item in choices if item != "+ Thêm model...")
        self.model_menu.configure(values=choices); self.model_var.set(selected)
        self.controller.set_official_model(selected, filter_type=self.controller.official_filter)

    def _official_model_changed(self, value):
        if value == "+ Thêm model...":
            self._add_official_model()
        else:
            self.controller.set_official_model(value, filter_type=self.filter_var.get())
            self._load_llm_settings_for_selection()

    def _save_official(self):
        from tkinter import messagebox
        if self.controller.official_configured and not messagebox.askyesno("Ghi đè cấu hình", "Thay thế API chính hãng đã lưu?", parent=self.root): return False
        result = self.controller.save_official_api(self.official_ref_entry.get())
        if result.get("ok"):
            self.official_ref_entry.delete(0, "end")
            self._load_llm_settings_for_selection()
        self.official_status.configure(text="Đã lưu an toàn · API key không được hiển thị" if result.get("ok") else result.get("error", "Không lưu được"), text_color="#36a269" if result.get("ok") else "#d34b52")

    def _model_changed(self):
        self._toggle_api_section("gateway")

    def _save_gateway(self):
        from tkinter import messagebox
        if self.controller.gateway_configured and not messagebox.askyesno("Ghi đè cấu hình", "Thay thế gateway đã lưu?", parent=self.root): return False
        self.controller.set_model("third_party_gateway", url=self.url.get(), model=self.model_name.get(), secret_ref=self.secret_ref.get(),
                                  protocol="anthropic_messages" if self.protocol_var.get() == "Messages API (/messages)" else "openai_chat_completions")
        result = self.controller.save_gateway_api()
        if result.get("ok"):
            self.secret_ref.delete(0, "end")
        self.gateway_status.configure(text="Đã lưu API bên thứ 3 an toàn · secret được giữ ẩn" if result.get("ok") else result.get("error", "Không lưu được API bên thứ 3"), text_color="#36a269" if result.get("ok") else "#d34b52")
        if result.get("ok"):
            self._load_llm_settings_for_selection()

    def _preview_icon(self): return "Ⅱ" if self.controller.preview_state in {"playing", "resumed"} else "▶"
    def _preview_text(self):
        state = {"playing": "Đang phát", "resumed": "Đang phát", "paused": "Tạm dừng", "finished": "Đã dừng"}.get(self.controller.preview_state, "Sẵn sàng · demo giao diện")
        return f"00:{self.controller.preview_position_seconds:02d} / 00:30 · {state}"

    def _set_playback_ui(self, state):
        mapped = {"playing": "playing", "paused": "paused", "stopped": "finished", "finished": "finished"}.get(state, "stopped")
        self.controller.preview_state = mapped
        if hasattr(self, "preview_button"):
            self.preview_button.configure(text=self._preview_icon())
        if hasattr(self, "preview_label"):
            label = {"playing": "Đang phát", "paused": "Tạm dừng", "finished": "Đã dừng"}[mapped]
            self.preview_label.configure(text=f"{label} · voice đã xuất")
        if mapped == "playing" and hasattr(self, "root") and not getattr(self, "_playback_poll_pending", False):
            self._playback_poll_pending = True
            self.root.after(500, self._refresh_playback_status)

    def _refresh_playback_status(self):
        self._playback_poll_pending = False
        if not self.controller.voice_output_path or not hasattr(self, "preview_label"):
            return
        try:
            from src.backend.audio_playback_service import get_playback_state
            actual = get_playback_state()
            mapped = "playing" if actual == "playing" else "paused" if actual == "paused" else "finished"
            if self.controller.preview_state != mapped:
                self._set_playback_ui(actual)
            if mapped == "playing":
                self.root.after(500, self._refresh_playback_status)
        except Exception:
            self._set_playback_ui("stopped")

    def _toggle_preview(self):
        if self.controller.voice_output_path:
            # Reconcile actual player status before deciding between pause and resume.
            from src.backend import audio_playback_service
            try:
                state = audio_playback_service.get_playback_state()
                if state == "playing":
                    self._set_playback_ui(audio_playback_service.pause_audio())
                elif state == "paused":
                    self._set_playback_ui(audio_playback_service.resume_audio())
                else:
                    audio_path = self.controller.voice_output_path
                    if not self._play_audio_file(audio_path):
                        return False
                    self._set_playback_ui("playing")
                return self.controller.preview_state
            except Exception as exc:
                self._audio_playback_error = str(exc) if str(exc).startswith("Windows") else "Không điều khiển được phát voice trên Windows."
                self.preview_label.configure(text=self._audio_playback_error)
                if hasattr(self, "config_test_status"):
                    self.config_test_status.configure(text=self._audio_playback_error, text_color="#d34b52")
                return False
        state = self.controller.toggle_preview()
        self.progress.set(self.controller.preview_position_seconds / 30)
        self.preview_button.configure(text=self._preview_icon())
        self.preview_label.configure(text=self._preview_text())
        return state

    def _stop_preview(self):
        if self.controller.voice_output_path:
            try:
                from src.backend.audio_playback_service import stop_audio
                stop_audio()
                self._set_playback_ui("stopped")
                return "stopped"
            except Exception:
                self.preview_label.configure(text="Không dừng được voice trên Windows.")
                return False
        self.controller.preview_position_seconds = 0
        self.controller.preview_state = "finished"
        self.progress.set(0)
        self.preview_button.configure(text=self._preview_icon())
        self.preview_label.configure(text="Đã dừng")
        return "stopped"

    def _sync_genre_widgets(self):
        if not hasattr(self, "genre_vars"):
            return
        secondary = {name.casefold() for name in self.controller.genres[1:]}
        for name, variable in self.genre_vars.items():
            is_secondary_option = any(item.casefold() == name.casefold() for item in self.controller.secondary_genre_options)
            if not is_secondary_option:
                variable.set(False)
                widget = self.genre_check_widgets.get(name)
                if widget is not None and hasattr(widget, "grid_remove"):
                    widget.grid_remove()
            else:
                variable.set(name.casefold() in secondary)
                widget = self.genre_check_widgets.get(name)
                if widget is not None:
                    index = self.controller.secondary_genre_options.index(next(item for item in self.controller.secondary_genre_options if item.casefold() == name.casefold()))
                    widget.grid(row=index // 2, column=index % 2, sticky="w", padx=4, pady=5)
        if hasattr(self, "primary_genre_menu"):
            self.primary_genre_menu.configure(values=self.controller.available_genres or [""])
        if hasattr(self, "primary_genre_var"):
            self.primary_genre_var.set(self.controller.main_genre or "")
        if hasattr(self, "genre_delete_menu"):
            self.genre_delete_menu.configure(values=self.controller.available_genres or [""])
            if self.genre_delete_var.get() not in self.controller.available_genres:
                self.genre_delete_var.set(self.controller.available_genres[0] if self.controller.available_genres else "")
        if hasattr(self, "genre_info"):
            self.genre_info.configure(text="Đã chọn: " + ", ".join(self.controller.genres), text_color=self.colors["muted"])

    def _set_project_idea_widget(self, value):
        self.project_idea_box.delete("1.0", "end")
        if value:
            self.project_idea_box.insert("1.0", value)
        elif not self.project_idea_box.focus_get():
            self.project_idea_box.insert("1.0", self.project_idea_placeholder)
            self.project_idea_box.configure(text_color=self.colors["muted"])

    def _project_idea_focus_in(self, _event=None):
        if self.project_idea_box.get("1.0", "end-1c") == self.project_idea_placeholder:
            self.project_idea_box.delete("1.0", "end")
            self.project_idea_box.configure(text_color=self.colors["text"])

    def _cancel_project_idea_debounce(self):
        after_id = getattr(self, "_project_idea_save_after_id", None)
        if after_id is not None:
            self._project_idea_save_after_id = None
            root = getattr(self, "root", None)
            if root is not None and hasattr(root, "after_cancel"):
                try:
                    root.after_cancel(after_id)
                except Exception:
                    pass

    def _flush_project_idea(self):
        self._cancel_project_idea_debounce()
        if hasattr(self, "project_idea_box"):
            value = self.project_idea_box.get("1.0", "end-1c")
            placeholder = getattr(self, "project_idea_placeholder", "")
            if value != placeholder:
                self.controller.save_project_idea(value)

    def _project_idea_focus_out(self, _event=None):
        self._flush_project_idea()
        if not self.controller.project_idea:
            self._set_project_idea_widget("")

    def _project_idea_changed(self, _event=None):
        if not hasattr(self, "project_idea_box"):
            return
        value = self.project_idea_box.get("1.0", "end-1c")
        if value == getattr(self, "project_idea_placeholder", ""):
            return
        root = getattr(self, "root", None)
        if root is None or not hasattr(root, "after"):
            self.controller.save_project_idea(value)
            return
        self._cancel_project_idea_debounce()
        self._project_idea_save_after_id = root.after(450, self._flush_project_idea)

    def _select_primary_genre(self, genre):
        self.controller.select_primary_genre(genre)
        self._sync_genre_widgets()

    def _select_secondary_genre(self, genre, variable):
        self.controller.select_genre(genre, variable.get())
        self._sync_genre_widgets()

    def _add_genre(self):
        try:
            name = self.genre_entry.get().strip()
            self.controller.add_genre(name)
            name = next(genre for genre in self.controller.available_genres if genre.casefold() == name.casefold())
            if name not in self.genre_vars:
                var = ctk.BooleanVar(value=False)
                self.genre_vars[name] = var
                checkbox = ctk.CTkCheckBox(
                    self.genre_checks,
                    text=name,
                    variable=var,
                    command=lambda genre=name, value=var: self._select_secondary_genre(genre, value),
                )
                self.genre_check_widgets[name] = checkbox
            self._sync_genre_widgets()
            self.genre_delete_var.set(name)
            self.genre_entry.delete(0, "end")
        except ValueError as exc:
            self.genre_info.configure(text=str(exc), text_color="#bd3d45")

    def _delete_genre(self):
        try:
            name = self.genre_delete_var.get()
            self.controller.delete_genre(name)
            self.genre_vars.pop(name, None)
            checkbox = self.genre_check_widgets.pop(name, None)
            if checkbox is not None:
                checkbox.destroy()
            self._sync_genre_widgets()
            self.genre_info.configure(text="Đã xóa thể loại: " + name, text_color=self.colors["muted"])
        except ValueError as exc:
            self.genre_info.configure(text=str(exc), text_color="#bd3d45")

    def _set_llm_cancel_visible(self, visible: bool):
        button = getattr(self, "_active_llm_cancel_button", None)
        if button is None:
            return
        if visible:
            button.configure(state="normal")
            if hasattr(button, "pack"):
                button.pack(side="right", padx=(6, 0))
        else:
            button.configure(state="disabled")
            if hasattr(button, "pack_forget"):
                button.pack_forget()

    def _llm_progress_ui_callback(self, root, *, effort=None):
        """Return the shared SSE progress renderer used by single and batch runs."""
        effort_label = str(effort or getattr(self.controller, "llm_effort", "") or "Mặc định")

        def update(event):
            progress = dict(event)
            progress["effort"] = effort_label
            self.controller.llm_progress = progress

            def apply():
                if hasattr(self, "llm_progress_label"):
                    self.llm_progress_label.configure(
                        text=(f"{progress.get('substep', 'LLM')} · {progress.get('model', '')} · {effort_label} · "
                              f"đã chờ {progress.get('elapsed_seconds', 0):.0f}s · "
                              f"{progress.get('received_characters', 0)} ký tự nhận · "
                              f"SSE {progress.get('streaming', False)}")
                    )

            root.after(0, apply)

        return update

    def _cancel_llm_request(self):
        event = getattr(self.controller, "_llm_cancel_event", None)
        if event is not None:
            event.set()
            if hasattr(self, "llm_progress_label"):
                self.llm_progress_label.configure(text="Đã yêu cầu hủy · chờ transport dừng an toàn…")
            if hasattr(self, "_active_llm_cancel_button"):
                self._active_llm_cancel_button.configure(state="disabled")
            return True
        self._set_llm_cancel_visible(False)
        return False

    def _run_configuration_test(self):
        if getattr(self, "_batch_running", False):
            return {"ok": False, "error": "Hãy đợi batch hiện tại hoàn tất trước khi chạy thử."}
        self._flush_project_idea()
        try:
            count = self.chapter.get().strip()
            self.controller.chapter_count = int(count)
        except (ValueError, AttributeError):
            count = self.chapter.get().strip() if hasattr(self, "chapter") else ""
        self.controller.main_character = self.character.get()
        self.controller.ending = self.ending.get()
        if hasattr(self, "narrative_style_var"):
            style_label = self.narrative_style_var.get()
            self.controller.narrative_style = (
                "first_person_healing" if "Ngôi thứ 1" in str(style_label) else "third_person"
            )
        self.controller.progress_callback = lambda _stage, _status, progress: self.tts_progress_bar.set(progress) if hasattr(self, "tts_progress_bar") else None
        self.controller.voice_gender = self.voice.get()
        if hasattr(self, "outline_agent_var"):
            self.controller.outline_agent_enabled = bool(self.outline_agent_var.get())
        if hasattr(self, "context_agent_var"):
            self.controller.context_agent_enabled = bool(self.context_agent_var.get())
        if hasattr(self, "psychology_agent_var"):
            self.controller.psychology_agent_enabled = bool(self.psychology_agent_var.get())
        if hasattr(self, "consistency_agent_var"):
            self.controller.consistency_agent_enabled = bool(self.consistency_agent_var.get())
        if hasattr(self, "summary_agent_var"):
            self.controller.summary_agent_enabled = bool(self.summary_agent_var.get())
        if getattr(self, "tts_mode", None) is not None:
            labels = {"VieNeu-TTS (Local API)": "vieneu", "gTTS (qua Internet)": "gtts", "Endpoint riêng /audio/speech": "custom"}
            self.controller.tts_mode = labels.get(self.tts_mode.get(), "vieneu")
        url_entry = getattr(self, "tts_url_entry", None)
        if url_entry is not None:
            self.controller.tts_url = url_entry.get().strip() or "http://localhost:8000"
        if self.controller.tts_mode == "vieneu" and hasattr(self, "vieneu_voice_menus"):
            self.controller.vieneu_voice_map = {key: pair[0].get() for key, pair in self.vieneu_voice_menus.items()}
        # Preset is a shared post-processing setting for every TTS provider.
        # Read the current widget value right before starting, regardless of save timing.
        if hasattr(self, "vieneu_preset_var"):
            selected_preset = self.vieneu_preset_var.get()
            self.controller.vieneu_preset = "" if selected_preset == "Không hậu kỳ" else selected_preset
        if getattr(self, "model_type_var", None) is not None:
            self.controller.model_type = self.model_type_var.get()
        if self.controller.model_type == "third_party_gateway" and getattr(self, "secret_ref", None) is not None:
            if self.gateway_account_var.get() != self.controller.gateway_account_name:
                self.controller.save_gateway_account(self.gateway_account_var.get())
            self.controller.set_model("third_party_gateway", url=self.url.get(), model=self.model_name.get(), secret_ref=self.secret_ref.get() or self.controller.gateway_secret_ref)
        if hasattr(self, "run_test_button"):
            self.run_test_button.configure(state="disabled", text="Đang tạo…")
        self.controller.script_step_status, self.controller.tts_step_status = "Đang chạy", "Chờ bước 1"
        self.controller._llm_cancel_event = threading.Event()
        effective_connect, effective_read = effective_llm_timeouts(
            {"connect_timeout": getattr(self.controller, "llm_connect_timeout", 20),
             "read_timeout": getattr(self.controller, "llm_read_timeout_override", None)},
            effort=getattr(self.controller, "llm_effort", ""),
        )
        self._log(
            "INFO",
            f"Bước 1 LLM timeout thực tế: connect_timeout={effective_connect}s · "
            f"read_timeout={effective_read}s · model={self.controller.official_model if self.controller.model_type == 'official' else self.controller.gateway_model} · "
            f"effort={getattr(self.controller, 'llm_effort', '') or 'Mặc định'}",
        )
        if hasattr(self, "llm_progress_label"):
            self.llm_progress_label.configure(text=f"Đang chuẩn bị · {self.controller.official_model if self.controller.model_type == 'official' else self.controller.gateway_model} · {self.controller.llm_effort or 'Mặc định'}")
        root = getattr(self, "root", None)
        if root is not None and hasattr(root, "after"):
            self.controller.llm_progress_callback = self._llm_progress_ui_callback(root)
        self._set_llm_cancel_visible(True)
        try:
            self.controller.chapter_count = int(self.chapter.get().strip())
        except (AttributeError, TypeError, ValueError):
            pass
        self._update_step_labels()
        self._refresh_chapter_selector()
        self.config_test_status.configure(text="Đang thực hiện Bước 1: Viết kịch bản (LLM)…", text_color=self.colors["muted"])
        genres = list(self.controller.genres)
        character = self.character.get()
        ending = self.ending.get()
        voice = self.voice.get()
        run_started = time.monotonic()

        def _finish_success(result):
            persist_error = None
            try:
                self._update_step_labels()
                if hasattr(self, "tts_progress_bar"):
                    self.tts_progress_bar.set(self.controller.tts_progress)
                self._refresh_chapter_selector()
                if hasattr(self, "script_draft_button"):
                    self.script_draft_button.configure(state="normal")
                if hasattr(self, "render_selected_button"):
                    self.render_selected_button.configure(state="normal")
                if hasattr(self, "approve_preview_button"):
                    self.approve_preview_button.configure(text="Chốt giọng & render phần còn lại")
                self._sync_approve_preview_button(reason="Kịch bản vừa thay đổi; hãy tạo preview giọng mới.")
                if hasattr(self, "preview_label"):
                    self.preview_label.configure(text="Kịch bản đã tạo · chưa xuất voice preview.")
                if hasattr(self, "voice"):
                    self.controller.voice_gender = self.voice.get()
                if hasattr(self, "tts_mode"):
                    self.controller.tts_mode = {"VieNeu-TTS (Local API)": "vieneu", "gTTS (qua Internet)": "gtts", "Endpoint riêng /audio/speech": "custom"}.get(self.tts_mode.get(), self.controller.tts_mode)
                if hasattr(self, "tts_url_entry"):
                    self.controller.tts_url = self.tts_url_entry.get().strip() or "http://localhost:8000"
                if hasattr(self, "tts_language"):
                    self.controller.tts_language = self.tts_language.get().rsplit("·", 1)[-1].strip()
                if hasattr(self, "vieneu_voice_menus"):
                    self.controller.vieneu_voice_map = {key: pair[0].get() for key, pair in self.vieneu_voice_menus.items()}
                if hasattr(self, "vieneu_preset_var"):
                    self.controller.vieneu_preset = "" if self.vieneu_preset_var.get() == "Không hậu kỳ" else self.vieneu_preset_var.get()
                try:
                    self.controller._persist_script_draft()
                except Exception as exc:
                    persist_error = exc
                    if hasattr(self, "_log"):
                        self._log("ERROR", f"Bước 1: đã nhận kết quả nhưng lưu bản thảo thất bại: {exc}")
                elapsed = time.monotonic() - run_started
                chapter_no = getattr(self.controller, "selected_chapter_number", 1)
                char_count = len(str(getattr(self.controller, "generated_script_text", "") or ""))
                if persist_error is None:
                    if hasattr(self, "config_test_status"):
                        self.config_test_status.configure(
                            text="Bước 1 hoàn tất: bản thảo đã lưu; hãy tạo voice preview để duyệt giọng.",
                            text_color="#36a269",
                        )
                    if hasattr(self, "_log"):
                        self._log(
                            "INFO",
                            f"Bước 1 hoàn tất · Chương {chapter_no} · {char_count} ký tự · {elapsed:.1f}s",
                        )
                else:
                    if hasattr(self, "config_test_status"):
                        self.config_test_status.configure(
                            text=f"Bước 1 đã nhận {char_count} ký tự nhưng lưu bản thảo lỗi: {persist_error}",
                            text_color="#d34b52",
                        )
                self._update_audio_role_status()
            finally:
                if hasattr(self, "tts_progress_bar"):
                    self.tts_progress_bar.set(0)
                if hasattr(self, "render_selected_button"):
                    self.render_selected_button.configure(state="normal")
                if hasattr(self, "run_test_button"):
                    self.run_test_button.configure(state="normal", text="Chạy thử · Bước 1")
                self.controller._llm_cancel_event = None
                self._set_llm_cancel_visible(False)
                self._reset_stop_ui("Đã dừng.", force_status=False)
            return {
                "ok": persist_error is None,
                "mode": "script_only",
                "script_status": self.controller.script_step_status,
                "tts_status": self.controller.tts_step_status,
                "result": result,
                **({"error": str(persist_error)} if persist_error is not None else {}),
            }

        def _finish_error(exc):
            message = str(exc)
            was_cancelled = bool(
                (getattr(self.controller, "_llm_cancel_event", None) is not None
                 and self.controller._llm_cancel_event.is_set())
                or "đã hủy" in message.casefold()
                or "cancelled" in message.casefold()
            )
            if message.startswith("Bước 1:") and self.controller.script_step_status == "Hoàn tất":
                self.controller.script_step_status = "Thất bại"
            if self.controller.script_step_status == "Đang chạy":
                failed_stage = "tts" if message.startswith("Bước 2:") else "script"
                if failed_stage == "script": self.controller.script_step_status = "Thất bại"
                else:
                    self.controller.script_step_status = "Hoàn tất"
                    self.controller.tts_step_status = "Thất bại"
            self._update_step_labels()
            self.config_test_status.configure(text=message, text_color="#b87919" if was_cancelled else "#d34b52")
            if hasattr(self, "preview_label"): self.preview_label.configure(text="Voice chưa được tạo.")
            if hasattr(self, "run_test_button"):
                self.run_test_button.configure(state="normal", text="Chạy thử · Bước 1")
            if hasattr(self, "tts_progress_bar") and was_cancelled:
                self.tts_progress_bar.set(0)
            self.controller._llm_cancel_event = None
            self._set_llm_cancel_visible(False)
            self._reset_stop_ui("Đã hủy theo yêu cầu." if was_cancelled else "Đã dừng.", force_status=was_cancelled)
            if hasattr(self, "llm_progress_label"):
                self.llm_progress_label.configure(
                    text="Đã hủy theo yêu cầu." if was_cancelled else "LLM: request đã kết thúc hoặc thất bại."
                )
            if hasattr(self, "_log"):
                self._log("INFO" if was_cancelled else "ERROR", message)
            self._update_audio_role_status()
            return {"ok": False, "mode": "provider_generation", "script_status": self.controller.script_step_status,
                    "tts_status": self.controller.tts_step_status, "error": message}

        root = getattr(self, "root", None)
        if root is not None and hasattr(root, "after"):
            self.controller.log_callback = lambda level, msg: root.after(
                0, lambda lv=level, text=msg: self._log(lv, text) if hasattr(self, "_log") else None
            )
            self.controller.progress_callback = lambda _stage, _status, progress: root.after(
                0, lambda p=progress: self.tts_progress_bar.set(p) if hasattr(self, "tts_progress_bar") else None
            )
            self.controller.llm_progress_callback = self._llm_progress_ui_callback(root)

            def _worker():
                try:
                    result = self.controller.generate_audio(
                        genres=genres, character=character, ending=ending, chapter_count=count, voice=voice
                    )
                    root.after(0, lambda r=result: _finish_success(r))
                except Exception as exc:
                    root.after(0, lambda e=exc: _finish_error(e))

            threading.Thread(target=_worker, daemon=True).start()
            return {"ok": True, "mode": "async_started"}

        if hasattr(self, "_log"):
            self.controller.log_callback = self._log

        try:
            result = self.controller.generate_audio(genres=genres, character=character,
                ending=ending, chapter_count=count, voice=voice)
            return _finish_success(result)
        except Exception as exc:
            return _finish_error(exc)

    def _chapter_readonly_text(self, chapter_number):
        chapter = next((item for item in self.controller.chapters
                        if int(item.get("chapter_index", -1)) == int(chapter_number)), None)
        return str(chapter.get("script_text") or "").strip() if chapter else ""

    def _chapter_selector_changed(self, value):
        match = re.search(r"Chương\s+(\d+)", str(value))
        if not match:
            return False
        chapter_number = int(match.group(1))
        if getattr(self, "_batch_running", False):
            # Browsing during generation must not mutate the controller state
            # owned by the worker thread (especially its in-flight chapter).
            self._batch_readonly_chapter_number = chapter_number
            self._batch_readonly_user_selected = True
            has_script = bool(self._chapter_readonly_text(chapter_number))
            if hasattr(self, "script_draft_button"):
                self.script_draft_button.configure(state="normal" if has_script else "disabled")
            if hasattr(self, "render_selected_button"):
                self.render_selected_button.configure(state="disabled")
            return True
        try:
            self.controller.select_chapter(chapter_number)
        except (ValueError, IndexError):
            return False
        self._refresh_chapter_selector()
        return True

    def _configured_chapter_count(self):
        try:
            count = int(self.chapter.get().strip())
        except (AttributeError, TypeError, ValueError):
            count = int(self.controller.chapter_count)
        if count < 1:
            count = 1
        self.controller.save_project_setting("chapter_count", count)
        return count

    def _reset_stop_ui(self, status_text: str = "Đã dừng.", *, force_status: bool = False):
        stop_event = getattr(self.controller, "_stop_chapter_batch", None)
        if stop_event is not None and hasattr(stop_event, "clear"):
            stop_event.clear()
        self._batch_running = False
        if hasattr(self, "stop_batch_button"):
            self.stop_batch_button.configure(state="disabled")
            if hasattr(self.stop_batch_button, "pack_forget"):
                self.stop_batch_button.pack_forget()
        if hasattr(self, "batch_progress_bar"):
            self.batch_progress_bar.set(0)
        if hasattr(self, "batch_status_label"):
            current = ""
            try:
                current = str(self.batch_status_label.cget("text") or "")
            except Exception:
                current = ""
            if force_status or "đang chờ chương hiện tại hoàn tất" in current.casefold():
                self.batch_status_label.configure(text=status_text)

    @staticmethod
    def _normalize_segmented_choice(value: Any, mapping: dict[str, str], default: str) -> str:
        raw = str(value or "").strip()
        if raw in mapping.values():
            return raw
        return mapping.get(raw.casefold(), default)

    @staticmethod
    def _paint_segmented_button(widget: Any, value: str) -> None:
        if widget is None:
            return
        if hasattr(widget, "set"):
            widget.set(value)
        buttons = getattr(widget, "_buttons_dict", None)
        if isinstance(buttons, dict) and buttons and hasattr(widget, "cget"):
            try:
                selected_color = widget.cget("selected_color")
                unselected_color = widget.cget("unselected_color")
            except Exception:
                return
            for label, btn in buttons.items():
                try:
                    btn.configure(fg_color=selected_color if label == value else unselected_color)
                except Exception:
                    pass

    def _sync_story_segmented_buttons(self):
        char_map = {
            "nam": "Nam",
            "male": "Nam",
            "nữ": "Nữ",
            "nu": "Nữ",
            "female": "Nữ",
        }
        ending_map = {
            "bad ending": "Bad Ending",
            "bad_ending": "Bad Ending",
            "open ending": "Open Ending",
            "open_ending": "Open Ending",
            "good ending": "Good Ending",
            "good_ending": "Good Ending",
        }
        char_value = self._normalize_segmented_choice(self.controller.main_character, char_map, "Nam")
        ending_value = self._normalize_segmented_choice(self.controller.ending, ending_map, "Good Ending")
        self.controller.main_character = char_value
        self.controller.ending = ending_value
        if hasattr(self, "character"):
            self.character.set(char_value)
        self._paint_segmented_button(getattr(self, "character_segmented", None), char_value)
        if hasattr(self, "ending"):
            self.ending.set(ending_value)
        self._paint_segmented_button(getattr(self, "ending_segmented", None), ending_value)

    def _create_new_project(self):
        from tkinter import messagebox, simpledialog
        self._flush_project_idea()
        project_id = simpledialog.askstring("Dự án mới", "Mã/tên dự án mới:", parent=self.root)
        if project_id is None:
            return False
        try:
            self.controller.create_new_project(project_id)
        except (ValueError, FileExistsError) as exc:
            messagebox.showerror("Không thể tạo dự án", str(exc), parent=self.root)
            return False
        self.controller.save_project_setting("chapter_count", self.chapter.get().strip() if hasattr(self, "chapter") else self.controller.chapter_count)
        self._sync_story_segmented_buttons()
        if hasattr(self, "chapter"):
            self.chapter.delete(0, "end")
            self.chapter.insert(0, str(self.controller.chapter_count))
        if hasattr(self, "narrative_style_var"):
            self.narrative_style_var.set('Ngôi thứ 3 (Mặc định)')
        if hasattr(self, "audio_role_mode_var"):
            self.audio_role_mode_var.set("Phân vai (nhiều giọng)")
        self.controller._persist_script_draft()
        self._refresh_chapter_selector()
        if hasattr(self, "script_draft_button"):
            self.script_draft_button.configure(state="disabled")
        if hasattr(self, "render_selected_button"):
            self.render_selected_button.configure(state="disabled")
        self.config_test_status.configure(text="Đã tạo dự án trống; các chương cũ được giữ nguyên trong lịch sử.",
                                          text_color=self.colors["muted"])
        return True

    def _refresh_chapter_selector_from_count(self):
        self._configured_chapter_count()
        self._refresh_chapter_selector()
        has_script = self.controller._chapter_has_generated_content(
            {"script_text": self.controller.generated_script_text}
        )
        if hasattr(self, "render_selected_button"):
            self.render_selected_button.configure(state="normal" if has_script else "disabled")
        if hasattr(self, "script_draft_button"):
            self.script_draft_button.configure(state="normal" if has_script else "disabled")
        if hasattr(self, "multi_select_button"):
            self.multi_select_button.configure(text=f"Chọn nhiều ({len(self.controller.selected_multi_chapter_indices)})")
        return True

    def _refresh_chapter_selector(self):
        if not hasattr(self, "chapter_selector"):
            return
        chapter_items = self.controller.chapter_selector_items(self._configured_chapter_count())
        labels = [f"Chương {item['chapter_index']} · {item['status']}" for item in chapter_items] or ["(chưa có chương)"]
        self.chapter_selector.configure(values=labels)
        selected = getattr(self.controller, "selected_chapter_number", None)
        if selected is None and self.controller.chapters:
            selected = int(self.controller.chapters[self.controller.selected_chapter_index].get("chapter_index", self.controller.selected_chapter_index + 1))
        selected_label = next((label for label in labels if label.startswith(f"Chương {selected} ·")), labels[0])
        self.chapter_selector_var.set(selected_label)
        if hasattr(self, "multi_select_button"):
            self.multi_select_button.configure(
                text=f"Chọn nhiều ({len(self.controller.selected_multi_chapter_indices)})")
        selected_item = next((item for item in chapter_items
                              if item["chapter_index"] == getattr(self.controller, "selected_chapter_number", 1)), None)
        has_script = bool(selected_item and self.controller._chapter_has_generated_content(selected_item["chapter"]))
        if hasattr(self, "render_selected_button"):
            self.render_selected_button.configure(state="normal" if has_script else "disabled")
        if hasattr(self, "script_draft_button"):
            self.script_draft_button.configure(state="normal" if has_script else "disabled")

    def _open_legacy_draft_folder(self):
        from tkinter import filedialog, simpledialog, messagebox
        folder = filedialog.askdirectory(parent=self.root, title="Chọn thư mục bản thảo cũ")
        if not folder:
            folder = simpledialog.askstring("Thư mục bản thảo cũ", "Nhập đường dẫn thư mục:", parent=self.root) or ""
        if not folder:
            return False
        try:
            entries = self.controller.scan_legacy_drafts(folder)
            self._legacy_selection_vars = {}
            self._rebuild_legacy_checkboxes()
            if not entries:
                messagebox.showinfo("Bản thảo cũ", "Không tìm thấy .txt, .md hoặc .json hợp lệ.", parent=self.root)
            return len(entries)
        except (ValueError, OSError) as exc:
            messagebox.showerror("Không mở được thư mục", str(exc), parent=self.root)
            return False

    def _legacy_render_items(self):
        split = bool(self.split_legacy_chapters_var.get()) if hasattr(self, "split_legacy_chapters_var") else False
        return self.controller.legacy_draft_render_items(split_by_chapter=split)

    def _rebuild_legacy_checkboxes(self):
        if not hasattr(self, "legacy_checks_frame"):
            return
        previous = getattr(self, "_legacy_selection_vars", {})
        selected_ids = {item_id for item_id, variable in previous.items() if variable.get()}
        previous_items = getattr(self, "_legacy_render_items_cache", [])
        selected_paths = {str(item["path"]) for item in previous_items
                          if str(item.get("id")) in selected_ids}
        for widget in self.legacy_checks_frame.winfo_children():
            widget.destroy()
        items = self._legacy_render_items()
        self._legacy_render_items_cache = items
        self._legacy_selection_vars = {}
        if not items:
            ctk.CTkLabel(self.legacy_checks_frame, text="Chưa quét bản thảo nào.",
                         text_color=self.colors["muted"]).pack(anchor="w", padx=5, pady=5)
        for item in items:
            item_id = str(item["id"])
            variable = ctk.BooleanVar(value=item_id in selected_ids or str(item["path"]) in selected_paths)
            checkbox = ctk.CTkCheckBox(
                self.legacy_checks_frame, text=item["name"], variable=variable,
                command=self._legacy_selection_changed)
            checkbox.pack(anchor="w", fill="x", padx=4, pady=2)
            self._legacy_selection_vars[item_id] = variable
        self._legacy_selection_changed()

    def _legacy_selection_changed(self):
        count = sum(1 for variable in getattr(self, "_legacy_selection_vars", {}).values() if variable.get())
        if hasattr(self, "legacy_render_button"):
            self.legacy_render_button.configure(text=f"Tạo voice bản cũ ({count})")
        if hasattr(self, "legacy_preview_button"):
            self.legacy_preview_button.configure(state="normal" if count else "disabled")

    def _select_all_legacy_drafts(self):
        for variable in getattr(self, "_legacy_selection_vars", {}).values():
            variable.set(True)
        self._legacy_selection_changed()

    def _deselect_legacy_drafts(self):
        for variable in getattr(self, "_legacy_selection_vars", {}).values():
            variable.set(False)
        self._legacy_selection_changed()

    def _selected_legacy_drafts(self):
        selected_ids = {item_id for item_id, variable in getattr(self, "_legacy_selection_vars", {}).items()
                        if variable.get()}
        return [item for item in self._legacy_render_items() if str(item["id"]) in selected_ids]

    def _preview_legacy_draft(self):
        from tkinter import messagebox
        entries = self._selected_legacy_drafts()
        if not entries:
            return False
        entry = entries[0]
        messagebox.showinfo(entry["name"], entry["text"][:12000], parent=self.root)
        return True

    def _render_legacy_drafts(self):
        self._capture_render_settings()
        entries = self._selected_legacy_drafts()
        if not entries:
            return {"ok": False, "error": "Chọn ít nhất một bản thảo cũ."}
        if getattr(self, "root", None) is not None and hasattr(self, "_batch_running") and self._batch_running:
            return {"ok": False, "error": "Hãy đợi batch hiện tại hoàn tất trước khi tạo voice bản cũ."}
        try:
            result = self.controller.render_legacy_drafts(
                [entry["id"] for entry in entries],
                split_by_chapter=bool(self.split_legacy_chapters_var.get()) if hasattr(self, "split_legacy_chapters_var") else False,
            )
            if hasattr(self, "config_test_status"):
                self.config_test_status.configure(text=f"Đã tạo voice cho {len(result)} bản thảo cũ; file gốc không bị thay đổi.", text_color="#36a269")
            return {"ok": True, "rendered": result}
        except Exception as exc:
            if hasattr(self, "config_test_status"):
                self.config_test_status.configure(text=str(exc), text_color="#d34b52")
            return {"ok": False, "error": str(exc)}

    def _edit_selected_chapter(self):
        if getattr(self, "_batch_running", False):
            return False
        if not self.controller.generated_script_text:
            return False
        modal = self._show_script_draft(editable=True)
        return modal or False

    def _capture_render_settings(self):
        if hasattr(self, "tts_mode"):
            self.controller.tts_mode = {
                "VieNeu-TTS (Local API)": "vieneu", "gTTS (qua Internet)": "gtts",
                "Endpoint riêng /audio/speech": "custom",
            }.get(self.tts_mode.get(), self.controller.tts_mode)
        if hasattr(self, "tts_url_entry"):
            entered_url = self.tts_url_entry.get().strip()
            if self.controller.tts_mode == "custom":
                self.controller.tts_custom_url = entered_url or self.controller.tts_custom_url
                self.controller.tts_url = self.controller.tts_custom_url
            else:
                self.controller.vieneu_url = entered_url or self.controller.vieneu_url
                self.controller.tts_url = self.controller.vieneu_url
        if hasattr(self, "tts_language"):
            self.controller.tts_language = self.tts_language.get().rsplit("·", 1)[-1].strip()
        if hasattr(self, "vieneu_preset_var"):
            selected = self.vieneu_preset_var.get()
            self.controller.vieneu_preset = "" if selected == "Không hậu kỳ" else selected
        if hasattr(self, "vieneu_voice_menus"):
            self.controller.vieneu_voice_map = {
                role: variable.get().strip()
                for role, (variable, _menu) in self.vieneu_voice_menus.items()
                if variable.get().strip() and variable.get() != "(chưa có giọng)"
            }
        if hasattr(self, "vieneu_default_entry"):
            model = self.vieneu_default_entry.get().strip()
            if self.controller.tts_mode == "custom":
                self.controller.tts_custom_model = model or "tts-1"
                self.controller.tts_model = self.controller.tts_custom_model
            else:
                self.controller.vieneu_model = model or "vieneu-tts"
                self.controller.tts_model = self.controller.vieneu_model

    def _chapter_group_mode_changed(self, mode):
        """Switch the group input between automatic batch size and manual chapters."""
        manual = str(mode).strip() == "Chọn thủ công"
        placeholder = (
            "Chương, khoảng · ví dụ 1-2, 4"
            if manual else "Kích thước lô · trống = tất cả"
        )
        if hasattr(self, "chapter_group_input"):
            self.chapter_group_input.configure(placeholder_text=placeholder)
        if hasattr(self, "chapter_group_status_label"):
            self.chapter_group_status_label.configure(
                text=(
                    "Chọn thủ công: nhập số hoặc khoảng, ví dụ 1-2, 4."
                    if manual else
                    "Tự chia lô: để trống sẽ ghép toàn bộ chương có kịch bản."
                ),
                text_color=self.colors["muted"],
            )
        return True

    def _chapter_group_inputs(self):
        """Parse the group controls and return only groups with saved scripts."""
        total = self._configured_chapter_count()
        available = [
            item["chapter_index"]
            for item in self.controller.chapter_selector_items(total)
            if str(item["chapter"].get("script_text") or "").strip()
        ]
        if not available:
            raise ValueError("Chưa có chương nào có kịch bản để render.")
        available_set = set(available)
        raw = self.chapter_group_input.get().strip() if hasattr(self, "chapter_group_input") else ""
        mode = self.chapter_group_mode_var.get() if hasattr(self, "chapter_group_mode_var") else "Tự chia lô"
        if mode == "Chọn thủ công":
            chosen = parse_manual_chapter_selection(raw, total)
            if not chosen:
                raise ValueError("Hãy nhập ít nhất một chương hoặc khoảng chương.")
            missing = [number for number in chosen if number not in available_set]
            if missing:
                raise ValueError(
                    "Chương chưa có kịch bản: " + ", ".join(str(number) for number in missing) + "."
                )
            groups = [chosen]
        else:
            parsed_groups = parse_auto_chapter_batches(raw, total)
            groups = [
                [number for number in group if number in available_set]
                for group in parsed_groups
            ]
            groups = [group for group in groups if group]
        if not groups:
            raise ValueError("Không có nhóm chương hợp lệ để render.")
        return groups

    @staticmethod
    def _chapter_group_label(group):
        return ", ".join(str(number) for number in group)

    def _render_chapter_groups(self):
        """Render each parsed group serially, then combine that group's audio."""
        try:
            self._capture_render_settings()
            groups = self._chapter_group_inputs()
        except (TypeError, ValueError) as exc:
            message = str(exc)
            if hasattr(self, "chapter_group_status_label"):
                self.chapter_group_status_label.configure(text=message, text_color="#d34b52")
            if hasattr(self, "_log"):
                self._log("ERROR", message)
            return {"ok": False, "error": message}

        root = getattr(self, "root", None)
        if root is None or not hasattr(root, "after"):
            try:
                results = []
                for position, group in enumerate(groups, start=1):
                    result = self.controller.render_chapters(
                        chapter_indices=group, combine=True, skip_rendered=True,
                    )
                    results.append(result)
                return {"ok": all(result.get("ok", False) for result in results), "groups": results}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}

        if getattr(self, "_batch_running", False):
            message = "Một batch render đang chạy."
            self.chapter_group_status_label.configure(text=message, text_color="#d34b52")
            return {"ok": False, "error": message}

        stop_event = getattr(self.controller, "_stop_chapter_batch", None)
        if stop_event is not None and hasattr(stop_event, "clear"):
            stop_event.clear()
        self._batch_running = True
        self.batch_progress_frame.pack(fill="x", padx=10, pady=(0, 8))
        self.batch_progress_bar.set(0)
        self.batch_status_label.configure(text=f"Đang chuẩn bị 1/{len(groups)} nhóm…", text_color=self.colors["muted"])
        self.chapter_group_status_label.configure(
            text=f"Đã nhận {len(groups)} nhóm: " + " · ".join(
                f"[{self._chapter_group_label(group)}]" for group in groups
            ),
            text_color=self.colors["muted"],
        )
        self.stop_batch_button.configure(state="normal")
        self.stop_batch_button.pack(side="right", padx=(8, 0))
        self.render_chapter_groups_button.configure(state="disabled")
        for name in (
            "render_all_chapters_button", "multi_select_button", "render_selected_button",
            "generate_all_scripts_button",
        ):
            widget = getattr(self, name, None)
            if widget is not None:
                widget.configure(state="disabled")

        def post_to_ui(callback):
            root.after(0, callback)

        def update_group_progress(group_position, group, event):
            state = event.get("state")
            chapter_no = event.get("chapter_index")
            total = max(1, int(event.get("total", len(group))))
            position = int(event.get("position", 0))
            completed = int(event.get("completed", 0))
            skipped = int(event.get("skipped", 0))
            errors = int(event.get("errors", 0))
            if state == "running":
                detail = f"Đang render Chương {chapter_no}"
            elif state == "skipped":
                detail = f"Bỏ qua Chương {chapter_no} (đã có audio)"
            else:
                detail = f"Xong Chương {chapter_no}" if not event.get("error") else f"Lỗi Chương {chapter_no}: {event['error']}"
            status = (
                f"Nhóm {group_position}/{len(groups)} [{self._chapter_group_label(group)}] · {detail} · "
                f"{position}/{total} (xong {completed}, bỏ qua {skipped}, lỗi {errors})"
            )
            color = "#d34b52" if event.get("error") else self.colors["muted"]
            post_to_ui(lambda text=status, text_color=color: (
                self.batch_status_label.configure(text=text, text_color=text_color),
                self.chapter_group_status_label.configure(text=text, text_color=text_color),
            ))

        def finish(group_results, error=None, stopped=False):
            results = [result for _position, _group, result in group_results]
            try:
                if error:
                    status = f"Render nhóm thất bại: {error}"
                    color = "#d34b52"
                    if hasattr(self, "_log"):
                        self._log("ERROR", status)
                else:
                    stopped = stopped or any(result.get("stopped") for result in results)
                    errors = [error for result in results for error in result.get("errors", [])]
                    exported = [
                        (position, group, str(result["combined_audio_path"]))
                        for position, group, result in group_results
                        if result.get("combined_audio_path")
                    ]
                    if stopped:
                        status = f"Đã dừng sau {len(results)}/{len(groups)} nhóm."
                        color = "#b87919"
                    elif errors:
                        status = f"Hoàn tất một phần: {len(results)} nhóm, {len(errors)} lỗi."
                        color = "#d34b52"
                    else:
                        status = f"Hoàn tất {len(results)}/{len(groups)} nhóm."
                        color = "#36a269"
                    if exported:
                        status += " File ghép: " + "; ".join(path for _position, _group, path in exported)
                    if hasattr(self, "_log"):
                        self._log("WARN" if stopped else "ERROR" if errors else "INFO", status)
                        for position, group, path in exported:
                            self._log(
                                "INFO",
                                f"Nhóm {position} [{self._chapter_group_label(group)}] đã xuất MP3: {path}",
                            )
                self.batch_status_label.configure(text=status, text_color=color)
                self.chapter_group_status_label.configure(text=status, text_color=color)
                if not error and not stopped and not any(result.get("errors") for result in results):
                    self.batch_progress_bar.set(1)
            finally:
                self._reset_stop_ui(status if "status" in locals() else "Đã dừng.", force_status=False)
                for name in (
                    "render_all_chapters_button", "multi_select_button", "render_selected_button",
                    "generate_all_scripts_button", "render_chapter_groups_button",
                ):
                    widget = getattr(self, name, None)
                    if widget is not None:
                        widget.configure(state="normal")
                self._refresh_chapter_selector()

        def worker():
            group_results = []
            error = None
            stopped = False
            try:
                for position, group in enumerate(groups, start=1):
                    if self.controller._stop_chapter_batch.is_set():
                        stopped = True
                        break
                    group_label = self._chapter_group_label(group)
                    post_to_ui(lambda pos=position, label=group_label: self.chapter_group_status_label.configure(
                        text=f"Đang chạy nhóm {pos}/{len(groups)}: Chương {label}", text_color=self.colors["muted"]
                    ))
                    callback = lambda event, pos=position, selected_group=group: update_group_progress(pos, selected_group, event)
                    result = self.controller.render_chapters(
                        chapter_indices=group,
                        combine=True,
                        skip_rendered=True,
                        progress_callback=callback,
                    )
                    group_results.append((position, group, result))
                    if result.get("stopped"):
                        stopped = True
                    if result.get("stopped") or result.get("errors"):
                        break
                    post_to_ui(lambda pos=position: self.batch_progress_bar.set(pos / len(groups)))
            except Exception as exc:
                error = str(exc)
            finally:
                post_to_ui(lambda: finish(group_results, error, stopped))

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "mode": "async_started", "groups": groups}

    def _render_selected_chapter(self):
        self._capture_render_settings()
        try:
            if hasattr(self, "render_selected_button"):
                self.render_selected_button.configure(state="disabled")
            self.config_test_status.configure(text="Đang render chương đang chọn…", text_color=self.colors["muted"])
            result = self.controller.render_selected_chapter()
            self.config_test_status.configure(text=f"Đã render chương {result['chapter_index']}: {Path(result['audio_path']).name}", text_color="#36a269")
            self._refresh_chapter_selector()
            return {"ok": True, "result": result}
        except Exception as exc:
            self.config_test_status.configure(text=str(exc), text_color="#d34b52")
            if hasattr(self, "render_selected_button"):
                self.render_selected_button.configure(state="normal")
            return {"ok": False, "error": str(exc)}

    def _render_all_chapters(self):
        from tkinter import messagebox
        indices = [item["chapter_index"] for item in self.controller.chapter_selector_items(self._configured_chapter_count())
                   if item["chapter"].get("script_text")]
        if not indices:
            return {"ok": False, "error": "Chưa có chương để render."}
        root = getattr(self, "root", None)
        if root is not None and not messagebox.askyesno(
                "Xác nhận render tất cả",
                f"Danh sách: Chương {', '.join(str(index) for index in indices)}\\n"
                f"Tổng cộng {len(indices)} chương có bản thảo. Tiếp tục?", parent=root):
            return {"ok": False, "cancelled": True}
        return self._render_chapter_indices(indices)

    def _select_and_render_chapters(self):
        from tkinter import messagebox, simpledialog
        available = [item["chapter_index"] for item in self.controller.chapter_selector_items(self._configured_chapter_count())
                     if item["chapter"].get("script_text")]
        if not available:
            return {"ok": False, "error": "Chưa có chương để render."}
        raw = simpledialog.askstring(
            "Chọn nhiều chương", "Nhập số (1,3,4) hoặc khoảng (2-6):", parent=self.root)
        if raw is None:
            return {"ok": False, "cancelled": True}
        try:
            chosen_set: set[int] = set()
            for token in raw.replace(" ", "").split(","):
                if not token:
                    continue
                if "-" in token:
                    start_text, end_text = token.split("-", 1)
                    start, end = int(start_text), int(end_text)
                    if start > end:
                        raise ValueError
                    chosen_set.update(range(start, end + 1))
                else:
                    chosen_set.add(int(token))
            chosen = sorted(chosen_set)
            if not chosen or any(index not in available for index in chosen):
                raise ValueError
        except ValueError:
            messagebox.showerror("Danh sách chương không hợp lệ", "Chỉ nhập chương đã có bản thảo, ví dụ 1,3 hoặc 2-6.", parent=self.root)
            return {"ok": False, "error": "Danh sách chương không hợp lệ."}
        self.controller.selected_multi_chapter_indices = chosen
        if hasattr(self, "multi_select_button"):
            self.multi_select_button.configure(text=f"Chọn nhiều ({len(chosen)}) · Xác nhận")
        preview = ", ".join(str(index) for index in chosen)
        if not messagebox.askyesno("Xác nhận render nhiều chương",
                                   f"Sẽ render {len(chosen)} chương: {preview}. Bắt đầu?", parent=self.root):
            self.controller.selected_multi_chapter_indices = []
            self.multi_select_button.configure(text="Chọn nhiều (0)")
            return {"ok": False, "cancelled": True}
        return self._render_chapter_indices(chosen)

    def _generate_all_scripts(self):
        root = getattr(self, "root", None)
        if getattr(self, "_batch_running", False):
            return {"ok": False, "error": "Một batch đang chạy."}
        if root is None or not hasattr(root, "after"):
            return {"ok": False, "error": "Cần giao diện để chạy batch kịch bản."}

        self._flush_project_idea()
        try:
            total = self._configured_chapter_count()
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        self.controller.chapter_count = total
        self.controller.main_character = self.character.get() if hasattr(self, "character") else self.controller.main_character
        self.controller.ending = self.ending.get() if hasattr(self, "ending") else self.controller.ending
        self.controller.voice_gender = self.voice.get() if hasattr(self, "voice") else self.controller.voice_gender
        if hasattr(self, "narrative_style_var"):
            self.controller.narrative_style = "first_person_healing" if "Ngôi thứ 1" in str(self.narrative_style_var.get()) else "third_person"
        if hasattr(self, "outline_agent_var"):
            self.controller.outline_agent_enabled = bool(self.outline_agent_var.get())
            self.controller.context_agent_enabled = bool(self.context_agent_var.get())
            self.controller.psychology_agent_enabled = bool(self.psychology_agent_var.get())
            self.controller.consistency_agent_enabled = bool(self.consistency_agent_var.get())
            self.controller.summary_agent_enabled = bool(self.summary_agent_var.get())
        if hasattr(self, "model_type_var") and self.model_type_var is not None:
            self.controller.model_type = self.model_type_var.get()
        if self.controller.model_type == "third_party_gateway" and getattr(self, "secret_ref", None) is not None:
            if self.gateway_account_var.get() != self.controller.gateway_account_name:
                self.controller.save_gateway_account(self.gateway_account_var.get())
            self.controller.set_model("third_party_gateway", url=self.url.get(), model=self.model_name.get(),
                                      secret_ref=self.secret_ref.get() or self.controller.gateway_secret_ref)
        if hasattr(self, "tts_mode"):
            self.controller.tts_mode = {"VieNeu-TTS (Local API)": "vieneu", "gTTS (qua Internet)": "gtts",
                                        "Endpoint riêng /audio/speech": "custom"}.get(self.tts_mode.get(), self.controller.tts_mode)
        if hasattr(self, "tts_url_entry"):
            self.controller.tts_url = self.tts_url_entry.get().strip() or self.controller.tts_url
        if hasattr(self, "vieneu_preset_var"):
            self.controller.vieneu_preset = "" if self.vieneu_preset_var.get() == "Không hậu kỳ" else self.vieneu_preset_var.get()
        if hasattr(self, "vieneu_voice_menus"):
            self.controller.vieneu_voice_map = {key: pair[0].get() for key, pair in self.vieneu_voice_menus.items()}

        genres = list(self.controller.genres)
        character = self.controller.main_character
        ending = self.controller.ending
        voice = self.controller.voice_gender
        resume = (
            (bool(self.resume_script_var.get()) if hasattr(self, "resume_script_var") else False)
            or (bool(self.skip_rendered_var.get()) if hasattr(self, "skip_rendered_var") else False)
        )
        self.controller._stop_chapter_batch.clear()
        self._batch_readonly_chapter_number = None
        self._batch_readonly_user_selected = False
        self.controller._llm_cancel_event = threading.Event()
        self.controller.llm_progress_callback = self._llm_progress_ui_callback(root)
        self.controller.log_callback = lambda level, message: root.after(
            0, lambda lv=level, text=message: self._log(lv, text) if hasattr(self, "_log") else None
        )
        self.controller.progress_callback = lambda _stage, _status, progress: root.after(
            0, lambda value=progress: self.tts_progress_bar.set(value)
            if hasattr(self, "tts_progress_bar") else None
        )
        self._batch_running = True
        self.batch_progress_frame.pack(fill="x", padx=10, pady=(0, 8))
        self.batch_progress_bar.set(0)
        self.batch_status_label.configure(text=f"Đang chuẩn bị tạo 1/{total}…", text_color=self.colors["muted"])
        self.stop_batch_button.configure(state="normal")
        if hasattr(self.stop_batch_button, "pack"):
            self.stop_batch_button.pack(side="right", padx=(8, 0))
        if hasattr(self, "generate_all_scripts_button"):
            self.generate_all_scripts_button.configure(state="disabled")
        if hasattr(self, "run_test_button"):
            self.run_test_button.configure(state="disabled")
        # Keep read-only navigation available while generation runs; only actions
        # that can mutate or launch work remain disabled.
        for name in ("render_all_chapters_button", "render_selected_button",
                     "multi_select_button", "edit_selected_chapter_button",
                     "create_new_project_button"):
            widget = getattr(self, name, None)
            if widget is not None:
                widget.configure(state="disabled")
        if hasattr(self, "chapter_selector"):
            self.chapter_selector.configure(state="normal")

        def chapter_started_on_ui(item):
            number = int(item["chapter_index"])
            if not getattr(self, "_batch_readonly_user_selected", False):
                self._batch_readonly_chapter_number = number
            model = (self.controller.official_model if self.controller.model_type == "official"
                     else self.controller.gateway_model)
            effort = self.controller.llm_effort or "Mặc định"
            self.controller.script_step_status = "Đang chạy"
            self.controller.tts_step_status = "Chờ bước 1"
            self.controller.llm_progress_callback = self._llm_progress_ui_callback(root, effort=effort)
            if hasattr(self, "script_step_label"):
                self.script_step_label.configure(
                    text=f"Bước 1: Viết kịch bản (LLM) · Chương {number}/{total} · Đang chạy"
                )
            if hasattr(self, "llm_progress_label"):
                self.llm_progress_label.configure(
                    text=f"Đang chuẩn bị · {model} · {effort} · đã chờ 0s · 0 ký tự nhận · SSE False"
                )
            self.controller.llm_progress = {
                "substep": "Đang chuẩn bị", "model": model, "elapsed_seconds": 0,
                "received_characters": 0, "streaming": False,
            }
            if hasattr(self, "tts_step_label"):
                self.tts_step_label.configure(
                    text="Bước 2: Tạo voice (TTS) · Không chạy ở chế độ chỉ viết kịch bản"
                )

        def completed_on_ui(item):
            number = int(item["chapter_index"])
            elapsed = float(item["elapsed_seconds"])
            if hasattr(self, "script_step_label"):
                self.script_step_label.configure(
                    text=f"Bước 1: Viết kịch bản (LLM) · Chương {number}/{total} · Hoàn tất"
                )
            if hasattr(self, "tts_step_label"):
                self.tts_step_label.configure(
                    text="Bước 2: Tạo voice (TTS) · Không chạy ở chế độ chỉ viết kịch bản"
                )
            # run_script_step has already selected and persisted this chapter.
            # Refresh selector widgets without writing controller state while the
            # worker continues post-write guidance for the same chapter.
            chapter_items = self.controller.chapter_selector_items(total)
            labels = [f"Chương {entry['chapter_index']} · {entry['status']}" for entry in chapter_items]
            self.chapter_selector.configure(values=labels)
            selected_for_preview = getattr(self, "_batch_readonly_chapter_number", None)
            selector_number = selected_for_preview or number
            selector_item = next((entry for entry in chapter_items
                                  if entry["chapter_index"] == selector_number), None)
            selector_status = selector_item["status"] if selector_item else "Chưa tạo"
            self.chapter_selector_var.set(f"Chương {selector_number} · {selector_status}")
            has_selected_script = bool(
                selector_item and self.controller._chapter_has_generated_content(selector_item["chapter"])
            )
            if hasattr(self, "script_draft_button"):
                self.script_draft_button.configure(state="normal" if has_selected_script else "disabled")
            if hasattr(self, "render_selected_button"):
                self.render_selected_button.configure(state="disabled")
            if hasattr(self, "config_test_status"):
                self.config_test_status.configure(text=f"Đã tạo Chương {number}; bản thảo đã lưu.", text_color="#36a269")
            if hasattr(self, "_log"):
                self._log("INFO", f"Tạo kịch bản Chương {number} · {item['char_count']} ký tự · {elapsed:.1f}s")
            self.batch_progress_bar.set(number / max(1, total))
            self.batch_status_label.configure(text=f"Đã tạo Chương {number}/{total}; chuẩn bị chương tiếp theo…")

        def finish_ui(result=None, error=None):
            try:
                if error:
                    if hasattr(self, "script_step_label"):
                        self.script_step_label.configure(text="Bước 1: Viết kịch bản (LLM) · Thất bại")
                    if hasattr(self, "tts_step_label"):
                        self.tts_step_label.configure(
                            text="Bước 2: Tạo voice (TTS) · Không chạy ở chế độ chỉ viết kịch bản"
                        )
                    if hasattr(self, "_log"):
                        self._log("ERROR", str(error))
                    self.batch_status_label.configure(text=str(error), text_color="#d34b52")
                    if hasattr(self, "config_test_status"):
                        self.config_test_status.configure(text=str(error), text_color="#d34b52")
                elif result is not None:
                    if hasattr(self, "script_step_label"):
                        final_state = "Đã dừng" if result.get("stopped") else "Hoàn tất"
                        self.script_step_label.configure(
                            text=f"Bước 1: Viết kịch bản (LLM) · {final_state}"
                        )
                    if hasattr(self, "tts_step_label"):
                        self.tts_step_label.configure(
                            text="Bước 2: Tạo voice (TTS) · Không chạy ở chế độ chỉ viết kịch bản"
                        )
                    if result.get("stopped"):
                        status = f"Đã dừng sau khi lưu {len(result['chapters'])} chương."
                    else:
                        status = f"Hoàn tất tạo kịch bản: {len(result['chapters'])} chương đã lưu; hãy đọc duyệt bản thảo."
                    self.batch_status_label.configure(text=status, text_color="#b87919" if result.get("stopped") else "#36a269")
                    if hasattr(self, "config_test_status"):
                        self.config_test_status.configure(text=status, text_color="#b87919" if result.get("stopped") else "#36a269")
                    if hasattr(self, "_log"):
                        self._log("WARN" if result.get("stopped") else "INFO", status)
            finally:
                self.controller._llm_cancel_event = None
                self._reset_stop_ui("Đã dừng.", force_status=False)
                self._batch_readonly_chapter_number = None
                self._refresh_chapter_selector()
                if hasattr(self, "run_test_button"):
                    self.run_test_button.configure(state="normal", text="Chạy thử · Bước 1")
                if hasattr(self, "generate_all_scripts_button"):
                    self.generate_all_scripts_button.configure(state="normal")
                for name in ("render_all_chapters_button", "multi_select_button",
                             "edit_selected_chapter_button", "create_new_project_button"):
                    widget = getattr(self, name, None)
                    if widget is not None:
                        widget.configure(state="normal")
                if hasattr(self, "chapter_selector"):
                    self.chapter_selector.configure(state="normal")

        def worker():
            try:
                def on_chapter_started(item):
                    callback_done = threading.Event()

                    def apply_started(started=dict(item)):
                        try:
                            chapter_started_on_ui(started)
                        finally:
                            callback_done.set()

                    root.after(0, apply_started)
                    callback_done.wait()

                def on_chapter_completed(item):
                    callback_done = threading.Event()

                    def apply_completed(completed=dict(item)):
                        try:
                            completed_on_ui(completed)
                        finally:
                            callback_done.set()

                    root.after(0, apply_completed)
                    callback_done.wait()

                result = self.controller.run_script_batch(
                    chapter_count=total, genres=genres, character=character, ending=ending, voice=voice,
                    resume=resume, chapter_completed_callback=on_chapter_completed,
                    chapter_started_callback=on_chapter_started,
                )
                root.after(0, lambda value=result: finish_ui(result=value))
            except Exception as exc:
                root.after(0, lambda error=exc: finish_ui(error=error))

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "mode": "async_started"}

    def _request_batch_stop(self):
        if getattr(self, "_batch_running", False):
            self.controller.request_stop_after_current_chapter()
            self.batch_status_label.configure(text="Đã yêu cầu dừng; đang chờ chương hiện tại hoàn tất.")
            return True
        return False

    def _render_chapter_indices(self, indices):
        self._capture_render_settings()
        root = getattr(self, "root", None)
        if indices is not None:
            indices = sorted(set(int(index) for index in indices))
        combine = bool(self.combine_chapters_var.get()) if hasattr(self, "combine_chapters_var") else False
        skip_rendered = bool(self.skip_rendered_var.get()) if hasattr(self, "skip_rendered_var") else True
        if root is None or not hasattr(root, "after"):
            try:
                return self.controller.render_chapters(indices, combine=combine, skip_rendered=skip_rendered)
            except Exception as exc:
                return {"ok": False, "error": str(exc)}

        if getattr(self, "_batch_running", False):
            return {"ok": False, "error": "Một batch render đang chạy."}
        stop_event = getattr(self.controller, "_stop_chapter_batch", None)
        if stop_event is not None and hasattr(stop_event, "clear"):
            stop_event.clear()
        self._batch_running = True
        self.batch_progress_frame.pack(fill="x", padx=10, pady=(0, 8))
        self.batch_progress_bar.set(0)
        self.batch_status_label.configure(text="Đang chuẩn bị…")
        self.stop_batch_button.configure(state="normal")
        if hasattr(self.stop_batch_button, "pack"):
            self.stop_batch_button.pack(side="right", padx=(8, 0))
        if hasattr(self, "render_selected_button"):
            self.render_selected_button.configure(state="disabled")

        def update_progress(event):
            total = max(1, int(event.get("total", 1)))
            completed = int(event.get("completed", 0))
            skipped = int(event.get("skipped", 0))
            errors = int(event.get("errors", 0))
            position = int(event.get("position", 0))
            chapter_no = event.get("chapter_index")
            char_count = event.get("char_count")
            elapsed = event.get("elapsed_seconds")
            err = event.get("error")
            state = event.get("state")
            if state == "running":
                status = (f"Đang render: Chương {chapter_no} / {total} "
                          f"(Đã xong: {completed} · Bỏ qua: {skipped} · Lỗi: {errors})")
                log_level = "INFO"
                log_msg = f"Bắt đầu render Chương {chapter_no}" + (f" ({char_count} ký tự)" if char_count is not None else "") + f" · lượt {position}/{total}"
            elif state == "skipped":
                status = (f"Bỏ qua Chương {chapter_no} / {total} "
                          f"(Đã xong: {completed} · Bỏ qua: {skipped} · Lỗi: {errors})")
                log_level = "INFO"
                reason = event.get("skip_reason") or "đã render trước đó"
                log_msg = f"Bỏ qua Chương {chapter_no} ({reason})"
            else:
                status = (f"Xong lượt {position} / {total} "
                          f"(Đã xong: {completed} · Bỏ qua: {skipped} · Lỗi: {errors})")
                if err:
                    log_level = "ERROR"
                    log_msg = f"Render Chương {chapter_no} thất bại" + (f" sau {elapsed:.1f}s" if elapsed is not None else "") + f": {err}"
                else:
                    log_level = "INFO"
                    extra = []
                    if char_count is not None:
                        extra.append(f"{char_count} ký tự")
                    if elapsed is not None:
                        extra.append(f"{elapsed:.1f}s")
                    suffix = f" ({' · '.join(extra)})" if extra else ""
                    log_msg = f"Hoàn tất render Chương {chapter_no}{suffix}"
            fraction = min(1.0, (position / total) if state != "running" else max(0, position - 1) / total)
            def _apply_progress(p=fraction, text=status, lv=log_level, msg=log_msg, st=state):
                self.batch_progress_bar.set(p)
                self.batch_status_label.configure(text=text)
                if hasattr(self, "_log"):
                    self._log(lv, msg)
                if st in {"complete", "stopped", "skipped"}:
                    self._refresh_chapter_selector()
            root.after(0, _apply_progress)

        def worker():
            try:
                result = self.controller.render_chapters(indices, combine=combine, skip_rendered=skip_rendered,
                                                         progress_callback=update_progress)
                def finish():
                    status = "Đã dừng."
                    color = "#b87919"
                    try:
                        if result.get("stopped"):
                            status, color = "Đã dừng.", "#b87919"
                        elif result.get("errors"):
                            status, color = f"Hoàn tất một phần: {len(result['chapters'])} đã xong, {len(result['errors'])} lỗi.", "#d34b52"
                        else:
                            status, color = (f"Hoàn tất: {len(result['chapters'])} đã xong · "
                                             f"{len(result.get('skipped', []))} bỏ qua · 0 lỗi."), "#36a269"
                        if result.get("combined_audio_path"):
                            status += f" File ghép: {Path(result['combined_audio_path']).name}"
                        if hasattr(self, "_log"):
                            self._log("WARN" if result.get("errors") else "INFO", status)
                    finally:
                        self._reset_stop_ui(status, force_status=True)
                        self.batch_status_label.configure(text=status, text_color=color)
                        if not result.get("stopped") and not result.get("errors"):
                            self.batch_progress_bar.set(1)
                        else:
                            self.batch_progress_bar.set(0)
                        self._refresh_chapter_selector()
                        if hasattr(self, "run_test_button"):
                            self.run_test_button.configure(state="normal", text="Chạy thử · Bước 1")
                root.after(0, finish)
            except Exception as exc:
                def finish_error(error=str(exc)):
                    try:
                        if hasattr(self, "_log"):
                            self._log("ERROR", f"Batch render thất bại: {error}")
                    finally:
                        self._reset_stop_ui(error, force_status=True)
                        self.batch_status_label.configure(text=error, text_color="#d34b52")
                        self.batch_progress_bar.set(0)
                        self._refresh_chapter_selector()
                        if hasattr(self, "run_test_button"):
                            self.run_test_button.configure(state="normal", text="Chạy thử · Bước 1")
                root.after(0, finish_error)
        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "mode": "async_started"}

    def _show_script_draft(self, editable=False):
        if getattr(self, "_batch_running", False):
            if editable:
                return False
            chapter_number = getattr(self, "_batch_readonly_chapter_number", None)
            text = self._chapter_readonly_text(chapter_number) if chapter_number is not None else ""
        else:
            text = self.controller.generated_script_text.strip()
        if not text:
            return False
        modal = ctk.CTkToplevel(self.root)
        modal.title("Bản thảo kịch bản")
        modal.geometry("760x620")
        modal.minsize(520, 400)
        modal.transient(self.root)
        p = PALETTES[self.theme_mode]
        modal.configure(fg_color=p.bg_app)
        panel = ctk.CTkFrame(modal, fg_color=p.bg_surface, corner_radius=LAYOUT.radius_md,
                             border_width=LAYOUT.border_width, border_color=p.border)
        panel.pack(fill="both", expand=True, padx=LAYOUT.pad_md, pady=LAYOUT.pad_md)
        ctk.CTkLabel(panel, text="Bản thảo · xem trước khi xuất voice", font=make_font("heading"),
                     text_color=p.text_primary).pack(anchor="w", padx=LAYOUT.pad_md, pady=(LAYOUT.pad_md, LAYOUT.pad_sm))
        from src.backend.vieneu_tts_provider import role_segment_counts
        role_counts = role_segment_counts(text)
        counts_text = (f"narrator: {role_counts['narrator']} đoạn | nam: {role_counts['nam']} đoạn | "
                       f"hanh: {role_counts['hanh']} đoạn")
        missing_roles = [role for role in ("nam", "hanh") if not role_counts[role]]
        warning = ("Cảnh báo: chưa có thẻ " + ", ".join(f"[{role}]" for role in missing_roles) +
                   "; các đoạn không gắn thẻ sẽ dùng giọng narrator.") if missing_roles else "Đã nhận diện đủ ba vai."
        ctk.CTkLabel(panel, text=counts_text, font=make_font("small"), text_color=p.text_primary).pack(
            anchor="w", padx=LAYOUT.pad_md, pady=(0, 2))
        ctk.CTkLabel(panel, text=warning, font=make_font("small"),
                     text_color="#d34b52" if missing_roles else p.text_muted, wraplength=690).pack(
            anchor="w", padx=LAYOUT.pad_md, pady=(0, LAYOUT.pad_sm))
        draft = ctk.CTkTextbox(panel, wrap="word", fg_color=p.bg_surface_elevated,
                               text_color=p.text_primary, border_color=p.border, border_width=LAYOUT.border_width)
        style_textbox(draft, mode=self.theme_mode)
        draft.pack(fill="both", expand=True, padx=LAYOUT.pad_md, pady=(0, LAYOUT.pad_sm))
        draft.insert("1.0", text)
        if not editable:
            draft.configure(state="disabled")
        footer = ctk.CTkFrame(panel, fg_color="transparent")
        footer.pack(fill="x", padx=LAYOUT.pad_md, pady=(0, LAYOUT.pad_md))
        if editable:
            def save_edit():
                self.controller.save_selected_chapter_text(draft.get("1.0", "end-1c"))
                modal.destroy()
                self.config_test_status.configure(text="Đã lưu nội dung chương đang chọn.", text_color="#36a269")
            save_button = ctk.CTkButton(footer, text="Lưu chương", command=save_edit)
            style_button(save_button, "primary", mode=self.theme_mode)
            save_button.pack(side="left")
            ctk.CTkLabel(footer, text="Đóng cửa sổ này sau khi lưu để render chương.",
                         text_color=p.text_muted, font=make_font("small")).pack(side="left", padx=8)
        else:
            ctk.CTkLabel(footer, text="Nội dung chương đã lưu riêng; chuyển chương bằng danh sách.",
                         text_color=p.text_muted, font=make_font("small")).pack(side="left")
        close_button = ctk.CTkButton(footer, text="Đóng", command=modal.destroy)
        style_button(close_button, "secondary", mode=self.theme_mode)
        close_button.pack(side="right")
        modal.update_idletasks()
        x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - modal.winfo_width()) // 2)
        y = self.root.winfo_rooty() + max(0, (self.root.winfo_height() - modal.winfo_height()) // 2)
        modal.geometry(f"+{x}+{y}")
        modal.grab_set()
        return modal

    def _export_voice(self):
        if not self.controller.generated_script_text:
            self.controller.tts_step_status = "Thất bại"
            self.config_test_status.configure(text="Bước 2: hãy chạy Bước 1 để tạo kịch bản trước.", text_color="#d34b52")
            self._update_step_labels()
            return {"ok": False, "error": "Bước 2: hãy chạy Bước 1 để tạo kịch bản trước."}
        self.controller.voice_gender = self.voice.get() if hasattr(self, "voice") else self.controller.voice_gender
        mode_widget = getattr(self, "tts_mode", None)
        if mode_widget is not None:
            self.controller.tts_mode = {"VieNeu-TTS (Local API)": "vieneu", "gTTS (qua Internet)": "gtts", "Endpoint riêng /audio/speech": "custom"}.get(mode_widget.get(), self.controller.tts_mode)
        url_widget = getattr(self, "tts_url_entry", None)
        if url_widget is not None:
            entered_url = url_widget.get().strip()
            if self.controller.tts_mode == "custom":
                self.controller.tts_custom_url = entered_url or self.controller.tts_custom_url
                self.controller.tts_url = self.controller.tts_custom_url
            elif self.controller.tts_mode == "vieneu":
                self.controller.vieneu_url = entered_url or "http://localhost:8000"
                self.controller.tts_url = self.controller.vieneu_url
        language_widget = getattr(self, "tts_language", None)
        if language_widget is not None:
            self.controller.tts_language = language_widget.get().rsplit("·", 1)[-1].strip()
        if self.controller.tts_mode == "vieneu":
            self.controller.vieneu_url = self.controller.tts_url
            model_widget = getattr(self, "vieneu_default_entry", None)
            self.controller.vieneu_model = (model_widget.get().strip() if model_widget is not None else self.controller.vieneu_model) or "vieneu-tts"
            self.controller.tts_model = self.controller.vieneu_model
        if hasattr(self, "vieneu_voice_menus"):
            self.controller.vieneu_voice_map = {key: pair[0].get() for key, pair in self.vieneu_voice_menus.items()}
        if hasattr(self, "vieneu_preset_var"):
            self.controller.vieneu_preset = "" if self.vieneu_preset_var.get() == "Không hậu kỳ" else self.vieneu_preset_var.get()
        if self.controller.tts_mode == "vieneu" and hasattr(self, "vieneu_voice_menus"):
            # Snapshot the widgets at click time. Preview must never depend on a
            # previously saved audio_preferences.json value.
            self.controller.vieneu_voice_map = {
                role: variables[0].get().strip()
                for role, variables in self.vieneu_voice_menus.items()
                if variables[0].get().strip() and variables[0].get() != "(chưa có giọng)"
            }
        if self.controller.tts_mode == "custom":
            custom_model_widget = getattr(self, "vieneu_default_entry", None)
            self.controller.tts_custom_model = (custom_model_widget.get().strip() if custom_model_widget is not None else self.controller.tts_custom_model) or "tts-1"
            self.controller.tts_model = self.controller.tts_custom_model
            self.controller.tts_custom_url = self.controller.tts_custom_url or self.tts_url_entry.get().strip()
            self.controller.tts_url = self.controller.tts_custom_url
        if hasattr(self, "render_selected_button"):
            self.render_selected_button.configure(state="disabled")
        # Release a previously opened MCI handle before replacing the preview;
        # the next play is bound to the newly generated, unique file path.
        if self.controller.voice_output_path:
            try:
                from src.backend.audio_playback_service import stop_audio
                stop_audio()
            except Exception:
                pass
        # Capture the latest UI selections before rendering; preset does not depend on Save.
        self.controller.tts_mode = {"VieNeu-TTS (Local API)": "vieneu", "gTTS (qua Internet)": "gtts", "Endpoint riêng /audio/speech": "custom"}.get(self.tts_mode.get(), self.controller.tts_mode)
        if hasattr(self, "vieneu_preset_var"):
            selected = self.vieneu_preset_var.get()
            self.controller.vieneu_preset = "" if selected == "Không hậu kỳ" else selected
        if hasattr(self, "tts_language"):
            self.controller.tts_language = self.tts_language.get().rsplit("·", 1)[-1].strip()
        self._log("INFO", f"Tạo voice preview: mode={self.controller.tts_mode}, model={self.controller.tts_model or 'default'}, url={self.controller.tts_url or 'http://localhost:8000'}.")
        if hasattr(self, "approve_preview_button"):
            self.approve_preview_button.configure(state="disabled")
            self._sync_approve_preview_button(rendering=True)
        try:
            result = self.controller.preview_voice()
            self._log("INFO", f"Voice preview hoàn tất: {result.get('audio_path', '')}; remainder_chars={len(self.controller.preview_remainder_text)}.")
        except Exception as exc:
            self._log("ERROR", f"Tạo voice preview thất bại: {exc}")
            self.config_test_status.configure(text=str(exc), text_color="#d34b52")
            self.preview_label.configure(text=str(exc))
            if hasattr(self, "render_selected_button"):
                self.render_selected_button.configure(state="normal")
            self._update_step_labels()
            self._sync_approve_preview_button(reason="Tạo preview thất bại; xem Logs hoặc thử lại.")
            return {"ok": False, "error": str(exc)}
        finally:
            self._sync_approve_preview_button(reason="Chưa có file preview hợp lệ; hãy tạo preview rồi thử lại.")
        self._update_step_labels()
        if self.controller.tts_mode == "vieneu":
            sent_map = result.get("voice_map_sent", {})
            voice_status = ", ".join(f"{role} → {voice}" for role, voice in sorted(sent_map.items())) or "không có nhãn speaker"
            self.config_test_status.configure(text=f"Voice gửi lên VieNeu-TTS: {voice_status}", text_color="#36a269")
        else:
            self.config_test_status.configure(text="Nghe preview rồi chọn ‘Chốt giọng & render phần còn lại’.", text_color="#36a269")
        self.preview_label.configure(text=f"Preview sẵn sàng · khoảng 27–30 giây · {Path(result['audio_path']).name}")
        self._sync_approve_preview_button()
        if hasattr(self, "render_selected_button"):
            self.render_selected_button.configure(state="normal")
        return {"ok": True, "result": result}

    def _approve_voice_preview(self):
        if not self.controller.preview_audio_path:
            message = "Hãy tạo preview giọng trước."
            self._log("WARN", f"Chốt preview bị chặn: {message}")
            self.config_test_status.configure(text=message, text_color="#d34b52")
            return {"ok": False, "error": message}
        selected_mode = {"VieNeu-TTS (Local API)": "vieneu", "gTTS (qua Internet)": "gtts", "Endpoint riêng /audio/speech": "custom"}.get(self.tts_mode.get(), self.controller.tts_mode)
        if self.controller.preview_tts_mode and selected_mode != self.controller.preview_tts_mode:
            self._log("WARN", "Chốt preview bị chặn: nguồn TTS đổi sau khi tạo preview.")
            self.config_test_status.configure(text="Nguồn TTS đã đổi; hãy tạo preview mới trước khi duyệt.", text_color="#d34b52")
            self.approve_preview_button.configure(state="normal", text="Tạo preview mới")
            return {"ok": False, "error": "Nguồn TTS đã đổi sau preview."}
        self.controller.tts_mode = selected_mode
        entered_url = self.tts_url_entry.get().strip()
        if self.controller.tts_mode == "custom":
            if entered_url:
                self.controller.tts_custom_url = entered_url
            self.controller.tts_url = self.controller.tts_custom_url
        elif self.controller.tts_mode == "vieneu":
            self.controller.vieneu_url = entered_url or "http://localhost:8000"
            self.controller.tts_url = self.controller.vieneu_url
        selected_language = self.tts_language.get().rsplit("·", 1)[-1].strip()
        selected_preset = "" if self.vieneu_preset_var.get() == "Không hậu kỳ" else self.vieneu_preset_var.get()
        if self.controller.preview_voice_signature and (selected_language != self.controller.preview_voice_signature.get("language")
                or selected_preset != self.controller.preview_voice_signature.get("postprocess_preset")):
            self._log("WARN", "Chốt preview bị chặn: ngôn ngữ hoặc preset đã đổi sau khi tạo preview.")
            self.config_test_status.configure(text="Ngôn ngữ hoặc preset đã đổi; hãy tạo preview mới trước khi duyệt.", text_color="#d34b52")
            self.approve_preview_button.configure(state="normal", text="Tạo preview mới")
            return {"ok": False, "error": "Cấu hình voice đã đổi sau preview."}
        self.controller.tts_language = selected_language
        self.controller.vieneu_preset = selected_preset
        if self.controller.tts_mode == "vieneu":
            self.controller.vieneu_url = entered_url or "http://localhost:8000"
            self.controller.tts_url = self.controller.vieneu_url
            model_widget = getattr(self, "vieneu_default_entry", None)
            self.controller.vieneu_model = (model_widget.get().strip() if model_widget is not None else self.controller.vieneu_model) or "vieneu-tts"
            self.controller.tts_model = self.controller.vieneu_model
        elif self.controller.tts_mode == "custom":
            custom_model_widget = getattr(self, "vieneu_default_entry", None)
            self.controller.tts_custom_model = (custom_model_widget.get().strip() if custom_model_widget is not None else self.controller.tts_custom_model) or "tts-1"
            self.controller.tts_model = self.controller.tts_custom_model
            self.controller.tts_custom_url = entered_url or self.controller.tts_custom_url
            self.controller.tts_url = self.controller.tts_custom_url
        self.controller.voice_gender = self.voice.get() if hasattr(self, "voice") else self.controller.voice_gender
        self.controller.vieneu_voice_map = {
            role: variables[0].get().strip()
            for role, variables in getattr(self, "vieneu_voice_menus", {}).items()
            if variables[0].get().strip() and variables[0].get() != "(chưa có giọng)"
        }
        self.controller.vieneu_preset = selected_preset
        self._log("INFO", f"Chốt preview: mode={self.controller.tts_mode}, model={self.controller.tts_model or 'default'}, remainder_chars={len(self.controller.preview_remainder_text)}; bắt đầu render.")
        self.approve_preview_button.configure(state="disabled", text="Đang render phần còn lại…")
        try:
            result = self.controller.approve_voice_preview()
            self._log("INFO", f"Chốt preview: render hoàn tất ({result.get('audio_path', '')}).")
            self.config_test_status.configure(text="Bước 2 hoàn tất: toàn bộ voice đã render.", text_color="#36a269")
            self.preview_label.configure(text=f"Voice hoàn chỉnh · {result.get('duration_seconds', '—')} giây · Sẵn sàng phát")
            self.approve_preview_button.configure(text="Đã chốt giọng")
            return {"ok": True, "result": result}
        except Exception as exc:
            self._log("ERROR", f"Chốt preview thất bại: {exc}")
            self.config_test_status.configure(text=f"Render phần còn lại thất bại: {exc}", text_color="#d34b52")
            self.preview_label.configure(text=f"Render phần còn lại thất bại: {exc}")
            self.approve_preview_button.configure(state="normal", text="Thử render phần còn lại")
            self._update_step_labels()
            return {"ok": False, "error": str(exc)}
        finally:
            self._sync_approve_preview_button(reason="Render thất bại; preview còn dùng được để thử lại.")

    def _update_step_labels(self):
        if hasattr(self, "script_step_label"):
            self.script_step_label.configure(text=f"Bước 1: Viết kịch bản (LLM) · {self.controller.script_step_status}")
        if hasattr(self, "tts_step_label"):
            self.tts_step_label.configure(text=f"Bước 2: Tạo voice (TTS) · {self.controller.tts_step_status}")

    def _play_audio_file(self, path):
        self._audio_playback_error = ""
        try:
            from src.backend.audio_playback_service import play_audio_file
            self.controller.voice_output_path = play_audio_file(path)
            return True
        except Exception as exc:
            # Playback errors originate in OS/codec layers; only the adapter's
            # curated diagnostics are allowed to reach the UI.
            message = str(exc)
            allowed = (
                "Tệp voice", "Không thể truy cập", "Định dạng voice", "Windows",
                "Không phát được", "Không khởi chạy được", "Đường dẫn tệp", "Chưa có đường dẫn",
            )
            self._audio_playback_error = message if message.startswith(allowed) else "Không phát được voice; kiểm tra codec, thiết bị âm thanh và âm lượng Windows."
            if hasattr(self, "preview_label"):
                self.preview_label.configure(text=self._audio_playback_error)
            if hasattr(self, "config_test_status"):
                self.config_test_status.configure(text=self._audio_playback_error, text_color="#d34b52")
            return False

    def _footer(self, back, forward):
        footer = ctk.CTkFrame(self.page, fg_color="transparent"); footer.pack(fill="x", pady=(6, 0))
        ctk.CTkButton(footer, text="← Quay lại", command=back, fg_color="#6d7b90").pack(side="left")
        ctk.CTkButton(footer, text="Tiếp tục →", width=150, height=42, command=forward).pack(side="right")

    def _continue(self):
        try: count = int(self.chapter.get().strip()); assert count >= 1
        except (ValueError, AssertionError): self.preview_label.configure(text="Số chương cần là số nguyên từ 1 trở lên."); return
        self.controller.chapter_count = count
        if self.model_type_var.get() == "third_party_gateway":
            self.controller.set_model("third_party_gateway", url=self.url.get(), model=self.model_name.get(), secret_ref=self.secret_ref.get())
            if not all((self.controller.gateway_url, self.controller.gateway_model)) or not (self.controller.gateway_secret_ref or self.controller.gateway_configured):
                self.preview_label.configure(text="Điền URL, Model và lưu API key/secret_ref an toàn trước khi tiếp tục."); return
        self._channel()

    def _back_to_settings(self):
        self.controller.navigate("settings")
        self._settings()

    def _channel(self):
        self.controller.navigate("channel"); self._clear(); self._heading("Đăng lên MXH", "Soạn, xem trước và kiểm tra từng bước. Không tải lên tự động.")
        body = ctk.CTkScrollableFrame(self.page, fg_color="transparent"); body.pack(fill="both", expand=True)
        left_card = self._card(body); left_card.pack(side="left", fill="both", expand=True, padx=(0, 8), pady=(0, 6))
        right_card = self._card(body); right_card.pack(side="left", fill="both", expand=True, padx=(8, 0), pady=(0, 6))
        form = ctk.CTkFrame(left_card, fg_color="transparent"); form.pack(fill="both", expand=True, padx=LAYOUT.pad_md, pady=LAYOUT.pad_md)
        media = ctk.CTkFrame(right_card, fg_color="transparent"); media.pack(fill="both", expand=True, padx=LAYOUT.pad_md, pady=LAYOUT.pad_md)
        ctk.CTkLabel(form, text="Nội dung & Tài khoản", font=make_font("subheading"), text_color=self.colors["text"]).pack(anchor="w", pady=(0, 6))
        ctk.CTkLabel(form, text="Nền tảng", text_color=self.colors["text"]).pack(anchor="w", pady=(2, 3))
        self.social_platform_var = ctk.StringVar(value=self.controller.social_platform)
        ctk.CTkOptionMenu(form, values=list(PLATFORMS), variable=self.social_platform_var, command=self._social_refresh).pack(fill="x", pady=(0, 6))
        account_ids = [item["id"] for item in self.controller.social_accounts_state["accounts"]]
        self.social_account_var = ctk.StringVar(value=self.controller.social_account_id)
        account_row = ctk.CTkFrame(form, fg_color="transparent"); account_row.pack(fill="x", pady=(0, 6))
        self.social_account_menu = ctk.CTkOptionMenu(account_row, values=account_ids or ["(Chưa có tài khoản)"], variable=self.social_account_var, command=self._social_account_changed)
        self.social_account_menu.pack(side="left", fill="x", expand=True)
        self._button(account_row, "+ Tài khoản", self._social_add_account, "secondary", width=98).pack(side="left", padx=4)
        self._button(account_row, "Cập nhật", self._social_update_account, "ghost", width=80).pack(side="left", padx=2)
        self._button(account_row, "Xóa tài khoản", self._social_delete_account, "danger", width=102).pack(side="left", padx=(2, 0))
        ctk.CTkLabel(form, text="Tiêu đề", text_color=self.colors["text"]).pack(anchor="w")
        self.social_title_entry = ctk.CTkEntry(form, placeholder_text="Tiêu đề bài đăng"); self.social_title_entry.pack(fill="x", pady=(2, 6))
        self.social_title_entry.insert(0, self.controller.social_title or suggested_title(self.controller.generated_script_text, self.controller.creative_brief, self.controller.social_content))
        schedule_row = ctk.CTkFrame(form, fg_color="transparent"); schedule_row.pack(fill="x", pady=(0, 6))
        ctk.CTkLabel(schedule_row, text="Lịch đăng (ISO, giờ địa phương)").pack(side="left", padx=(0, 8))
        self.social_schedule_entry = ctk.CTkEntry(schedule_row, placeholder_text="YYYY-MM-DDTHH:MM")
        self.social_schedule_entry.insert(0, self.controller.social_schedule)
        self.social_schedule_entry.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(form, text="Nội dung", text_color=self.colors["text"]).pack(anchor="w")
        self.social_content_entry = ctk.CTkTextbox(form, height=130, wrap="word"); self.social_content_entry.pack(fill="both", expand=True, pady=(2, 6))
        if self.controller.social_content: self.social_content_entry.insert("1.0", self.controller.social_content)

        if IMAGE_AGENT_UI_ENABLED:
            ctk.CTkLabel(media, text="Nguồn hình ảnh", font=make_font("subheading"), text_color=self.colors["text"]).pack(anchor="w", pady=(0, 4))
            self.image_mode_var = ctk.StringVar(value=self.controller.image_mode)
            ctk.CTkSegmentedButton(media, values=list(IMAGE_MODES), variable=self.image_mode_var, command=self._image_mode_changed).pack(fill="x", pady=(2, 6))
            image_row = ctk.CTkFrame(media, fg_color="transparent"); image_row.pack(fill="x", pady=(0, 6))
            self.static_image_label = ctk.CTkLabel(image_row, text=self.controller.static_image_path or "Ảnh nền mặc định sẽ được tạo nếu chưa chọn file.", text_color=self.colors["muted"], wraplength=320, justify="left")
            self.static_image_label.pack(side="left", fill="x", expand=True, anchor="w")
            self._button(image_row, "Chọn ảnh tĩnh…", self._choose_static_image, "secondary").pack(side="right", padx=(6, 0))
        if IMAGE_AGENT_UI_ENABLED:
            ctk.CTkLabel(media, text="Phần xem video để kiểm tra · clip cuối cùng", font=make_font("subheading"), text_color=self.colors["text"]).pack(anchor="w", pady=(6, 2))
            self.clip_info_label = ctk.CTkLabel(media, text=self._clip_display_text(), text_color=self.colors["muted"], anchor="w", justify="left", wraplength=420)
            self.clip_info_label.pack(fill="x", pady=(2, 4))
            clip_actions = ctk.CTkFrame(media, fg_color="transparent"); clip_actions.pack(fill="x", pady=(0, 6))
            self._button(clip_actions, command=self._build_clip, variant="secondary", text="Dựng / Làm mới clip").pack(side="left", padx=(0, 6))
            self._button(clip_actions, command=self._open_clip, variant="ghost", text="Xem / Mở clip").pack(side="left")
        else:
            ctk.CTkLabel(media, text="Chức năng hình ảnh và dựng clip đang tạm ẩn.", font=make_font("small"), text_color=self.colors["muted"]).pack(anchor="w", pady=(6, 2))
        linked = "Kịch bản: có" if self.controller.generated_script_text else "Kịch bản: chưa có"
        linked += " · Voice: có" if self.controller.voice_output_path else " · Voice: chưa có"
        ctk.CTkLabel(media, text=linked, font=make_font("small"), text_color=self.colors["muted"]).pack(anchor="w", pady=(0, 4))
        self.social_preview = ctk.CTkTextbox(media, height=120, wrap="word"); self.social_preview.pack(fill="both", expand=True, pady=(2, 6))
        self.social_status_label = ctk.CTkLabel(media, text=self.controller.social_status, text_color=self.colors["muted"], wraplength=420, justify="left"); self.social_status_label.pack(anchor="w")
        self.social_confirm_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(media, text="Tôi xác nhận thao tác Đăng là do tôi chủ động bấm", variable=self.social_confirm_var).pack(anchor="w", pady=(6, 4))
        actions = ctk.CTkFrame(self.page, fg_color="transparent"); actions.pack(fill="x", pady=(4, 0))
        self._button(actions, "Xem trước / Chuẩn bị", self._social_prepare, "ghost").pack(side="left", padx=(0, 6))
        self._button(actions, "Lưu nháp cục bộ", self._social_draft, "secondary").pack(side="left", padx=(0, 6))
        self._button(actions, "Kiểm tra trước khi đăng", self._social_check, "secondary").pack(side="left")
        self._button(actions, command=self._social_publish, variant="primary", text="Đăng").pack(side="right", padx=(6, 0))
        self._button(actions, "Đánh dấu đã xuất bản", self._social_mark_published, "ghost").pack(side="right")
        self._social_render_preview()
        self._footer(self._back_to_settings, self._settings); self._bubble()

    def _clip_display_text(self):
        path = self.controller.generated_clip_path
        name = Path(path).name if path else "Chưa có clip"
        size_label = ""
        if path:
            try:
                size = Path(path).stat().st_size
                size_label = f" · {size:,} byte" if size > 0 else " · tệp rỗng (0 byte)"
            except OSError:
                size_label = " · không truy cập được"
        return f"Trạng thái: {self.controller.clip_status} · Tệp: {name}{size_label}" + (f"\n{path}" if path else "")

    def _image_mode_changed(self, mode):
        self.controller.set_image_mode(mode)
        if hasattr(self, "static_image_label"):
            self.static_image_label.configure(text=self.controller.static_image_path or "Ảnh nền mặc định sẽ được tạo nếu chưa chọn file.")
        return mode

    def _choose_static_image(self):
        from tkinter import filedialog
        selected = filedialog.askopenfilename(parent=self.root, title="Chọn ảnh tĩnh", filetypes=[("Tệp ảnh", "*.png *.jpg *.jpeg *.bmp *.webp"), ("Tất cả", "*.*")])
        if not selected:
            return False
        try:
            path = self.controller.choose_static_image(selected)
            self.image_mode_var.set("Ảnh tĩnh")
            self.static_image_label.configure(text=path)
            return path
        except Exception as exc:
            self.static_image_label.configure(text=str(exc), text_color="#d34b52")
            return False

    def _build_clip(self):
        self.controller.image_mode = self.image_mode_var.get() if hasattr(self, "image_mode_var") else self.controller.image_mode
        self.controller.set_image_mode(self.controller.image_mode)
        try:
            path = self.controller.build_clip()
            if hasattr(self, "clip_info_label"):
                self.clip_info_label.configure(text=self._clip_display_text(), text_color="#36a269")
            if hasattr(self, "social_status_label"):
                self.social_status_label.configure(text="Clip đã dựng; hãy chạy lại kiểm tra trước khi Đăng.", text_color=self.colors["muted"])
            return path
        except Exception as exc:
            self.controller.clip_status = "Thất bại"
            if hasattr(self, "clip_info_label"):
                self.clip_info_label.configure(text=self._clip_display_text() + "\n" + str(exc), text_color="#d34b52")
            return False

    def _open_clip(self):
        try:
            path = Path(self.controller.generated_clip_path).expanduser().resolve()
            if not path.is_file() or path.stat().st_size <= 0:
                raise ValueError("Clip chưa được dựng hoặc tệp clip rỗng.")
            import os, webbrowser
            if hasattr(os, "startfile"):
                os.startfile(str(path))
            else:
                webbrowser.open(path.as_uri())
            return True
        except Exception as exc:
            if hasattr(self, "clip_info_label"):
                self.clip_info_label.configure(text=self._clip_display_text() + "\n" + str(exc), text_color="#d34b52")
            return False

    def _social_capture(self):
        title = self.social_title_entry.get().strip()
        content = self.social_content_entry.get("1.0", "end").strip()
        scheduled_at = self.social_schedule_entry.get().strip()
        return self.controller.set_social_post(self.social_platform_var.get(), title, content,
            scheduled_at=scheduled_at, account_id=self.social_account_var.get())

    def _social_account_changed(self, value):
        self.controller.manage_social_account("select", account_id=value)
        self._social_capture()

    def _social_account_modal(self, *, account=None):
        """Show one themed modal for creating or updating a social account."""
        from urllib.parse import urlsplit
        editing = account is not None
        modal = ctk.CTkToplevel(self.root)
        modal.title("Cập nhật tài khoản MXH" if editing else "Thêm tài khoản MXH")
        modal.resizable(False, False)
        modal.transient(self.root)
        p = PALETTES[self.theme_mode]
        modal.configure(fg_color=p.bg_surface)
        body = ctk.CTkFrame(modal, fg_color=p.bg_surface, corner_radius=LAYOUT.radius_md)
        body.pack(fill="both", expand=True, padx=LAYOUT.pad_md, pady=LAYOUT.pad_md)

        ctk.CTkLabel(body, text="Nền tảng", text_color=p.text_primary).pack(anchor="w", pady=(0, 4))
        platform_var = ctk.StringVar(value=account.get("platform") if editing else self.social_platform_var.get())
        platform_menu = ctk.CTkOptionMenu(body, values=list(PLATFORMS), variable=platform_var)
        platform_menu.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(body, text="Tên tài khoản", text_color=p.text_primary).pack(anchor="w", pady=(0, 4))
        name_entry = ctk.CTkEntry(body, placeholder_text="Ví dụ: Kênh YouTube chính")
        name_entry.pack(fill="x", pady=(0, 2))
        if editing:
            name_entry.insert(0, account.get("name", ""))
        name_error = ctk.CTkLabel(body, text="", text_color=p.error, wraplength=420, justify="left")
        name_error.pack(anchor="w", fill="x", pady=(0, 8))
        ctk.CTkLabel(body, text="URL endpoint (tuỳ chọn)", text_color=p.text_primary).pack(anchor="w", pady=(0, 4))
        endpoint_entry = ctk.CTkEntry(body, placeholder_text="https://api.example.com:443/v1 (để trống nếu chưa dùng)")
        endpoint_entry.pack(fill="x", pady=(0, 2))
        if editing:
            endpoint_entry.insert(0, account.get("api_endpoint", ""))
        endpoint_error = ctk.CTkLabel(body, text="", text_color=p.error, wraplength=420, justify="left")
        endpoint_error.pack(anchor="w", fill="x", pady=(0, 8))
        ctk.CTkLabel(body, text="Secret ref (tuỳ chọn)", text_color=p.text_primary).pack(anchor="w", pady=(0, 4))
        secret_entry = ctk.CTkEntry(body, placeholder_text="env:TEN_BIEN hoặc secretstore:ten-khoa", show="•")
        secret_entry.pack(fill="x", pady=(0, 2))
        secret_error = ctk.CTkLabel(body, text="Chỉ nhập tham chiếu; không dán API key thô.", text_color=p.text_muted,
                                    font=make_font("small"))
        secret_error.pack(anchor="w", fill="x", pady=(0, 8))
        result = {"saved": False}

        def save():
            name = name_entry.get().strip()
            endpoint = endpoint_entry.get().strip()
            secret_ref = secret_entry.get().strip()
            name_error.configure(text="")
            endpoint_error.configure(text="")
            secret_error.configure(text="Chỉ nhập tham chiếu; không dán API key thô.", text_color=p.text_muted)
            if not name:
                name_error.configure(text="Hãy nhập tên tài khoản.")
                name_entry.focus_set()
                return
            if endpoint:
                try:
                    parsed = urlsplit(endpoint)
                    _ = parsed.port  # Access validates malformed/out-of-range ports.
                    valid = parsed.scheme.lower() in {"http", "https"} and bool(parsed.hostname) and not parsed.username and not parsed.password and not parsed.fragment
                except ValueError:
                    valid = False
                if not valid:
                    endpoint_error.configure(text="URL cần bắt đầu bằng http:// hoặc https:// và có host/port hợp lệ.")
                    endpoint_entry.focus_set()
                    return
            if secret_ref and not (secret_ref.startswith("env:") and len(secret_ref) > 4 or
                                   secret_ref.startswith("secretstore:") and len(secret_ref) > len("secretstore:")):
                secret_error.configure(text="Secret ref chỉ chấp nhận env:... hoặc secretstore:...; không nhập key thô.",
                                       text_color=p.error)
                secret_entry.focus_set()
                return
            try:
                self.controller.manage_social_account(
                    "save", name=name, platform=platform_var.get(),
                    account_id=account.get("id") if editing else None,
                    api_endpoint=endpoint, secret_ref=secret_ref)
            except (ValueError, OSError) as exc:
                error_label.configure(text=str(exc))
                return
            result["saved"] = True
            modal.destroy()

        buttons = ctk.CTkFrame(body, fg_color="transparent")
        buttons.pack(fill="x", pady=(2, 0))
        cancel_button = ctk.CTkButton(buttons, text="Hủy", command=modal.destroy)
        style_button(cancel_button, "secondary", mode=self.theme_mode)
        cancel_button.pack(side="right", padx=(LAYOUT.pad_xs, 0))
        save_button = ctk.CTkButton(buttons, text="Lưu", command=save)
        style_button(save_button, "primary", mode=self.theme_mode)
        save_button.pack(side="right")
        modal.update_idletasks()
        width, height = max(480, modal.winfo_reqwidth()), modal.winfo_reqheight()
        parent_x, parent_y = self.root.winfo_rootx(), self.root.winfo_rooty()
        parent_w, parent_h = self.root.winfo_width(), self.root.winfo_height()
        modal.geometry(f"{width}x{height}+{parent_x + max(0, (parent_w - width) // 2)}+{parent_y + max(0, (parent_h - height) // 2)}")
        modal.grab_set()
        name_entry.focus_set()
        self.root.wait_window(modal)
        if result["saved"]:
            state = self.controller.social_accounts_state
            values = [item["id"] for item in state["accounts"]] or ["(Chưa có tài khoản)"]
            self.social_account_menu.configure(values=values)
            self.social_account_var.set(self.controller.social_account_id or values[0])
        return result["saved"]

    def _social_add_account(self):
        return self._social_account_modal()

    def _social_update_account(self):
        account_id = self.social_account_var.get()
        account = next((item for item in self.controller.social_accounts_state["accounts"] if item["id"] == account_id), None)
        if not account: return False
        return self._social_account_modal(account=account)

    def _social_delete_account(self):
        account_id = self.social_account_var.get()
        if not account_id or account_id == "(Chưa có tài khoản)": return False
        from tkinter import messagebox
        if not messagebox.askyesno("Xóa tài khoản", f"Bạn có chắc muốn xóa tài khoản {account_id}?", parent=self.root):
            return False
        self.controller.manage_social_account("delete", account_id=account_id)
        values = [item["id"] for item in self.controller.social_accounts_state["accounts"]] or ["(Chưa có tài khoản)"]
        self.social_account_menu.configure(values=values)
        self.social_account_var.set(self.controller.social_account_id or values[0])
        return True

    def _social_render_preview(self):
        post = self._social_capture()
        self.social_preview.delete("1.0", "end")
        self.social_preview.insert("1.0", post_preview(post))
        self.social_status_label.configure(text=self.controller.social_status)

    def _social_refresh(self, _value=None):
        self._social_render_preview()

    def _social_prepare(self):
        self._social_capture()
        post = self.controller.social_action("prepare")
        self.social_preview.delete("1.0", "end"); self.social_preview.insert("1.0", post_preview(post))
        self.social_status_label.configure(text=post["status"])
        return post

    def _social_draft(self):
        self._social_capture()
        post = self.controller.social_action("draft")
        self.social_preview.delete("1.0", "end"); self.social_preview.insert("1.0", post_preview(post))
        self.social_status_label.configure(text=post["status"])
        return post

    def _social_check(self):
        self._social_capture()
        result = self.controller.check_social_post()
        message = "Kiểm tra đạt · có thể bấm Đăng" if result["ok"] else "Kiểm tra chưa đạt: " + " ".join(result["issues"])
        self.social_status_label.configure(text=message, text_color="#36a269" if result["ok"] else "#d34b52")
        return result

    def _social_publish(self):
        from tkinter import messagebox
        if hasattr(self, "social_confirm_var") and not self.social_confirm_var.get():
            self.social_status_label.configure(text="Xác nhận thao tác đăng trước khi tiếp tục.", text_color=PALETTES[self.theme_mode].warning)
            return False
        if not messagebox.askyesno("Xác nhận đăng", "Tiếp tục với thao tác đăng đã được kiểm tra?", parent=self.root): return False
        self._social_capture()
        post = self.controller.social_action("publish")
        check = post.get("check", {})
        message = post["status"] if check.get("ok") else "Kiểm tra chưa đạt: " + " ".join(check.get("issues", []))
        self.social_preview.delete("1.0", "end"); self.social_preview.insert("1.0", post_preview(post))
        self.social_status_label.configure(text=message, text_color="#36a269" if check.get("ok") else "#d34b52")
        return post

    def _social_mark_published(self):
        # Backward-compatible local-only explicit manual confirmation hook.
        return self._social_publish()

    def _bubble(self):
        self.assistant_bubble = ctk.CTkButton(self.page, text="✦ Agent hỗ trợ", width=150, height=38, corner_radius=20, command=self._toggle_chat)
        self.assistant_bubble.place(relx=1, rely=1, anchor="se", x=-8, y=-66)
        if self.controller.assistant_open: self._chat_panel()

    def _toggle_chat(self):
        if self.assistant_panel is not None and self.assistant_panel.winfo_exists():
            self.assistant_panel.destroy(); self.assistant_panel = None; self.controller.toggle_assistant(False)
        else: self.controller.toggle_assistant(True); self._chat_panel()

    def _chat_panel(self):
        if self.assistant_panel is not None and self.assistant_panel.winfo_exists(): return
        self.assistant_panel = ctk.CTkFrame(self.page, width=340, height=320, fg_color=self.colors["card"], corner_radius=14, border_width=1, border_color=self.colors["border"])
        self.assistant_panel.place(relx=1, rely=1, anchor="se", x=-8, y=-112)
        head = ctk.CTkFrame(self.assistant_panel, fg_color="transparent"); head.pack(fill="x", padx=9, pady=7)
        ctk.CTkLabel(head, text="Agent hỗ trợ", font=ctk.CTkFont(size=15, weight="bold"), text_color=self.colors["text"]).pack(side="left")
        ctk.CTkButton(head, text="Thu gọn", width=70, height=26, command=self._toggle_chat).pack(side="right")
        self.chat_log = ctk.CTkTextbox(self.assistant_panel, height=205, wrap="word"); self.chat_log.pack(fill="both", expand=True, padx=9, pady=4)
        self.chat_log.insert("end", "Agent: Xin chào! Mình có thể hỗ trợ bạn thiết lập Audio.\n")
        row = ctk.CTkFrame(self.assistant_panel, fg_color="transparent"); row.pack(fill="x", padx=9, pady=8)
        self.chat_entry = ctk.CTkEntry(row, placeholder_text="Nhập tin nhắn…"); self.chat_entry.pack(side="left", fill="x", expand=True); self.chat_entry.bind("<Return>", lambda _event: self._send_chat())
        ctk.CTkButton(row, text="Gửi", width=55, command=self._send_chat).pack(side="left", padx=5)

    def _send_chat(self):
        response = self.controller.send_support_message(self.chat_entry.get())
        if response["user"]:
            self.chat_log.insert("end", f"Bạn: {response['user']}\nAgent: {response['assistant']}\n"); self.chat_log.see("end"); self.chat_entry.delete(0, "end")

    def run(self): self.root.mainloop(); return 0


def create_app(*, headless=False): return HeadlessDesktopShell() if headless or ctk is None else VideDesktopApp()
