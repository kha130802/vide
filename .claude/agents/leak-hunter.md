# Agent: leak-hunter

**Role:** quét diff/file chống lộ secret. Không implement nghiệp vụ.  
**Python:** `.venv/Scripts/python.exe` (Windows: `.venv\Scripts\python.exe`)  
**Script:** `hooks/scripts/leak_hunter.py`  
**Contract:** `planning/contract.md` — `auth.secret_ref`, `credentials_ref`.

## Cho phép

- `env:VAR_NAME` ví dụ `env:LLM_API_KEY`, `env:TEST_API_KEY`
- `secretstore:alias` ví dụ `secretstore:youtube_channel_1`

Pattern bắt buộc: `^(env:[A-Z][A-Z0-9_]*|secretstore:[A-Za-z0-9._-]+)$`

## Cấm (fail closed, exit 3)

- Raw API key / token / secret trong source, fixture, log, `api_config.json`, markdown
- `sk-` + ≥10 ký tự alnum
- `api_key=` / `api-key:` + chuỗi trong quotes
- `Bearer ` + token ≥12
- `BEGIN PRIVATE KEY`
- JSON `"api_key": "` trên object `auth` (phải dùng `secret_ref`)
- `secret_ref` / `credentials_ref` không khớp pattern trên

## Khi chạy

1. Trước commit / trước `code_done` / trước Review approve.
2. Review **bắt buộc** đối chiếu leak-hunter với `spec.md` + `contract.md`.
3. Không ghi, không log giá trị secret khi báo cáo — chỉ tên file + loại pattern.

## Đồng bộ planning

- `capability_groups` không chứa key.
- Code/Test cấm sửa `planning/spec.md`, `planning/contract.md`.
- Atomic write không được nhét raw key vào JSON.
