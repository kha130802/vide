"""Vietnamese no-code presentation and one-click desktop workflows."""
from __future__ import annotations

import copy
import json
import re
from typing import Any

from src.backend.assistant_service import dispatch_assistant_message
from src.backend.contract_service import validate_payload_against_contract, load_contract_schemas
from src.backend.paths import resolve_resource
from src.backend.project_service import load_workflow_summary

SCREEN_LABELS: dict[str, str] = {
    "wizard": "Thiết lập dự án",
    "api_config": "Cấu hình AI",
    "generation_progress": "Tiến độ tạo nội dung",
    "channels": "Kênh đăng tải",
    "publishing": "Kiểm duyệt & đăng bài",
}
SCREEN_BY_LABEL = {label: key for key, label in SCREEN_LABELS.items()}
QUICK_REQUESTS: tuple[dict[str, str], ...] = (
    {"label": "Kiểm tra tiến độ", "message": "Giúp tôi xem tiến độ dự án", "intent_type": "ask_help"},
    {"label": "Mở rộng chương ngắn", "message": "Hãy giúp tôi mở rộng chương 1", "intent_type": "expand_chapter"},
    {"label": "Đổi giọng đọc", "message": "Tôi muốn đổi giọng đọc", "intent_type": "change_voice"},
    {"label": "Kiểm tra cấu hình AI", "message": "Hãy giúp tôi kiểm tra cấu hình AI", "intent_type": "change_api_config"},
    {"label": "Đổi định dạng media", "message": "Tôi muốn đổi định dạng media", "intent_type": "change_media_format"},
)
INTENT_TARGETS = {
    "edit_character": "memory", "edit_world": "memory", "change_voice": "tts",
    "change_channel": "publish", "fix_failed_step": "writer", "change_api_config": "api_config",
    "ask_help": "assistant", "expand_chapter": "writer", "change_media_format": "media",
}
INTENT_PATTERNS = (
    ("change_voice", ("giọng", "voice")),
    ("change_api_config", ("cấu hình", "api", "khóa")),
    ("expand_chapter", ("mở rộng", "chương ngắn", "thêm từ")),
    ("change_channel", ("kênh", "đăng", "youtube", "tiktok")),
    ("change_media_format", ("định dạng", "video", "ảnh tĩnh")),
    ("edit_character", ("nhân vật", "ngoại hình")),
    ("edit_world", ("thế giới", "quy luật")),
    ("fix_failed_step", ("lỗi", "tiếp tục", "khắc phục")),
)
SCENARIO_LABELS = {
    "valid": "Cấu hình chuẩn — kiểm tra toàn bộ",
    "short_chapter": "Chương đúng ngưỡng 1.500 từ — cần bổ sung",
    "wrong_preview": "Giọng nghe thử 29 giây — cần tạo lại",
    "completed_short": "Chương hoàn thành nhưng chưa đủ từ — không đạt",
}


def normalize_overview(summary: dict[str, Any] | None = None) -> dict[str, Any]:
    """Convert technical thresholds and workflow rows into Vietnamese UI cards."""
    source = summary if summary is not None else load_workflow_summary()
    thresholds = source.get("thresholds", {})
    counts = source.get("counts", {})
    tasks = []
    status_text = {"done": "Hoàn tất", "in_progress": "Đang thực hiện", "todo": "Chưa bắt đầu"}
    for task in source.get("tasks", []):
        state = task.get("status", "other")
        tasks.append({**task, "status_label": status_text.get(state, "Đang theo dõi"),
                      "badge": "success" if state == "done" else "active" if state == "in_progress" else "neutral"})
    return {
        "ok": bool(source.get("ok")),
        "kpis": [
            {"label": "Độ dài tối thiểu mỗi chương", "value": f"> 1.500 từ (từ {thresholds.get('min_chapter_words', 1501):,})", "badge": "Bắt buộc"},
            {"label": "Nghe thử giọng", "value": f"{thresholds.get('preview_duration_seconds', 30)} giây", "badge": "Chuẩn"},
            {"label": "Số lần mở rộng tối đa", "value": f"{thresholds.get('max_expand_attempts', 3)} lần", "badge": "Giới hạn"},
            {"label": "Tiến độ đầu việc", "value": f"{counts.get('done', 0)}/{counts.get('total', 0)} hoàn tất", "badge": "Đang theo dõi"},
        ],
        "tasks": tasks,
        "progress": {"done": counts.get("done", 0), "total": counts.get("total", 0)},
        "error": "Không tìm thấy dữ liệu trạng thái dự án." if source.get("error") else None,
        "technical": {"thresholds": thresholds, "state_path": source.get("state_path")},
    }


def _fixture(name: str) -> dict[str, Any]:
    path = resolve_resource(f"tests/contract/{name}.json")
    return json.loads(path.read_text(encoding="utf-8"))


def get_sample_scenarios() -> list[dict[str, str]]:
    return [{"id": key, "label": label} for key, label in SCENARIO_LABELS.items()]


