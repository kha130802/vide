# WORKFLOW_HOOKS — bảo vệ hợp đồng, chống lộ secret, cập nhật state

**schema_version:** `1.0.0`  
**Vai trò Plan:** được sửa spec/contract.  
**Vai trò Code / Test:** **cấm** sửa `planning/spec.md`, `planning/contract.md`.

Scripts mẫu: `hooks/scripts/`.

---

## 1. Điểm móc (khi nào chạy)

| Hook | Thời điểm | Script | Fail closed |
|------|-----------|--------|-------------|
| `pre-commit` / `pre-code-write` | Trước khi Code/Test ghi file | `protect_planning.py` | Có |
| `pre-commit` | Mọi diff staged | `leak_hunter.py` | Có |
| `post-task-status` | Đổi `task_status` | `update_state.py` | Có (transition sai) |
| `pre-push` | Trước push | cả protect + leak | Có |

Biến môi trường vai trò: `DSH_ROLE` ∈ `Plan` | `Code` | `Test` | `Review`.

---

## 2. Hook chặn sửa spec/contract

**File cấm khi `DSH_ROLE` ∈ {Code, Test}:**

- `planning/spec.md`
- `planning/contract.md`

`planning/state.md` được phép sửa **chỉ** qua `update_state.py` (không sửa bảng quyền).  
`planning/task.md` cấm Code/Test.

Exit code:

- `0` — cho qua
- `2` — chặn sửa spec/contract
- `3` — chặn lộ secret
- `4` — transition state không hợp lệ

---

## 3. Hook chống lộ API key / token / secret

Cấm trong diff (added lines):

- `secret_ref` không khớp `^(env:[A-Z][A-Z0-9_]*|secretstore:[A-Za-z0-9._-]+)$` nếu dòng gán giá trị key thô
- Pattern: `sk-[A-Za-z0-9]{10,}`, `api_key\s*=\s*['\"][^'\"]+`, `Bearer [A-Za-z0-9._-]{12,}`, `BEGIN PRIVATE KEY`
- JSON `"auth": { "api_key": "` (phải dùng `secret_ref`)

Cho phép: `env:LLM_API_KEY`, `secretstore:youtube_channel_1`.

---

## 4. Hook cập nhật `planning/state.md`

```text
python hooks/scripts/update_state.py --task TASK-04 --from in_progress --to code_done --role Code --note "writer expand"
```

Chỉ nhận cặp chuyển trong `planning/state.md` mục 2. Ghi thêm dòng nhật ký ISO-8601.

---

## 5. Script Python — `protect_planning.py`

Xem `hooks/scripts/protect_planning.py`.

## 6. Script Python — `leak_hunter.py`

Xem `hooks/scripts/leak_hunter.py`.

## 7. Script Python — `update_state.py`

Xem `hooks/scripts/update_state.py`.

## 8. Wrapper Bash — `pre-commit.sh`

Xem `hooks/scripts/pre-commit.sh`.

## 9. Gắn git (tham khảo)

```
#!/bin/sh
export DSH_ROLE="${DSH_ROLE:-Code}"
python hooks/scripts/protect_planning.py || exit $?
python hooks/scripts/leak_hunter.py || exit $?
```

Plan set `DSH_ROLE=Plan` khi cần chỉnh spec.

---

## 10. Liên kết task

Thực thi đầy đủ + test hook = **TASK-11**. Test contract = **TASK-12**.
