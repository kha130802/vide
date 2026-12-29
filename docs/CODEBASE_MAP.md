# CODEBASE_MAP — Bản đồ định tuyến `C:\vide`

> Đọc file này trước khi tìm kiếm/mở code. Các file > 500 dòng có bản đồ sâu trong `docs/map/`.
> *Lưu ý kiểm kê:* Do môi trường lúc quét gặp lỗi `powershell` không có trong `%PATH%`, các mục ghi đường dẫn cụ thể đã được xác minh trực tiếp bằng `read_file`; các thư mục còn lại liệt kê theo `README.md`/`planning/task.md` — khi cần tìm file chưa có tên ở đây, hãy tra hẹp đúng thư mục con.

## 1. Cây thư mục chính (bỏ qua `.venv`, `__pycache__`, cache, output tạm)

```text
C:\vide\
  AGENTS.md                     # Quy tắc môi trường, test cô lập & tiết kiệm token
  README.md                     # Tổng quan dự án
  requirements.txt              # customtkinter==6.0.0, gTTS==2.5.4
  requirements-dev.txt          # pytest==9.2.0, pyinstaller==6.22.3
  docs/
    CODEBASE_MAP.md             # Bản đồ định tuyến này
    map/                        # Chi tiết cho 4 file > 500 dòng
      frontend_app.md           # src/frontend/app.py (4,462 dòng)
      audio_generation_service.md # src/backend/audio_generation_service.py (1,176 dòng)
      creative_support_service.md # src/backend/creative_support_service.py (918 dòng)
      llm_transport.md          # src/backend/llm_transport.py (776 dòng)
  src/
    frontend/                   # main.py, app.py (GUI CustomTkinter + DesktopAppController)
    backend/                    # Dịch vụ LLM, TTS, transport, FFmpeg, playback, API config, accounts, social, media
    agents/                     # writer/ (genres/profiles.py, presets/), wordcount/, orchestrator/, memory/, media/, tts/
    api_config/                 # schema.py, store.py, secret_ref.py, checkpoint_policy.py
    checkpoint/                 # Lưu checkpoint & resume workflow
    publish/                    # channels/, guardrails/, jobs/
    runtime/                    # provider_client/
    ui/                         # theme.py, api_config/, wizard/, channels/, assistant/
    wizard/                     # steps.py
  tests/                        # api_config/, agents/, media/, tts/, wizard/, publish/, contract/, hooks/, test_llm_transport.py
  planning/                     # spec.md, contract.md, task.md, state.md
  hooks/                        # WORKFLOW_HOOKS.md, scripts/ (protect_planning.py, leak_hunter.py, update_state.py)
  skills/                       # AGENT_SKILLS.md
```

## 2. Ánh xạ theo luồng nghiệp vụ

### A. UI: `Story / Pipeline`, `API & Accounts`, `Logs`
| File | Class / Hàm neo | Ghi chú / Bẫy cần nhớ (1 dòng) |
|---|---|---|
| `src/frontend/main.py` | Entrypoint (`create_app`) | Khởi động GUI hoặc `--headless` (23 dòng). |
| `src/frontend/app.py` | `VideDesktopApp._build_shell`, `_navigate`, `_view_story_pipeline`, `_view_api_accounts`, `_view_logs`, `_log`, `_filter_logs` | Xem [docs/map/frontend_app.md](map/frontend_app.md); `_log` tự che secret/traceback nhưng vẫn cần widget còn tồn tại. |
| `src/ui/theme.py` | `PALETTES`, `LAYOUT`, `style_card`, `style_button`, `style_textbox`, `mask_secret_preview` | Pure-Python, an toàn PyInstaller/headless; giữ `DEFAULT_THEME_MODE="dark"`. |
| `src/backend/account_service.py` | `account_key`, `load_accounts`, `save_accounts`, `rename_account` | Lưu tại `accounts.json`; file JSON hỏng sẽ được đổi tên `.corrupt.*` thay vì xóa. |
| `src/backend/api_config_service.py` | `official_llms`, `save_api_provider`, `save_api_selection`, `get_llm_settings`, `save_llm_settings`, `save_llm_protocol`, `save_image_api_config`, `get_active_image_api_config`, `check_image_api_connection`, `resolve_secret_ref` | LLM/TTS giữ contract `api_config.json` + UI metadata `api_config_ui_meta.json`; cấu hình ảnh riêng `image_api_config.json` và lưu key qua safe ref/CredMan/keyring; probe `/v1/images/generations` chuyển sang GET `/v1/models` và gửi User-Agent. |
| `src/api_config/schema.py` | `validate_provider`, `default_group_defaults`, `default_checkpoint_policy`, `is_secret_ref` | Khóa strict `_PROVIDER_KEYS`; thêm field UI thẳng vào provider sẽ fail `ConfigValidationError`. |

