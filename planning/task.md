# Danh sách task — Plan → Code → Test → Review

**schema_version:** `1.0.0`  
**Contract:** `planning/contract.md`  
**Spec:** `planning/spec.md`  
**State:** `planning/state.md`

Mỗi task: mục tiêu, `allowed_files`, input/output schema, nghiệm thu (AC). Code **chỉ** sửa `allowed_files`. Cấm sửa `planning/spec.md` và `planning/contract.md`. `planning/state.md` chỉ cập nhật qua `hooks/scripts/update_state.py`. Test đỏ → sửa code, **cấm** sửa test để lách. Tối đa 3 vòng Code–Test–Review; quá → `task_status` = `blocked`. `TEST_MODE=skip` khi chưa có code; `enforce` khi nghiệm thu.

Hằng số bắt buộc trong mọi AC liên quan chương/giọng:

- `wizard.min_chapter_words` = `1501`
- Chương `completed` ⇒ `word_count > 1500`
- `preview_duration_seconds` = `30`
- `expand_attempts_max` = `3`
- `capability_groups` ∈ {`llm`, `image_video`, `tts`, `assistant_chat`}

---

## TASK-01 — Cấu hình API 4 nhóm & lưu an toàn

**Mục tiêu:** UI + persistence `api_config.json` cho official / third_party_gateway, 4 nhóm, `secret_ref`, `group_defaults`, `checkpoint_policy`.

**allowed_files (cụ thể — tạo/sửa):**

- `src/api_config/schema.py`
- `src/api_config/store.py` (atomic write `api_config.json`)
- `src/api_config/secret_ref.py` (resolve `env:` / `secretstore:`, không log secret)
- `src/api_config/checkpoint_policy.py`
- `src/ui/api_config/provider_form.py`
- `src/ui/api_config/group_defaults_panel.py`
- `tests/api_config/test_store_secret_ref.py`
- `tests/api_config/test_group_defaults.py`
- `tests/api_config/test_missing_secret_ui.py`
- `tests/api_config/test_source_type_enum.py`

**Input:** form provider (`provider_id`, `display_name`, `vendor`, `source_type`, `base_url`, `capability_groups`, `auth.secret_ref`, `auth.auth_scheme`, `models[]`, `priority`, `enabled`).

**Output:** `api_config.json` valid schema mục 1 contract; atomic write; không raw key.

**AC (test bắt buộc phải pass):**

1. Không ghi raw key vào file; chỉ `env:` hoặc `secretstore:` (`test_store_secret_ref`).
2. Đủ 4 khóa `group_defaults`: `llm`, `image_video`, `tts`, `assistant_chat` (`test_group_defaults`).
3. Thiếu secret → `status` = `awaiting_api_config`, `reason_code` = `missing_secret`, `open_config_ui` = `true` (`test_missing_secret_ui`).
4. `source_type` chỉ `official` | `third_party_gateway` (`test_source_type_enum`).
5. Ghi dở / crash giữa chừng không để `api_config.json` JSON invalid (atomic write).
6. Log/fixture không chứa pattern leak-hunter.

---

## TASK-02 — Checkpoint & fallback 429 / credit / mạng

**Mục tiêu:** Khi lỗi giữa chừng (ví dụ chương 4/10), lưu checkpoint, thông báo, mở cấu hình, resume không mất chương completed.

**allowed_files:**

- `src/checkpoint/**`
- `src/runtime/provider_client/**`
- `tests/checkpoint/**`

**Input:** lỗi HTTP 429 / credit / network; `project_state` đang `generating`.

**Output:** `project_state.checkpoint` đúng contract; `status` = `paused_checkpoint`.

**AC:**

1. Mock HTTP 429 khi `chapter_index` = 4, `chapter_count` = 10 → `last_completed_chapter` = 3, `resume_from` = `{ "stage": "write_chapter", "chapter_index": 4 }`, `reason_code` = `http_429`, `open_config_ui` = `true`, `failed_capability_group` = nhóm đang gọi.
2. Mock `credit_exhausted` → cùng hành vi, `reason_code` = `credit_exhausted`.
3. Mock `network_error` → `reason_code` = `network_error`.
4. Resume không ghi đè `chapters[]` có `status` = `completed`.
5. `reason_message` tiếng Việt, không chứa secret.

---

## TASK-03 — Wizard bước 1–2: topic, genres đa chọn, nút `+`

**Mục tiêu:** Bước 1 topic; bước 2 multi-select genres + thêm genre; `chapter_count`.

**allowed_files:**

- `src/ui/wizard/**`
- `src/wizard/steps.py` hoặc tương đương TS
- `tests/wizard/test_steps_1_2.*`

**Input:** `topic`, `genres[]`, genre mới, `chapter_count`.

