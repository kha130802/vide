"""Three-screen No-Code Audio desktop application."""
from __future__ import annotations

import re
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
from src.backend.api_config_service import official_llms, normalize_official_model_ids, save_api_provider, save_api_selection
from src.backend.account_service import account_key, load_accounts, save_accounts
from src.backend.audio_generation_service import generate_audio_preview
from src.backend.creative_support_service import build_creative_guidance
from src.backend.social_post_service import (PLATFORMS, build_post, post_preview, save_draft, transition_post,
    load_social_accounts, save_social_account, select_social_account, delete_social_account,
    suggested_title, default_schedule, validate_post)
from src.backend.image_clip_service import IMAGE_MODES, load_image_config, save_image_config, validate_image, make_default_image, generate_image_from_story, build_final_clip
from src.ui.theme import (DEFAULT_THEME_MODE, PALETTES, LAYOUT, TYPOGRAPHY_SCALE, make_font,
    get_font_spec, resolve_font_family, apply_appearance_mode, style_card, style_button,
    style_entry, style_textbox, mask_secret_preview)

TAB_TITLES = ("Chọn dạng", "Thiết lập & Nghe thử", "Channel")
BASIC_GENRES = ("Phiêu lưu", "Kinh dị", "Tình cảm", "Hài hước", "Khoa học viễn tưởng", "Trinh thám")
QUICK_REQUESTS = (
    {"label": "Kiểm tra tiến độ", "message": "Giúp tôi xem tiến độ dự án"},
    {"label": "Mở rộng chương ngắn", "message": "Hãy giúp tôi mở rộng chương 1"},
    {"label": "Đổi giọng đọc", "message": "Tôi muốn đổi giọng đọc"},
    {"label": "Kiểm tra cấu hình AI", "message": "Hãy giúp tôi kiểm tra cấu hình AI"},
)
SECRET_REF_RE = re.compile(r"(?:env:[A-Z][A-Z0-9_]*|secretstore:[A-Za-z0-9._-]+)\Z")


def get_writable_config_path():
    return get_writable_data_dir() / "api_config.json"


def get_audio_preferences_path():
    return get_writable_data_dir() / "audio_preferences.json"


