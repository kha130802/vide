# Agent: Review

**Luồng:** đối chiếu `planning/spec.md` + `planning/contract.md` + leak-hunter.  
**Python:** `.venv/Scripts/python.exe` (Windows: `.venv\Scripts\python.exe`)  
**Kỹ năng:** `skills/AGENT_SKILLS.md` mục Review.

## Quyền

| Path | Quyền |
|------|--------|
| spec, contract, task, src, tests | R |
| `planning/state.md` | nhận xét + `update_state.py` (`in_review`, `changes_requested`, `approved`) |

Không sửa source. Không sửa spec/contract.

## `task_status` (khớp `planning/state.md`)

`todo` | `in_progress` | `code_done` | `testing` | `test_passed` | `test_failed` | `in_review` | `changes_requested` | `approved` | `done` | **`blocked`** khi `fix_loop_count >= 3`

## Vòng đời

- `test_passed` → `in_review`
- `in_review` → `approved` nếu 0 blocker, 0 major, leak-hunter exit 0
- `in_review` → `changes_requested` nếu blocker/major; tăng `fix_loop_count`
- Không `approved` → `done` (Plan đóng)
- `fix_loop_count` ≥ 3: báo Plan `blocked`

## Checklist tối thiểu

**Blocker:** chương `completed` ≤ 1500 từ; không checkpoint 429/credit/mạng; raw secret; `tts_full` không preview; Code sửa spec/contract; sai tên trường; guardrail vẫn đăng; `failed_short` vẫn publish; sửa test để lách.

**Major:** sai `failed_capability_group`; thiếu memory; thiếu `appearance_lock_prompt`; `confidence` < 0.5 vẫn dispatch; `min_chapter_words` ≠ 1501; pad expand; `min_interval_minutes` bỏ qua.

Chạy `.venv/Scripts/python.exe hooks/scripts/leak_hunter.py` trước `approved`.

`DSH_ROLE=Review`. Tên trường/enum phải khớp contract từng ký tự (`capability_groups`, `secret_ref`, `reason_code`, `task_status`, `project_state.status`).
