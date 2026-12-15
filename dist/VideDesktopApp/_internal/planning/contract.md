# Hợp đồng dữ liệu (JSON Schema) — schema_version `1.0.0`

Mọi runtime artifact **bắt buộc** validate theo schema dưới đây. Tên trường khớp `planning/spec.md` và `planning/task.md`.

- Draft JSON Schema: `https://json-schema.org/draft/2020-12/schema`
- Encoding: UTF-8
- Thời gian: ISO-8601 (`date-time`)
- Cấm property lạ ở root object (`additionalProperties: false`) trừ khi schema lồng ghi khác.

Hằng số:

- `MIN_CHAPTER_WORD_COUNT` = `1501`
- `CHAPTER_WORD_FAIL_THRESHOLD` = `1500`
- `VOICE_PREVIEW_DURATION_SECONDS` = `30`
- `expand_attempts_max` = `3`

---

## 1. `api_config.json`

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://vide.local/schemas/api_config.json",
  "title": "api_config",
  "type": "object",
  "additionalProperties": false,
  "required": [
    "schema_version",
    "providers",
    "group_defaults",
    "checkpoint_policy"
  ],
  "properties": {
    "schema_version": { "type": "string", "const": "1.0.0" },
    "updated_at": { "type": "string", "format": "date-time" },
    "providers": {
      "type": "array",
      "items": { "$ref": "#/$defs/provider" }
    },
    "group_defaults": {
      "type": "object",
      "additionalProperties": false,
      "required": ["llm", "image_video", "tts", "assistant_chat"],
      "properties": {
        "llm": { "$ref": "#/$defs/group_default" },
        "image_video": { "$ref": "#/$defs/group_default" },
        "tts": { "$ref": "#/$defs/group_default" },
        "assistant_chat": { "$ref": "#/$defs/group_default" }
      }
    },
    "checkpoint_policy": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "on_http_429",
        "on_network_error",
        "on_credit_exhausted",
        "open_config_ui"
      ],
      "properties": {
        "on_http_429": { "type": "boolean" },
        "on_network_error": { "type": "boolean" },
        "on_credit_exhausted": { "type": "boolean" },
        "open_config_ui": { "type": "boolean" }
      }
    }
  },
  "$defs": {
    "capability_group": {
      "type": "string",
      "enum": ["llm", "image_video", "tts", "assistant_chat"]
    },
    "source_type": {
      "type": "string",
      "enum": ["official", "third_party_gateway"]
    },
    "model_role": {
      "type": "string",
      "enum": [
        "writer",
        "memory_summary",
        "orchestrator",
        "image_gen",
        "video_gen",
        "tts_preview",
        "tts_full",
        "assistant"
      ]
    },
    "group_default": {
      "type": "object",
      "additionalProperties": false,
      "properties": {
        "active_provider_id": { "type": ["string", "null"] },
        "active_model_id": { "type": ["string", "null"] }
      }
    },
    "provider": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "provider_id",
        "display_name",
        "vendor",
        "source_type",
        "base_url",
        "capability_groups",
        "auth",
        "models",
        "priority",
        "enabled"
      ],
      "properties": {
        "provider_id": { "type": "string", "minLength": 1 },
        "display_name": { "type": "string", "minLength": 1 },
        "vendor": { "type": "string", "minLength": 1 },
        "source_type": { "$ref": "#/$defs/source_type" },
        "base_url": { "type": "string", "minLength": 1 },
        "capability_groups": {
          "type": "array",
          "minItems": 1,
          "items": { "$ref": "#/$defs/capability_group" },
          "uniqueItems": true
        },
        "auth": {
          "type": "object",
          "additionalProperties": false,
          "required": ["secret_ref", "auth_scheme"],
          "properties": {
            "secret_ref": {
              "type": "string",
              "pattern": "^(env:[A-Z][A-Z0-9_]*|secretstore:[A-Za-z0-9._-]+)$"
            },
            "auth_scheme": {
              "type": "string",
              "enum": ["bearer", "header_api_key", "query_api_key"]
            },
            "header_name": { "type": "string" }
          }
        },
        "models": {
          "type": "array",
          "items": {
            "type": "object",
            "additionalProperties": false,
            "required": ["model_id", "capability_group", "roles"],
            "properties": {
              "model_id": { "type": "string", "minLength": 1 },
              "capability_group": { "$ref": "#/$defs/capability_group" },
              "roles": {
                "type": "array",
                "minItems": 1,
                "items": { "$ref": "#/$defs/model_role" },
                "uniqueItems": true
              },
              "supports_seed": { "type": "boolean" },
              "supports_reference_image": { "type": "boolean" }
            }
          }
        },
        "priority": { "type": "integer", "minimum": 1 },
        "enabled": { "type": "boolean" }
      }
    }
  }
}
```

**Ví dụ hợp lệ (không chứa raw key):**

```json
{
  "schema_version": "1.0.0",
  "updated_at": "2026-12-12T08:00:00Z",
  "providers": [
    {
      "provider_id": "prov_llm_official",
      "display_name": "LLM Official",
      "vendor": "example-llm",
      "source_type": "official",
      "base_url": "https://api.example.com/v1",
      "capability_groups": ["llm"],
      "auth": {
        "secret_ref": "env:LLM_API_KEY",
        "auth_scheme": "bearer"
      },
      "models": [
        {
          "model_id": "writer-large",
          "capability_group": "llm",
          "roles": ["writer", "memory_summary", "orchestrator"]
        }
      ],
      "priority": 1,
      "enabled": true
    }
  ],
  "group_defaults": {
    "llm": {
      "active_provider_id": "prov_llm_official",
      "active_model_id": "writer-large"
    },
    "image_video": { "active_provider_id": null, "active_model_id": null },
    "tts": { "active_provider_id": null, "active_model_id": null },
    "assistant_chat": { "active_provider_id": null, "active_model_id": null }
  },
  "checkpoint_policy": {
    "on_http_429": true,
    "on_network_error": true,
    "on_credit_exhausted": true,
    "open_config_ui": true
  }
}
```

---

## 2. `story_bible.json`

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://vide.local/schemas/story_bible.json",
  "title": "story_bible",
  "type": "object",
  "additionalProperties": false,
  "required": [
    "schema_version",
    "project_id",
    "topic",
    "genres",
    "world_laws",
    "characters",
    "plot_summaries",
    "continuity_notes"
  ],
  "properties": {
    "schema_version": { "type": "string", "const": "1.0.0" },
    "project_id": { "type": "string", "minLength": 1 },
    "topic": { "type": "string" },
    "genres": {
      "type": "array",
      "items": { "type": "string", "minLength": 1 },
      "uniqueItems": true
    },
    "world_laws": {
      "type": "array",
      "items": { "type": "string" }
    },
    "characters": {
      "type": "array",
      "items": { "$ref": "#/$defs/character" }
    },
    "plot_summaries": {
      "type": "array",
      "items": { "$ref": "#/$defs/plot_summary" }
    },
    "continuity_notes": {
      "type": "array",
      "items": { "type": "string" }
    }
  },
  "$defs": {
    "character": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "character_id",
        "name",
        "appearance",
        "outfit",
        "personality",
        "appearance_lock_prompt",
        "milestones"
      ],
      "properties": {
        "character_id": { "type": "string", "minLength": 1 },
        "name": { "type": "string", "minLength": 1 },
        "appearance": { "type": "string" },
        "outfit": { "type": "string" },
        "personality": { "type": "string" },
        "appearance_lock_prompt": { "type": "string" },
        "reference_asset_id": { "type": ["string", "null"] },
        "seed": { "type": ["integer", "null"] },
        "milestones": {
          "type": "array",
          "items": {
            "type": "object",
            "additionalProperties": false,
            "required": ["chapter_index", "note"],
            "properties": {
              "chapter_index": { "type": "integer", "minimum": 1 },
              "note": { "type": "string" }
            }
          }
        }
      }
    },
    "plot_summary": {
      "type": "object",
      "additionalProperties": false,
      "required": ["chapter_index", "word_count", "summary", "updated_at", "stale"],
      "properties": {
        "chapter_index": { "type": "integer", "minimum": 1 },
        "word_count": { "type": "integer", "minimum": 0 },
        "summary": { "type": "string" },
        "updated_at": { "type": "string", "format": "date-time" },
        "stale": { "type": "boolean" }
      }
    }
  }
}
```

