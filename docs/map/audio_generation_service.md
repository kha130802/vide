# Map sâu: `src/backend/audio_generation_service.py` (1,176 dòng)

Quay lại [CODEBASE_MAP.md](../CODEBASE_MAP.md). Chỉ đọc lát cắt dòng cần sửa.

## 1. URL, protocol & effort (L50–L235)
| Hàm / Class | Vùng dòng | Ghi chú / Bẫy |
|---|---|---|
| `_SafeAPIError`, `_safe_api_url`, `_safe_target_label`, `_join_endpoint` | L50–L106 | Chặn userinfo/fragment; khử trùng `/v1/v1` và `/messages`. |
| `_anthropic_messages_payload`, `_anthropic_text`, `_is_messages_endpoint`, `_gemini_model_name`, `_http_error_message` | L109–L153 | Convert OpenAI messages sang Messages API (`system` tách riêng, giữ `output_config`/`thinking`). |
| `effective_llm_timeouts`, `effective_llm_max_tokens` | L156–L179 | `connect`: 15–30s (mặc định 20s); `read`: 300–3600s (`600s` khi `effort=high`, còn lại `300s`); `max_tokens`: `24000` khi `high`, còn lại `12000`. |
| `_effort_payload`, `_apply_effort`, `_effort_unsupported_error` | L182–L222 | OpenAI: `reasoning_effort`; Anthropic: `output_config.effort` (bỏ qua `minimal`); Google: `thinkingConfig.thinkingBudget`. |
| `_secret_diagnostic_flags`, `_safe_error_excerpt`, `_request_json` | L225–L300 | Che secret/Bearer/key; khi `preserve_transport_errors=False` bọc timeout/cancel thành `_SafeAPIError`. |

## 2. Genre profile & tiện ích audio/FFmpeg (L303–L616)
| Hàm | Vùng dòng | Ghi chú / Bẫy |
|---|---|---|
| `generate_genre_profile` | L306–L368 | 1 request JSON 5 khóa cho thể loại custom; caller chịu trách nhiệm cache. |
| `_ensure_audio_file`, `_cleanup_stale_previews` | L371–L390 | Xóa preview cũ > 24h (`audio_preview_*.mp3`), bỏ qua file đang phát trên Windows. |
| `_split_voice_preview`, `_split_tts_chunks` | L393–L436 | `_split_tts_chunks` gọi `sanitize_tts_text` và cắt `max_characters=1100` theo ranh giới câu. |
| `_apply_audio_postprocess` | L439–L476 | Preset `warm_story` & `dark_thriller`; ghi file tạm rồi `.replace()`, fail loudly nếu thiếu `ffmpeg` hoặc exit != 0. |
| `_merge_audio_paths` | L479–L517 | Ghép chunk bằng `filter_complex concat`; chèn `aevalsrc=0:d=0.3` khi đổi vai. |
| `_concat_chapter_audio_paths`, `_concat_audio_files` | L520–L590 | Ghép chương ưu tiên stream-copy `-f concat -c copy` nếu cùng container, fallback re-encode `libmp3lame`. |

## 3. Hàm trung tâm `generate_audio_preview` (L593–L1200+)
- **Bước 1 (`_step="script"` hoặc `"all"`):** L632–L1170+
  - Chương nối tiếp được sub-agent rà soát; chỉ lỗi continuity cứng mới FAIL, góp ý văn phong là WARN; khi PASS lấy `memory_updates` từ JSON review để cập nhật `story_bible.json` atomic (dữ liệu thiếu/sai schema chỉ cảnh báo); khi FAIL giữ failure/rewrite_instruction vào prompt viết lại, tối đa 1 lần viết lại, lưu draft bị loại riêng và trả lý do rõ; batch stop được kiểm tra giữa các lượt.
  - Dựng prompt với `CRAFT_RULES`, `PACING_MODES_RULES`, `ANTI_SLOP_RULES`, `VOICE_SAMPLE`, `genre_profile`, `active_arc`, `resolved_arcs`, `creative_guidance`.
  - **Bẫy Ending (L652–L666):** Chỉ `ending == "good ending"` có `ending_rules` riêng (chương cuối cấm twist/cliffhanger mới; chưa phải chương cuối cấm khép sớm). `Bad Ending` / `Open Ending` chỉ nằm trong JSON `writer_request`.
  - **Bẫy `Phân vai` vs `Không phân vai` (L678–L681):** `single_voice` yêu cầu plain text không thẻ vai; `multi` yêu cầu mỗi đoạn mở đầu bằng `[narrator]`/`[nam]`/`[hanh]`.
  - `call_llm` (L708–L856): tự chọn SSE streaming qua `llm_transport.request_text` khi `stream_enabled` và `urlopen` chưa bị monkeypatch.
  - Vòng mở rộng (L861–L888): tối đa 3 lần nếu `count_words(text) < MIN_CHAPTER_WORD_COUNT (1501)`; lỗi sẽ map rõ `LLMCancelled`, `LLMReadTimeout`, `LLMConnectTimeout`, `LLMEmptyResponse`, `LLMStreamIncomplete`.
- **Bước 2 (`_step="voice"` hoặc `"voice_preview"`):** L950–L1104
  - Preview dùng `vieneu_tts_provider.split_preview_text` và đặt tên `audio_preview_<ns>_<hash>_<id>.mp3`.
  - **VieNeu:** gửi cả block văn bản cho `vieneu_tts_provider.synthesize` với `postprocess_preset=""`.
  - **gTTS:** lặp từng chunk gọi `gtts_provider.synthesize_preview` rồi `_merge_audio_paths`.
  - **Custom `/audio/speech`:** dùng `desktop_tts_custom` từ `api_config.json`, bearer `secret_ref`, ghép chunk bằng `_merge_audio_paths`.
  - Nối `append_audio_path` nếu duyệt preview -> áp dụng `_apply_audio_postprocess` **một lần duy nhất** -> đo duration -> cảnh báo nếu preview ngoài `24–33s`.

## 4. Đo thời lượng & helper cũ (L1107–L1176)
- `_measure_audio_duration`: parse `Duration:` từ `ffmpeg -i` stderr.
- `_trim_audio_to_preview`: helper legacy giữ để tương thích ngược.
