# Map sâu: `src/frontend/app.py` (4,462 dòng)

Quay lại [CODEBASE_MAP.md](../CODEBASE_MAP.md). Chỉ đọc lát cắt dòng cần sửa.

## 1. Hằng số & helper đầu file (L1–L58)
- `TAB_TITLES`, `BASIC_GENRES`, `QUICK_REQUESTS`, `SECRET_REF_RE`, `IMAGE_AGENT_UI_ENABLED = False`
- `get_writable_config_path()` (`api_config.json`), `get_audio_preferences_path()` (`audio_preferences.json`)

## 2. `DesktopAppController` (framework-neutral, headless-safe)
| Hàm / Nhóm | Vùng dòng | Ghi chú / Bẫy |
|---|---|---|
| `__init__` | L61–L368 | Khởi tạo state, tải `active_project.json`, `audio_preferences.json`, `api_config.json`, `api_config_ui_meta.json`, social drafts; nếu lệch `project_id` hoặc legacy thì tách sang `new_<hash>` (không ghi đè). |
| `_load_script_draft`, `_persist_script_draft` | L370–L490 | Ghi atomic `chapters.json` kèm field legacy (`script_text`, `generation_request`, `tts_config`, `audio_path`); chuẩn hóa placeholder `kịch bản mới` và không ghi placeholder rỗng thành nội dung chương. |
| `create_new_project`, `select_chapter`, `save_selected_chapter_text`, `chapter_selector_items` | L481–L568 | Đổi chương luôn flush bản thảo đang sửa và reset `voice_preview_approved`. |
| `render_selected_chapter`, `_render_selected_chapter_unlocked`, `request_stop_after_current_chapter`, `render_chapters` | L570–L707 | `_chapter_render_lock` ép `concurrency=1`; `skip_rendered=True` bỏ qua khi có file audio hợp lệ hoặc `status == rendered`; `combine=True` gọi `_concat_chapter_audio_paths`; có `gc.collect()` giữa các chương. |
| `scan_legacy_drafts`, `split_legacy_draft_by_chapter`, `legacy_draft_render_items`, `render_legacy_drafts`, `_render_legacy_drafts_unlocked` | L709–L841 | Đọc `.txt/.md/.json` read-only; chặn `output_dir` trùng/nằm trong thư mục nguồn. |
| `_load_audio_preferences`, `save_audio_preferences` | L843–L892 | Lưu atomic `mode`, `audio_role_mode`, `vieneu_*`, `genres`, `main_genre`. |
| `save_aux_api`, `select_account`, `_load_account_api_settings`, `_apply_loaded_gateway_provider`, `_load_gateway_provider_settings`, `save_gateway_account`, `rename_account` | L894–L1063 | Gateway theo account dùng `gateway_<account_key>` (hoặc `third_party_gateway` cho `Default`). |
| `_generation_config`, `generate_audio`, `run_script_batch`, `run_script_step` | L1065–L1530 | Nạp `llm_settings` theo provider+model; Bước 1 force rewrite đúng chương chọn và thay đúng slot; batch chạy tuần tự, Resume (kể cả checkbox bỏ qua đã render) chỉ bỏ chương có `script_text.strip()` không rỗng bất kể status, atomic checkpoint ngay sau output LLM rồi callback UI trước chương kế; lỗi giữ chương đã xong. |
| `preview_voice`, `approve_voice_preview`, `export_voice` | L1296–L1425 | Lưu `preview_voice_signature`; đổi mode/ngôn ngữ/preset/voice_map sau preview sẽ chặn chốt và yêu cầu tạo preview mới. |
| `set_image_mode`, `choose_static_image`, `_selected_image_path`, `build_clip` | L1427–L1486 | Tạo `default_story_background.bmp` nếu chưa có ảnh tĩnh. |
| `set_social_post`, `manage_social_account`, `_social_signature`, `check_social_post`, `social_action` | L1488–L1557 | Bắt buộc khớp `_social_checked_signature` trước `publish` cục bộ. |
| `fetch_project_overview`, `send_natural_request`, `test_audio_configuration`, `select_primary_genre`/`add_genre`/`delete_genre`, `select_api_section`, `set_model`, `save_official_api`, `save_gateway_api`, `send_support_message` | L1559–L1860+ | Validate cục bộ, quản lý catalog official/gateway và cầu nối Floating Assistant. |