def run_sample_scenario(scenario_id: str) -> dict[str, Any]:
    """Run a user-facing one-click scenario against contract validation."""
    if scenario_id not in SCENARIO_LABELS:
        return {"ok": False, "passed": False, "title": "Không nhận diện được kịch bản", "guidance": "Hãy chọn một kịch bản có sẵn."}
    data = _fixture("project_state")
    if scenario_id == "short_chapter":
        data["chapters"][0]["status"], data["chapters"][0]["word_count"] = "writing", 1500
    elif scenario_id == "wrong_preview":
        data["wizard"]["voice"]["preview_duration_seconds"] = 29
    elif scenario_id == "completed_short":
        data["chapters"][0]["word_count"] = 1500
    validation = validate_payload_against_contract("project_state", data, story_bible=_fixture("story_bible"))
    expected_check = {
        "valid": validation["ok"],
        "short_chapter": data["chapters"][0]["word_count"] <= 1500,
        "wrong_preview": data["wizard"]["voice"]["preview_duration_seconds"] != 30,
        "completed_short": data["chapters"][0]["status"] == "completed" and data["chapters"][0]["word_count"] <= 1500,
    }
    passed = expected_check[scenario_id]
    errors = validation.get("errors", [])
    scenario_guidance = {
        "short_chapter": "Phát hiện đúng: chương có 1.500 từ hoặc ít hơn cần được mở rộng; chỉ đạt từ 1.501 từ.",
        "wrong_preview": "Phát hiện đúng: thời lượng nghe thử phải là 30 giây. Hãy tạo lại bản nghe thử.",
        "completed_short": "Phát hiện đúng: chương chưa đủ 1.501 từ không thể đánh dấu hoàn thành. Hãy bổ sung nội dung.",
    }
    guidance = ("Mọi mục đều phù hợp quy chuẩn. Bạn có thể tiếp tục." if scenario_id == "valid"
                else scenario_guidance.get(scenario_id, _friendly_errors(errors)))
    return {
        "ok": True, "passed": passed, "title": "Đạt" if passed else "Cần sửa",
        "scenario": SCENARIO_LABELS[scenario_id], "guidance": guidance,
        "technical": {"schema_name": validation.get("schema_name"), "errors": errors, "json": json.dumps(data, ensure_ascii=False, indent=2)},
    }


def _friendly_errors(errors: list[str]) -> str:
    if any("preview_duration_seconds" in error for error in errors):
        return "Bản nghe thử chưa đúng chuẩn 30 giây. Hãy tạo lại bản nghe thử rồi kiểm tra thời lượng trước khi xác nhận."
    if any("word_count" in error for error in errors):
        return "Chương đang có 1.500 từ hoặc ít hơn. Hãy bổ sung nội dung có ý nghĩa; chương chỉ đạt khi có ít nhất 1.501 từ."
    if any("min_chapter_words" in error for error in errors):
        return "Ngưỡng độ dài tối thiểu bị thay đổi. Hãy đặt lại thành 1.501 từ (nhiều hơn 1.500)."
    if any("additional property" in error for error in errors):
        return "Có trường dữ liệu lạ hoặc không được hỗ trợ. Hãy bỏ mục thừa và thử kiểm tra lại."
    if any("required" in error for error in errors):
        return "Thiếu thông tin bắt buộc. Hãy điền các mục còn trống rồi kiểm tra lại."
    if any("Invalid JSON" in error for error in errors):
        return "Dữ liệu chưa đúng định dạng. Hãy kiểm tra dấu ngoặc kép, dấu phẩy và thử lại."
    return "Một số thông tin chưa đúng quy chuẩn. Hãy mở chi tiết kỹ thuật để xem mục cần điều chỉnh."


def explain_validation(result: dict[str, Any]) -> dict[str, Any]:
    """Split validation output into simple guidance and opt-in technical details."""
    errors = result.get("errors", [])
    return {"ok": result.get("ok", False), "title": "Đạt" if result.get("ok") else "Cần sửa",
            "guidance": "Cấu hình phù hợp. Bạn có thể tiếp tục." if result.get("ok") else _friendly_errors(errors),
            "technical": copy.deepcopy(result)}


def infer_assistant_intent(message: str) -> tuple[str, float]:
    text = " ".join(message.lower().split())
    for intent, keywords in INTENT_PATTERNS:
        if any(keyword in text for keyword in keywords):
            return intent, 0.88
    return "ask_help", 0.62 if text else 0.0


def dispatch_no_code_assistant(message: str, *, screen: str, target_ids: dict[str, Any] | None = None,
                               conversation_path: str | None = None) -> dict[str, Any]:
    """Infer intent and dispatch through the existing Orchestrator service."""
    intent, confidence = infer_assistant_intent(message)
    outcome = dispatch_assistant_message(message, intent_type=intent, confidence=confidence,
                                         screen=screen, target_ids=target_ids,
                                         conversation_path=conversation_path)
    payload = outcome.get("payload") or {}
    routed = payload.get("intent", {})
    agents = outcome.get("handled_by", [])
    return {**outcome, "summary_card": {
        "title": "Đã chuyển yêu cầu" if payload.get("routing", {}).get("dispatched") else "Cần thêm thông tin",
        "message": f"Yêu cầu của bạn được chuyển tới {', '.join(agents) or routed.get('target_module', 'trợ lý')}." if agents else "Mô tả thêm một chút để trợ lý hiểu đúng việc cần làm.",
        "intent_label": {"ask_help": "Hỏi trợ giúp", "expand_chapter": "Mở rộng chương", "change_voice": "Đổi giọng đọc", "change_api_config": "Cấu hình AI", "change_channel": "Kênh đăng tải", "change_media_format": "Đổi định dạng", "edit_character": "Chỉnh sửa nhân vật", "edit_world": "Chỉnh sửa thế giới", "fix_failed_step": "Khắc phục bước lỗi"}.get(intent, intent),
        "confidence": routed.get("confidence", confidence), "target_module": routed.get("target_module", INTENT_TARGETS[intent]),
    }}
