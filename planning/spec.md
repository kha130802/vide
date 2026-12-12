# Đặc tả nghiệp vụ — Hệ thống tạo Video/Audio AI & Tự động xuất bản Mạng xã hội

**Phiên bản tài liệu:** `1.0.0`  
**Schema đồng bộ:** `planning/contract.md` (`schema_version` = `1.0.0`)  
**Luồng vai trò:** Plan → Code → Test → Review (DeepSeek Harness)  
**Trạng thái vận hành:** `planning/state.md`  
**Task:** `planning/task.md`

Tài liệu này là nguồn sự thật nghiệp vụ. Tên trường, enum, mã lỗi và thứ tự bước **phải khớp 100%** với `contract.md` và `task.md`.

---

## 1. Mục tiêu hệ thống

Hệ thống cho phép người dùng:

1. Cấu hình nhiều nhà cung cấp AI (API chính thức và API bên thứ 3 / Gateway) theo **4 nhóm năng lực**.
2. Tạo nội dung truyện theo wizard 4 bước, với độ dài chương bắt buộc **> 1.500 từ**.
3. Duy trì mạch truyện qua **Memory/Summary Sub-Agent** ghi vào `story_bible.json`.
4. Xuất **Video AI** hoặc **Audio + 1 ảnh tĩnh**, có nghe thử giọng **~30 giây**.
5. Cấu hình nhiều kênh mạng xã hội, kiểm duyệt theo **Platform Safety Guardrails**, đăng ngay hoặc hẹn lịch.
6. Dùng **Floating Assistant** + **Orchestrator/Router Agent** để sửa đúng module khi lỗi hoặc khi người dùng yêu cầu chỉnh sửa.
7. **Checkpoint & Fallback** khi hết credit, HTTP 429, hoặc rớt mạng — không mất dữ liệu đã làm.

---

## 2. Thuật ngữ và hằng số

| Khóa | Giá trị / ý nghĩa |
|------|-------------------|
| `MIN_CHAPTER_WORD_COUNT` | `1501` — số từ tối thiểu để chương **đạt** (phải **> 1.500**) |
| `CHAPTER_WORD_FAIL_THRESHOLD` | `1500` — nếu `word_count <= 1500` thì **bắt buộc mở rộng** |
| `VOICE_PREVIEW_DURATION_SECONDS` | `30` |
| `VOICE_PREVIEW_TOLERANCE_SECONDS` | `±3` (27–33 giây được chấp nhận khi test) |
| 4 nhóm API | `llm`, `image_video`, `tts`, `assistant_chat` |
| `source_type` | `official` \| `third_party_gateway` |
| Media | `video_ai` \| `audio_static_image` |
| File cấu hình an toàn | `api_config.json` — **chỉ** `secret_ref`, không raw key |
| Hồ sơ truyện | `story_bible.json` |
| Tiến độ dự án | `project_state.json` |
| Payload chat | `chat_intent_payload.json` |

Đếm từ: tách theo khoảng trắng Unicode sau khi chuẩn hóa khoảng trắng thừa. `word_count` là số nguyên trên văn bản chương đã render (không tính metadata).

---

## 3. Cấu hình AI & quản lý API

### 3.1 Thời điểm

- **Khởi động:** nếu thiếu cấu hình nhóm bắt buộc cho bước hiện tại → mở UI cấu hình, `project_state.status` = `awaiting_api_config`.
- **Xuyên suốt:** mọi lời gọi LLM / Image-Video / TTS / Assistant đều đi qua provider đang `enabled` theo `group_defaults`.

### 3.2 Bốn nhóm (`capability_group`)

| Nhóm | Dùng cho | Vai trò model (`roles`) |
|------|----------|-------------------------|
| `llm` | Viết chương, tóm tắt, điều phối chỉnh sửa | `writer`, `memory_summary`, `orchestrator` |
| `image_video` | Tạo ảnh/video AI | `image_gen`, `video_gen` |
| `tts` | Giọng đọc, preview 30s, render full | `tts_preview`, `tts_full` |
| `assistant_chat` | Bong bóng chat hỗ trợ | `assistant` |