---

## 3. `project_state.json`

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://vide.local/schemas/project_state.json",
  "title": "project_state",
  "type": "object",
  "additionalProperties": false,
  "required": [
    "schema_version",
    "project_id",
    "status",
    "wizard",
    "checkpoint",
    "chapters",
    "channels",
    "publish_jobs",
    "platform_rules"
  ],
  "properties": {
    "schema_version": { "type": "string", "const": "1.0.0" },
    "project_id": { "type": "string", "minLength": 1 },
    "status": {
      "type": "string",
      "enum": [
        "draft",
        "wizard",
        "awaiting_api_config",
        "generating",
        "awaiting_voice_preview",
        "paused_checkpoint",
        "publishing",
        "completed",
        "failed"
      ]
    },
    "wizard": { "$ref": "#/$defs/wizard" },
    "checkpoint": { "$ref": "#/$defs/checkpoint" },
    "chapters": {
      "type": "array",
      "items": { "$ref": "#/$defs/chapter" }
    },
    "channels": {
      "type": "array",
      "items": { "$ref": "#/$defs/channel" }
    },
    "publish_jobs": {
      "type": "array",
      "items": { "$ref": "#/$defs/publish_job" }
    },
    "platform_rules": {
      "type": "array",
      "items": { "$ref": "#/$defs/platform_rule" }
    },
    "static_image_asset_id": { "type": ["string", "null"] },
    "open_config_ui": { "type": "boolean" },
    "open_config_capability_group": {
      "type": ["string", "null"],
      "enum": ["llm", "image_video", "tts", "assistant_chat", null]
    }
  },
  "$defs": {
    "reason_code": {
      "type": "string",
      "enum": [
        "http_429",
        "credit_exhausted",
        "network_error",
        "provider_5xx",
        "missing_secret",
        "content_policy_block",
        "chapter_too_short",
        "rate_limit_channel",
        "sensitive_content",
        "copyright_risk",
        "aspect_ratio_mismatch",
        "preview_not_accepted",
        "min_interval_violation",
        "guardrail_warning",
        "none"
      ]
    },
    "resume_stage": {
      "type": "string",
      "enum": [
        "write_chapter",
        "expand_chapter",
        "memory_update",
        "voice_preview",
        "tts_full",
        "image_gen",
        "video_gen",
        "publish",
        "idle"
      ]
    },
    "wizard": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "current_step",
        "topic",
        "genres",
        "chapter_count",
        "min_chapter_words",
        "media_format",
        "voice"
      ],
      "properties": {
        "current_step": { "type": "integer", "minimum": 1, "maximum": 5 },
        "topic": { "type": "string" },
        "genres": {
          "type": "array",
          "items": { "type": "string", "minLength": 1 },
          "uniqueItems": true
        },
        "chapter_count": { "type": "integer", "minimum": 1 },
        "min_chapter_words": { "type": "integer", "const": 1501 },
        "media_format": {
          "type": ["string", "null"],
          "enum": ["video_ai", "audio_static_image", null]
        },
        "voice": {
          "type": "object",
          "additionalProperties": false,
          "required": [
            "voice_id",
            "gender",
            "style",
            "preview_accepted",
            "preview_duration_seconds"
          ],
          "properties": {
            "voice_id": { "type": ["string", "null"] },
            "gender": {
              "type": ["string", "null"],
              "enum": ["male", "female", "other", null]
            },
            "style": { "type": ["string", "null"] },
            "preview_accepted": { "type": "boolean" },
            "preview_duration_seconds": { "type": "integer", "const": 30 },
            "preview_asset_id": { "type": ["string", "null"] }
          }
        }
      }
    },
    "checkpoint": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "last_completed_chapter",
        "total_chapters",
        "reason_code",
        "reason_message",
        "resume_from",
        "open_config_ui"
      ],
      "properties": {
        "last_completed_chapter": { "type": "integer", "minimum": 0 },
        "total_chapters": { "type": "integer", "minimum": 1 },
        "reason_code": { "$ref": "#/$defs/reason_code" },
        "reason_message": { "type": "string" },
        "resume_from": {
          "type": "object",
          "additionalProperties": false,
          "required": ["stage", "chapter_index"],
          "properties": {
            "stage": { "$ref": "#/$defs/resume_stage" },
            "chapter_index": { "type": "integer", "minimum": 1 }
          }
        },
        "open_config_ui": { "type": "boolean" },
        "failed_capability_group": {
          "type": ["string", "null"],
          "enum": ["llm", "image_video", "tts", "assistant_chat", null]
        }
      }
    },
    "chapter": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "chapter_index",
        "word_count",
        "status",
        "body",
        "expand_attempts",
        "stale",
        "needs_recheck"
      ],
      "properties": {
        "chapter_index": { "type": "integer", "minimum": 1 },
        "word_count": { "type": "integer", "minimum": 0 },
        "status": {
          "type": "string",
          "enum": [
            "pending",
            "writing",
            "expanding",
            "completed",
            "failed_short",
            "failed"
          ]
        },
        "body": { "type": "string" },
        "expand_attempts": { "type": "integer", "minimum": 0, "maximum": 3 },
        "stale": { "type": "boolean" },
        "needs_recheck": { "type": "boolean" },
        "asset_ids": {
          "type": "array",
          "items": { "type": "string" }
        },
        "stale_asset_ids": {
          "type": "array",
          "items": { "type": "string" }
        }
      }
    },
    "channel": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "channel_id",
        "display_name",
        "platform",
        "credentials_ref",
        "aspect_ratio_target",
        "enabled",
        "max_posts_per_day",
        "posts_count_today",
        "min_interval_minutes"
      ],
      "properties": {
        "channel_id": { "type": "string", "minLength": 1 },
        "display_name": { "type": "string", "minLength": 1 },
        "platform": {
          "type": "string",
          "enum": ["youtube", "tiktok", "facebook", "other"]
        },
        "credentials_ref": {
          "type": "string",
          "pattern": "^(env:[A-Z][A-Z0-9_]*|secretstore:[A-Za-z0-9._-]+)$"
        },
        "aspect_ratio_target": { "type": "string", "minLength": 1 },
        "enabled": { "type": "boolean" },
        "max_posts_per_day": { "type": "integer", "minimum": 1 },
        "posts_count_today": { "type": "integer", "minimum": 0 },
        "min_interval_minutes": { "type": "integer", "minimum": 0 },
        "last_published_at": { "type": ["string", "null"], "format": "date-time" }
      }
    },
    "publish_job": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "job_id",
        "channel_id",
        "publish_mode",
        "status",
        "labels",
        "safety_flags"
      ],
      "properties": {
        "job_id": { "type": "string", "minLength": 1 },
        "channel_id": { "type": "string", "minLength": 1 },
        "publish_mode": { "type": "string", "enum": ["immediate", "scheduled"] },
        "scheduled_at": { "type": ["string", "null"], "format": "date-time" },
        "status": {
          "type": "string",
          "enum": [
            "pending_guardrails",
            "draft",
            "needs_review",
            "blocked",
            "queued",
            "published",
            "failed"
          ]
        },
        "labels": {
          "type": "array",
          "items": { "type": "string", "enum": ["ai_generated", "fiction"] }
        },
        "safety_flags": {
          "type": "array",
          "items": { "type": "string" }
        },
        "reason_code": { "$ref": "#/$defs/reason_code" },
        "asset_id": { "type": ["string", "null"] }
      }
    },
    "platform_rule": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "platform",
        "allowed_aspect_ratios",
        "max_posts_per_day",
        "require_ai_label",
        "require_fiction_label",
        "block_on_sensitive",
        "block_on_copyright_risk",
        "min_interval_minutes"
      ],
      "properties": {
        "platform": {
          "type": "string",
          "enum": ["youtube", "tiktok", "facebook", "other"]
        },
        "allowed_aspect_ratios": {
          "type": "array",
          "minItems": 1,
          "items": { "type": "string" }
        },
        "max_posts_per_day": { "type": "integer", "minimum": 1 },
        "require_ai_label": { "type": "boolean" },
        "require_fiction_label": { "type": "boolean" },
        "block_on_sensitive": { "type": "boolean" },
        "block_on_copyright_risk": { "type": "boolean" },
        "min_interval_minutes": { "type": "integer", "minimum": 0 }
      }
    }
  }
}
```

**Checkpoint ví dụ (chương 4/10, HTTP 429):**

```json
{
  "last_completed_chapter": 3,
  "total_chapters": 10,
  "reason_code": "http_429",
  "reason_message": "Hết hạn mức (HTTP 429) khi viết chương 4/10. Đã lưu checkpoint. Hãy đổi API/Key rồi chạy tiếp.",
  "resume_from": { "stage": "write_chapter", "chapter_index": 4 },
  "open_config_ui": true,
  "failed_capability_group": "llm"
}
```

---

## 4. `chat_intent_payload.json`

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://vide.local/schemas/chat_intent_payload.json",
  "title": "chat_intent_payload",
  "type": "object",
  "additionalProperties": false,
  "required": [
    "schema_version",
    "conversation_id",
    "project_id",
    "user_message",
    "intent",
    "routing"
  ],
  "properties": {
    "schema_version": { "type": "string", "const": "1.0.0" },
    "conversation_id": { "type": "string", "minLength": 1 },
    "project_id": { "type": "string", "minLength": 1 },
    "user_message": { "type": "string", "minLength": 1 },
    "created_at": { "type": "string", "format": "date-time" },
    "intent": {
      "type": "object",
      "additionalProperties": false,
      "required": ["intent_type", "target_module", "target_ids", "confidence"],
      "properties": {
        "intent_type": {
          "type": "string",
          "enum": [
            "edit_character",
            "edit_world",
            "change_voice",
            "change_channel",
            "fix_failed_step",
            "change_api_config",
            "ask_help",
            "expand_chapter",
            "change_media_format"
          ]
        },
        "target_module": {
          "type": "string",
          "enum": [
            "writer",
            "memory",
            "tts",
            "media",
            "publish",
            "api_config",
            "assistant"
          ]
        },
        "target_ids": {
          "type": "object",
          "additionalProperties": {
            "type": ["string", "integer", "null"]
          }
        },
        "confidence": { "type": "number", "minimum": 0, "maximum": 1 }
      }
    },
    "routing": {
      "type": "object",
      "additionalProperties": false,
      "required": ["orchestrator_model_ref", "dispatched_agents", "dispatched"],
      "properties": {
        "orchestrator_model_ref": { "type": "string" },
        "dispatched": { "type": "boolean" },
        "dispatched_agents": {
          "type": "array",
          "items": { "type": "string" }
        },
        "skip_reason": { "type": ["string", "null"] }
      }
    }
  }
}
```

