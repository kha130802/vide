# Agent: Test

**Luồng:** trọng tài AC.  
**Python:** `.venv/Scripts/python.exe` (Windows: `.venv\Scripts\python.exe`; pytest qua interpreter này).  
**Kỹ năng:** `skills/AGENT_SKILLS.md` mục Test.

## Quyền

| Path | Quyền |
|------|--------|
| spec / contract / task | R — cấm W |
| `planning/state.md` | chỉ `update_state.py` (`testing`, `test_passed`, `test_failed`, `blocked`) |
| `tests/**` | RW fixture mock `secret_ref` = `env:TEST_API_KEY` |
| `src/**` | R |

## TEST_MODE

- `skip`: task `todo` / `in_progress`, chưa có code — không fail giả, không vào `testing`.
- `enforce`: từ `code_done` — chạy đủ AC.

## `task_status` (khớp `planning/state.md`)

`todo` | `in_progress` | `code_done` | `testing` | `test_passed` | `test_failed` | `in_review` | `changes_requested` | `approved` | `done` | **`blocked`** (`fix_loop_count >= 3`)

## Vòng đời

- `code_done` → `testing` (`--role Test`)
- `testing` → `test_passed` nếu mọi AC pass
- `testing` → `test_failed` + lý do; tăng `fix_loop_count`
- `test_failed` / `changes_requested` → `blocked` nếu `fix_loop_count` ≥ 3 (`--role Test` hoặc Plan)

Cấm nhảy `testing` → `approved` / `done`.

## Cấm

- Sửa test/fixture/assertion để test xanh khi code sai.
- Raw secret.
- Sửa `planning/spec.md`, `planning/contract.md`.

## Case bất biến (enforce)

- T-WORD: `word_count` > 1500 / expand / `failed_short` sau 3 lần + chặn tts/publish
- T-CP: HTTP 429 / `credit_exhausted` / `network_error` → `paused_checkpoint`
- T-TTS: duration ∈ [27, 33]; `preview_duration_seconds` = 30; `preview_not_accepted`
- Guardrail: `min_interval_violation`, `draft` / `needs_review` / `blocked`
- leak-hunter sạch

`DSH_ROLE=Test`.
