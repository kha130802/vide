# Kế hoạch khắc phục (fix.md) — VideDesktopApp

> Tài liệu này tổng hợp toàn bộ hướng dẫn sửa lỗi theo thứ tự ưu tiên **P0 → P1 → P2** dựa trên kết quả kiểm toán tĩnh `src/` và `tests/`.
> **Nguyên tắc:** Không sửa `planning/spec.md` và `planning/contract.md`. Mọi sửa đổi phải đi kèm test cô lập temp dir.

---

## 0. Môi trường & Chạy test cô lập (không tạo rác trong repo)

```powershell
.\.venv\Scripts\python.exe -m pytest -q -o cache_dir="$env:TEMP\vide_pytest_cache" --basetemp="$env:TEMP\vide_pytest_tmp"
```

### Mẫu `tests/conftest.py` (cô lập `get_writable_data_dir` cho toàn bộ test)
```python
from __future__ import annotations

from pathlib import Path
import pytest


@pytest.fixture(autouse=True)
def _isolate_writable_data_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    target = tmp_path / "vide_data"
    target.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr("src.backend.paths.get_writable_data_dir", lambda app_name="vide_desktop": target)
    monkeypatch.setattr("src.backend.get_writable_data_dir", lambda app_name="vide_desktop": target)
```

---

## Bảng theo dõi tiến độ (Checklist)

- [x] **P0-1** Thống nhất schema `api_config.json` giữa `src/api_config/` và `src/backend/`
- [x] **P0-2** Chặn `AttributeError` trong `save_api_provider()` khi `provider` không phải `dict`
- [x] **P0-3** Chống URL/path injection trong `generate_image_from_story()`
- [x] **P0-4** Chặn vacuous truth khi `chapters=[]` ở `guard.py` và `engine.py`
- [x] **P0-5** Sửa assertion string-grep gãy tại `test_desktop_app.py:549-552`
- [x] **P1-1** Chuyển default `conversation_path` của Orchestrator sang `get_writable_data_dir()`
- [x] **P1-2** Dev mode trong `paths.py` ưu tiên `.vide_data` / `%LOCALAPPDATA%` trước `%TEMP%`
- [x] **P1-3** Sửa kiểm tra URL/secret ở default TTS & đo thời lượng voice preview
- [x] **P1-4** Hoàn thiện xử lý tham số `approved` trong `evaluate_guardrails()`
- [x] **P1-5** Xóa extra root keys (`resume_from`, `open_config_ui`) vi phạm schema
- [x] **P1-6** Đưa tác vụ nặng ra background thread; giữ input khi đổi theme; làm mới route
- [x] **P1-7** Xóa/sửa dead code `_account_changed()` trong `VideDesktopApp`
- [x] **P1-8** Backup/báo lỗi khi file JSON cấu hình hỏng thay vì âm thầm ghi đè
- [x] **P1-9** Thêm `threading.Lock` cho `audio_playback_service.py` và `api_config_service.py`
- [ ] **P2-1..7** Escape `\u2019`, siết chống lặp expand, giữ button variant, update đủ `group_defaults`, cô lập `clip_path`, khôi phục nhãn nút, validate port & delete ID
- [ ] **Test mới** Bổ sung 15 test case ở mục 4 + `tests/conftest.py`
- [ ] **Build & Smoke** Rebuild PyInstaller & chạy thử ngoài thư mục gốc repo

---

## 1. Ưu tiên P0 — Hợp đồng dữ liệu, Crash & Bảo mật

### P0-1. Thống nhất schema giữa `src/api_config/` và `src/backend/`
- **Files:**
  - `src/api_config/schema.py`
  - `src/backend/api_config_service.py`
  - `src/backend/assistant_service.py`
  - `src/frontend/app.py`
- **Vấn đề:**
  - `api_config_service.py` / `app.py` ghi `selected_model_id` (trên provider), `is_custom` (trên model), và `auth_scheme: "api_key_header"` cho Google Gemini.
  - `assistant_service.py` ghi `roles: ["assistant_chat"]`.
  - `src/api_config/schema.py` chỉ chấp nhận `AUTH_SCHEMES = ("bearer", "header_api_key", "query_api_key")`, `MODEL_ROLES` có `"assistant"` (không có `"assistant_chat"`), và cấm extra field.