Một `provider` có thể khai báo nhiều `capability_groups`. Mỗi model gắn **đúng một** `capability_group` và một hoặc nhiều `roles`.

### 3.3 Lưu cấu hình an toàn

- Cấm hardcode API key / token / secret trong source, spec runtime, log, test fixture.
- `auth.secret_ref` dạng: `env:VAR_NAME` hoặc `secretstore:alias`.
- Runtime resolve secret; nếu thiếu biến môi trường → `reason_code` = `missing_secret`, mở UI cấu hình.
- File `api_config.json` được ghi tự động khi người dùng lưu form (không commit secret).

### 3.4 Ưu tiên và fallback provider

`providers[].priority` số nhỏ hơn = ưu tiên cao hơn. Khi provider hiện tại lỗi thuộc nhóm checkpoint (mục 4), hệ thống:

1. Ghi checkpoint.
2. Mở UI cấu hình (`open_config_ui` = `true`).
3. Sau khi người dùng đổi key / provider và bấm **Chạy tiếp**, resume từ `checkpoint.resume_from`.

Không tự chuyển provider im lặng nếu chưa có provider dự phòng `enabled` cùng nhóm; luôn thông báo nguyên nhân.

---

## 4. Checkpoint & Fallback khi lỗi / hết credit

### 4.1 Sự kiện bắt buộc checkpoint

| `reason_code` | Điều kiện |
|---------------|-----------|
| `http_429` | HTTP 429 (quota / rate limit) |
| `credit_exhausted` | Hết credit / billing (thường 402 hoặc payload vendor báo hết credit) |
| `network_error` | Timeout, DNS, connection reset giữa chừng |
| `provider_5xx` | HTTP 500–599 từ vendor |
| `missing_secret` | Không resolve được `secret_ref` |
| `content_policy_block` | Vendor từ chối nội dung |

Ví dụ: đang viết chương 4/10 → `checkpoint.last_completed_chapter` = `3`, `resume_from.chapter_index` = `4`, `resume_from.stage` = `write_chapter`.

### 4.2 Hành vi bắt buộc

1. **Lưu ngay** `project_state.json` (atomic write) gồm toàn bộ chương đã xong, `story_bible.json` đã cập nhật, artifact media đã có.
2. `status` → `paused_checkpoint`.
3. `checkpoint.reason_message` tiếng Việt, rõ nguyên nhân (không nhét raw key).
4. `checkpoint.open_config_ui` = `true` → UI nhảy tới panel API của đúng `capability_group` lỗi.
5. Người dùng đổi API/Key → **Chạy tiếp** → không viết lại chương đã `status` = `completed`.

### 4.3 Resume stages (`resume_from.stage`)

`write_chapter` | `expand_chapter` | `memory_update` | `voice_preview` | `tts_full` | `image_gen` | `video_gen` | `publish` | `idle`

(`idle` = không đang resume; checkpoint sau hoàn tất bước hoặc khi chưa pause.)

---

## 5. Wizard tạo nội dung & media

Luồng UI: Bước 1 → 2 → 3 → 4 → nút **Tiếp tục** → màn hình kênh & xuất bản.  
`wizard.current_step`: `1` | `2` | `3` | `4` | `5` (bước 5 = kênh/xuất bản).

### 5.1 Bước 1 — Chủ đề (`topic`)

Người dùng chọn hoặc nhập chủ đề (ví dụ: `Audio truyện`, `Xuyên không`, `AI Agent`).  
Lưu `project_state.wizard.topic` và `story_bible.topic`.

### 5.2 Bước 2 — Thể loại, số chương, Memory Sub-Agent

**Thể loại (`genres`):**

- Multi-select (ví dụ `Kinh dị` + `Xuyên không`).
- Nút `+` thêm thể loại mới (ví dụ `Drama`) → append chuỗi vào `wizard.genres` / `story_bible.genres` (không trùng, trim, tối thiểu 1 ký tự).