## 3. `HeadlessDesktopShell` & `VideDesktopApp`
| Hàm / Nhóm | Vùng dòng | Ghi chú / Bẫy |
|---|---|---|
| `HeadlessDesktopShell` | ~L1865 | Phục vụ `--headless` / test không GUI. |
| `_build_shell`, `_toggle_log_drawer`, `_toggle_sidebar`, `_navigate`, `_set_active_nav` | ~L1910–L2060 | Route: `dashboard`, `settings`, `api`, `audio`, `gateway`, `logs`; `api/audio/gateway` rebuild mỗi lần mở. |
| `_view_dashboard`, `_view_story_pipeline`, `_view_api_accounts`, `_view_tts_audio`, `_view_gateway_automation`, `_view_logs` | ~L2060–L2240 | Trang `Logs` lọc theo mức và tự che secret/traceback qua `_log`/`_filter_logs`. |
| `_log`, `_filter_logs`, `_copy_logs`, `_clear_logs`, `_apply_theme_to_page`, `_toggle_theme` | ~L2240–L2365 | `_apply_legacy_list_theme` đồng bộ màu list bản thảo cũ. |
| `_settings` (màn hình chính Story / Pipeline) | L2367–L2810 | Thể loại, Ending (`Bad/Open/Good Ending`), `audio_role_mode`, chọn LLM/effort, batch render và batch tạo kịch bản tuần tự/Resume/Dừng, `Thư mục bản thảo cũ`, VieNeu/gTTS/custom, FFmpeg preset, player preview 27–30s. |
| `_render_aux_api_setup`, `_render_model_picker`, `_render_official_fields` | L2665–L2845 | Panel `API chính hãng` & `API bên thứ 3`, `connect/read timeout`, `max_tokens`, checkbox SSE. |
| `_load_llm_settings_for_selection`, `_save_llm_effort`, `_quick_effort_changed`, `_save_llm_transport` | L2847–L2935 | Đồng bộ `official_effort_var`, `gateway_effort_var`, `quick_effort_var`. |
| `_audio_role_mode_changed`, `_update_audio_role_status`, `_sync_role_voice_controls`, `_tts_mode_changed`, `_save_and_load_tts`, `_vieneu_load_voices`, `_save_tts` | L2937–L3055 | Đổi chế độ `single`/`multi` chỉ lưu preference, không sửa bản thảo. |
| `_gateway_account_changed`, `_official_account_changed`, `_toggle_api_section`, `_save_official`, `_save_gateway` | L3057–L3200 | Dùng `after=` khi `pack()` để panel API không nhảy xuống dưới mục Voice. |
| `_set_playback_ui`, `_refresh_playback_status`, `_toggle_preview`, `_stop_preview`, `_play_audio_file` | L3200–L3275, L4075–L4095 | Poll MCI mỗi 500ms khi `playing`. |
| `_run_configuration_test`, `_cancel_llm_request`, `_set_llm_cancel_visible` | L3345–L3540 | Chạy worker thread + `root.after` cập nhật tiến độ SSE; luôn snapshot UI widget trước khi gọi service. |
| `_chapter_selector_changed`, `_create_new_project`, `_open_legacy_draft_folder`, `_rebuild_legacy_checkboxes`, `_render_legacy_drafts`, `_render_selected_chapter`, `_render_all_chapters`, `_select_and_render_chapters`, `_generate_all_scripts`, `_request_batch_stop`, `_render_chapter_indices`, `_show_script_draft` | L3542–L4445 | Batch kịch bản checkpoint và cập nhật UI từng chương trước khi tiếp tục; modal bản thảo (`editable=True/False`) hiển thị đếm đoạn theo vai `[narrator]/[nam]/[hanh]`. |
| `_export_voice`, `_approve_voice_preview` | L3947–L4073 | Gọi `stop_audio()` giải phóng handle MCI trước khi thay preview mới. |
| `_channel`, `_social_*`, `_bubble`, `_chat_panel`, `_send_chat`, `create_app` | L4105–L4462 | Màn MXH có checkbox xác nhận thủ công; Floating Assistant góc phải dưới. |
