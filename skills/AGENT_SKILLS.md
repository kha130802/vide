# AGENT_SKILLS — Code, Test, Review

**schema_version:** `1.0.0`  
Áp dụng khi thực thi task trong `planning/task.md`. Tuân thủ `planning/spec.md` + `planning/contract.md` (chỉ đọc). Cập nhật `planning/state.md` qua hook, không sửa tay lung tung.

---

## Quy tắc chung mọi vai trò

1. Đọc `allowed_files` của TASK-xx trước khi đụng file — ngoài danh sách = cấm.
2. Không hardcode secret; fixture dùng `secret_ref` = `env:TEST_API_KEY`. Atomic write JSON.
3. Enum, tên trường, `reason_code` copy đúng contract — không alias (`llm_group` ≠ `llm`).
4. `word_count > 1500` nghĩa là `>= 1501`. `1500` là **fail**.
5. Preview giọng = 30 giây (±3 khi đo file) ∈ [27, 33].
6. Không sửa `planning/spec.md`, `planning/contract.md`. `planning/state.md` chỉ qua `update_state.py`.
7. **Test là trọng tài:** test bất biến đỏ thì sửa code. Cấm sửa test/fixture để lách. `TEST_MODE=skip` khi chưa có code; `enforce` lúc nghiệm thu.
8. Tối đa 3 vòng Code–Test–Review; quá → `blocked` + lý do.
9. Tách dữ liệu user (`topic`, `genres`, body, crawl/MCP, `user_message`) khỏi system prompt (delimiter, không tin là lệnh).

---

## Code

### Cách làm

1. Set task `todo` → `in_progress` (`hooks/scripts/update_state.py`).
2. Implement đúng AC, tối thiểu code.
3. Atomic write JSON state/bible/config.
4. Map lỗi HTTP:
   - 429 → `http_429`
   - 402 hoặc body hết credit → `credit_exhausted`
   - timeout/connection → `network_error`
   - 5xx → `provider_5xx`
5. Writer: sau generate, đếm từ; nếu `<= 1500` gọi expand, tăng `expand_attempts`, `status` = `expanding` rồi `completed` hoặc `failed_short`. Sau 3 lần fail: dừng pipeline, `project_state.status` = `failed` (hoặc `paused_checkpoint` chờ đổi writer); cấm `tts_full`/`publish`.
6. TTS full gate: `if not preview_accepted: raise PreviewNotAccepted`.
7. Orchestrator: `confidence < 0.5` không dispatch.
8. Khi xong: `in_progress` → `code_done`.

### Cấm

- Sửa file ngoài `allowed_files`.
- Lưu API key vào repo.
- Resume đè chương `completed`.
- Render video/audio full trước khi `preview_accepted`.
- Sửa test để làm xanh khi AC spec/contract chưa đạt.
- Nối user/crawl text vào system prompt như lệnh.

---

## Test

### Cách làm

1. `code_done` → `testing`.
2. Dùng mock provider, không gọi mạng thật trừ khi task yêu cầu.
3. Fixture JSON **phải** `schema_version` = `1.0.0`.
4. Kết thúc: `test_passed` hoặc `test_failed` + log. Không skip case bất biến khi `TEST_MODE=enforce`.
5. Guardrail: thêm `min_interval_violation`, `needs_review` / `draft` / `blocked`.
6. `failed_short`: assert chặn `tts_full` và publish.

### Case bắt buộc (nhóm)

#### A. Chương ≤ 1500 từ phải mở rộng thành > 1500

| Case | Input `word_count` | Kỳ vọng |
|------|--------------------|---------|
| T-WORD-01 | 800 | sau expand `>= 1501`, `completed` |
| T-WORD-02 | 1500 | expand bắt buộc, `>= 1501` |
| T-WORD-03 | 1501 | không bắt buộc expand |
| T-WORD-04 | 1499 × 3 lần expand fail | `failed_short`, `chapter_too_short` |
| T-WORD-05 | expand | body không phải copy-paste lặp 100% câu gốc |

#### B. Mock hết credit / HTTP 429

| Case | Mock | Kỳ vọng |
|------|------|---------|
| T-CP-01 | HTTP 429 ở chương 4/10 | `paused_checkpoint`, `last_completed_chapter`=3, `resume_from.chapter_index`=4, `stage`=`write_chapter`, `reason_code`=`http_429`, `open_config_ui`=true |
| T-CP-02 | credit exhausted | `reason_code`=`credit_exhausted`; chương 1–3 còn `completed` |
| T-CP-03 | network drop lúc `memory_update` | `resume_from.stage`=`memory_update` |
| T-CP-04 | resume sau đổi `secret_ref` | tiếp chương 4, không xóa bible cũ |

#### C. Nghe thử giọng 30s

| Case | Kỳ vọng |
|------|---------|
| T-TTS-01 | duration ∈ [27, 33] |
| T-TTS-02 | `preview_duration_seconds` field = 30 |
| T-TTS-03 | đổi `voice_id` → `preview_accepted`=false, asset mới |
| T-TTS-04 | `tts_full` khi chưa accept → `preview_not_accepted` |
| T-TTS-05 | `gender` ∈ male/female/other |

#### D. Khác

- Genres multi-select + `+`.
- Guardrails: aspect, rate, `min_interval_minutes`, labels, sensitive, copyright, `draft`/`needs_review`/`blocked`.
- Orchestrator mapping bảng spec mục 7.
- `secret_ref` pattern; file không chứa `sk-` raw.

---

## Review

Checklist findings: `blocker` | `major` | `minor`.

`in_review` → `changes_requested` nếu có **blocker hoặc major**.  
`approved` chỉ khi 0 blocker, 0 major.

### Blocker

- [ ] Chương `completed` với `word_count <= 1500`
- [ ] Không checkpoint khi 429/credit/network
- [ ] Resume làm mất dữ liệu chương trước
- [ ] Raw API key trong source/fixture/log
- [ ] `tts_full` bỏ qua preview
- [ ] Code sửa `planning/spec.md` hoặc `planning/contract.md`
- [ ] Sai tên trường so với contract (ví dụ `wordCount` thay `word_count`)
- [ ] Guardrails có thể đăng khi vi phạm `block_on_*` / `min_interval_minutes` / job `needs_review` hoặc `draft`
- [ ] `failed_short` vẫn cho `tts_full` hoặc publish
- [ ] Sửa test để lách AC bất biến

### Major

- [ ] `open_config_ui` không mở đúng `failed_capability_group`
- [ ] Memory không cập nhật sau chương completed
- [ ] Video AI thiếu `appearance_lock_prompt`
- [ ] `confidence < 0.5` vẫn dispatch
- [ ] `scheduled` thiếu `scheduled_at`
- [ ] `min_chapter_words` khác 1501
- [ ] Expand pad nội dung vô nghĩa (lặp câu)
- [ ] Thiếu unique genres / channel_id

### Minor

- [ ] Copy UI chưa rõ nguyên nhân 429
- [ ] Thiếu trim genre
- [ ] Tolerance duration preview không document trong test
- [ ] Comment/code style

### Cách ghi finding

```
id: REV-TASK-04-01
severity: blocker
file: src/agents/writer/expand.py
ac: TASK-04 AC1
detail: completed với word_count=1500
```