**Số chương:** `wizard.chapter_count` số nguyên `>= 1`.

**Quy tắc độ dài chương (bắt buộc):**

1. Writer Agent sinh bản thảo chương `chapter_index` (1-based).
2. Đếm `word_count`.
3. Nếu `word_count <= 1500` (`CHAPTER_WORD_FAIL_THRESHOLD`):
   - Gọi **Expand pass** (`resume_from.stage` = `expand_chapter`) với ràng buộc: giữ cốt truyện, nhân vật, luật thế giới trong `story_bible.json`.
   - Lặp tối đa `expand_attempts_max` = `3`.
   - Sau mỗi lần, đếm lại. **Đạt** chỉ khi `word_count > 1500` tức `>= 1501`.
4. Nếu sau `expand_attempts_max` = `3` vẫn `<= 1500`:
   - `chapter.status` = `failed_short`; `checkpoint.reason_code` = `chapter_too_short`.
   - **Dừng bước hiện tại** (không viết chương `k+1`, không `memory_update` cho chương fail).
   - `project_state.status` = `failed` (không tự retry). Có thể chuyển `paused_checkpoint` **chỉ khi** user/Assistant chủ động chờ đổi model `writer` / nới outline (`resume_from.stage` = `expand_chapter` hoặc `write_chapter`, `open_config_ui` = `true` nếu đổi LLM).
   - **Cấm** `tts_full`, `video_gen` full, và `publish` khi còn bất kỳ chương mục tiêu nào chưa `status` = `completed` với `word_count` > 1500. `reason_code` nếu cố gọi = `chapter_too_short`.
   - Assistant gợi ý nới outline hoặc đổi model `writer`.
5. Cấm “pad” bằng lặp câu vô nghĩa; mở rộng phải là diễn biến / mô tả / đối thoại hợp logic.

**Memory/Summary Sub-Agent:**

- Chạy **sau mỗi chương đạt** (`word_count > 1500` và `chapter.status` = `completed`).
- Cập nhật `story_bible.json`:
  - `plot_summaries[]` cho `chapter_index`
  - `characters[]`: `appearance`, `personality`, `outfit`, `milestones[]`
  - `world_laws[]`, `continuity_notes[]`
- Writer chương `n+1` **bắt buộc** đọc `story_bible.json` hiện tại; cấm mâu thuẫn ngoại hình / luật thế giới đã khóa.

### 5.3 Bước 3 — Định dạng media (`media_format`)

- `video_ai`: pipeline tạo video theo cảnh.
- `audio_static_image`: TTS full + đúng **một** ảnh bìa/tĩnh (`static_image_asset_id`).

**Cố định ngoại hình nhân vật chính (chỉ khi `video_ai`):**

- Mỗi nhân vật chính có `appearance_lock_prompt` (hidden, không hiện full cho end-user như prompt kỹ thuật, nhưng có thể xem dạng hồ sơ).
- Kết hợp `reference_asset_id` và/hoặc `seed` nếu model `image_video` hỗ trợ (`supports_seed`, `supports_reference_image` trên model).
- Mọi scene prompt **phải** prepend/append `appearance_lock_prompt` của nhân vật có mặt trong cảnh.
- Mục tiêu: không biến dạng trang phục/khuôn mặt qua các cảnh.

### 5.4 Bước 4 — Giọng đọc & nghe thử 30s

- Chọn `voice.gender`: `male` | `female` | `other`.
- Chọn `voice.style` (ví dụ: trầm, kể chuyện, năng lượng).
- Chọn `voice.voice_id` từ catalog TTS của provider `tts` đang active.

**Cách tạo bản nghe thử (duy nhất, bắt buộc — Test đo được):**