**Quy tắc routing:** nếu `intent.confidence < 0.5` thì `routing.dispatched` = `false`, `skip_reason` = `low_confidence`, `dispatched_agents` = `[]`.

**Ánh xạ intent → module (bắt buộc):**

| intent_type | target_module | dispatched_agents điển hình |
|-------------|----------------|-----------------------------|
| edit_character | memory | `["memory"]` hoặc `["memory","writer"]` |
| edit_world | memory | `["memory"]` |
| change_voice | tts | `["tts"]` |
| change_channel | publish | `["publish"]` |
| fix_failed_step | theo checkpoint | module của `resume_from.stage` |
| change_api_config | api_config | `["api_config"]` |
| ask_help | assistant | `["assistant"]` |
| expand_chapter | writer | `["writer"]` |
| change_media_format | media | `["media"]` |

`change_voice` phải set `wizard.voice.preview_accepted` = `false` và `status` = `awaiting_voice_preview`.

---

## 5. Quy tắc validate chéo (không chỉ schema)

1. `wizard.min_chapter_words` **luôn** `1501`.
2. `wizard.voice.preview_duration_seconds` **luôn** `30`.
3. Chương `status` = `completed` ⇒ `word_count >= 1501`.
4. `tts_full` bị cấm khi `preview_accepted` = `false` (`reason_code` = `preview_not_accepted`).
5. `secret_ref` / `credentials_ref` không được chứa chuỗi key thô (hook leak-hunter).
6. `publish_mode` = `scheduled` ⇒ `scheduled_at` khác `null`.
7. `checkpoint.total_chapters` = `wizard.chapter_count`.
8. `plot_summaries.word_count` của chương completed (và `stale` = `false`) phải khớp `chapters[].word_count`.
9. `publish_mode` = `immediate` bị cấm khi job `status` ∈ {`blocked`, `needs_review`, `draft`}.
10. Khoảng cách đăng: nếu `last_published_at` + `min_interval_minutes` chưa tới → `reason_code` = `min_interval_violation`, job `status` = `blocked`.
11. Sau `edit_character` / `edit_world` / `expand_chapter` tại chương `k`: mọi `chapters[]` có `chapter_index` > `k` phải `needs_recheck` = `true` và `stale` = `true`; `plot_summaries` tương ứng `stale` = `true`.
12. `change_voice` / `change_media_format`: asset TTS/video/preview cũ đưa vào `stale_asset_ids` (hoặc `wizard.voice.preview_accepted` = `false`); cấm dùng asset đó cho `tts_full` / publish.
13. Sau `expand_attempts` = 3 mà `word_count` <= 1500: `chapter.status` = `failed_short`, `checkpoint.reason_code` = `chapter_too_short`, `project_state.status` = `failed` (hoặc `paused_checkpoint` khi user chờ đổi writer). Cấm `tts_full` và mọi `publish_jobs` chuyển `queued`/`published` khi còn chương mục tiêu chưa `completed` với `word_count` >= 1501.