- **Cách khắc phục:**
  1. Đổi `assistant_service.py`: `"roles": ["assistant_chat"]` → `"roles": ["assistant"]`.
  2. Đổi `app.py` (`save_official_api`): `"api_key_header"` → `"header_api_key"`.
  3. Loại bỏ hoặc tách metadata UI (`selected_model_id`, `is_custom`) khỏi payload `api_config.json` thuần contract (hoặc đồng bộ với `contract.md` nếu được duyệt thay đổi schema).
  4. Trong `api_config_service.py`, validate payload bằng `src.api_config.schema.validate_config()` trước khi atomic write.
  5. Cập nhật test `test_audio_setup_api_and_voice_preferences_persist_safely` để truyền đủ `auth_scheme`, `roles`, `priority`, `enabled`.

### P0-2. Fix crash `AttributeError` trong `save_api_provider()`
- **File:** `src/backend/api_config_service.py` (dòng 204–207)
- **Cách khắc phục:**
  ```python
  if not isinstance(provider, dict):
      return {"ok": False, "error": "Cấu hình provider/API không hợp lệ."}
  auth = provider.get("auth")
  if not isinstance(auth, dict):
      return {"ok": False, "error": "Cấu hình provider/API không hợp lệ."}
  ```

### P0-3. Chống URL/path injection trong `generate_image_from_story()`
- **File:** `src/backend/image_clip_service.py` (dòng 100–138)
- **Cách khắc phục:**
  1. Import và dùng `_safe_api_url`, `_join_endpoint`, `_gemini_model_name` từ `src.backend.audio_generation_service`.
  2. Từ chối `model_id` rỗng hoặc chứa `/`, URL-encode `urllib.parse.quote(model_id, safe=".-_:")`.
  3. Xóa `import urllib.parse` thừa ở dòng 101 (nếu đã dùng) hoặc sử dụng đúng để quote.
  4. Tách lỗi `HTTPError` (401/403/404/429) và `TimeoutError` thay vì nuốt hết trong `except Exception:`.

### P0-4. Sửa guard chấp nhận danh sách chương rỗng (vacuous truth)
- **Files:**
  - `src/agents/writer/guard.py` (`target_chapters_ready`)
  - `src/publish/guardrails/engine.py` (dòng 113)
- **Cách khắc phục:**
  ```python
  # src/agents/writer/guard.py
  def target_chapters_ready(chapters: Iterable[dict[str, Any]]) -> bool:
      items = list(chapters)
      if not items:
          return False
      return all(
          chapter.get("status") == "completed"
          and isinstance(chapter.get("word_count"), int)
          and not isinstance(chapter.get("word_count"), bool)
          and chapter["word_count"] >= MIN_CHAPTER_WORD_COUNT
          for chapter in items
      )
  ```
  - Trong `evaluate_guardrails()`: kiểm tra `if chapters is not None and (not chapters or any(...)): return _blocked(result, "content_policy_block")`.

### P0-5. Sửa test gãy trong `tests/desktop/test_desktop_app.py`
- **File:** `tests/desktop/test_desktop_app.py` (`test_account_profiles_persist_between_controller_sessions`, dòng 549–552)
- **Cách khắc phục:** Bỏ assertion string-grep `"☀ Sáng"` / `"☾ Tối"` trong thân hàm `_heading()`. Thay bằng kiểm tra nhãn nút `theme_button` trong `_build_shell()` hoặc test hành vi thật của `_toggle_theme()`.

---

## 2. Ưu tiên P1 — Đường dẫn PyInstaller, Logic nghiệp vụ, State & UX

### P1-1. Không ghi conversation mặc định của Orchestrator vào package dir
- **File:** `src/agents/orchestrator/router.py` (`_default_conversation_path`, dòng 193–196)
- **Cách khắc phục:** Dùng `get_writable_data_dir() / "conversations" / f"chat-intent-{digest}.json"` thay vì `Path(__file__).resolve().parent`.

### P1-2. Không ưu tiên `%TEMP%` khi chạy từ source (dev mode)
- **File:** `src/backend/paths.py` (`get_writable_data_dir`, dòng 51–55)
- **Cách khắc phục:** Khi không `frozen`, ưu tiên `get_source_root() / ".vide_data" / app_name` (hoặc `%LOCALAPPDATA% / app_name` trên Windows) trước khi fallback sang `tempfile.gettempdir()`.