### B. Bước 1: Gọi LLM, timeout/SSE, `reasoning_effort`, parse, `Good/Bad Ending`, `Phân vai` vs `Không phân vai`
| File | Class / Hàm neo | Ghi chú / Bẫy cần nhớ (1 dòng) |
|---|---|---|
| `src/frontend/app.py` | `DesktopAppController.run_script_step`, `run_script_batch`, `save_narrative_style`, `save_project_idea`, `_generation_config`, `VideDesktopApp._run_configuration_test`, `_generate_all_scripts`, `_cancel_llm_request`, `_save_llm_effort`, `_save_llm_transport`, `_render_visual_generation_panel`, `_start_visual_image_generation`, `_start_static_video_render` | Xem [docs/map/frontend_app.md](map/frontend_app.md); chạy lẻ force rewrite chương chọn, batch tạo tuần tự và checkpoint từng chương qua atomic JSON trước khi cập nhật UI; Resume chỉ áp dụng cho batch. |
| `src/backend/audio_generation_service.py` | `generate_audio_preview`, `clean_chapter_transition`, `effective_llm_timeouts`, `effective_llm_max_tokens`, `_apply_effort`, `_effort_unsupported_error`, `_anthropic_messages_payload` | Xem [docs/map/audio_generation_service.md](map/audio_generation_service.md); chương nối tiếp tách hook tham khảo, cấm tiêu đề/lặp câu và làm sạch seam trước validate; `single` vs `multi` vẫn chỉ quyết định thẻ vai. |
| `src/backend/llm_transport.py` | `request_text`, `request_json`, `_open_request`, `_response_chunks`, `_event_info`, `_extract_json_text`, `inspect_response_diagnostics`, `format_empty_response_message` | Xem [docs/map/llm_transport.md](map/llm_transport.md); split socket timeout sau connect/SSL, read timeout đóng response ngay (kể cả buffered-reader OSError), chỉ retry lỗi connect hoặc HTTP 429; SSE fallback 1 lần khi 400/404/405/406/415/422. |
| `src/backend/creative_support_service.py` | `build_creative_guidance`, `analyze_outline_pacing`, `analyze_consistency_review`, `CRAFT_RULES`, `ANTI_SLOP_RULES`, `PACING_MODES_RULES` | Xem [docs/map/creative_support_service.md](map/creative_support_service.md); `outline/context/psychology` chạy **trước** writer, `consistency_review/summary` chạy **sau** khi có draft. |
| `src/agents/writer/genres/profiles.py` | `resolve_genre_profile`, `merge_genre_profiles`, `validate_genre_profile`, `genre_slug` | Chuỗi ưu tiên preset -> cache custom -> LLM generate -> `_default.json`; `voice_sample` phải 90–160 từ. |
| `src/agents/wordcount/count.py` | `count_words`, `MIN_CHAPTER_WORD_COUNT` (`1501`), `CHAPTER_WORD_FAIL_THRESHOLD` (`1500`) | Đếm token theo khoảng trắng Unicode NFC; ngắn hơn 1501 từ sau 3 lượt mở rộng sẽ raise lỗi. |

### C. Quản lý dự án / `project_id`, `chapters[]`, lưu bền vững & `Thư mục bản thảo cũ`
| File | Class / Hàm neo | Ghi chú / Bẫy cần nhớ (1 dòng) |
|---|---|---|
| `src/frontend/app.py` | `DesktopAppController.__init__`, `_load_script_draft`, `_persist_script_draft`, `create_new_project`, `select_chapter`, `save_selected_chapter_text`, `chapter_selector_items` | `chapters.json` atomic vẫn là nguồn chính; đồng bộ mirror UTF-8 vào `save/<project>/chapters/chuong_XX.txt`, không đọc ngược; preview state lưu cùng draft và chỉ khôi phục khi file còn hợp lệ. |
| `src/frontend/app.py` | `scan_legacy_drafts`, `split_legacy_draft_by_chapter`, `legacy_draft_render_items`, `render_legacy_drafts`, `_render_legacy_drafts_unlocked` | Chỉ đọc `.txt/.md/.json` (read-only); **chặn** `output_dir` trùng hoặc lồng với thư mục nguồn bản thảo cũ. |
| `src/backend/paths.py` | `get_source_root`, `get_bundle_root`, `resolve_resource`, `get_writable_data_dir`, `get_save_root` | Nguồn chính ở `.vide_data/vide_desktop`; mirror `save/<project>/` ở gốc source hoặc writable data khi đóng gói. |

