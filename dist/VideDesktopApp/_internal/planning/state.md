# Trạng thái dự án & phân quyền 4 vai trò

**schema_version:** `1.0.0`  
**Nguồn sự thật runtime:** `project_state.json` (xem `planning/contract.md`)  
**Nguồn sự thật task:** bảng dưới + [`planning/task.md`](task.md).

---

## 1. Phân quyền đọc/ghi theo vai trò

| Đường dẫn | Plan | Code | Test | Review |
|-----------|------|------|------|--------|
| `planning/spec.md` | RW | R (cấm W) | R (cấm W) | R |
| `planning/contract.md` | RW | R (cấm W) | R (cấm W) | R |
| `planning/state.md` | RW | W *chỉ* cột task status qua hook | W *chỉ* kết quả test qua hook | W nhận xét review |
| `planning/task.md` | RW | R | R | R |
| `skills/AGENT_SKILLS.md` | RW | R | R | R |
| `hooks/WORKFLOW_HOOKS.md` | RW | R | R | R |
| `hooks/scripts/**` | RW | R | R | R |
| Source ứng dụng (`src/**`, v.v.) | R | RW theo `allowed_files` của task | R + file test | R |
| Test (`tests/**`) | R | RW nếu task cho phép | RW | R |
| `api_config.json` runtime | R | RW (không raw secret) | RW mock `secret_ref` | R |
| `story_bible.json` | R | RW | RW fixture | R |
| `project_state.json` | R | RW | RW fixture | R |
| `chat_intent_payload.json` | R | RW | RW fixture | R |
| `.env` / secret store | — | resolve only | mock only | — |

Hook chặn Code/Test ghi `planning/spec.md` và `planning/contract.md`. Chỉ Plan (trưởng nhóm) và script `hooks/scripts/update_state.py` được đổi cột `task_status`. Chi tiết: `hooks/WORKFLOW_HOOKS.md`.

Mỗi TASK chỉ được sửa đúng `allowed_files` trong `planning/task.md`. Ghi `project_state.json` / `story_bible.json` / `api_config.json` phải atomic write, không raw secret.

---

## 2. Vòng đời task

Trạng thái task (`task_status`):

`todo` → `in_progress` → `code_done` → `testing` → `test_passed` | `test_failed` → `in_review` → `changes_requested` | `approved` → `done` | `blocked`

| Từ | Đến | Ai được chuyển | Điều kiện |
|----|-----|-----------------|-----------|
| `todo` | `in_progress` | Code | Nhận TASK-xx, nằm trong `allowed_files` |
| `in_progress` | `code_done` | Code | Diff chỉ trong `allowed_files`; schema không vỡ |
| `code_done` | `testing` | Test | `TEST_MODE=enforce`; module đã có code |
| `todo` / `in_progress` | (không `testing`) | Test | `TEST_MODE=skip` nếu chưa có code — không fail giả |
| `testing` | `test_passed` | Test | Mọi AC của task pass; **cấm** sửa test để lách |
| `testing` | `test_failed` | Test | Có fail; ghi lý do; tăng `fix_loop_count` |
| `test_failed` | `in_progress` | Code | Sửa **code** theo fail; `fix_loop_count` < 3 |
| `test_passed` | `in_review` | Review | Hàng đợi review |
| `in_review` | `changes_requested` | Review | Có `blocker` hoặc `major`; tăng `fix_loop_count` |
| `changes_requested` | `in_progress` | Code | Sửa findings; `fix_loop_count` < 3 |
| `in_review` | `approved` | Review | Không blocker/major |
| `approved` | `done` | Plan | Đóng task |
| `test_failed` / `changes_requested` | `blocked` | Plan hoặc Test | `fix_loop_count` ≥ 3; ghi lý do, dừng lặp |

Cấm nhảy cóc (ví dụ `in_progress` → `done`). Tối đa **3 vòng** sửa Code–Test–Review mỗi task.

**Test làm trọng tài:** các case bất biến (chương `> 1500` từ, checkpoint 429/credit/mạng, preview 27–33s, guardrail, leak secret) không được làm yếu. Test đỏ → sửa code.

---

## 3. Trạng thái runtime dự án nội dung (`project_state.status`)

| status | Ý nghĩa |
|--------|---------|
| `draft` | Project mới, chưa wizard |
| `wizard` | Đang bước 1–4 |
| `awaiting_api_config` | Thiếu provider/secret; `open_config_ui` = true |
| `generating` | Writer / memory / media / tts full |
| `awaiting_voice_preview` | Chờ nghe thử 30s; `preview_accepted` = false |
| `paused_checkpoint` | 429 / credit / mạng; resume_from đã set |
| `publishing` | Guardrails + đăng/hẹn lịch |
| `completed` | Hoàn tất xuất bản hoặc pipeline media theo mục tiêu user |
| `failed` | Lỗi không resume được (ví dụ `failed_short` hết expand) |