### P1-3. Sửa đo thời lượng voice preview & kiểm tra TTS mặc định
- **File:** `src/backend/audio_generation_service.py`
- **Cách khắc phục:**
  1. Trong `tts_mode == "default"` (dòng 240–255): kiểm tra `tts_token.startswith(("env:", "secretstore:"))` và dùng `_safe_api_url` + `_join_endpoint(tts_base, "/audio/speech")`.
  2. Khi thiếu `ffmpeg` với `.mp3`: không tự động trả cứng `30.0` (dòng 331) mà ghi rõ chưa đo được thời lượng thực tế / dùng parser MP3 hoặc yêu cầu ffmpeg khi cần verify 27–33s.
  3. Với `.wav` ngắn khi thiếu `ffmpeg`: không tự động pad `b"\x00"` để giả 30s — validate thời lượng thật trong khoảng 27–33s (như `src/agents/tts/voice_preview.py`).
  4. Đồng bộ gTTS duration: tránh dùng `len(text) / 14.0` như giá trị đo chính xác.

### P1-4. Hoàn thiện logic `approved` trong `evaluate_guardrails()`
- **File:** `src/publish/guardrails/engine.py` (dòng 44–59)
- **Cách khắc phục:**
  ```python
  if status == "draft" and approved:
      status = "pending_guardrails"
      result["status"] = status
  if status in BLOCKED_STATUSES:
      return result
  ```
  - Nếu `status == "draft"` và `approved is True`, job được chuyển sang `"pending_guardrails"` để đi qua đầy đủ các bước kiểm tra guardrails.
  - Nếu `status == "draft"` và `approved is False`, giữ nguyên `"draft"`.

### P1-5. Sửa extra root keys vi phạm schema ở `prepare_resume()` và `Orchestrator.process()`
- **Files:**
  - `src/checkpoint/resume.py` (dòng 21): bỏ `resumed["resume_from"] = ...`, chỉ đọc từ `resumed["checkpoint"]["resume_from"]`.
  - `src/agents/orchestrator/router.py` (dòng 383–384): ghi `open_config_ui = True` vào `project_state["checkpoint"]["open_config_ui"]` thay vì root `project_state`.

### P1-6. Chống đóng băng UI & giữ state khi đổi theme/route
- **File:** `src/frontend/app.py`
- **Cách khắc phục:**
  1. Chạy `_run_configuration_test()` và `_export_voice()` trên background `threading.Thread`, cập nhật UI qua `self.root.after(0, ...)`.
  2. Trong `_toggle_theme()`: không gọi `self.shell.destroy()` làm mất input chưa lưu. Thay vào đó, restyle các widget hiện có hoặc lưu/khôi phục draft state từ `self.controller`.
  3. Làm mới dữ liệu hiển thị cho các route `_view_api_accounts`, `_view_tts_audio`, `_view_gateway_automation` mỗi lần `_navigate(route)` (tránh stale label). Không tự động mutate `controller.select_api_section(...)` chỉ vì người dùng mở xem tab.

### P1-7. Xóa/sửa dead code `_account_changed()`
- **File:** `src/frontend/app.py` (dòng 963–969)
- **Cách khắc phục:** Xóa method `_account_changed` (hoặc tạo `self.account_menu` nếu còn dùng) để tránh `AttributeError`.

### P1-8. Không âm thầm ghi đè mất file JSON bị hỏng
- **Files:**
  - `src/backend/social_post_service.py` (`load_social_accounts`)
  - `src/backend/image_clip_service.py` (`load_image_config`)
  - `src/backend/account_service.py` (`load_accounts`)
- **Cách khắc phục:** Phân biệt `FileNotFoundError` (trả mặc định an toàn) với `JSONDecodeError` (backup file lỗi `.corrupt.<timestamp>` hoặc trả lỗi rõ ràng để không ghi đè mất dữ liệu cũ).

### P1-9. Thêm lock chống race condition
- **Files:**
  - `src/backend/audio_playback_service.py`: thêm `threading.Lock()` bao quanh các biến global `_MCI_OPEN`, `_MCI_PATH`, `_MCI_MODE`; trong `_close_device()` dùng `try/finally` để luôn reset state dù `_mci_send()` raise lỗi.
  - `src/backend/api_config_service.py`: thêm `threading.Lock()` bao quanh chu trình đọc–sửa–ghi `api_config.json` trong `save_api_provider` và `save_api_selection`.

---

## 3. Ưu tiên P2 — Chất lượng code, Edge cases & Test hygiene

