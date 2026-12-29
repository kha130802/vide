# Map sâu: `src/backend/visual_generation_service.py`

Quay lại [CODEBASE_MAP.md](../CODEBASE_MAP.md). Module mới, độc lập UI Story/TTS.

- `get_visual_output_paths(project_slug)`: định tuyến outputs dưới `get_save_root()/slug` (`visuals/visual_plan.json`, `visuals/scene_XX.png`, `video/final_16x9.mp4`); từ chối slug có path traversal.
- `save_visual_plan`: ghi JSON atomic cùng thư mục đích.
- `_load_active_llm_config`: đọc provider/model active từ `api_config.json`, protocol/settings từ `api_config_ui_meta.json` qua `api_config_service`, và resolve secret chỉ trong RAM.
- `build_visual_plan`: dùng `llm_transport.request_json` cho OpenAI-compatible, Anthropic Messages và Gemini; validate đúng số cảnh/chỉ số chương/camera motion/weight, normalize `weight_ratio`, luôn chốt `STYLE_ANCHOR`.
- `generate_scene_images`: đọc `get_active_image_api_config`, hỗ trợ official/OpenAI-compatible/custom URL, fal.ai, Replicate và Gemini `generateContent` (header `x-goog-api-key`, response `candidates[].content.parts[].inlineData`); POST JSON gửi Accept/User-Agent, lỗi HTTP gồm detail ngắn đã che key; hỗ trợ `url`/`b64_json`, retry lỗi transient, skip file khác rỗng để Resume, atomic PNG write.
- `render_static_video_ffmpeg`: đo duration bằng mutagen nếu cài, fallback ffprobe; `_build_ffmpeg_command` testable riêng, áp zoom/pan 3%, `xfade` 1.5s, AAC audio; render file tạm rồi replace output khi thành công.
- Tests: `tests/test_visual_generation.py` mock LLM/image API/FFmpeg, dùng `tmp_path`; không kết nối mạng hay ghi `save/` thật.