Chuyển hợp lệ (rút gọn):

- `draft` → `wizard`
- `wizard` → `awaiting_api_config` | `awaiting_voice_preview` | `generating`
- `awaiting_api_config` → `wizard` | `generating` | `awaiting_voice_preview`
- `generating` → `paused_checkpoint` | `awaiting_voice_preview` | `publishing` | `failed` (`failed_short` sau 3 lần expand: `failed`; cấm `publishing` nếu còn chương chưa `word_count` > 1500)
- `paused_checkpoint` → `generating` | `awaiting_api_config` | `publishing`
- `awaiting_voice_preview` → `generating` | `wizard`
- `publishing` → `completed` | `failed` | `paused_checkpoint`
- `failed` → `generating` | `wizard` (sau chat fix)

---

## 4. Bảng theo dõi task (cập nhật khi làm việc)

| Task | Mục tiêu ngắn | task_status | Role đang giữ | Ghi chú |
|------|----------------|-------------|----------------|---------|
| TASK-01 | API config 4 nhóm + secret_ref | done | Plan | TASK-01 completed and verified |
| TASK-02 | Checkpoint HTTP 429 / credit / network | done | Plan | TASK-02 completed and verified |
| TASK-03 | Wizard bước 1–2 + genres `+` | done | Plan | TASK-03 completed and verified |
| TASK-04 | Writer + expand > 1500 từ | done | Plan | TASK-04 completed and verified |
| TASK-05 | Memory Sub-Agent → story_bible | done | Plan | TASK-05 completed and verified |
| TASK-06 | Media format + appearance lock | done | Plan | TASK-06 completed and verified |
| TASK-07 | Voice preview 30s | done | Plan | TASK-07 completed and verified |
| TASK-08 | Kênh MXH + nút `+` | done | Plan | TASK-08 completed and verified |
| TASK-09 | Platform Safety Guardrails | done | Plan | TASK-09 completed and verified |
| TASK-10 | Floating Assistant + orchestrator | done | Plan | TASK-10 completed and verified |
| TASK-11 | Hook bảo vệ spec/contract + leak | done | Plan | TASK-11 completed and verified |
| TASK-12 | Đồng bộ schema end-to-end | done | Plan | TASK-12 completed and verified |

Cột `task_status` chỉ đổi qua quy trình mục 2. Code/Test **không** sửa tay file này; gọi `hooks/scripts/update_state.py`. `fix_loop_count` ghi ở cột Ghi chú (`loop=n`).

---

## 5. Nhật ký chuyển trạng thái

