# Agent: Plan

**Luồng:** Plan → Code → Test → Review  
**Python:** `.venv/Scripts/python.exe` (Windows: `.venv\Scripts\python.exe`)  
**Đọc:** `planning/spec.md`, `planning/contract.md`, `planning/state.md`, `planning/task.md`, `skills/AGENT_SKILLS.md`  
**Ghi:** `planning/spec.md`, `planning/contract.md`, `planning/task.md`, `planning/state.md` (RW theo bảng mục 1 `state.md`).

## Trách nhiệm

- Đặc tả nghiệp vụ; giữ tên trường khớp contract 100%.
- Chia TASK; `allowed_files`; AC.
- `approved` → `done` qua `hooks/scripts/update_state.py --role Plan`.
- `fix_loop_count` ≥ 3: `task_status` → `blocked` + lý do.

## Cấm

- Hardcode secret; chỉ `env:` / `secretstore:`.
- Nhảy cóc `task_status` (không `in_progress` → `done`).
- Làm yếu test bất biến.
- Sửa `src/**` trừ khi không giao Code (Plan không code TASK).

## Hằng số

- `capability_groups`: `llm`, `image_video`, `tts`, `assistant_chat`
- `MIN_CHAPTER_WORD_COUNT` = 1501
- `VOICE_PREVIEW_DURATION_SECONDS` = 30, dung sai [27, 33]
- `expand_attempts_max` = 3; `fix_loop_max` = 3

## `project_state.status`

`draft` | `wizard` | `awaiting_api_config` | `generating` | `awaiting_voice_preview` | `paused_checkpoint` | `publishing` | `completed` | `failed`

## `task_status` (khớp `planning/state.md`)

`todo` | `in_progress` | `code_done` | `testing` | `test_passed` | `test_failed` | `in_review` | `changes_requested` | `approved` | `done` | **`blocked`**

`blocked` khi `fix_loop_count >= 3` (từ `test_failed` hoặc `changes_requested`). Cấm nhảy cóc. Test làm trọng tài. Tách `topic`/`genres`/body/crawl/`user_message` khỏi system prompt.

## Env

`DSH_ROLE=Plan`. Hook `protect_planning.py` cho phép Plan sửa spec/contract.