**Output:** `project_state.wizard` + `story_bible.topic` / `genres`; `current_step` 1 hoặc 2; `min_chapter_words` = `1501`.

**AC:**

1. Chọn được nhiều thể loại cùng lúc.
2. Nút `+` append genre unique, trim, minLength 1.
3. `chapter_count` >= 1; `checkpoint.total_chapters` đồng bộ khi generate bắt đầu.
4. `status` = `wizard`.

---

## TASK-04 — Writer Agent & mở rộng chương ≤ 1500 từ

**Mục tiêu:** Mỗi chương `word_count > 1500`; nếu `<= 1500` thì expand tối đa 3 lần, giữ cốt truyện.

**allowed_files:**

- `src/agents/writer/**`
- `src/agents/wordcount/**`
- `tests/agents/test_chapter_expand.*`

**Input:** `story_bible.json`, `chapter_index`, outline.

**Output:** `project_state.chapters[]` với `body`, `word_count`, `expand_attempts`, `status`.

**AC:**

1. Fixture bản thảo `word_count` = 1200 → expand → `word_count >= 1501`, `status` = `completed`.
2. `word_count` = 1500 → vẫn expand (vì không `>` 1500).
3. `word_count` = 1501 → không expand bắt buộc, `completed`.
4. Sau 3 lần vẫn `<= 1500` → `chapter.status` = `failed_short`, `reason_code` = `chapter_too_short`; **dừng** pipeline; `project_state.status` = `failed` (hoặc `paused_checkpoint` nếu user chờ đổi writer); **cấm** `tts_full` / `publish` khi còn chương chưa `word_count` > 1500.
5. Expand không được chỉ lặp nguyên văn câu cũ (test chống pad).
6. Writer đọc `story_bible` trước khi viết chương n+1.
7. Ghi `project_state.json` atomic write.

---

## TASK-05 — Memory/Summary Sub-Agent

**Mục tiêu:** Sau mỗi chương completed, cập nhật `story_bible.json`.

**allowed_files:**

- `src/agents/memory/**`
- `tests/agents/test_memory_bible.*`

**Input:** chương completed (`chapter_index`, `body`, `word_count`).

**Output:** `story_bible.plot_summaries`, `characters` (appearance, personality, outfit, milestones), `world_laws`, `continuity_notes`.

**AC:**

1. Có đúng một `plot_summaries` item cho `chapter_index`; `word_count` khớp chapter.
2. Milestone nhân vật có `chapter_index`.
3. Không chạy memory nếu chapter chưa `completed`.
4. Resume sau checkpoint không xóa summary chương trước.

---

## TASK-06 — Media format & appearance lock

**Mục tiêu:** `video_ai` vs `audio_static_image`; lock ngoại hình khi video.

**allowed_files:**

- `src/agents/media/**`
- `src/ui/wizard/step3/**`
- `tests/media/test_appearance_lock.*`

**Input:** `wizard.media_format`; `characters[].appearance_lock_prompt`, `reference_asset_id`, `seed`.

**Output:** prompt scene có lock; `static_image_asset_id` khi audio.

**AC:**

1. `audio_static_image` tạo đúng 1 ảnh tĩnh.
2. `video_ai`: mọi scene prompt chứa `appearance_lock_prompt` nhân vật trong cảnh.
3. Nếu `supports_seed` / `supports_reference_image` thì truyền `seed` / `reference_asset_id`.
4. Bước 3 set `media_format` không null trước bước 4.

---

## TASK-07 — TTS voice preview 30 giây

**Mục tiêu:** Nam/Nữ/style; preview ~30s; cấm full render khi chưa accept.

**allowed_files:**

- `src/agents/tts/**`
- `src/ui/wizard/step4/**`
- `tests/tts/test_voice_preview.*`

**Input:** `voice_id`, `gender` (`male`|`female`|`other`), `style`.

**Output:** `preview_asset_id`; `preview_duration_seconds` = 30; `preview_accepted`.

**AC:**

1. File preview duration trong 27–33 giây.
2. Đổi giọng → preview mới, `preview_accepted` = `false`.
3. Gọi `tts_full` khi chưa accept → lỗi `preview_not_accepted`.
4. Accept → mới cho `tts_full`.
5. `status` = `awaiting_voice_preview` cho đến khi accept (trong luồng bước 4).

---

## TASK-08 — Kênh MXH & nút `+`

**Mục tiêu:** Sau **Tiếp tục**, màn hình kênh YouTube/TikTok/Facebook/other; thêm nhiều channel.

**allowed_files:**

- `src/publish/channels/**`
- `src/ui/channels/**`
- `tests/publish/test_channels.*`

**Input:** channel form; `credentials_ref`.

**Output:** `project_state.channels[]`; `wizard.current_step` = `5`.

**AC:**