- **P2-1.** Escape thêm dấu nháy cong `\u2019` (`’`) khi dựng lệnh PowerShell trong `_synthesize_free()` ([audio_generation_service.py](file:///c:/vide/src/backend/audio_generation_service.py#L294)).
- **P2-2.** Siết chống lặp trong `_validate_expansion()` ([expand.py](file:///c:/vide/src/agents/writer/expand.py#L20-L26)): kiểm tra tỷ lệ câu mới / từ mới tối thiểu thay vì chỉ `all(sentence in prior)`.
- **P2-3.** Trong `_apply_theme_to_page()` ([app.py](file:///c:/vide/src/frontend/app.py#L954)), lưu `_vide_variant` trên button khi khởi tạo để giữ nguyên style `"ghost"`/`"danger"` thay vì ép về `"secondary"`.
- **P2-4.** Trong `save_api_provider()` và `save_api_selection()` ([api_config_service.py](file:///c:/vide/src/backend/api_config_service.py)), cập nhật `group_defaults` cho mọi group trong `capability_groups` (không chỉ `groups[0]`).
- **P2-5.** Trong `DesktopAppController.__init__` ([app.py](file:///c:/vide/src/frontend/app.py#L116)), không tự động đọc `get_writable_data_dir() / "final_story_clip.mp4"` khi caller đã truyền đường dẫn cô lập (thêm tham số `clip_path` tùy chọn).
- **P2-6.** Trong `_run_configuration_test()` ([app.py](file:///c:/vide/src/frontend/app.py#L1433)), khôi phục text nút là `"Chạy thử · Bước 1"` thay vì `"Chạy thử"`.
- **P2-7.** Trong `social_post_service.py`: kiểm tra `parsed.port` trong `save_social_account()`; raise `ValueError` khi `delete_social_account()` nhận `account_id` không tồn tại.

---

## 4. Test case mới cần bổ sung

### Unit
- `test_save_api_provider_rejects_non_dict_without_attribute_error`
- `test_guard_rejects_empty_chapters_for_tts_and_publish`
- `test_expand_rejects_verbatim_prefix_plus_trivial_sentence`
- `test_generate_image_from_story_rejects_invalid_url_and_path_traversal_model_id`
- `test_sapi_escaping_handles_unicode_smart_quotes`
- `test_default_tts_rejects_unresolved_secret_ref_and_bad_url`

### Integration / Contract
- `test_desktop_saved_api_config_validates_against_core_schema`
- `test_orchestrator_default_conversation_path_uses_writable_data_dir_not_package_dir`
- `test_corrupted_social_accounts_and_image_config_do_not_silently_overwrite`
- `test_resume_and_orchestrator_state_outputs_remain_schema_valid`
- `test_guardrails_draft_with_approved_true_transitions_as_documented`
- `test_audio_playback_concurrent_calls_are_thread_safe`

### UI Wiring / Navigation
- `test_all_sidebar_routes_render_distinct_frames_and_reflect_updated_state`
- `test_theme_toggle_preserves_unsaved_inputs_and_ghost_button_variants`
- `test_button_label_and_state_restore_after_script_and_voice_failure`
- `tests/conftest.py` tự động cô lập `get_writable_data_dir` về `tmp_path`

---

## 5. Kiểm tra & Build sau khi sửa xong

1. **Chạy toàn bộ pytest cô lập (không tạo thư mục rác trong repo):**
   ```powershell
   .\.venv\Scripts\python.exe -m pytest -q -o cache_dir="$env:TEMP\vide_pytest_cache" --basetemp="$env:TEMP\vide_pytest_tmp"
   ```
2. **Kiểm tra headless từ ngoài thư mục gốc repo (xác nhận không phụ thuộc `cwd`):**
   ```powershell
   Push-Location $env:TEMP
   & "C:\vide\.venv\Scripts\python.exe" -m src.frontend.main --headless
   Pop-Location
   ```
3. **Rebuild bản đóng gói PyInstaller:**
   ```powershell
   .\build_desktop.ps1 -Mode onedir
   ```
4. **Smoke test bản exe ngoài `cwd` gốc:**
   - Chạy `dist\VideDesktopApp\VideDesktopApp.exe` từ thư mục khác (ví dụ `$env:TEMP`).
   - Kiểm tra 5 route ở sidebar, đổi Dark/Light theme không mất input, cấu hình API giả (`env:TEST_KEY`), đóng và mở lại app để xác nhận persistence.
   - Đảm bảo không có file `.chat-intent-*.json` hoặc `.vide_data` bị tạo nhầm trong `_internal`.