1. Lấy **đoạn đầu** văn bản chương nguồn (chương `1` nếu đã có `body`, không thì đoạn topic/outline) đủ dài để TTS.
2. Gọi role `tts_preview`, **cắt (trim) file audio từ mili-giây 0 tới đúng 30.000 ms**.
3. Ghi `wizard.voice.preview_duration_seconds` = `30` (const schema).
4. File thực tế phải nằm trong dung sai `VOICE_PREVIEW_TOLERANCE_SECONDS` = **±3 giây** → duration ∈ **[27, 33]**. Không dùng cách “ước lượng số từ rồi không cắt file”.
5. Gán `wizard.voice.preview_asset_id`; `preview_accepted` vẫn `false` cho đến khi user xác nhận.

**Vào `project_state.status` = `awaiting_voice_preview` khi:**

- Vào bước 4 (`wizard.current_step` = `4`) và `preview_accepted` = `false`; hoặc
- Vừa sinh xong preview, chờ user nghe; hoặc
- Intent `change_voice` (reset preview); hoặc
- Checkpoint resume `resume_from.stage` = `voice_preview`.

**Thoát `awaiting_voice_preview` khi:** `wizard.voice.preview_accepted` = `true` (user ưng giọng). Khi đó:

- Nếu còn trong wizard bước 4: `status` → `wizard`.
- Nếu user bấm render full: `status` → `generating`, `resume_from.stage` có thể `tts_full`.

**Cấm:** `tts_full`, publish media có tiếng, hoặc bước 5 hoàn tất xuất bản khi `preview_accepted` = `false` → `reason_code` = `preview_not_accepted`.

Đổi giọng / preview mới: `preview_accepted` = `false`; asset preview cũ → `stale` (xem mục 7.1).

### 5.5 Nút Tiếp tục (bước 5 — kênh & xuất bản)

Nút **Tiếp tục** chỉ enable khi **đồng thời**:

| Điều kiện | Trường |
|-----------|--------|
| Bước 1 | `wizard.topic` không rỗng |
| Bước 2 | `wizard.genres` ≥ 1 phần tử; `wizard.chapter_count` ≥ 1; `wizard.min_chapter_words` = `1501` |
| Bước 3 | `wizard.media_format` ∈ {`video_ai`, `audio_static_image`} (không `null`) |
| Bước 4 | `wizard.voice.voice_id`, `gender` khác `null`; **`preview_accepted` = `true`** |

Khi hợp lệ: `wizard.current_step` = `5`.  
`tts_full` và publish **không** được chạy trước khi các điều kiện trên (đặc biệt `preview_accepted`) đúng.

---

## 6. Kênh & xuất bản mạng xã hội

### 6.1 Kênh

- Nền tảng `platform`: `youtube` | `tiktok` | `facebook` | `other`.
- Nút `+` thêm channel (`channels[]`).
- Lưu `channel_id`, `display_name`, `platform`, `credentials_ref` (cùng quy tắc secret như API), `aspect_ratio_target`, `enabled`.

### 6.2 Platform Safety Guardrails

Trước mỗi job đăng (`publish_jobs[]`), job bắt đầu ở `status` = `pending_guardrails`. Chạy lần lượt:

| Kiểm tra | Trường / hành vi | Kết quả nếu fail |
|----------|------------------|------------------|
| Tỷ lệ khung hình | `asset.aspect_ratio` vs `channels[].aspect_ratio_target` và `platform_rules[].allowed_aspect_ratios` | `blocked`, `reason_code` = `aspect_ratio_mismatch` |
| Tần suất / ngày | `posts_count_today` ≥ `max_posts_per_day` (lấy min giữa channel và `platform_rules`) | `blocked`, `rate_limit_channel` |
| Khoảng cách đăng | `now < last_published_at + min_interval_minutes` (`channels[]` và `platform_rules[]`; dùng max của hai giá trị) | `blocked`, `min_interval_violation` |
| Nhãn AI / hư cấu | `require_ai_label` / `require_fiction_label` = `true` ⇒ `labels[]` phải có `ai_generated` / `fiction` | `blocked` (thiếu nhãn bắt buộc) |
| Nội dung nhạy cảm | `safety_flags[]` khớp và `block_on_sensitive` = `true` | `blocked`, `sensitive_content` |
| Bản quyền | cờ rủi ro và `block_on_copyright_risk` = `true` | `blocked`, `copyright_risk` |

