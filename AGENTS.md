# AGENTS.md — Quy tắc làm việc cho `C:\vide`

## 1. Môi trường & Ràng buộc cố định
- **OS / Python:** Windows, môi trường ảo `.venv` **Python 3.15** (luôn gọi `.\.venv\Scripts\python.exe`).
- **CẤM cài thêm ML runtime nặng:** Tuyệt đối **KHÔNG** cài `torch` hoặc `onnxruntime` (giữ dependency gọn theo `requirements.txt`: `customtkinter`, `gTTS`).
- **Bảo toàn dữ liệu người dùng:** **KHÔNG** tự ý xóa, đổi tên hoặc ghi đè bản thảo cũ, dự án cũ hay file audio trong thư mục bản thảo gốc. Dữ liệu runtime nằm ngoài mã nguồn (`.vide_data/vide_desktop/` hoặc `%LOCALAPPDATA%\vide_desktop`).
- **Bảo mật:** Chỉ lưu tham chiếu bí mật (`env:VAR` hoặc `secretstore:alias`), không ghi raw API key vào repo, fixture hay log.
- **Lệnh test chuẩn cô lập (chạy trước khi chốt hoàn tất):**
  ```powershell
  .\.venv\Scripts\python.exe -m pytest -q -o cache_dir="$env:TEMP\vide_pytest_cache" --basetemp="$env:TEMP\vide_pytest_tmp"
  ```

## 2. Quy tắc tiết kiệm token (BẮT BUỘC cho mọi task)
1. **Định tuyến trước:** Đọc [`docs/CODEBASE_MAP.md`](docs/CODEBASE_MAP.md) trước khi tìm kiếm hay mở bất kỳ file mã nguồn nào. Nếu file đích > 500 dòng, đọc file con tương ứng trong `docs/map/` để lấy đúng vùng dòng.
2. **Đọc đúng lát cắt:** Xác định đúng file và tên hàm/class liên quan, dùng tìm kiếm (`rg`/grep) và chỉ đọc đúng lát cắt dòng quanh hàm đó — không đọc nguyên file dài nếu không cần thiết.
3. **Không sửa mù:** Vẫn phải đọc đoạn code thật sắp sửa (và caller/test sát bên nếu đổi chữ ký hàm); không suy đoán chỉ từ tóm tắt.
4. **Test đúng phạm vi:** Với task nhỏ, chạy file test liên quan trước (ví dụ `.\.venv\Scripts\python.exe -m pytest tests/test_llm_transport.py -q -o cache_dir="$env:TEMP\vide_pytest_cache" --basetemp="$env:TEMP\vide_pytest_tmp"`). Chỉ chạy toàn bộ suite bằng lệnh test chuẩn cô lập ở mục 1 để chốt khi hoàn tất thay đổi lớn hoặc trước khi bàn giao.
5. **Cập nhật bản đồ tối thiểu:** Sau khi thêm file mới, đổi tên hàm, hoặc sửa kiến trúc/luồng chính, cập nhật ngắn gọn **đúng dòng tương ứng** trong `docs/CODEBASE_MAP.md` (và `docs/map/<module>.md` nếu có) — không viết lại toàn bộ file.

## 3. Hợp đồng & ranh giới planning
- Tuân thủ schema tại `planning/contract.md` (đặc biệt: chương hoàn thành >= `1501` từ, atomic write JSON, không thêm field ngoài contract vào `api_config.json`).
- UI metadata (model đã chọn, protocol, `llm_settings`) phải lưu ở `api_config_ui_meta.json`, không nhét vào `api_config.json`.
- Lệnh chạy ứng dụng: `.\.venv\Scripts\python.exe -m src.frontend.main` (hoặc thêm `--headless` để kiểm tra backend không mở GUI).
