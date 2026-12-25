# Map sâu: `src/backend/creative_support_service.py` (918 dòng)

Quay lại [CODEBASE_MAP.md](../CODEBASE_MAP.md). Chỉ đọc lát cắt dòng cần sửa.

## 1. Hằng số & rule prompt (L12–L106)
- Ngưỡng mềm: `CHAPTER_TARGET_WORD_MIN=1800`, `CHAPTER_TARGET_WORD_MAX=2400`, `CHAPTER_REVIEW_WARN_WORDS=1400`, `BEAT_TARGET_WORD_MIN=350`, `BEAT_TARGET_WORD_MAX=450`, `5–6` beat/chương.
- Prompt rules: `PACING_MODES`, `PACING_MODES_RULES`, `VOICE_SAMPLE_NOTE`, `GENRE_VOICE_SAMPLE_NOTE`, `PHYSICAL_CONTINUITY_RULES`, `CRAFT_RULES`, `ANTI_SLOP_RULES`, `VOICE_SAMPLE`.
- `CREATIVE_AGENT_METADATA`: metadata cho 5 sub-agent (`outline_pacing`, `context`, `psychology`, `consistency_review`, `summary`).

## 2. Chuẩn hóa text TTS (L109–L148)
| Hàm | Vùng dòng | Ghi chú / Bẫy |
|---|---|---|
| `normalize_tts_text` | L109–L137 | Unescape `\n`/`\r\n`, xóa `n` đứng lẻ đầu dòng hoặc trước `[narrator]/[nam]/[hanh]` do lỗi escape, chuyển `snake_case.ext` thành chữ đọc được. |
| `sanitize_tts_text` | L140–L148 | Gọi `normalize_tts_text` rồi xóa ký tự `*` (bullet/in đậm Markdown) để TTS không đọc thành tiếng. |

## 3. Phân tích trước khi viết (L151–L426)
- `_resolve_arc_mode`: `>= 4` chương mặc định `episodic_arcs`, ngược lại `single_arc`.
- `_build_chapter_beats`, `analyze_outline_pacing` (L181–L363): tách riêng `arc_chapter_index/arc_total_chapters` (tiến độ vụ) và `chapter_index/total_chapters` (tiến độ bộ); hỗ trợ `active_arc` & `resolved_arcs`.
- `analyze_context` (L366–L379), `analyze_psychology` (L382–L402).

## 4. Rà soát nhất quán & tóm tắt sau khi viết (L405–L918)
- Pattern rà soát (L410–L485): `_META_LEAKS`, `_SENSORY_MOTIFS`, `_VAGUE_DETAIL_PATTERNS`, `_ACTION_SEQUENCES`, `_LOCKED_DOOR_PATTERN`, `_INTACT_SEAL_PATTERN`, `_BOUND_HANDS_PATTERN`.
- `_check_physical_contradictions` (L488–L535): bắt mâu thuẫn vật lý liền kề (cửa khóa/chốt trong, niêm phong còn nguyên, tay bị trói).
- `analyze_consistency_review` (L538–L841): kiểm tra thiếu beat, hụt < 1400 từ, lộ nhãn meta, ký tự `*`, lặp cảm giác/động tác (cửa sổ 900 ký tự), câu dài > 40 từ, sáo ngữ thể loại, đối chiếu `story_bible` — không sửa draft gốc.
- `analyze_summary` (L844–L876), `build_creative_guidance` (L879–L918): helper thuần in-memory, không gọi mạng hay ghi đĩa.