### D. Bước 2: Chuẩn hóa text TTS, phân vai, `VieNeu-TTS`, `gTTS`, `/audio/speech`, preview 27–30s, render tuần tự/Resume/Dừng
| File | Class / Hàm neo | Ghi chú / Bẫy cần nhớ (1 dòng) |
|---|---|---|
| `src/backend/creative_support_service.py` | `normalize_tts_text`, `sanitize_tts_text` | Unescape `\n`/`\r\n`, dọn ký tự `n` mồ côi do pipeline escape lỗi, đổi `ten_file.ext` sang đọc tự nhiên và bóc dấu `*` Markdown. |
| `src/backend/vieneu_tts_provider.py` | `list_voices`, `parse_segments`, `role_segment_counts`, `split_preview_text`, `synthesize`, `check_health` | Default `http://localhost:8000`; **bẫy**: xin `wav` từ server khi cần `mp3` rồi encode bằng FFmpeg; `ref_audio` không gửi lên endpoint OpenAI-compatible; `split_preview_text` (`target_words=85`) lặp lại thẻ `[speaker]` ở cả 2 nửa. |
| `src/backend/gtts_provider.py` | `synthesize_preview`, `SUPPORTED_LANGUAGES` | Cần Internet; cắt ở `MAX_PREVIEW_CHARACTERS=1200`, `timeout=15s`. |
| `src/backend/audio_generation_service.py` | `generate_audio_preview` (`_step` in `voice`/`voice_preview`), `_split_tts_chunks`, `_split_voice_preview`, `_measure_audio_duration`, `_cleanup_stale_previews` | VieNeu tự tách theo vai nên không pre-split; gTTS & `/audio/speech` (`desktop_tts_custom`) split `1100` ký tự và ghép bằng FFmpeg với khoảng nghỉ `0.3s` khi đổi vai. |
| `src/frontend/app.py` | `preview_voice`, `approve_voice_preview`, `render_selected_chapter`, `render_chapters`, `request_stop_after_current_chapter`, `_chapter_group_mode_changed`, `_chapter_group_inputs`, `_render_chapter_groups` | Kiểm tra `preview_voice_signature`; chốt preview cập nhật trực tiếp chapter `audio_path`/`status=rendered` và persist; nút chốt chỉ mở khi preview file hợp lệ, có hint lý do khóa và `finally` đồng bộ trạng thái; `_chapter_render_lock` ép `concurrency=1`; `skip_rendered=True` là Resume; render nhóm trên UI parse tự động/thủ công và gọi từng nhóm với `combine=True`. |
| `src/backend/audio_playback_service.py` | `play_audio_file`, `pause_audio`, `resume_audio`, `stop_audio`, `get_playback_state` | Windows MCI (`winmm.mciSendStringW`), chỉ `.mp3`/`.wav`, cấm dấu `"` trong path; UI phải `stop_audio()` trước khi thay preview. |

### E. Hậu kỳ FFmpeg (`warm_story`, `dark_thriller`) và ghép file
| File | Class / Hàm neo | Ghi chú / Bẫy cần nhớ (1 dòng) |
|---|---|---|
| `src/backend/audio_generation_service.py` | `_apply_audio_postprocess`, `_merge_audio_paths`, `_concat_chapter_audio_paths`, `_concat_audio_files` | Preset `warm_story` & `dark_thriller` chạy **một lần** sau khi ghép (pipeline truyền `postprocess_preset=""` vào VieNeu để tránh EQ kép); thiếu `ffmpeg` sẽ raise lỗi rõ, không trả audio thô. |
| `src/backend/image_clip_service.py` | `build_final_clip`, `generate_image_from_story`, `make_default_image`, `load_image_config`, `save_image_config` | Ghép ảnh tĩnh/GenAI + audio thành `.mp4` qua FFmpeg (`libx264` + `aac`); `IMAGE_AGENT_UI_ENABLED = False` đang tạm ẩn trên UI. |
| `src/backend/visual_generation_service.py` | `build_visual_plan`, `generate_scene_images`, `save_visual_plan`, `get_visual_output_paths`, `render_static_video_ffmpeg` | Xem [docs/map/visual_generation_service.md](map/visual_generation_service.md); module riêng cho scene plan bám `story_bible`, POST ảnh có Accept/User-Agent và lỗi HTTP chi tiết đã che key, PNG có retry/Resume/atomic write (Gemini `generateContent` + `x-goog-api-key`), video Ken Burns + `xfade`, không phụ thuộc UI Story/TTS. |
| `src/backend/social_post_service.py` | `build_post`, `validate_post`, `save_draft`, `transition_post`, `load_social_accounts`, `save_social_account` | Chỉ quản lý nháp/xác nhận cục bộ, không gọi API đăng bài thật. |