class DesktopAppController:
    """Framework-neutral state/controller; safe for headless interaction tests."""
    def __init__(self, *, account_config_path=None, api_config_path=None, social_accounts_path=None, social_posts_path=None, image_config_path=None, audio_preferences_path=None) -> None:
        self.screen = "dashboard"
        self.genres: list[str] = []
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
        self.gateway_secret_ref = ""
        self.gateway_configured = False
        self.voice_gender = "Nữ"
        self.tts_voice_id = ""
        self.tts_provider_id = ""
        self.tts_url = ""
        self.tts_model = "tts-1"
        self.tts_secret_ref = ""
        self.tts_configured = False
        self.tts_mode = "default"
        self.tts_language = "vi"
        self.script_step_status = "Chưa chạy"
        self.tts_step_status = "Chưa chạy"
        self.tts_progress = 0.0
        self.context_agent_enabled = True
        self.psychology_agent_enabled = True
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
        self.audio_preferences = self._load_audio_preferences()
        self.image_config = load_image_config(image_config_path)
        self.voice_gender = str(self.audio_preferences.get("voice", "Nữ"))
        self.tts_language = str(self.audio_preferences.get("language", "vi"))
        self.tts_mode = str(self.audio_preferences.get("mode", "default"))
        self.tts_voice_id = str(self.audio_preferences.get("voice_id", ""))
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
        self.voice_output_path = ""
        self.last_tts_config: dict[str, Any] | None = None
        self.last_tts_output_dir = None
        self.generated_script_text = ""
        self.last_generation_request: dict[str, Any] | None = None
        self.generation_status = ""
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
            configured = json.loads((self.api_config_path or get_writable_config_path()).read_text(encoding="utf-8"))
            for provider in configured.get("providers", []):
                pid = str(provider.get("provider_id", ""))
                if pid.startswith("gateway_") and (pid == "gateway_" + account_key(self.account_name) or pid == "third_party_gateway"):
                    self.gateway_configured = True
                    self.gateway_provider_id = pid
                    self.gateway_account_name = self.account_name if pid != "third_party_gateway" else "Default"
                    self.gateway_secret_ref = provider.get("auth", {}).get("secret_ref", "")
                    self.gateway_url = provider.get("base_url", "")
                    models = provider.get("models", [])
                    self.gateway_model = str(provider.get("selected_model_id") or (models[0].get("model_id", "") if models else ""))
                elif pid.startswith("official_"):
                    vendor = provider.get("vendor")
                    llm_name = next((name for name, meta in official_llms().items() if meta["vendor"] == vendor), None)
                    account_suffix = "" if self.account_name == "Default" else "_" + account_key(self.account_name)
                    if llm_name and pid == f"official_{vendor}{account_suffix}":
                        self.official_configured = True
                        self.official_secret_ref = provider.get("auth", {}).get("secret_ref", "")
                        self.official_llm = llm_name
                        self.official_model = self.official_catalog[llm_name]["models"][0]
                        models = provider.get("models", [])
                        model_ids = normalize_official_model_ids(vendor, models)
                        if model_ids:
                            known = self.official_catalog[llm_name]["models"]
                            known.extend(model for model in model_ids if model not in known)
                            self.official_model = str(provider.get("selected_model_id") or model_ids[0])
                            if self.official_model not in known: self.official_model = model_ids[0]
                if pid == "desktop_tts_custom" and "tts" in provider.get("capability_groups", []):
                    self.tts_configured = True
                    self.tts_provider_id = pid
                    self.tts_url = provider.get("base_url", "")
                    models = provider.get("models", [])
                    self.tts_model = models[0].get("model_id", "tts-1") if models else "tts-1"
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

    def _load_audio_preferences(self):
        import json
        path = self.audio_preferences_path or get_audio_preferences_path()
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError, TypeError):
            return {}

    def save_audio_preferences(self, *, voice=None, language=None, mode=None, voice_id=None):
        import json
        from src.backend.api_config_service import _atomic_write_json
        if voice is not None: self.voice_gender = str(voice)
        if language is not None: self.tts_language = str(language)
        if mode is not None: self.tts_mode = str(mode)
        if voice_id is not None: self.tts_voice_id = str(voice_id)
        path = Path(self.audio_preferences_path or get_audio_preferences_path())
        data = {"voice": self.voice_gender, "language": self.tts_language, "mode": self.tts_mode,
                "voice_id": self.tts_voice_id}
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
            "models": [{"model_id": str(model).strip(), "capability_group": group, "roles": ["image_generation" if kind == "image" else "publish"]}],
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
            configured = json.loads((self.api_config_path or get_writable_config_path()).read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return
        for provider in configured.get("providers", []):
            pid = str(provider.get("provider_id", ""))
            if pid == self.gateway_provider_id or (self.account_name == "Default" and pid == "third_party_gateway"):
                self.gateway_configured = True
                self.gateway_provider_id = pid
                self.gateway_secret_ref = provider.get("auth", {}).get("secret_ref", "")
                self.gateway_url = provider.get("base_url", "")
                models = provider.get("models", [])
                self.gateway_model = str(provider.get("selected_model_id") or (models[0].get("model_id", "") if models else ""))
            elif pid.startswith("official_"):
                vendor = provider.get("vendor")
                llm_name = next((name for name, meta in official_llms().items() if meta["vendor"] == vendor), None)
                suffix = "" if self.account_name == "Default" else "_" + account_key(self.account_name)
                if llm_name and pid == f"official_{vendor}{suffix}":
                    self.official_configured = True
                    self.official_secret_ref = provider.get("auth", {}).get("secret_ref", "")
                    self.official_llm = llm_name
                    self.official_model = self.official_catalog[llm_name]["models"][0]
                    models = provider.get("models", [])
                    model_ids = normalize_official_model_ids(vendor, models)
                    if model_ids:
                        known = self.official_catalog[llm_name]["models"]
                        known.extend(model for model in model_ids if model not in known)
                        self.official_model = str(provider.get("selected_model_id") or model_ids[0])
                        if self.official_model not in known: self.official_model = model_ids[0]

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
        provider = next((item for item in saved.get("providers", []) if item.get("provider_id") == provider_id), None)
        if provider is None:
            raise RuntimeError("Bước 1: không tìm thấy provider LLM cho account đang chọn. Lưu API trước khi chạy thử.")
        tts_provider = next((item for item in saved.get("providers", []) if item.get("provider_id") == self.tts_provider_id and "tts" in item.get("capability_groups", [])), None) if self.tts_provider_id else None
        if tts_provider is None:
            tts_provider = next((item for item in saved.get("providers", []) if item.get("vendor") == "openai" or item.get("source_type") == "third_party_gateway"), None)
        return {"provider": provider, "model": model}, tts_provider

    def generate_audio(self, *, genres=None, character=None, ending=None, chapter_count=None, voice=None, service=None, output_dir=None):
        return self.run_script_step(genres=genres, character=character, ending=ending, chapter_count=chapter_count,
                                    voice=voice, service=service, output_dir=output_dir)

    def run_script_step(self, *, genres=None, character=None, ending=None, chapter_count=None, voice=None, service=None, output_dir=None):
        chosen_genres = list(genres if genres is not None else self.genres)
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
        # Chạy thử luôn tạo đúng một chương mẫu, bất kể số chương toàn dự án.
        self.generated_script_text = ""
        self.last_generation_request = None
        self.voice_output_path = ""
        request = {"genres": chosen_genres, "character": character or self.main_character,
                   "ending": ending or self.ending, "chapter_count": 1, "voice": voice or self.voice_gender,
                   "account": self.account_name, "creative_brief": self.creative_brief, "_step": "script"}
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
        guidance = build_creative_guidance(
            request.get("creative_brief", ""), context_enabled=self.context_agent_enabled,
            psychology_enabled=self.psychology_agent_enabled, genre=", ".join(chosen_genres),
            character=request["character"], scene=request.get("scene", ""), emotion=request.get("emotion", ""))
        self.last_creative_guidance = guidance
        request["creative_guidance"] = guidance["guidance"]
        result = (service or self.generation_service)(
            provider_config, request,
            tts_config={"provider": tts_provider, "model": self.tts_model, "mode": self.tts_mode, "language": self.tts_language},
            stage_callback=update_stage, output_dir=output_dir)
        if not result.get("ok", True):
            self.script_step_status = "Thất bại"
            raise RuntimeError("Bước 1: LLM không hoàn tất việc tạo kịch bản.")
        self.generated_script_text = str(result.get("script_text") or result.get("text") or "").strip()
        self.last_generation_request = {**request, "creative_guidance": request.get("creative_guidance", "")}
        self.last_tts_config = {"provider": tts_provider, "model": self.tts_model, "mode": self.tts_mode, "language": self.tts_language}
        self.last_tts_output_dir = output_dir
        self.voice_output_path = ""
        self.generation_status = "Đã tạo kịch bản; chờ xuất voice." if self.generated_script_text else "Chưa tạo được kịch bản."
        if not self.generated_script_text:
            self.script_step_status = "Thất bại"
            raise RuntimeError("Bước 1: LLM không trả về nội dung kịch bản.")
        return {**result, "ok": True, "script_text": self.generated_script_text, "script_only": True}

    def export_voice(self, *, service=None, output_dir=None):
        from pathlib import Path
        if not self.generated_script_text or not self.last_generation_request:
            self.tts_step_status = "Thất bại"
            raise RuntimeError("Bước 2: chưa có kịch bản; chạy Bước 1 trước.")
        provider_config, tts_provider = self._generation_config()
        tts_config = dict(self.last_tts_config or {"provider": tts_provider, "model": self.tts_model, "mode": self.tts_mode, "language": self.tts_language})
        tts_config.update({"mode": self.tts_mode, "language": self.tts_language, "model": self.tts_model})
        request = {**self.last_generation_request, "_step": "voice", "script_text": self.generated_script_text,
                   "voice": self.voice_gender or self.last_generation_request.get("voice", "Nữ")}
        self.tts_step_status = "Đang chạy"
        self.tts_progress = 0.0
        def update_stage(stage, status):
            if stage == "tts":
                self.tts_step_status = {"running": "Đang chạy", "complete": "Hoàn tất", "failed": "Thất bại"}.get(status, status)
                self.tts_progress = 1.0 if status == "complete" else 0.5 if status == "running" else 0.0
                callback = getattr(self, "progress_callback", None)
                if callback: callback(stage, status, self.tts_progress)
        try:
            result = (service or self.generation_service)(
                provider_config, request,
                tts_config=tts_config,
                stage_callback=update_stage, output_dir=output_dir if output_dir is not None else self.last_tts_output_dir)
        except Exception:
            self.tts_step_status = "Thất bại"
            self.tts_progress = 0.0
            callback = getattr(self, "progress_callback", None)
            if callback: callback("tts", "failed", 0.0)
            raise
        audio_value = str(result.get("audio_path") or "").strip()
        if not result.get("ok", True):
            self.tts_step_status = "Thất bại"
            self.tts_progress = 0.0
            raise RuntimeError("Bước 2: TTS không hoàn tất; kiểm tra cấu hình, tệp và trạng thái voice.")
        if not audio_value:
            self.tts_step_status = "Thất bại"
            self.tts_progress = 0.0
            raise RuntimeError("Bước 2: nguồn TTS không trả về đường dẫn tệp voice.")
        try:
            audio_path = Path(audio_value).expanduser().resolve()
            if not audio_path.is_file() or audio_path.stat().st_size <= 0:
                self.tts_step_status = "Thất bại"
                self.tts_progress = 0.0
                raise RuntimeError("Bước 2: voice không được tạo hoàn chỉnh (tệp bị thiếu hoặc 0 byte).")
        except RuntimeError:
            raise
        except (OSError, TypeError, ValueError):
            self.tts_step_status = "Thất bại"
            self.tts_progress = 0.0
            raise RuntimeError("Bước 2: không thể truy cập tệp voice vừa tạo; kiểm tra thư mục dữ liệu hoặc tạo lại.") from None
        self.voice_output_path = str(audio_path)
        self.tts_step_status = "Hoàn tất"
        self.tts_progress = 1.0
        callback = getattr(self, "progress_callback", None)
        if callback: callback("tts", "complete", 1.0)
        return {**result, "audio_path": self.voice_output_path, "ok": True}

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
                "genre_count": len(genres if genres is not None else self.genres),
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

    def select_genre(self, genre, selected=True):
        name = genre.strip()
        if selected and name and name not in self.genres: self.genres.append(name)
        elif not selected and name in self.genres: self.genres.remove(name)
        return list(self.genres)

    def add_genre(self, genre):
        if not genre.strip(): raise ValueError("Thể loại cần có ít nhất một ký tự")
        return self.select_genre(genre.strip())

    def select_api_section(self, section):
        if section not in {None, "official", "gateway"}: raise ValueError("Mục API không hợp lệ")
        # Idempotent selection guarantees that clicking the already-selected
        # default API still opens its panel instead of toggling it closed.
        self.api_section = section
        if section is not None:
            self.model_type = "official" if section == "official" else "third_party_gateway"
        return self.api_section

    def set_model(self, model_type, *, url="", model="", secret_ref=""):
        if model_type not in {"official", "third_party_gateway"}: raise ValueError("Loại API không hợp lệ")
        self.model_type = model_type
        self.gateway_url = url.strip()
        self.gateway_model = model.strip()
        # Keep the entered value only in process memory until backend migrates
        # pasted credentials into the OS credential store.
        self.gateway_secret_ref = secret_ref.strip()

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
            "capability_groups": ["llm"], "auth": {"secret_ref": credential, "auth_scheme": "api_key_header" if meta["vendor"] == "google" else "bearer"},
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
        if not self.gateway_model.strip() or not self.gateway_secret_ref.strip():
            return {"ok": False, "error": "Cần URL, model và secret_ref hợp lệ; không nhập API key thô."}
        result = save_api_provider({
            "provider_id": getattr(self, "gateway_provider_id", "third_party_gateway"), "display_name": f"Gateway · {self.gateway_account_name}",
            "vendor": "custom_gateway", "source_type": "third_party_gateway", "base_url": self.gateway_url,
            "capability_groups": ["llm"], "auth": {"secret_ref": self.gateway_secret_ref, "auth_scheme": "bearer"},
            "models": [{"model_id": self.gateway_model, "capability_group": "llm", "roles": ["writer", "memory_summary", "orchestrator"]}],
            "selected_model_id": self.gateway_model,
            "priority": 2, "enabled": True,
        }, config_path=config_path or self.api_config_path)
        if result.get("ok"):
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
        if agent not in {"context", "psychology"}:
            raise ValueError("Sub-agent không hợp lệ")
        result = build_creative_guidance(
            brief, context_enabled=agent == "context", psychology_enabled=agent == "psychology",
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
    def __init__(self, controller=None):
        if ctk is None: raise RuntimeError("customtkinter is not installed in this environment")
        self.controller = controller or DesktopAppController()
        ctk.set_appearance_mode("Dark" if self.controller.dark_mode else "Light")
        ctk.set_default_color_theme("blue")
        self.root = ctk.CTk()
        self.root.title("Vide — Tạo Audio truyện")
        self.root.geometry("1120x790")
        self.root.minsize(900, 680)
        self.page = ctk.CTkFrame(self.root, fg_color="transparent")
        self.page.pack(fill="both", expand=True, padx=34, pady=24)
        self.assistant_panel = None
        self._render_screen()

    @property
    def dark(self): return self.controller.dark_mode
    @property
    def colors(self):
        return {"page": "#151923" if self.dark else "#f7f9fc", "card": "#202633" if self.dark else "#ffffff",
                "text": "#f1f4fa" if self.dark else "#18243a", "muted": "#a6b0c2" if self.dark else "#68758b",
                "soft": "#293447" if self.dark else "#f1f5fb", "border": "#394458" if self.dark else "#dfe6f0"}

    def _clear(self):
        for child in self.page.winfo_children(): child.destroy()
        self.assistant_panel = None

    def _render_screen(self):
        {"dashboard": self._dashboard, "settings": self._settings, "channel": self._channel}[self.controller.screen]()

    def _heading(self, title, subtitle):
        row = ctk.CTkFrame(self.page, fg_color="transparent"); row.pack(fill="x")
        ctk.CTkLabel(row, text=title, font=ctk.CTkFont(size=27, weight="bold"), text_color=self.colors["text"]).pack(side="left", anchor="w", pady=(4, 3))
        ctk.CTkButton(row, text="☀ Sáng" if self.dark else "☾ Tối", width=104, height=36, command=self._toggle_theme).pack(side="right", padx=(0, 8))
        ctk.CTkLabel(self.page, text=subtitle, text_color=self.colors["muted"]).pack(anchor="w", pady=(0, 20))

    def _account_changed(self, value):
        if value == "+ Account mới...":
            import tkinter.simpledialog as simpledialog
            value = simpledialog.askstring("Account", "Tên account mới:", parent=self.root)
            if not value: return
        self.controller.select_account(value)
        self.account_menu.configure(values=[*self.controller.account_names, "+ Account mới..."])
        self.account_menu.set(value)

    def _toggle_theme(self):
        self.controller.set_dark_mode()
        ctk.set_appearance_mode("Dark" if self.dark else "Light")
        self._render_screen()

    def _dashboard(self):
        self.controller.navigate("dashboard"); self._clear()
        self._heading("Bạn muốn tạo nội dung gì?", "Bắt đầu đơn giản — có thể thêm các dạng nội dung khác sau này.")
        ctk.CTkButton(self.page, text="♫\n\nAudio\n\nTạo truyện audio với giọng đọc AI và ảnh tĩnh", width=330, height=235, corner_radius=20,
                      fg_color=self.colors["card"], hover_color=self.colors["soft"], text_color=self.colors["text"], border_width=1,
                      border_color=self.colors["border"], font=ctk.CTkFont(size=20, weight="bold"), command=self._settings).pack(anchor="nw", pady=8)
        self._bubble()

    def _label(self, parent, text): ctk.CTkLabel(parent, text=text, font=ctk.CTkFont(size=15, weight="bold"), text_color=self.colors["text"]).pack(anchor="w", padx=16, pady=(12, 5))

    def _settings(self):
        self.controller.navigate("settings"); self._clear()
        self._heading("Thiết lập Audio", "Chọn thể loại, nhân vật, mô hình và giọng đọc.")
        body = ctk.CTkScrollableFrame(self.page, fg_color="transparent"); body.pack(fill="both", expand=True)
        left = ctk.CTkFrame(body, fg_color=self.colors["card"], corner_radius=16); left.pack(side="left", fill="both", expand=True, padx=(0, 10))
        right = ctk.CTkFrame(body, fg_color=self.colors["card"], corner_radius=16); right.pack(side="left", fill="both", expand=True, padx=(10, 0))
        self._label(left, "Thể loại · chọn nhiều")
        checks = ctk.CTkFrame(left, fg_color="transparent"); checks.pack(fill="x", padx=12)
        self.genre_vars = {}
        for i, genre in enumerate(BASIC_GENRES):
            var = ctk.BooleanVar(value=genre in self.controller.genres); self.genre_vars[genre] = var
            ctk.CTkCheckBox(checks, text=genre, variable=var, command=lambda name=genre, value=var: self.controller.select_genre(name, value.get())).grid(row=i//2, column=i%2, sticky="w", padx=4, pady=5)
        add = ctk.CTkFrame(left, fg_color="transparent"); add.pack(fill="x", padx=14, pady=7)
        self.genre_entry = ctk.CTkEntry(add, placeholder_text="Thể loại mới"); self.genre_entry.pack(side="left", fill="x", expand=True)
        ctk.CTkButton(add, text="+", width=42, command=self._add_genre).pack(side="left", padx=5)
        self.genre_info = ctk.CTkLabel(left, text="", anchor="w", text_color=self.colors["muted"]); self.genre_info.pack(fill="x", padx=16)
        self._label(left, "Nhân vật chính"); self.character = ctk.StringVar(value=self.controller.main_character)
        ctk.CTkSegmentedButton(left, values=["Nam", "Nữ"], variable=self.character, command=lambda value: setattr(self.controller, "main_character", value)).pack(anchor="w", padx=16)
        self._label(left, "Ending"); self.ending = ctk.StringVar(value=self.controller.ending)
        ctk.CTkSegmentedButton(left, values=["Bad Ending", "Open Ending", "Good Ending"], variable=self.ending, command=lambda value: setattr(self.controller, "ending", value)).pack(fill="x", padx=16)
        self._label(left, "Số chương"); self.chapter = ctk.CTkEntry(left, width=130); self.chapter.insert(0, str(self.controller.chapter_count)); self.chapter.pack(anchor="w", padx=16, pady=(0, 14))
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
        self.context_agent_var = ctk.BooleanVar(value=self.controller.context_agent_enabled)
        self.psychology_agent_var = ctk.BooleanVar(value=self.controller.psychology_agent_enabled)
        agent_row = ctk.CTkFrame(right, fg_color="transparent"); agent_row.pack(fill="x", padx=12)
        ctk.CTkCheckBox(agent_row, text="Bối cảnh", variable=self.context_agent_var, command=lambda: setattr(self.controller, "context_agent_enabled", bool(self.context_agent_var.get()))).pack(side="left", padx=4)
        ctk.CTkCheckBox(agent_row, text="Tâm lý", variable=self.psychology_agent_var, command=lambda: setattr(self.controller, "psychology_agent_enabled", bool(self.psychology_agent_var.get()))).pack(side="left", padx=4)
        self.run_test_button = ctk.CTkButton(right, text="Chạy thử · Bước 1", command=self._run_configuration_test)
        self.run_test_button.pack(anchor="w", padx=16, pady=(4, 4))
        self.export_voice_button = ctk.CTkButton(right, text="Xuất voice · Bước 2", command=self._export_voice, state="disabled")
        self.export_voice_button.pack(anchor="w", padx=16, pady=(0, 8))
        self._label(right, "Voice / TTS · độc lập với LLM")
        mode_labels = {"default": "Dùng nguồn mặc định khả dụng", "gtts": "gTTS (qua Internet)", "free": "TTS free (cục bộ)", "custom": "Endpoint riêng /audio/speech"}
        self.tts_mode = ctk.StringVar(value=mode_labels.get(self.controller.tts_mode, mode_labels["default"]))
        ctk.CTkOptionMenu(right, values=["Dùng nguồn mặc định khả dụng", "gTTS (qua Internet)", "TTS free (cục bộ)", "Endpoint riêng /audio/speech"], variable=self.tts_mode, command=self._tts_mode_changed).pack(fill="x", padx=16, pady=3)
        language_labels = {"vi": "Tiếng Việt · vi", "en": "English · en", "fr": "Français · fr", "ja": "日本語 · ja", "ko": "한국어 · ko", "zh-CN": "中文 · zh-CN", "es": "Español · es", "de": "Deutsch · de"}
        self.tts_language = ctk.StringVar(value=language_labels.get(self.controller.tts_language, "Tiếng Việt · vi"))
        ctk.CTkOptionMenu(right, values=list(language_labels.values()), variable=self.tts_language, command=self._tts_language_changed).pack(fill="x", padx=16, pady=(2, 4))
        self.tts_free_status = ctk.CTkLabel(right, text="TTS free: phát hiện engine khi chạy thử.", text_color=self.colors["muted"])
        self.tts_free_status.pack(anchor="w", padx=16, pady=(0, 3))
        self.tts_config_panel = ctk.CTkFrame(right, fg_color=self.colors["soft"], corner_radius=10)
        self.tts_url_entry = ctk.CTkEntry(self.tts_config_panel, placeholder_text="URL TTS (base URL, endpoint /audio/speech)"); self.tts_url_entry.pack(fill="x", padx=8, pady=(8, 3))
        self.tts_model_entry = ctk.CTkEntry(self.tts_config_panel, placeholder_text="Model TTS (mặc định tts-1)"); self.tts_model_entry.insert(0, self.controller.tts_model); self.tts_model_entry.pack(fill="x", padx=8, pady=3)
        self.tts_secret_entry = ctk.CTkEntry(self.tts_config_panel, placeholder_text="API key hoặc secret_ref riêng cho TTS", show="•"); self.tts_secret_entry.pack(fill="x", padx=8, pady=3)
        ctk.CTkButton(self.tts_config_panel, text="Lưu nguồn Voice / TTS an toàn", command=self._save_tts).pack(anchor="w", padx=8, pady=4)
        self.tts_status = ctk.CTkLabel(self.tts_config_panel, text="TTS riêng chưa cấu hình", text_color=self.colors["muted"]); self.tts_status.pack(anchor="w", padx=8, pady=(0, 6))
        self.tts_config_panel.pack(fill="x", padx=14, pady=(0, 5))
        self._label(right, "Chọn voice · giọng xuất")
        self.voice = ctk.StringVar(value=self.controller.voice_gender)
        ctk.CTkSegmentedButton(right, values=["Nam", "Nữ"], variable=self.voice, command=self._voice_changed).pack(anchor="center", padx=16, pady=4)
        ctk.CTkLabel(right, text="Ngôn ngữ TTS và voice được giữ khi chuyển trang / mở lại ứng dụng.", text_color=self.colors["muted"]).pack(anchor="w", padx=16, pady=(0, 3))
        player = ctk.CTkFrame(right, fg_color=self.colors["soft"], corner_radius=14); player.pack(fill="x", padx=14, pady=(6, 8))
        ctk.CTkLabel(player, text="Nghe thử · 00:27–00:30", font=ctk.CTkFont(size=15, weight="bold"), text_color=self.colors["text"]).pack(pady=(10, 2))
        self.progress = ctk.CTkProgressBar(player); self.progress.pack(fill="x", padx=16, pady=7)
        self.progress.set(self.controller.preview_position_seconds / 30)
        player_controls = ctk.CTkFrame(player, fg_color="transparent"); player_controls.pack(pady=4)
        self.preview_button = ctk.CTkButton(player_controls, text=self._preview_icon(), width=58, height=48, font=ctk.CTkFont(size=22), command=self._toggle_preview)
        self.preview_button.pack(side="left", padx=4)
        ctk.CTkButton(player_controls, text="■ Dừng", width=82, height=42, command=self._stop_preview).pack(side="left", padx=4)
        self.voice_player = None
        self.preview_label = ctk.CTkLabel(player, text=self._preview_text(), text_color=self.colors["muted"]); self.preview_label.pack(pady=(2, 10))
        self.tts_progress_bar = ctk.CTkProgressBar(self.page)
        self.tts_progress_bar.pack(fill="x", side="bottom", pady=(0, 4))
        self.tts_progress_bar.set(self.controller.tts_progress)
        self._footer(self._dashboard, self._continue); self._bubble()

    def _render_aux_api_setup(self, parent):
        self._label(parent, "Setup API · hình ảnh GenAI / MXH (tuỳ chọn)")
        self.aux_api_status = ctk.CTkLabel(parent, text="Cấu hình được lưu riêng theo từng thành phần.", text_color=self.colors["muted"])
        self.aux_api_status.pack(anchor="w", padx=16, pady=(0, 3))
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
        if self.controller.gateway_url: self.url.insert(0, self.controller.gateway_url)
        self.model_name = ctk.CTkEntry(self.gateway, placeholder_text="Model"); self.model_name.pack(fill="x", padx=8, pady=4)
        if self.controller.gateway_model: self.model_name.insert(0, self.controller.gateway_model)
        self.secret_ref = ctk.CTkEntry(self.gateway, placeholder_text="Dán API key hoặc nhập secret_ref", show="•"); self.secret_ref.pack(fill="x", padx=8, pady=4)
        ctk.CTkButton(self.gateway, text="Lưu API bên thứ 3", command=self._save_gateway).pack(anchor="w", padx=8, pady=(2, 4))
        self.gateway_status = ctk.CTkLabel(self.gateway, text="", text_color=self.colors["muted"]); self.gateway_status.pack(anchor="w", padx=8, pady=(0, 7))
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
        mode = "gtts" if value == "gTTS (qua Internet)" else "free" if value == "TTS free (cục bộ)" else "custom" if value == "Endpoint riêng /audio/speech" else "default"
        self.controller.save_audio_preferences(mode=mode)
        if hasattr(self, "tts_free_status"):
            if self.controller.tts_mode == "gtts":
                self.tts_free_status.configure(text="gTTS cần Internet; dùng giọng/ngôn ngữ đã chọn và có giới hạn thời gian.", text_color=self.colors["muted"])
            else:
                self.tts_free_status.configure(text="TTS free dùng engine cục bộ khả dụng (Windows SAPI hoặc edge-tts).", text_color=self.colors["muted"])
        if value == "Endpoint riêng /audio/speech":
            self.tts_config_panel.pack(fill="x", padx=14, pady=(0, 5))
        else:
            self.tts_config_panel.pack_forget()

    def _save_tts(self):
        self.controller.tts_url = self.tts_url_entry.get().strip()
        self.controller.tts_model = self.tts_model_entry.get().strip() or "tts-1"
        self.controller.tts_secret_ref = self.tts_secret_entry.get().strip()
        if not self.controller.tts_url or not self.controller.tts_secret_ref:
            self.tts_status.configure(text="Cần URL và API key/secret_ref; key được lưu an toàn.", text_color="#d34b52")
            return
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
            self.tts_secret_entry.delete(0, "end")
            self.tts_status.configure(text="Đã lưu nguồn TTS an toàn; secret không hiển thị.", text_color="#36a269")
        else:
            self.tts_status.configure(text=result.get("error", "Không lưu được cấu hình TTS."), text_color="#d34b52")

    def _gateway_account_changed(self, value):
        if value == "+ Account mới...":
            import tkinter.simpledialog as simpledialog
            value = simpledialog.askstring("Account API bên thứ 3", "Tên account gateway mới:", parent=self.root)
            if not value: return
        self.controller.save_gateway_account(value)
        self.gateway_account_var.set(value)
        self.official_account_var.set(value)
        self.gateway_account_menu.configure(values=[*self.controller.account_names, "+ Account mới..."])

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
        result = self.controller.save_official_api(self.official_ref_entry.get())
        if result.get("ok"):
            self.official_ref_entry.delete(0, "end")
        self.official_status.configure(text="Đã lưu an toàn · API key không được hiển thị" if result.get("ok") else result.get("error", "Không lưu được"), text_color="#36a269" if result.get("ok") else "#d34b52")

    def _model_changed(self):
        self._toggle_api_section("gateway")

    def _save_gateway(self):
        self.controller.set_model("third_party_gateway", url=self.url.get(), model=self.model_name.get(), secret_ref=self.secret_ref.get())
        result = self.controller.save_gateway_api()
        if result.get("ok"):
            self.secret_ref.delete(0, "end")
        self.gateway_status.configure(text="Đã lưu API bên thứ 3 an toàn · key không hiển thị" if result.get("ok") else result.get("error", "Không lưu được API bên thứ 3"), text_color="#36a269" if result.get("ok") else "#d34b52")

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

    def _add_genre(self):
        try:
            self.controller.add_genre(self.genre_entry.get()); self.genre_info.configure(text="Đã chọn: " + ", ".join(self.controller.genres)); self.genre_entry.delete(0, "end")
        except ValueError as exc: self.genre_info.configure(text=str(exc), text_color="#bd3d45")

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
        if hasattr(self, "context_agent_var"):
            self.controller.context_agent_enabled = bool(self.context_agent_var.get())
        if hasattr(self, "psychology_agent_var"):
            self.controller.psychology_agent_enabled = bool(self.psychology_agent_var.get())
        if getattr(self, "tts_mode", None) is not None:
            selected_tts_mode = self.tts_mode.get()
            self.controller.tts_mode = "gtts" if selected_tts_mode == "gTTS (qua Internet)" else "free" if selected_tts_mode == "TTS free (cục bộ)" else "custom" if selected_tts_mode == "Endpoint riêng /audio/speech" else "default"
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
        try:
            result = self.controller.generate_audio(genres=self.controller.genres, character=self.character.get(),
                ending=self.ending.get(), chapter_count=count, voice=self.voice.get())
            self._update_step_labels()
            if hasattr(self, "tts_progress_bar"):
                self.tts_progress_bar.set(self.controller.tts_progress)
            self.config_test_status.configure(text="Bước 1 hoàn tất: kịch bản đã sẵn sàng. Bấm Xuất voice khi muốn chạy Bước 2.", text_color="#36a269")
            if hasattr(self, "export_voice_button"):
                self.export_voice_button.configure(state="normal")
            if hasattr(self, "preview_label"):
                self.preview_label.configure(text="Kịch bản đã tạo · chưa xuất voice.")
            return {"ok": True, "mode": "script_only", "script_status": self.controller.script_step_status,
                    "tts_status": self.controller.tts_step_status, "result": result}
        except Exception as exc:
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
            return {"ok": False, "mode": "provider_generation", "script_status": self.controller.script_step_status,
                    "tts_status": self.controller.tts_step_status, "error": message}
        finally:
            if hasattr(self, "run_test_button"):
                self.run_test_button.configure(state="normal", text="Chạy thử")

    def _export_voice(self):
        if not self.controller.generated_script_text:
            self.controller.tts_step_status = "Thất bại"
            self.config_test_status.configure(text="Bước 2: hãy chạy Bước 1 để tạo kịch bản trước.", text_color="#d34b52")
            self._update_step_labels()
            return {"ok": False, "error": "Bước 2: hãy chạy Bước 1 để tạo kịch bản trước."}
        if hasattr(self, "export_voice_button"):
            self.export_voice_button.configure(state="disabled", text="Đang xuất voice…")
        self.controller.progress_callback = lambda _stage, _status, progress: self.tts_progress_bar.set(progress) if hasattr(self, "tts_progress_bar") else None
        try:
            result = self.controller.export_voice()
            self._update_step_labels()
            # Export is deliberately separate from playback: the path is retained
            # and the user starts audio only by pressing the preview/play button.
            self.preview_label.configure(text=f"Voice đã tạo · {result.get('duration_seconds', 30)} giây · Sẵn sàng phát")
            self.config_test_status.configure(text="Bước 2 hoàn tất: voice đã tạo. Bấm Chạy để phát.", text_color="#36a269")
            return {"ok": True, "result": result}
        except Exception as exc:
            self._update_step_labels()
            self.config_test_status.configure(text=str(exc), text_color="#d34b52")
            if hasattr(self, "preview_label"):
                self.preview_label.configure(text=str(exc))
            return {"ok": False, "error": str(exc)}
        finally:
            if hasattr(self, "export_voice_button"):
                self.export_voice_button.configure(state="normal" if self.controller.generated_script_text else "disabled", text="Xuất voice · Bước 2")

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
        card = ctk.CTkFrame(self.page, fg_color=self.colors["card"], corner_radius=18); card.pack(fill="both", expand=True, pady=(0, 6))
        form = ctk.CTkFrame(card, fg_color="transparent"); form.pack(fill="both", expand=True, padx=16, pady=10)
        ctk.CTkLabel(form, text="Nền tảng", text_color=self.colors["text"]).pack(anchor="w", pady=(2, 3))
        self.social_platform_var = ctk.StringVar(value=self.controller.social_platform)
        ctk.CTkOptionMenu(form, values=list(PLATFORMS), variable=self.social_platform_var, command=self._social_refresh).pack(fill="x", pady=(0, 5))
        account_ids = [item["id"] for item in self.controller.social_accounts_state["accounts"]]
        self.social_account_var = ctk.StringVar(value=self.controller.social_account_id)
        account_row = ctk.CTkFrame(form, fg_color="transparent"); account_row.pack(fill="x", pady=(0, 5))
        self.social_account_menu = ctk.CTkOptionMenu(account_row, values=account_ids or ["(Chưa có tài khoản)"], variable=self.social_account_var, command=self._social_account_changed)
        self.social_account_menu.pack(side="left", fill="x", expand=True)
        ctk.CTkButton(account_row, text="+ Tài khoản", width=95, command=self._social_add_account).pack(side="left", padx=4)
        ctk.CTkButton(account_row, text="Cập nhật", width=85, command=self._social_update_account).pack(side="left", padx=4)
        ctk.CTkButton(account_row, text="Xóa tài khoản", width=100, command=self._social_delete_account).pack(side="left")
        ctk.CTkLabel(form, text="Tiêu đề", text_color=self.colors["text"]).pack(anchor="w")
        self.social_title_entry = ctk.CTkEntry(form, placeholder_text="Tiêu đề bài đăng"); self.social_title_entry.pack(fill="x", pady=(2, 4))
        self.social_title_entry.insert(0, self.controller.social_title or suggested_title(self.controller.generated_script_text, self.controller.creative_brief, self.controller.social_content))
        schedule_row = ctk.CTkFrame(form, fg_color="transparent"); schedule_row.pack(fill="x", pady=(0, 5))
        ctk.CTkLabel(schedule_row, text="Lịch đăng (ISO, giờ địa phương)").pack(side="left", padx=(0, 8))
        self.social_schedule_entry = ctk.CTkEntry(schedule_row, placeholder_text="YYYY-MM-DDTHH:MM")
        self.social_schedule_entry.insert(0, self.controller.social_schedule)
        self.social_schedule_entry.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(form, text="Nội dung", text_color=self.colors["text"]).pack(anchor="w")
        self.social_content_entry = ctk.CTkTextbox(form, height=90, wrap="word"); self.social_content_entry.pack(fill="x", pady=(2, 6))
        if self.controller.social_content: self.social_content_entry.insert("1.0", self.controller.social_content)
        ctk.CTkLabel(form, text="Nguồn hình ảnh", text_color=self.colors["text"]).pack(anchor="w")
        self.image_mode_var = ctk.StringVar(value=self.controller.image_mode)
        ctk.CTkSegmentedButton(form, values=list(IMAGE_MODES), variable=self.image_mode_var, command=self._image_mode_changed).pack(fill="x", pady=(2, 4))
        image_row = ctk.CTkFrame(form, fg_color="transparent"); image_row.pack(fill="x", pady=(0, 5))
        self.static_image_label = ctk.CTkLabel(image_row, text=self.controller.static_image_path or "Ảnh nền mặc định sẽ được tạo nếu chưa chọn file.", text_color=self.colors["muted"])
        self.static_image_label.pack(side="left", fill="x", expand=True, anchor="w")
        ctk.CTkButton(image_row, text="Chọn ảnh tĩnh…", command=self._choose_static_image).pack(side="right", padx=(5, 0))
        ctk.CTkLabel(form, text="Phần xem video để kiểm tra · clip cuối cùng", text_color=self.colors["text"]).pack(anchor="w")
        self.clip_info_label = ctk.CTkLabel(form, text=self._clip_display_text(), text_color=self.colors["muted"], anchor="w", justify="left", wraplength=850)
        self.clip_info_label.pack(fill="x", pady=(2, 3))
        clip_actions = ctk.CTkFrame(form, fg_color="transparent"); clip_actions.pack(fill="x", pady=(0, 5))
        ctk.CTkButton(clip_actions, text="Dựng / Làm mới clip", command=self._build_clip).pack(side="left", padx=(0, 5))
        ctk.CTkButton(clip_actions, text="Xem / Mở clip", command=self._open_clip).pack(side="left", padx=5)
        linked = "Kịch bản: có" if self.controller.generated_script_text else "Kịch bản: chưa có"
        linked += " · Voice: có" if self.controller.voice_output_path else " · Voice: chưa có"
        ctk.CTkLabel(form, text=linked, text_color=self.colors["muted"]).pack(anchor="w", pady=(0, 5))
        self.social_preview = ctk.CTkTextbox(form, height=115, wrap="word"); self.social_preview.pack(fill="both", expand=True, pady=(2, 5))
        self.social_status_label = ctk.CTkLabel(form, text=self.controller.social_status, text_color=self.colors["muted"]); self.social_status_label.pack(anchor="w")
        actions = ctk.CTkFrame(form, fg_color="transparent"); actions.pack(fill="x", pady=(5, 0))
        ctk.CTkButton(actions, text="Xem trước / Chuẩn bị", command=self._social_prepare).pack(side="left", padx=(0, 5))
        ctk.CTkButton(actions, text="Lưu nháp cục bộ", command=self._social_draft).pack(side="left", padx=5)
        ctk.CTkButton(actions, text="Kiểm tra trước khi đăng", command=self._social_check).pack(side="left", padx=5)
        self.social_confirm_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(form, text="Tôi xác nhận thao tác Đăng là do tôi chủ động bấm", variable=self.social_confirm_var).pack(anchor="w", pady=(5, 0))
        ctk.CTkButton(actions, text="Đăng", command=self._social_publish).pack(side="right", padx=(5, 0))
        ctk.CTkButton(actions, text="Đánh dấu đã xuất bản", command=self._social_mark_published).pack(side="right", padx=(5, 0))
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

    def _social_add_account(self):
        import tkinter.simpledialog as simpledialog
        name = simpledialog.askstring("Tài khoản MXH", "Tên tài khoản:", parent=self.root)
        if not name: return False
        platform = self.social_platform_var.get()
        endpoint = simpledialog.askstring("Endpoint API (tuỳ chọn)", "URL endpoint (để trống nếu chưa dùng):", parent=self.root) or ""
        secret_ref = simpledialog.askstring("Thông tin xác thực (tuỳ chọn)", "Chỉ nhập env:... / secretstore:...; không dán key thô:", parent=self.root) or ""
        self.controller.manage_social_account("save", name=name, platform=platform, api_endpoint=endpoint, secret_ref=secret_ref)
        state = self.controller.social_accounts_state
        values = [item["id"] for item in state["accounts"]]
        self.social_account_menu.configure(values=values)
        self.social_account_var.set(self.controller.social_account_id)
        return True

    def _social_update_account(self):
        import tkinter.simpledialog as simpledialog
        account_id = self.social_account_var.get()
        account = next((item for item in self.controller.social_accounts_state["accounts"] if item["id"] == account_id), None)
        if not account: return False
        name = simpledialog.askstring("Cập nhật tài khoản", "Tên tài khoản:", initialvalue=account["name"], parent=self.root)
        if not name: return False
        endpoint = simpledialog.askstring("Endpoint API", "URL endpoint (để trống giữ nguyên):", initialvalue=account.get("api_endpoint", ""), parent=self.root)
        secret_ref = simpledialog.askstring("Cập nhật tham chiếu credential", "env:... hoặc secretstore:... (để trống giữ hiện tại):", parent=self.root) or ""
        self.controller.manage_social_account("save", name=name, platform=account["platform"], account_id=account_id,
            api_endpoint=endpoint or account.get("api_endpoint", ""), secret_ref=secret_ref)
        return True

    def _social_delete_account(self):
        account_id = self.social_account_var.get()
        if not account_id or account_id == "(Chưa có tài khoản)": return False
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
