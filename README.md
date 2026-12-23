# Vide — ứng dụng desktop tạo audio truyện

Vide là ứng dụng desktop tiếng Việt hỗ trợ xây dựng nội dung truyện, tạo và nghe thử giọng đọc, chuẩn bị ảnh/clip minh họa, cấu hình nhà cung cấp AI và soạn nội dung cho các kênh mạng xã hội. Dự án gồm giao diện desktop, các dịch vụ backend, những module workflow/agent và bộ kiểm thử hợp đồng dữ liệu.

> **Lưu ý phạm vi:** Một số luồng AI, TTS, hình ảnh và mạng xã hội phụ thuộc cấu hình API, kết nối mạng hoặc công cụ bên ngoài. Module mạng xã hội hiện lưu/đưa bài vào quy trình cục bộ; mã hiện tại không tự gọi API để đăng trực tiếp lên nền tảng.

## Tính năng

- Giao diện desktop dùng CustomTkinter, có chế độ chạy headless để kiểm tra backend.
- Quản lý hồ sơ/tài khoản và cấu hình LLM chính thức hoặc endpoint tương thích/gateway.
- Sinh kịch bản qua API LLM; hỗ trợ ba nguồn TTS: VieNeu-TTS (Local API, mặc định), gTTS (qua Internet) và Endpoint riêng `/audio/speech`.
- Tạo voice preview khoảng 27–30 giây theo ranh giới câu, nghe duyệt trước khi render phần còn lại; bản thảo được lưu bền vững.
- Hậu kỳ âm thanh FFmpeg dùng chung với các preset `warm_story` và `dark_thriller`.
- Chọn ảnh tĩnh hoặc tạo ảnh qua endpoint tương thích; ghép ảnh và audio thành clip bằng FFmpeg.
- Wizard và agent workflow cho chủ đề, thể loại, độ dài chương, tóm tắt/memory, định dạng media, preview giọng, kênh và kiểm duyệt bài.
- Floating Assistant/Orchestrator định tuyến một số yêu cầu tới module liên quan.
- Kiểm tra dữ liệu JSON theo hợp đồng, hỗ trợ checkpoint/resume trong workflow.
- Bộ kiểm thử tự động với các tình huống API, hợp đồng, TTS, guardrails và giao diện.

## Công nghệ và yêu cầu

- Python **3.10 trở lên** (khuyến nghị Python 3.11+).
- Windows được ưu tiên và cần thiết cho phát audio hiện tại (Windows MCI). Giao diện đồ họa cần Tkinter có sẵn trong bản Python.
- Gói Python: xem [`requirements.txt`](requirements.txt); gói kiểm thử trong [`requirements-dev.txt`](requirements-dev.txt).
- Kết nối Internet và thông tin xác thực hợp lệ khi sử dụng nhà cung cấp AI/gTTS.
- FFmpeg nằm trong `PATH` nếu cần ghép clip hoặc xử lý một số định dạng audio.

## Cài đặt từ mã nguồn

### Windows PowerShell

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt -r requirements-dev.txt
```

Nếu PowerShell không cho phép kích hoạt môi trường, có thể gọi Python trực tiếp:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt
```

### macOS / Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt -r requirements-dev.txt
```

Một số tính năng phát audio của ứng dụng chỉ triển khai cho Windows.

## Chạy ứng dụng

Từ thư mục gốc repository:

```bash
python -m src.frontend.main
```

Khởi tạo backend và kiểm tra ở chế độ không mở cửa sổ GUI:

```bash
python -m src.frontend.main --headless
```

Nếu Windows có sẵn bản đóng gói, có thể chạy `dist/VideDesktopApp.exe`. Khi chạy từ mã nguồn, dữ liệu có thể ghi được lưu trong thư mục dữ liệu ứng dụng bên ngoài source tree; vị trí cụ thể được chọn theo quyền ghi của hệ điều hành.

## Chạy kiểm thử

```bash
python -m pytest -q
```

Các test chủ yếu dùng dữ liệu giả và không cần gọi API thật. Không đưa API key thật vào fixture hoặc log.

## Cấu hình bảo mật

- Cấu hình provider dùng tham chiếu bí mật như `env:LLM_API_KEY` hoặc `secretstore:alias`; không commit raw API key/token.
- Đặt biến môi trường trước khi chạy ứng dụng, ví dụ PowerShell:

  ```powershell
  $env:LLM_API_KEY = "<API key của bạn>"
  ```

- Có thể cấu hình provider trong giao diện ứng dụng. Cấu hình và dữ liệu runtime được lưu ở thư mục dữ liệu có thể ghi, không nhất thiết nằm trong repository.
- Chỉ dùng thông tin xác thực cho dịch vụ mà bạn có quyền truy cập. Kiểm tra `planning/spec.md` và `planning/contract.md` để biết các quy tắc dữ liệu, checkpoint và guardrails.

## Cấu trúc dự án

```text
src/
  agents/           Writer, memory, media, TTS và orchestrator
  api_config/       Schema, lưu cấu hình provider và secret reference
  backend/          Dịch vụ ứng dụng, API, audio, ảnh/clip, dữ liệu và validation
  checkpoint/       Lưu checkpoint và resume workflow
  frontend/         Ứng dụng desktop và entrypoint
  publish/          Quản lý kênh và kiểm duyệt job
  runtime/          Client gọi provider
  ui/               Thành phần giao diện và wizard
  wizard/           Quy tắc các bước wizard
tests/              Unit/integration tests và fixture hợp đồng
planning/
  spec.md            Đặc tả nghiệp vụ
  contract.md        Hợp đồng/schema dữ liệu runtime
  task.md            Các task và tiêu chí nghiệm thu
  state.md           Trạng thái task và quy tắc workflow
hooks/               Hook bảo vệ hợp đồng và secret
skills/              Hướng dẫn vai trò Code/Test/Review
video/               Tài liệu thành phần video
requirements.txt     Dependencies runtime
requirements-dev.txt Dependencies phát triển/kiểm thử
```

## Quy tắc nghiệp vụ quan trọng

- Chương chỉ hoàn thành khi có **ít nhất 1.501 từ**; thử mở rộng tối đa 3 lần nếu ngắn hơn.
- Preview giọng dừng ở ranh giới câu gần mốc 28 giây; không cắt giữa chữ/câu. Độ dài thực tế tùy độ dài câu và tốc độ đọc.
- Không render TTS đầy đủ trước khi người dùng chấp nhận preview.
- Khi lỗi provider/quota/mạng, workflow có checkpoint để tiếp tục mà giữ dữ liệu đã hoàn tất.
- Kiểm duyệt kênh có thể chặn hoặc yêu cầu người dùng xem lại trước khi xếp hàng đăng.
- Ghi các file JSON quan trọng theo cách atomic và không lưu raw secret.

Xem [`planning/spec.md`](planning/spec.md), [`planning/contract.md`](planning/contract.md), [`planning/task.md`](planning/task.md) và [`hooks/WORKFLOW_HOOKS.md`](hooks/WORKFLOW_HOOKS.md) để biết chi tiết.

## Đóng góp

Trước khi sửa mã, hãy đọc task tương ứng trong `planning/task.md` và chỉ thay đổi các tệp thuộc phạm vi task. Không sửa hợp đồng/spec để làm cho test qua; chạy test liên quan và toàn bộ `python -m pytest -q` trước khi gửi thay đổi.