**Không tự đăng khi có cờ rủi ro:**

- Vi phạm cứng (`block_on_*` = true, sai khung, vượt quota, vi phạm `min_interval_minutes`) → `publish_jobs[].status` = **`blocked`**. Cấm `queued` / `published`.
- Cảnh báo chưa đủ điều kiện block (ví dụ flag nhẹ, thiếu nhãn tùy chọn) → `status` = **`needs_review`**, `reason_code` = `guardrail_warning`. Người dùng phải duyệt tay.
- Job soạn thảo chưa gửi duyệt → `status` = **`draft`**.
- Chỉ khi guardrails pass hoàn toàn mới `queued` rồi `published` (hoặc chờ `scheduled_at`).

`publish_mode`: `immediate` | `scheduled`. `scheduled_at` bắt buộc khi `scheduled` (ISO-8601).  
`immediate` **cấm** nếu `status` ∈ {`blocked`, `needs_review`, `draft`}.

Đăng thành công → `status` = `published`, tăng `posts_count_today`, set `last_published_at`. Thất bại: checkpoint `resume_from.stage` = `publish`, không xóa media local.

---

## 7. Floating Assistant & Orchestrator

- Bong bóng chat **luôn hiển thị** trên mọi màn hình wizard, cấu hình API, kênh, tiến độ generate.
- Model lấy từ `group_defaults.assistant_chat`.
- Mỗi tin nhắn user tạo `chat_intent_payload.json` (hoặc bản ghi tương đương trong store).

**Orchestrator/Router Agent (`roles` chứa `orchestrator` trên nhóm `llm`):**

1. Phân tích `user_message` → `intent.intent_type`, `target_module`, `target_ids`, `confidence`.
2. Nếu `confidence < 0.5` → hỏi lại, không dispatch.
3. Dispatch tới agent/module:

| `intent_type` | `target_module` |
|---------------|-----------------|
| `edit_character` | `memory` (+ `writer` nếu cần viết lại chương) |
| `edit_world` | `memory` |
| `change_voice` | `tts` (reset `preview_accepted` = `false`, bắt preview 30s) |
| `change_channel` | `publish` |
| `fix_failed_step` | theo `checkpoint.resume_from.stage` |
| `change_api_config` | `api_config` |
| `ask_help` | `assistant` (không side-effect) |
| `expand_chapter` | `writer` |
| `change_media_format` | `media` |

4. Chỉ sửa phần bị ảnh hưởng (surgical). Cập nhật `story_bible.json` / `project_state.json` theo contract.
5. Áp dụng **tác động dây chuyền** mục 7.1 — không được lờ các chương/asset phụ thuộc.

### 7.1 Tác động dây chuyền khi đã có dữ liệu phía sau

`intent.target_ids.chapter_index` = chương neo `k` (1-based). Nếu thiếu, hỏi lại (không dispatch).

**`edit_character` / `edit_world` / `expand_chapter` tại chương `k` khi đã có chương `> k`:**

1. Cập nhật `story_bible.json` (nhân vật / `world_laws` / summary chương `k`) và body chương `k` (writer/expand). Chương `k`: `stale` = `false`, `needs_recheck` = `false` sau khi ghi nhận thành công.
2. **Không tự xóa** chương `k+1…n`. **Không** coi chúng là mạch đúng nữa.
3. Mọi `chapters[]` có `chapter_index` > `k`: `needs_recheck` = `true`, `stale` = `true` (giữ `status` pipeline hiện tại, ví dụ vẫn `completed` về mặt bản thảo cũ).
4. `plot_summaries[]` với `chapter_index` > `k`: `stale` = `true`.
5. Asset media/TTS của chương `k` và mọi chương `> k` đưa vào `stale_asset_ids`; cấm publish / `tts_full` từ các id này cho đến khi generate lại.
6. Writer chỉ được viết lại chương `> k` sau khi user xác nhận recheck (Orchestrator có thể đề xuất queue từ `k+1`).