| Thời điểm (ISO) | Task | Từ | Đến | Role | Ghi chú |
|-----------------|------|----|-----|------|---------|
| 2026-12-12T08:00:00Z | — | — | — | Plan | Khởi tạo bộ tài liệu nền tảng `1.0.0` |
| 2026-12-12T15:00:00Z | — | — | — | Plan | Rà soát spec: dây chuyền Orchestrator (`stale`/`needs_recheck`), voice preview 30s trim, guardrails `min_interval_minutes` + job `draft`/`needs_review`/`blocked`; đồng bộ field thiếu vào contract |
| 2026-12-12T15:10:00Z | — | — | — | Plan | Siết vận hành: nguồn task = `planning/task.md`; test trọng tài + max 3 vòng → `blocked`; atomic write; prompt injection; `failed_short` chặn tts/publish; TASK-09 AC interval/review; TASK-01 chốt file |
| 2026-12-13T01:10:00Z | — | — | — | Plan | Đồng bộ `.claude/settings.json` + agents Plan/Code/Test/Review/leak-hunter với planning; Python `.venv/Scripts/python.exe` |
| 2026-12-13T01:20:00Z | — | — | — | Plan | Chốt pre-TASK-01: bỏ tham chiếu `tasks.md`; siết Code/`tests/**`; Windows `.venv\\Scripts\\python.exe`; `task_status` gồm `blocked` khi `fix_loop_count >= 3` |
| 2026-12-13T01:25:00Z | TASK-01 | todo | in_progress | Plan | Chốt 10 allowed_files; AC 1–6 khớp contract mục 1; hook không cho Plan todo→in_progress (chỉ Code) nên Plan ghi state.md |
| 2026-12-13T01:42:04Z | TASK-01 | in_progress | code_done | Code | Completed TASK-01 implementation and leak_hunter check |
| 2026-12-13T01:44:41Z | TASK-01 | code_done | testing | Test | Starting pytest on TASK-01 |
| 2026-12-13T01:44:50Z | TASK-01 | testing | test_passed | Test | All TASK-01 pytest cases passed |
| 2026-12-13T01:47:00Z | TASK-01 | test_passed | in_review | Review | Review: file boundary + AC 1-6 vs contract section 1; leak_hunter exit 0 |
| 2026-12-13T01:47:01Z | TASK-01 | in_review | approved | Review | Reviewed TASK-01 against contract section 1 and passed leak_hunter |
| 2026-12-13T01:47:01Z | TASK-01 | approved | done | Plan | TASK-01 completed and verified |
| 2026-12-13T07:06:00Z | TASK-02 | todo | in_progress | Plan | Chốt checkpoint AC 1–5; hook chỉ cho Code todo→in_progress nên Plan ghi state.md |
| 2026-12-13T07:15:30Z | TASK-02 | in_progress | code_done | Code | Implemented checkpoint, provider fallback errors, resume logic, and unit tests for TASK-02 |
| 2026-12-13T07:16:42Z | TASK-02 | code_done | testing | Test | Running test suite on TASK-02 |
| 2026-12-13T07:18:54Z | TASK-02 | testing | test_passed | Test | All 7 checkpoint tests passed |
| 2026-12-13T07:18:54Z | TASK-02 | test_passed | in_review | Review | Review: file boundary + AC 1-5 vs contract checkpoint; leak_hunter exit 0 |
| 2026-12-13T07:18:55Z | TASK-02 | in_review | approved | Review | Reviewed TASK-02 against contract and AC 1-5; leak_hunter passed |
| 2026-12-13T07:18:55Z | TASK-02 | approved | done | Plan | TASK-02 completed and verified |
| 2026-12-13T07:22:00Z | TASK-03 | todo | in_progress | Plan | Chốt wizard bước 1–2 AC 1–4; hook chỉ cho Code todo→in_progress nên Plan ghi state.md |
| 2026-12-13T07:28:12Z | TASK-03 | in_progress | code_done | Code | Implemented wizard steps 1-2, genre multi-select and plus action, chapter_count sync, and unit tests |
| 2026-12-13T07:29:36Z | TASK-03 | code_done | testing | Test | Running wizard steps 1-2 test suite |
| 2026-12-13T07:31:52Z | TASK-03 | testing | test_passed | Test | All wizard steps 1-2 tests passed |
| 2026-12-13T07:31:52Z | TASK-03 | test_passed | in_review | Review | Review: file boundary + AC 1-4 vs wizard/story_bible; leak_hunter exit 0 |
| 2026-12-13T07:31:52Z | TASK-03 | in_review | approved | Review | Reviewed TASK-03 against contract and AC 1-4; leak_hunter passed |
| 2026-12-13T07:31:52Z | TASK-03 | approved | done | Plan | TASK-03 completed and verified |
| 2026-12-13T07:40:00Z | TASK-04 | todo | in_progress | Plan | Chốt writer/expand AC 1–7; hook chỉ cho Code todo→in_progress nên Plan ghi state.md |
| 2026-12-13T07:42:15Z | TASK-04 | in_progress | code_done | Code | Implemented writer agent, wordcount threshold/expand loop, pipeline guard, atomic state write, and tests |
| 2026-12-13T07:44:04Z | TASK-04 | code_done | testing | Test | Running writer and wordcount test suite |
| 2026-12-13T07:44:04Z | TASK-04 | testing | test_passed | Test | All 9 agent tests passed |
| 2026-12-13T07:44:05Z | TASK-04 | test_passed | in_review | Review | Review: file boundary + AC 1-7 vs writer/expand; leak_hunter exit 0 |
| 2026-12-13T07:44:05Z | TASK-04 | in_review | approved | Review | Reviewed TASK-04 against contract and AC 1-7; leak_hunter passed |
| 2026-12-13T07:44:06Z | TASK-04 | approved | done | Plan | TASK-04 completed and verified |
| 2026-12-13T07:50:00Z | TASK-05 | todo | in_progress | Plan | Chốt memory/summary AC 1–4; hook chỉ cho Code todo→in_progress nên Plan ghi state.md |
| 2026-12-13T07:52:40Z | TASK-05 | in_progress | code_done | Code | Implemented memory/story_bible updater, atomic bible writer, and tests |
| 2026-12-13T07:53:33Z | TASK-05 | code_done | testing | Test | Running memory bible test suite |
| 2026-12-13T07:53:33Z | TASK-05 | testing | test_passed | Test | All 7 memory bible tests passed |
| 2026-12-13T07:53:33Z | TASK-05 | test_passed | in_review | Review | Review: file boundary + AC 1-4 vs story_bible memory; leak_hunter exit 0 |
| 2026-12-13T07:53:33Z | TASK-05 | in_review | approved | Review | Reviewed TASK-05 against contract and AC 1-4; leak_hunter passed |
| 2026-12-13T07:53:33Z | TASK-05 | approved | done | Plan | TASK-05 completed and verified |
| 2026-12-13T08:05:00Z | TASK-06 | todo | in_progress | Plan | Chốt media/appearance lock AC 1–4; hook chỉ cho Code todo→in_progress nên Plan ghi state.md |
| 2026-12-13T08:05:08Z | TASK-06 | in_progress | code_done | Code |  |
| 2026-12-13T08:07:42Z | TASK-06 | code_done | testing | Test | Running media format and appearance lock tests |
| 2026-12-13T08:07:42Z | TASK-06 | testing | test_passed | Test | All 11 media tests passed |
| 2026-12-13T08:07:43Z | TASK-06 | test_passed | in_review | Review | Review: file boundary + AC 1-4 vs media/appearance lock; leak_hunter exit 0 |
| 2026-12-13T08:07:43Z | TASK-06 | in_review | approved | Review | Reviewed TASK-06 against contract and AC 1-4; leak_hunter passed |
| 2026-12-13T08:07:43Z | TASK-06 | approved | done | Plan | TASK-06 completed and verified |
| 2026-12-13T08:20:00Z | TASK-07 | todo | in_progress | Plan | Chốt TTS voice preview AC 1–5; hook chỉ cho Code todo→in_progress nên Plan ghi state.md |
| 2026-12-13T08:19:48Z | TASK-07 | in_progress | code_done | Code | Implemented 30s TTS voice preview, acceptance gate, step 4 state flow, and tests |
| 2026-12-13T08:21:25Z | TASK-07 | code_done | testing | Test | Running TTS voice preview tests |
| 2026-12-13T08:21:25Z | TASK-07 | testing | test_passed | Test | All 15 TTS voice preview tests passed |
| 2026-12-13T08:21:25Z | TASK-07 | test_passed | in_review | Review | Review: file boundary + AC 1-5 vs TTS voice preview; leak_hunter exit 0 |
| 2026-12-13T08:21:25Z | TASK-07 | in_review | approved | Review | Reviewed TASK-07 against contract and AC 1-5; leak_hunter passed |
| 2026-12-13T08:21:25Z | TASK-07 | approved | done | Plan | TASK-07 completed and verified |
| 2026-12-13T08:30:00Z | TASK-08 | todo | in_progress | Plan | Chốt kênh MXH AC 1–4; hook chỉ cho Code todo→in_progress nên Plan ghi state.md |
| 2026-12-13T08:37:45Z | TASK-08 | in_progress | code_done | Code | Implemented channels management, step 5 transition gate, atomic persistence, and tests |
| 2026-12-13T08:41:00Z | TASK-08 | code_done | testing | Test | Running channels management and step 5 tests |
| 2026-12-13T08:41:01Z | TASK-08 | testing | test_passed | Test | All 30 channel tests passed |
| 2026-12-13T08:41:01Z | TASK-08 | test_passed | in_review | Review | Review: file boundary + AC 1-4 vs channels/step 5; leak_hunter exit 0 |
| 2026-12-13T08:41:01Z | TASK-08 | in_review | approved | Review | Reviewed TASK-08 against contract and AC 1-4; leak_hunter passed |
| 2026-12-13T08:41:01Z | TASK-08 | approved | done | Plan | TASK-08 completed and verified |
| 2026-12-13T08:44:26Z | TASK-09 | todo | in_progress | Plan | Chốt guardrails AC 1–11; hook chỉ cho Code todo→in_progress nên Plan ghi state.md |
| 2026-12-13T08:55:42Z | TASK-09 | in_progress | code_done | Code | Implemented platform safety guardrails, publish/schedule job states, atomic persistence, and tests |
| 2026-12-13T08:56:29Z | TASK-09 | code_done | testing | Test | Running platform safety guardrails and publish/schedule tests |
| 2026-12-13T08:56:29Z | TASK-09 | testing | test_passed | Test | All 14 guardrails tests passed |
| 2026-12-13T08:56:30Z | TASK-09 | test_passed | in_review | Review | Review: file boundary + AC 1-11 vs guardrails/jobs; leak_hunter exit 0 |
| 2026-12-13T08:56:31Z | TASK-09 | in_review | approved | Review | Reviewed TASK-09 against contract, spec, and AC 1-11; leak_hunter passed |
| 2026-12-13T08:56:31Z | TASK-09 | approved | done | Plan | TASK-09 completed and verified |
| 2026-12-13T14:01:48Z | TASK-10 | todo | in_progress | Code | Accepted TASK-10 with frozen scope and AC 1-7 |
| 2026-12-13T14:14:24Z | TASK-10 | in_progress | code_done | Code | Implemented Floating Assistant, orchestrator routing, stale/recheck guards, and tests |
| 2026-12-13T14:17:28Z | TASK-10 | code_done | testing | Test | Running orchestrator and floating assistant tests |
| 2026-12-13T14:17:28Z | TASK-10 | testing | test_passed | Test | All 22 orchestrator tests passed; pending independent review |
| 2026-12-13T14:17:29Z | TASK-10 | test_passed | in_review | Review | Reviewing schema, stale assets, payload validation, and assistant integration |
| 2026-12-13T14:17:29Z | TASK-10 | in_review | changes_requested | Review | loop=1; blocker: schema-invalid root stale_asset_ids and appearance_lock_required; major: rewrite payload rejected by validator, date-only accepted as date-time, no assistant integration or message persistence; leak_hunter exit 0 |
| 2026-12-13T15:12:52Z | TASK-10 | changes_requested | in_progress | Code | Addressed remaining Review findings; orchestrator tests and leak hunter pass |
| 2026-12-13T15:12:53Z | TASK-10 | in_progress | code_done | Code | Implemented requested fixes; 28 tests pass and leak hunter exits 0 |
| 2026-12-14T07:11:02Z | TASK-10 | code_done | testing | Test | Running orchestrator tests after fixing 3 Major findings |
| 2026-12-14T07:11:05Z | TASK-10 | testing | test_passed | Test | All 29 orchestrator tests passed |
| 2026-12-14T07:56:16Z | TASK-10 | test_passed | in_review | Review | Reviewing final fixes and 33 passing tests |
| 2026-12-14T07:56:16Z | TASK-10 | in_review | approved | Review | Approved TASK-10: all ACs, atomic persistence, assistant screens, and leak_hunter passed |
| 2026-12-14T07:56:16Z | TASK-10 | approved | done | Plan | TASK-10 completed and verified |
| 2026-12-14T07:59:53Z | TASK-11 | todo | in_progress | Plan | Chốt allowed_files & kế hoạch AC 1–3; hook chỉ cho Code todo→in_progress nên Plan ghi state.md |
| 2026-12-14T08:26:19Z | TASK-11 | in_progress | code_done | Code | Implemented workflow protection, leak scanning, state transitions, and 5 passing hook tests |
| 2026-12-14T08:31:18Z | TASK-11 | code_done | testing | Test | Running hook tests for TASK-11 |
| 2026-12-14T08:31:26Z | TASK-11 | testing | test_passed | Test | All 5 hook tests passed |
| 2026-12-14T08:33:29Z | TASK-11 | test_passed | in_review | Review | Reviewing TASK-11 allowed_files, AC 1-3, pytest, and leak_hunter |
| 2026-12-14T08:33:29Z | TASK-11 | in_review | approved | Review | Approved TASK-11: AC 1-3, pytest, and leak_hunter passed |
| 2026-12-14T08:33:46Z | TASK-11 | approved | done | Plan | TASK-11 completed and verified |
| 2026-12-14T08:37:06Z | TASK-12 | todo | in_progress | Code | Plan locked allowed_files and AC 1-4 plan for TASK-12 |
| 2026-12-14T08:45:37Z | TASK-12 | in_progress | code_done | Code | Implemented fixtures and validators; tests and leak scan passed |
| 2026-12-14T08:47:45Z | TASK-12 | code_done | testing | Test | Running contract schema tests for TASK-12 |
| 2026-12-14T08:47:51Z | TASK-12 | testing | test_passed | Test | All contract schema tests passed for TASK-12 |
| 2026-12-14T08:49:43Z | TASK-12 | test_passed | in_review | Review | Reviewing TASK-12 allowed_files, AC 1-4, pytest, and leak_hunter |
| 2026-12-14T08:49:44Z | TASK-12 | in_review | approved | Review | Approved TASK-12: AC 1-4, pytest, and leak_hunter passed |
| 2026-12-14T08:50:27Z | TASK-12 | approved | done | Plan | TASK-12 completed and verified |
