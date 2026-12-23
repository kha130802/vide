"""Three-screen No-Code Audio desktop application."""
from __future__ import annotations

import logging
import re
import sys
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
    validate_json_text, get_writable_data_dir,
)
from src.backend.api_config_service import load_provider_ui_meta, official_llms, normalize_official_model_ids, save_api_provider, save_api_selection
from src.backend.account_service import account_key, load_accounts, save_accounts
from src.backend.audio_generation_service import generate_audio_preview, generate_genre_profile
from src.backend.creative_support_service import CREATIVE_AGENT_METADATA, analyze_consistency_review, build_creative_guidance
from src.agents.writer.genres.profiles import merge_genre_profiles, resolve_genre_profile
from src.backend.social_post_service import (PLATFORMS, build_post, post_preview, save_draft, transition_post,
    load_social_accounts, save_social_account, select_social_account, delete_social_account,
    suggested_title, default_schedule, validate_post)
from src.backend.image_clip_service import IMAGE_MODES, load_image_config, save_image_config, validate_image, make_default_image, generate_image_from_story, build_final_clip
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
        self.social_accounts_path = social_accounts_path
        self.social_posts_path = social_posts_path
        self.image_config_path = image_config_path
        self.audio_preferences_path = audio_preferences_path
        self.draft_path = Path(draft_path) if draft_path is not None else get_writable_data_dir() / "script_drafts" / "latest.json"
        self.audio_preferences = self._load_audio_preferences()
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
        self.last_generation_request: dict[str, Any] | None = None
        self.last_tts_config: dict[str, Any] | None = None
        self.preview_remainder_text = ""
        self.preview_audio_path = ""
        self.preview_tts_mode: str | None = None
        self.preview_voice_signature: dict[str, Any] | None = None
        self.voice_preview_approved = False
        self.generation_status = ""
        self._load_script_draft()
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

    def _load_script_draft(self):
        import json
        try:
            data = json.loads(self.draft_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return False
        if not isinstance(data, dict) or not isinstance(data.get("script_text"), str):
            return False
        self.generated_script_text = data["script_text"]
        request = data.get("generation_request")
        self.last_generation_request = request if isinstance(request, dict) else {"voice": self.voice_gender}
        config = data.get("tts_config")
        self.last_tts_config = config if isinstance(config, dict) else None
        self.generation_status = "Đã khôi phục bản thảo từ ổ đĩa."
        self.script_step_status = "Hoàn tất"
        return True

    def _persist_script_draft(self):
        from src.backend.api_config_service import _atomic_write_json
        self.draft_path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_json(self.draft_path, {
            "script_text": self.generated_script_text,
            "generation_request": self.last_generation_request or {},
            "tts_config": self.last_tts_config or {},
        })
        return self.draft_path

    def _load_audio_preferences(self):
        import json
        path = self.audio_preferences_path or get_audio_preferences_path()
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError, TypeError):
            return {}

    def save_audio_preferences(self, *, voice=None, language=None, mode=None,
                               vieneu_base_url=None, vieneu_voice_map=None, vieneu_default_voice=None, vieneu_preset=None, vieneu_model=None):
        import json
        from src.backend.api_config_service import _atomic_write_json
        if voice is not None: self.voice_gender = str(voice)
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
                "vieneu_model": self.vieneu_model,
                "genres": list(self.available_genres),
                "main_genre": self.main_genre,
                "selected_secondary_genres": [name for name in self.genres if name.casefold() != (self.main_genre or "").casefold()]}
        _atomic_write_json(path, data)
        self.audio_preferences = data
        return data

    def save_aux_api(self, kind, *, url, model, secret_ref, config_path=None):
        """Persist image/social provider metadata without replacing other API providers."""
        from src.backend.api_config_service import save_api_provider
        groups = {"image": "image_video", "social": "assistant_chat"}
        if kind not in groups: raise ValueError("Nhóm API không hợp lệ.")
        group = groups[kind]
        provider_id = "desktop_image_genai" if kind == "image" else "desktop_social_api"
        label = "GenAI hình ảnh" if kind == "image" else "MXH · đăng bài"
        result = save_api_provider({"provider_id": provider_id, "display_name": label,
            "vendor": "custom_" + kind, "source_type": "third_party_gateway", "base_url": str(url).strip(),
            "capability_groups": [group], "auth": {"secret_ref": str(secret_ref).strip(), "auth_scheme": "bearer"},
            "models": [{"model_id": str(model).strip(), "capability_group": group, "roles": ["image_gen" if kind == "image" else "assistant"]}],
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
        if provider is None and self.model_type == "official" and self.official_llm == "Claude":
            suffix = "" if self.account_name == "Default" else "_" + account_key(self.account_name)
            provider = next((dict(item) for item in saved.get("providers", []) if str(item.get("provider_id", "")) == "official_anthropic" + suffix and item.get("auth")), None)
        if provider is None and self.model_type == "official":
            provider = next((dict(item) for item in saved.get("providers", []) if str(item.get("provider_id", "")).startswith("official_") and item.get("auth")), None)
        if provider is None:
            raise RuntimeError("Bước 1: không tìm thấy provider LLM cho account đang chọn. Lưu API trước khi chạy thử.")
        from src.backend.api_config_service import get_llm_protocol
        provider["llm_protocol"] = get_llm_protocol(str(provider.get("provider_id", provider_id)), config_path=config_path) or (
            "anthropic_messages" if str(provider.get("base_url", "")).rstrip("/").lower().endswith("/messages")
            else "openai_chat_completions"
        )
        tts_provider = next((item for item in saved.get("providers", []) if item.get("provider_id") == self.tts_provider_id and "tts" in item.get("capability_groups", [])), None) if self.tts_provider_id else None
        return {"provider": provider, "model": model}, tts_provider

    def generate_audio(self, *, genres=None, character=None, ending=None, chapter_count=None, voice=None, service=None, output_dir=None):
        return self.run_script_step(genres=genres, character=character, ending=ending, chapter_count=chapter_count,
                                    voice=voice, service=service, output_dir=output_dir)

    def run_script_step(self, *, genres=None, character=None, ending=None, chapter_count=None, voice=None, service=None, output_dir=None):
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
        def profile_generator(name):
            return generate_genre_profile(provider_config, name)
        profile_warning_messages = []
        genre_profile = merge_genre_profiles(
            chosen_genres,
            resolver=lambda name: resolve_genre_profile(
                name, generator=profile_generator, on_warning=profile_warning_messages.append,
            ),
        )
        # Chạy thử tạo một chương mới; giữ bản nháp cũ cho tới khi chương mới được lưu thành công.
        previous_script = self.generated_script_text
        previous_request = self.last_generation_request
        previous_config = self.last_tts_config
        self.voice_output_path = ""
        request = {"genres": chosen_genres, "character": character or self.main_character,
                   "ending": ending or self.ending, "chapter_count": 1, "chapter_index": 1,
                   "total_chapters": int(count), "arc_chapter_index": 1,
                   "arc_total_chapters": None, "voice": voice or self.voice_gender,
                   "account": self.account_name, "creative_brief": self.creative_brief, "_step": "script",
                   "genre_profile": genre_profile}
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
        # Outline/context/psychology run before the writer. Review and summary
        # run after the generated draft is available (see below).
        guidance = build_creative_guidance(
            request.get("creative_brief", ""), outline_enabled=self.outline_agent_enabled,
            context_enabled=self.context_agent_enabled, psychology_enabled=self.psychology_agent_enabled,
            consistency_enabled=False, summary_enabled=False, genre=", ".join(chosen_genres),
            character=request["character"], scene=request.get("scene", ""), emotion=request.get("emotion", ""),
            chapter_index=1, chapter_count=count, total_chapters=count,
            arc_chapter_index=1, arc_total_chapters=None,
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
            result = (service or self.generation_service)(
                provider_config, request,
                tts_config={"provider": tts_provider, "model": self.tts_model, "mode": self.tts_mode,
                            "language": self.tts_language, "base_url": self.tts_url,
                            "default_voice": self.vieneu_default_voice,
                            "voice_map": dict(self.vieneu_voice_map),
                            "postprocess_preset": self.vieneu_preset},
                stage_callback=update_stage, output_dir=output_dir)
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
        post_write_guidance = build_creative_guidance(
            request.get("creative_brief", ""), outline_enabled=False,
            context_enabled=False, psychology_enabled=False,
            consistency_enabled=self.consistency_agent_enabled,
            summary_enabled=self.summary_agent_enabled, draft=self.generated_script_text,
            genre=", ".join(chosen_genres), character=request["character"],
            scene=request.get("scene", ""), emotion=request.get("emotion", ""),
            planned_beats=outline["beats"] if outline is not None else None,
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
            "voice_map": dict(self.vieneu_voice_map), "postprocess_preset": self.vieneu_preset,
        }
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
        self.vieneu_preset = ""
        tts_config.update({"mode": self.tts_mode, "language": self.tts_language, "model": self.tts_model,
                           "base_url": self.tts_url or "http://localhost:8000",
                           "default_voice": self.vieneu_default_voice, "voice_map": dict(self.voice_map),
                           "postprocess_preset": ""})
        request = {**self.last_generation_request, "_step": "voice_preview",
                   "script_text": self.generated_script_text,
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
            self.preview_audio_path = str(preview_path)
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
            self.voice_preview_approved = True
            self.tts_step_status = "Hoàn tất"
            return {"ok": True, "audio_path": self.preview_audio_path, "preview_only": False}
        if not Path(self.preview_audio_path).is_file():
            raise RuntimeError("Bước 2: tệp voice preview không còn tồn tại; hãy tạo preview lại.")
        config, _tts_provider = self._generation_config()
        full_script = self.generated_script_text
        preview_path_to_remove = Path(self.preview_audio_path)
        from src.backend.vieneu_tts_provider import split_preview_text
        _preview_text, _remainder_check = split_preview_text(full_script)
        request = {**(self.last_generation_request or {}), "_step": "voice", "script_text": _remainder_check or self.preview_remainder_text,
                   "voice": self.voice_gender or "Nữ"}
        tts_config = dict(self.last_tts_config or {})
        tts_config.update({"mode": self.tts_mode, "language": self.tts_language, "model": self.tts_model,
                           "base_url": self.tts_url or "http://localhost:8000", "default_voice": self.vieneu_default_voice,
                           "voice_map": dict(self.vieneu_voice_map), "append_audio_path": self.preview_audio_path,
                           "postprocess_preset": self.vieneu_preset})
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
            self.preview_audio_path = self.voice_output_path
            try:
                if preview_path_to_remove.resolve() != final_audio_path:
                    preview_path_to_remove.unlink(missing_ok=True)
            except OSError:
                pass
            self.preview_remainder_text = ""
            self.voice_preview_approved = True
            self.tts_step_status = "Hoàn tất"
            self._persist_script_draft()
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
        self._build_shell()
        self._navigate("dashboard")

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
        left = self._card(body); left.pack(side="left", fill="both", expand=True, padx=(0, 8))
        right = self._card(body); right.pack(side="left", fill="both", expand=True, padx=(8, 0))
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
        self._label(left, "Nhân vật chính"); self.character = ctk.StringVar(value=self.controller.main_character)
        ctk.CTkSegmentedButton(left, values=["Nam", "Nữ"], variable=self.character, command=lambda value: setattr(self.controller, "main_character", value)).pack(anchor="w", padx=16)
        self._label(left, "Ending"); self.ending = ctk.StringVar(value=self.controller.ending)
        ctk.CTkSegmentedButton(left, values=["Bad Ending", "Open Ending", "Good Ending"], variable=self.ending, command=lambda value: setattr(self.controller, "ending", value)).pack(fill="x", padx=16)
        self._label(left, "Số chương"); self.chapter = ctk.CTkEntry(left, width=130); self.chapter.insert(0, str(self.controller.chapter_count)); self.chapter.pack(anchor="w", padx=16, pady=(0, 4))
        ctk.CTkLabel(left, text="Mỗi chương cần > 1.500 từ trước khi xuất voice / đăng bài.", font=make_font("small"), text_color=self.colors["muted"]).pack(anchor="w", padx=16, pady=(0, 14))
        self._render_model_picker(right)
        if self.controller.api_section is None:
            self.controller.select_api_section("official")
        self._apply_api_section()
        self._render_aux_api_setup(right)
        self.config_test_status = ctk.CTkLabel(right, text="Chạy thử gồm hai bước độc lập.", anchor="w", text_color=self.colors["muted"], wraplength=390)
        self.config_test_status.pack(fill="x", padx=16, pady=(2, 4))
        self.script_step_label = ctk.CTkLabel(right, text="Bước 1: Viết kịch bản (LLM) · Chưa chạy", anchor="w", text_color=self.colors["muted"], wraplength=390)
        self.script_step_label.pack(fill="x", padx=16, pady=2)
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
        self.run_test_button = ctk.CTkButton(action_row, text="Chạy thử · Bước 1", command=self._run_configuration_test)
        self.run_test_button._vide_variant = "primary"
        self.run_test_button.pack(side="left", padx=(0, 6))
        self.script_draft_button = ctk.CTkButton(action_row, text="Xem bản thảo", command=self._show_script_draft, state="disabled")
        self.script_draft_button._vide_variant = "secondary"
        self.script_draft_button.pack(side="left")
        self.export_voice_button = ctk.CTkButton(right, text="Xuất voice · Bước 2", command=self._export_voice, state="disabled")
        self.export_voice_button._vide_variant = "secondary"
        self.export_voice_button.pack(anchor="w", padx=16, pady=(0, 8))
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
        for speaker in ("narrator", "nam", "hanh"):
            row = ctk.CTkFrame(self.vieneu_panel, fg_color="transparent")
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
        self.vieneu_preset_var = ctk.StringVar(value=self.controller.vieneu_preset or "Không hậu kỳ")
        self._label(right, "Hậu kỳ âm thanh (FFmpeg preset)")
        ctk.CTkOptionMenu(right, values=["Không hậu kỳ", "warm_story", "dark_thriller"], variable=self.vieneu_preset_var,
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
        self.preview_label = ctk.CTkLabel(player, text=self._preview_text(), text_color=self.colors["muted"]); self.preview_label.pack(pady=(2, 10))
        self.tts_progress_bar = ctk.CTkProgressBar(self.page)
        self.tts_progress_bar.pack(fill="x", side="bottom", pady=(0, 4))
        self.tts_progress_bar.set(self.controller.tts_progress)
        self._footer(self._dashboard, self._continue); self._bubble()

    def _render_aux_api_setup(self, parent):
        self._label(parent, "Setup API · MXH (tuỳ chọn)")
        self.aux_api_status = ctk.CTkLabel(parent, text="Cấu hình được lưu riêng theo từng thành phần.", text_color=self.colors["muted"])
        self.aux_api_status.pack(anchor="w", padx=16, pady=(0, 3))
        if IMAGE_AGENT_UI_ENABLED:
            self.image_api_url = ctk.CTkEntry(parent, placeholder_text="URL API hình ảnh GenAI"); self.image_api_url.pack(fill="x", padx=16, pady=2)
            self.image_api_model = ctk.CTkEntry(parent, placeholder_text="Model hình ảnh"); self.image_api_model.pack(fill="x", padx=16, pady=2)
            self.image_api_secret = ctk.CTkEntry(parent, placeholder_text="Secret ref hình ảnh (env:... / secretstore:...)", show="•"); self.image_api_secret.pack(fill="x", padx=16, pady=2)
            ctk.CTkButton(parent, text="Lưu API hình ảnh", command=lambda: self._save_aux_api("image")).pack(anchor="w", padx=16, pady=2)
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
        self._label(parent, "Viết kịch bản (LLM)")
        self.model_type_var = ctk.StringVar(value=self.controller.model_type)
        if self.controller.model_type == "third_party_gateway" and not self.controller.api_section:
            self.controller.model_type = "official"
            self.model_type_var.set("official")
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
        self.secret_ref = ctk.CTkEntry(self.gateway, placeholder_text="API key/secret_ref (để trống nếu chỉ sửa URL/model)", show="•"); self.secret_ref.pack(fill="x", padx=8, pady=4)
        ctk.CTkButton(self.gateway, text="Lưu API bên thứ 3", command=self._save_gateway).pack(anchor="w", padx=8, pady=(2, 4))
        gateway_status_text = "Đã cấu hình; secret được giữ an toàn." if self.controller.gateway_configured else ""
        gateway_status_color = "#36a269" if self.controller.gateway_configured else self.colors["muted"]
        self.gateway_status = ctk.CTkLabel(self.gateway, text=gateway_status_text, text_color=gateway_status_color); self.gateway_status.pack(anchor="w", padx=8, pady=(0, 7))
        self._apply_api_section()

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
        self._label(parent, "Lưu tham chiếu an toàn")
        ref_row = ctk.CTkFrame(parent, fg_color="transparent"); ref_row.pack(fill="x", padx=16)
        self.official_ref_entry = ctk.CTkEntry(ref_row, placeholder_text="Dán API key hoặc nhập secret_ref (env:... / secretstore:...)", show="•")
        self.official_ref_entry.pack(side="left", fill="x", expand=True)
        self.official_status = ctk.CTkLabel(parent, text="Đã cấu hình" if self.controller.official_configured else "Chưa cấu hình · không nhập API key tại đây", text_color="#36a269" if self.controller.official_configured else self.colors["muted"])
        self.official_status.pack(anchor="w", padx=16, pady=3)
        ctk.CTkButton(parent, text="Lưu API chính hãng", command=self._save_official).pack(anchor="w", padx=16, pady=(2, 8))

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

    def _official_account_changed(self, value):
        if value == "+ Account mới...":
            import tkinter.simpledialog as simpledialog
            value = simpledialog.askstring("Account API chính hãng", "Tên account mới:", parent=self.root)
            if not value: return
        self.controller.select_account(value)
        self.official_account_var.set(value)
        self.official_account_menu.configure(values=[*self.controller.account_names, "+ Account mới..."])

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

    def _save_official(self):
        from tkinter import messagebox
        if self.controller.official_configured and not messagebox.askyesno("Ghi đè cấu hình", "Thay thế API chính hãng đã lưu?", parent=self.root): return False
        result = self.controller.save_official_api(self.official_ref_entry.get())
        if result.get("ok"):
            self.official_ref_entry.delete(0, "end")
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

    def _run_configuration_test(self):
        try:
            count = self.chapter.get().strip()
            self.controller.chapter_count = int(count)
        except (ValueError, AttributeError):
            count = self.chapter.get().strip() if hasattr(self, "chapter") else ""
        self.controller.main_character = self.character.get()
        self.controller.ending = self.ending.get()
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
            self.controller.vieneu_preset = "" if self.vieneu_preset_var.get() == "Không hậu kỳ" else self.vieneu_preset_var.get()
        if getattr(self, "model_type_var", None) is not None:
            self.controller.model_type = self.model_type_var.get()
        if self.controller.model_type == "third_party_gateway" and getattr(self, "secret_ref", None) is not None:
            if self.gateway_account_var.get() != self.controller.gateway_account_name:
                self.controller.save_gateway_account(self.gateway_account_var.get())
            self.controller.set_model("third_party_gateway", url=self.url.get(), model=self.model_name.get(), secret_ref=self.secret_ref.get() or self.controller.gateway_secret_ref)
        if hasattr(self, "run_test_button"):
            self.run_test_button.configure(state="disabled", text="Đang tạo…")
        self.controller.script_step_status, self.controller.tts_step_status = "Đang chạy", "Chờ bước 1"
        self._update_step_labels()
        self.config_test_status.configure(text="Đang thực hiện Bước 1: Viết kịch bản (LLM)…", text_color=self.colors["muted"])
        genres = list(self.controller.genres)
        character = self.character.get()
        ending = self.ending.get()
        voice = self.voice.get()

        def _finish_success(result):
            self._update_step_labels()
            if hasattr(self, "tts_progress_bar"):
                self.tts_progress_bar.set(self.controller.tts_progress)
            self.config_test_status.configure(text="Bước 1 hoàn tất: bản thảo đã lưu; hãy tạo voice preview để duyệt giọng.", text_color="#36a269")
            if hasattr(self, "script_draft_button"):
                self.script_draft_button.configure(state="normal")
            if hasattr(self, "export_voice_button"):
                self.export_voice_button.configure(state="normal", text="Tạo preview giọng")
            if hasattr(self, "approve_preview_button"):
                self.approve_preview_button.configure(state="disabled", text="Chốt giọng & render phần còn lại")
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
            self.controller._persist_script_draft()
            if hasattr(self, "run_test_button"):
                self.run_test_button.configure(state="normal", text="Chạy thử · Bước 1")
            return {"ok": True, "mode": "script_only", "script_status": self.controller.script_step_status,
                    "tts_status": self.controller.tts_step_status, "result": result}

        def _finish_error(exc):
            message = str(exc)
            if message.startswith("Bước 1:") and self.controller.script_step_status == "Hoàn tất":
                self.controller.script_step_status = "Thất bại"
            if self.controller.script_step_status == "Đang chạy":
                failed_stage = "tts" if message.startswith("Bước 2:") else "script"
                if failed_stage == "script": self.controller.script_step_status = "Thất bại"
                else:
                    self.controller.script_step_status = "Hoàn tất"
                    self.controller.tts_step_status = "Thất bại"
            self._update_step_labels()
            self.config_test_status.configure(text=message, text_color="#d34b52")
            if hasattr(self, "preview_label"): self.preview_label.configure(text="Voice chưa được tạo.")
            if hasattr(self, "run_test_button"):
                self.run_test_button.configure(state="normal", text="Chạy thử · Bước 1")
            return {"ok": False, "mode": "provider_generation", "script_status": self.controller.script_step_status,
                    "tts_status": self.controller.tts_step_status, "error": message}

        root = getattr(self, "root", None)
        if root is not None and hasattr(root, "after"):
            self.controller.progress_callback = lambda _stage, _status, progress: root.after(
                0, lambda p=progress: self.tts_progress_bar.set(p) if hasattr(self, "tts_progress_bar") else None
            )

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

        try:
            result = self.controller.generate_audio(genres=genres, character=character,
                ending=ending, chapter_count=count, voice=voice)
            return _finish_success(result)
        except Exception as exc:
            return _finish_error(exc)

    def _show_script_draft(self):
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
        draft = ctk.CTkTextbox(panel, wrap="word", fg_color=p.bg_surface_elevated,
                               text_color=p.text_primary, border_color=p.border, border_width=LAYOUT.border_width)
        style_textbox(draft, mode=self.theme_mode)
        draft.pack(fill="both", expand=True, padx=LAYOUT.pad_md, pady=(0, LAYOUT.pad_sm))
        draft.insert("1.0", text)
        draft.configure(state="disabled")
        ctk.CTkLabel(panel, text="Đóng cửa sổ này rồi bấm ‘Xuất voice’ khi bạn đã sẵn sàng.",
                     text_color=p.text_muted, font=make_font("small")).pack(anchor="w", padx=LAYOUT.pad_md, pady=(0, LAYOUT.pad_sm))
        close_button = ctk.CTkButton(panel, text="Đóng", command=modal.destroy)
        style_button(close_button, "secondary", mode=self.theme_mode)
        close_button.pack(anchor="e", padx=LAYOUT.pad_md, pady=(0, LAYOUT.pad_md))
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
        if self.controller.tts_mode == "custom":
            custom_model_widget = getattr(self, "vieneu_default_entry", None)
            self.controller.tts_custom_model = (custom_model_widget.get().strip() if custom_model_widget is not None else self.controller.tts_custom_model) or "tts-1"
            self.controller.tts_model = self.controller.tts_custom_model
            self.controller.tts_custom_url = self.controller.tts_custom_url or self.tts_url_entry.get().strip()
            self.controller.tts_url = self.controller.tts_custom_url
        if hasattr(self, "export_voice_button"):
            self.export_voice_button.configure(state="disabled", text="Đang tạo preview…")
        try:
            result = self.controller.preview_voice()
        except Exception as exc:
            self.config_test_status.configure(text=str(exc), text_color="#d34b52")
            self.preview_label.configure(text=str(exc))
            if hasattr(self, "export_voice_button"):
                self.export_voice_button.configure(state="normal", text="Tạo preview giọng")
            self._update_step_labels()
            return {"ok": False, "error": str(exc)}
        self._update_step_labels()
        self.preview_label.configure(text=f"Preview sẵn sàng · khoảng 27–30 giây · {Path(result['audio_path']).name}")
        self.config_test_status.configure(text="Nghe preview rồi chọn ‘Chốt giọng & render phần còn lại’.", text_color="#36a269")
        if hasattr(self, "approve_preview_button"):
            self.approve_preview_button.configure(state="normal")
        if hasattr(self, "export_voice_button"):
            self.export_voice_button.configure(state="normal", text="Tạo lại preview giọng")
        return {"ok": True, "result": result}

    def _approve_voice_preview(self):
        if not self.controller.preview_audio_path:
            self.config_test_status.configure(text="Hãy tạo preview giọng trước.", text_color="#d34b52")
            return {"ok": False}
        selected_mode = {"VieNeu-TTS (Local API)": "vieneu", "gTTS (qua Internet)": "gtts", "Endpoint riêng /audio/speech": "custom"}.get(self.tts_mode.get(), self.controller.tts_mode)
        if self.controller.preview_tts_mode and selected_mode != self.controller.preview_tts_mode:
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
        self.controller.vieneu_voice_map = {key: pair[0].get() for key, pair in self.vieneu_voice_menus.items()}
        self.approve_preview_button.configure(state="disabled", text="Đang render phần còn lại…")
        try:
            result = self.controller.approve_voice_preview()
            self.config_test_status.configure(text="Bước 2 hoàn tất: toàn bộ voice đã render.", text_color="#36a269")
            self.preview_label.configure(text=f"Voice hoàn chỉnh · {result.get('duration_seconds', '—')} giây · Sẵn sàng phát")
            self.approve_preview_button.configure(text="Đã chốt giọng")
            return {"ok": True, "result": result}
        except Exception as exc:
            self.config_test_status.configure(text=str(exc), text_color="#d34b52")
            self.approve_preview_button.configure(state="normal", text="Thử render phần còn lại")
            self._update_step_labels()
            return {"ok": False, "error": str(exc)}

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