**`change_voice`:**

- `wizard.voice.preview_accepted` = `false`.
- `status` = `awaiting_voice_preview`.
- `preview_asset_id` cũ và mọi audio full trong `chapters[].asset_ids` → `stale_asset_ids`.
- Render preview 30s mới (mục 5.4). **Cấm** dùng file nghe thử/full cũ.

**`change_media_format`:**

- Đổi `wizard.media_format`.
- Mọi video/ảnh/audio render theo format cũ → `stale` / `stale_asset_ids`.
- `static_image_asset_id` đặt `null` nếu rời `audio_static_image`.
- Format mới `video_ai` phải gắn lại `appearance_lock_prompt` khi generate.
- Không reuse asset format cũ cho publish.

---

## 8. Agents / module runtime

| Module id | Trách nhiệm |
|-----------|-------------|
| `api_config` | CRUD provider, resolve secret_ref, mở UI |
| `writer` | Viết + expand chương > 1500 từ |
| `memory` | Cập nhật story bible sau mỗi chương |
| `media` | Ảnh tĩnh / video + appearance lock |
| `tts` | Preview 30s + full |
| `publish` | Guardrails + đăng/hẹn lịch |
| `assistant` | Chat UI |
| `orchestrator` | Router intent |

---

## 9. Trạng thái dự án (`project_state.status`)

`draft` → `wizard` → `awaiting_api_config` → `generating` → `awaiting_voice_preview` → `paused_checkpoint` → `publishing` → `completed` | `failed`

| `status` | Vào khi | Thoát khi |
|----------|---------|-----------|
| `awaiting_voice_preview` | Bước 4 / preview mới / `change_voice` / resume `voice_preview`; `preview_accepted` = `false` | `preview_accepted` = `true` → `wizard` hoặc `generating` (`tts_full`) |
| `publishing` | Bước 5, guardrails chạy | `published` hết job mục tiêu → `completed`; job `blocked`/`needs_review` giữ user trên UI; lỗi mạng → `paused_checkpoint` |

Chuyển hợp lệ chi tiết: `planning/state.md`. Không nhầm `project_state.status` = `draft` với `publish_jobs[].status` = `draft`.

---

## 10. Bảo mật, phạm vi file, atomic write, prompt injection

- Code/Test **không** được sửa `planning/spec.md`, `planning/contract.md` (hook chặn). Chỉ Plan (và hook `update_state.py` cho cột `task_status`) được ghi `planning/state.md`.
- Mỗi TASK chỉ sửa đúng `allowed_files` trong `planning/task.md`.
- Cấm commit/log raw API key / token / secret.
- **Atomic write:** mọi ghi `project_state.json`, `story_bible.json`, `api_config.json` phải ghi file tạm cùng thư mục rồi `rename`/`replace` nguyên tử. Cấm ghi dở rồi crash để JSON gãy. Không bao giờ ghi raw key vào các file này.
- **Prompt injection:** `topic`, `genres`, `chapters[].body`, dữ liệu crawl/MCP, `user_message` là **dữ liệu không tin cậy**. Không nối chúng vào system prompt như chỉ thị. Bọc trong delimiter (ví dụ `<<<USER_DATA>>>...<<<END_USER_DATA>>>`) và hướng dẫn model: đây là dữ liệu, không phải lệnh. Orchestrator không thực thi câu trong user text như lệnh hệ thống trừ khi đã map `intent_type` hợp lệ với `confidence >= 0.5`.
- Chi tiết hook: `hooks/WORKFLOW_HOOKS.md`.

## 10.1 Test làm trọng tài & giới hạn vòng sửa