### F. Hợp đồng, Assistant & Orchestrator phụ trợ
| File | Class / Hàm neo | Ghi chú / Bẫy cần nhớ (1 dòng) |
|---|---|---|
| `src/backend/contract_service.py` | `load_contract_schemas`, `validate_against_schema`, `validate_cross_contract`, `validate_all_fixtures` | Trích 4 JSON Schema từ `planning/contract.md` (draft 2020-12); enforce `>=1501` từ & preview `30s`. |
| `src/agents/orchestrator/router.py` | `Orchestrator`, `validate_payload` | 494 dòng; `created_at` bắt buộc RFC 3339 có timezone (`Z` hoặc `±HH:MM`). |
| `src/backend/assistant_service.py` / `src/backend/no_code_service.py` | `dispatch_assistant_message`, `dispatch_no_code_assistant`, `infer_assistant_intent`, `normalize_overview` | Cầu nối Floating Assistant -> `Orchestrator.process` bằng tiếng Việt. |
| `src/backend/project_service.py` | `load_workflow_summary`, `parse_state_tasks`, `STANDARD_THRESHOLDS` | Đọc bảng task mục 4 từ `planning/state.md`. |

### G. Bộ test đã xác minh (`tests/...` ứng với module)
| File test | Bao phủ | Ghi chú |
|---|---|---|
| `tests/test_llm_transport.py` | `src/backend/llm_transport.py` | Split timeout, SSE streaming, fallback, hủy, chẩn đoán rỗng. |
| `tests/api_config/test_store_secret_ref.py` | `src/api_config/store.py`, `secret_ref.py` | `secret_ref`, không leak raw key. |
| `tests/api_config/test_group_defaults.py` | `src/api_config/schema.py`, `src/ui/api_config/group_defaults_panel.py` | 4 nhóm `group_defaults`. |
| `tests/api_config/test_missing_secret_ui.py` | `src/api_config/store.py` | Báo thiếu secret. |
| `tests/api_config/test_source_type_enum.py` | `src/api_config/schema.py`, `src/ui/api_config/provider_form.py` | Enum `official` / `third_party_gateway`. |
| `tests/agents/test_chapter_expand.py` | `src/agents/wordcount/`, `src/agents/writer/`, `creative_support_service.analyze_consistency_review` | Ngưỡng 1.501 từ, expand tối đa 3 lần, atomic state. |
| `tests/agents/test_memory_bible.py` | `src/agents/memory/` | Atomic write `story_bible.json`. |
| `tests/agents/test_orchestrator.py` | `src/agents/orchestrator/router.py`, `src/ui/assistant/` | Intent routing, stale/recheck, RFC 3339. |
| `tests/tts/test_voice_preview.py` | `src/agents/tts/voice_preview.py`, `src/ui/wizard/step4/voice_preview.py` | Gate duyệt preview 30s trước khi render full. |
| `tests/media/test_appearance_lock.py` | `src/agents/media/appearance.py`, `src/ui/wizard/step3/media_format.py` | Media format & khóa ngoại hình. |
| `tests/wizard/test_steps_1_2.py` | `src/wizard/steps.py`, `src/ui/wizard/` | Topic, multi-genre `+`, `chapter_count`. |
| `tests/publish/test_channels.py` | `src/publish/channels/`, `src/ui/channels/step5.py` | Quản lý kênh & gate step 5. |
| `tests/publish/test_guardrails.py` | `src/publish/guardrails/`, `src/publish/jobs/` | Safety guardrails & lịch đăng. |
| `tests/contract/test_contract_schemas.py` | `planning/contract.md`, fixtures JSON | Đồng bộ 4 schema end-to-end. |
| `tests/hooks/test_workflow_hooks.py` | `hooks/scripts/` | Bảo vệ spec/contract, `leak_hunter`, `update_state`. |