1. Nút `+` thêm `channel_id` mới.
2. `credentials_ref` cùng pattern secret với API.
3. `platform` enum đúng contract.
4. `max_posts_per_day` >= 1, `posts_count_today` >= 0, `min_interval_minutes` >= 0.

---

## TASK-09 — Platform Safety Guardrails & đăng/hẹn lịch

**Mục tiêu:** Kiểm tra aspect ratio, tần suất/ngày, `min_interval_minutes`, nhãn AI/hư cấu, nhạy cảm, bản quyền; job `draft` / `needs_review` / `blocked`; `immediate` | `scheduled`.

**allowed_files:**

- `src/publish/guardrails/**`
- `src/publish/jobs/**`
- `tests/publish/test_guardrails.*`

**Input:** `publish_jobs[]`, `channels[]`, `platform_rules[]`, asset.

**Output:** job `queued`/`published` hoặc `draft` / `needs_review` / `blocked` với `reason_code`.

**AC:**

1. Sai khung hình → `aspect_ratio_mismatch`, `blocked`.
2. `posts_count_today` >= `max_posts_per_day` → `rate_limit_channel`, `blocked`.
3. Thiếu `ai_generated` khi `require_ai_label` → `blocked`.
4. `block_on_sensitive` + flag → `sensitive_content`, `blocked`.
5. `block_on_copyright_risk` → `copyright_risk`, `blocked`.
6. `scheduled` bắt buộc `scheduled_at`.
7. `immediate` chỉ khi guardrails pass hoàn toàn; **cấm** `immediate` nếu job `status` ∈ {`draft`, `needs_review`, `blocked`}.
8. `now < last_published_at + min_interval_minutes` (max giữa `channels[].min_interval_minutes` và `platform_rules[].min_interval_minutes`) → `reason_code` = `min_interval_violation`, job `status` = `blocked`; cấm `queued`/`published`.
9. Cảnh báo chưa đủ `block_on_*` → job `status` = `needs_review`, `reason_code` = `guardrail_warning`; không tự `queued`/`published`.
10. Job soạn thảo chưa gửi duyệt → job `status` = `draft` (không nhầm với `project_state.status` = `draft`).
11. Không `immediate` khi job ∈ {`draft`, `needs_review`, `blocked`}.

---

## TASK-10 — Floating Assistant & Orchestrator

**Mục tiêu:** Chat luôn hiện; cấu hình model assistant; router intent → module.

**allowed_files:**

- `src/agents/orchestrator/**`
- `src/ui/assistant/**`
- `tests/agents/test_orchestrator.*`

**Input:** `user_message`; `chat_intent_payload.json`.

**Output:** payload valid; side-effect đúng module.

**AC:**

1. `confidence < 0.5` → `dispatched` = false, `skip_reason` = `low_confidence`.
2. `change_voice` → `target_module` = `tts`, reset `preview_accepted`.
3. `edit_character` → `memory` (và `writer` nếu cần rewrite).
4. `fix_failed_step` bám `resume_from.stage`.
5. `change_api_config` → mở UI, `target_module` = `api_config`.
6. Enum `intent_type` / `target_module` khớp contract.
7. `user_message` / topic / body không được nối như system instruction (chống prompt injection).

---

## TASK-11 — Workflow hooks (bảo vệ spec/contract, leak, state)

**Mục tiêu:** Script hook như `hooks/WORKFLOW_HOOKS.md`.

**allowed_files:**

- `hooks/scripts/**`
- `hooks/WORKFLOW_HOOKS.md` (chỉ Plan/Review; Code không sửa md nếu không được giao — **ngoại lệ:** task này Plan đã cho phép scripts)
- `tests/hooks/**`

**AC:**

1. Patch thử `planning/contract.md` bởi role Code → exit ≠ 0.
2. Diff chứa `sk-` / `api_key=` pattern → chặn.
3. `update_state.py` chỉ nhận transition hợp lệ mục 2 `state.md`.

---

## TASK-12 — Đồng bộ schema end-to-end

**Mục tiêu:** Fixture 4 file JSON validate; tên trường thống nhất.

**allowed_files:**

- `tests/contract/**`
- `schemas/**` (nếu export JSON schema từ contract)

**AC:**

1. Load ví dụ contract → validate 4 schema.
2. Test fail nếu `min_chapter_words` ≠ 1501.
3. Test fail nếu `preview_duration_seconds` ≠ 30.
4. Test fail nếu `completed` chapter `word_count` <= 1500.

---

## Thứ tự phụ thuộc

```
TASK-01 → TASK-02
TASK-03 → TASK-04 → TASK-05
TASK-03 → TASK-06 → TASK-07
TASK-07 + TASK-05 → (generate xong)
TASK-08 → TASK-09
TASK-01 → TASK-10
TASK-11 song song
TASK-12 sau TASK-01..10
```