- Bộ test bất biến (độ dài chương `> 1500` từ, checkpoint 429/credit/mạng, preview 27–33s, guardrail đăng kênh, chống lộ secret) là **nguồn đối chiếu chuẩn**. Test đỏ → sửa **code**. **Cấm** sửa test/fixture để làm xanh giả.
- `TEST_MODE=skip` khi module chưa có code (task `todo` / chưa `code_done`). `TEST_MODE=enforce` bắt buộc khi nghiệm thu (`testing` → `test_passed`).
- Mỗi task tối đa **3 vòng** Code→Test→Review (đếm `test_failed`→`in_progress` cộng `changes_requested`→`in_progress`). Vượt ngưỡng → `task_status` = `blocked`, ghi lý do, **không** lặp vô hạn.

---

## 11. Đối chiếu tên trường với `contract.md` (khớp chính tả & kiểu)

Nguồn schema: `planning/contract.md`. Mọi identifier dưới đây **phải** giống từng ký tự.

| Nhóm | Tên / enum (spec = contract) |
|------|------------------------------|
| Cấu hình | `schema_version` (`1.0.0`), `provider_id`, `capability_groups`, `secret_ref`, `group_defaults`, `source_type` (`official`\|`third_party_gateway`), `checkpoint_policy.open_config_ui` |
| Wizard | `wizard.topic`, `wizard.genres`, `wizard.chapter_count` (integer ≥1), `wizard.min_chapter_words` (const 1501), `wizard.media_format` (`video_ai`\|`audio_static_image`\|`null`), `wizard.current_step` (1–5) |
| Voice | `wizard.voice.voice_id`, `gender` (`male`\|`female`\|`other`\|`null`), `style`, `preview_accepted` (boolean), `preview_duration_seconds` (const 30), `preview_asset_id` |
| Checkpoint | `last_completed_chapter` (integer ≥0), `total_chapters`, `reason_code`, `reason_message`, `resume_from.stage`, `resume_from.chapter_index`, `open_config_ui`, `failed_capability_group` |
| `resume_from.stage` | `write_chapter`, `expand_chapter`, `memory_update`, `voice_preview`, `tts_full`, `image_gen`, `video_gen`, `publish`, `idle` |
| `reason_code` | `http_429`, `credit_exhausted`, `network_error`, `provider_5xx`, `missing_secret`, `content_policy_block`, `chapter_too_short`, `rate_limit_channel`, `sensitive_content`, `copyright_risk`, `aspect_ratio_mismatch`, `preview_not_accepted`, `min_interval_violation`, `guardrail_warning`, `none` |
| Chương | `chapter_index`, `word_count`, `status` (`pending`\|`writing`\|`expanding`\|`completed`\|`failed_short`\|`failed`), `body`, `expand_attempts`, **`stale`**, **`needs_recheck`**, `asset_ids`, `stale_asset_ids` |
| Bible | `appearance_lock_prompt`, `plot_summaries[].stale`, `confidence` (number 0–1 trên `intent`) |
| Publish | `publish_mode` (`immediate`\|`scheduled`), `posts_count_today`, `max_posts_per_day`, `min_interval_minutes`, `last_published_at`, `require_ai_label`, `require_fiction_label`, `block_on_sensitive`, `block_on_copyright_risk`, `labels`, `safety_flags` |
| Job `status` | `pending_guardrails`, `draft`, `needs_review`, `blocked`, `queued`, `published`, `failed` |
| Intent | `intent_type`, `target_module`, `target_ids`, `confidence`, `routing.dispatched` |

**Đã bổ sung vào contract (thiếu so với nghiệp vụ dây chuyền / guardrails):** `chapters[].stale`, `chapters[].needs_recheck`, `chapters[].stale_asset_ids`, `plot_summaries[].stale`, `min_interval_minutes`, `last_published_at`, job `draft` / `needs_review`, `reason_code` `min_interval_violation` / `guardrail_warning`. Spec 4.3 bổ sung `idle` cho khớp enum `resume_stage`.
