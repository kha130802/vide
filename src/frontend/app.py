"""Desktop UI (customtkinter) and controller backed by src.backend."""
from __future__ import annotations

import json
from typing import Any

try:
    import customtkinter as ctk
except ImportError:  # pragma: no cover - fallback for headless/minimal environments
    ctk = None

from src.backend import (
    DEFAULT_SCREENS,
    SCHEMA_NAMES,
    SUPPORTED_INTENTS,
    dispatch_assistant_message,
    get_assistant_mount,
    load_workflow_summary,
    resolve_resource,
    validate_all_fixtures,
    validate_json_text,
)

TAB_TITLES: tuple[str, ...] = (
    "Trạng thái & Chuẩn dự án",
    "Kiểm tra Contract & Schema",
    "Điều phối & Trợ lý",
)


class DesktopAppController:
    """Framework-neutral controller bridging frontend actions to src.backend."""

    def fetch_project_overview(self) -> dict[str, Any]:
        return load_workflow_summary()

    def run_all_fixture_checks(self) -> dict[str, Any]:
        return validate_all_fixtures()

    def load_sample_json(self, schema_name: str) -> str:
        sample_path = resolve_resource(f"tests/contract/{schema_name}.json")
        if sample_path.exists():
            return sample_path.read_text(encoding="utf-8")
        return "{}"

    def validate_custom_json(self, schema_name: str, raw_json: str) -> dict[str, Any]:
        story_bible_raw = None
        if schema_name == "project_state":
            sb_path = resolve_resource("tests/contract/story_bible.json")
            if sb_path.exists():
                story_bible_raw = sb_path.read_text(encoding="utf-8")
        return validate_json_text(schema_name, raw_json, story_bible_raw=story_bible_raw)

    def fetch_assistant_mount(self, screen: str) -> dict[str, Any]:
        return get_assistant_mount(screen)

    def send_assistant_command(
        self,
        *,
        user_message: str,
        intent_type: str,
        confidence: float,
        screen: str,
    ) -> dict[str, Any]:
        return dispatch_assistant_message(
            user_message=user_message,
            intent_type=intent_type,
            confidence=confidence,
            screen=screen,
        )


class HeadlessDesktopShell:
    """Minimal non-GUI shell used when customtkinter is unavailable or in headless mode."""

    def __init__(self, controller: DesktopAppController | None = None) -> None:
        self.controller = controller or DesktopAppController()
        self.tabs = list(TAB_TITLES)
        self.last_overview = self.controller.fetch_project_overview()
        self.last_contract_report = self.controller.run_all_fixture_checks()
        self.last_assistant_mount = self.controller.fetch_assistant_mount("wizard")

    def run(self) -> int:
        return 0


class VideDesktopApp:
    """CustomTkinter desktop application for project status, contract validation, and assistant routing."""

    def __init__(self, controller: DesktopAppController | None = None) -> None:
        if ctk is None:
            raise RuntimeError("customtkinter is not installed in this environment")
        self.controller = controller or DesktopAppController()
        ctk.set_appearance_mode("System")
        ctk.set_default_color_theme("blue")

        self.root = ctk.CTk()
        self.root.title("Vide Desktop — Contract & Orchestrator")
        self.root.geometry("980x680")

        self.tabview = ctk.CTkTabview(self.root)
        self.tabview.pack(fill="both", expand=True, padx=14, pady=14)
        for title in TAB_TITLES:
            self.tabview.add(title)

        self._build_status_tab(self.tabview.tab(TAB_TITLES[0]))
        self._build_contract_tab(self.tabview.tab(TAB_TITLES[1]))
        self._build_assistant_tab(self.tabview.tab(TAB_TITLES[2]))

    def _build_status_tab(self, parent: Any) -> None:
        header = ctk.CTkFrame(parent)
        header.pack(fill="x", padx=10, pady=(10, 6))
        self.status_summary_label = ctk.CTkLabel(header, text="", anchor="w", justify="left")
        self.status_summary_label.pack(side="left", fill="x", expand=True, padx=10, pady=8)
        ctk.CTkButton(header, text="Làm mới", command=self.refresh_status_tab, width=110).pack(
            side="right", padx=10, pady=8
        )

        self.status_box = ctk.CTkTextbox(parent, wrap="word")
        self.status_box.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.refresh_status_tab()

    def refresh_status_tab(self) -> None:
        summary = self.controller.fetch_project_overview()
        thresholds = summary["thresholds"]
        counts = summary["counts"]
        self.status_summary_label.configure(
            text=(
                f"Schema v{thresholds['schema_version']} | "
                f"min_chapter_words={thresholds['min_chapter_words']} | "
                f"preview_duration_seconds={thresholds['preview_duration_seconds']} | "
                f"Tasks done: {counts['done']}/{counts['total']}"
            )
        )
        lines = [f"Nguồn: {summary['state_path']}", ""]
        for task in summary["tasks"]:
            lines.append(
                f"- {task['task_id']} [{task['status']}] ({task['role']}): {task['title']} — {task['note']}"
            )
        if summary.get("error"):
            lines.append(f"\nLỗi: {summary['error']}")
        self.status_box.delete("1.0", "end")
        self.status_box.insert("1.0", "\n".join(lines))

    def _build_contract_tab(self, parent: Any) -> None:
        controls = ctk.CTkFrame(parent)
        controls.pack(fill="x", padx=10, pady=(10, 6))

        self.schema_var = ctk.StringVar(value=SCHEMA_NAMES[0])
        ctk.CTkOptionMenu(
            controls,
            values=list(SCHEMA_NAMES),
            variable=self.schema_var,
            command=lambda _: self.load_selected_fixture(),
        ).pack(side="left", padx=8, pady=8)
        ctk.CTkButton(controls, text="Validate 4 Fixture", command=self.run_all_fixtures).pack(
            side="left", padx=6, pady=8
        )
        ctk.CTkButton(controls, text="Kiểm tra JSON", command=self.validate_editor_json).pack(
            side="left", padx=6, pady=8
        )

        self.contract_editor = ctk.CTkTextbox(parent, wrap="none", height=300)
        self.contract_editor.pack(fill="both", expand=True, padx=10, pady=(0, 6))
        self.contract_output = ctk.CTkTextbox(parent, wrap="word", height=160)
        self.contract_output.pack(fill="x", padx=10, pady=(0, 10))
        self.load_selected_fixture()

    def load_selected_fixture(self) -> None:
        raw = self.controller.load_sample_json(self.schema_var.get())
        self.contract_editor.delete("1.0", "end")
        self.contract_editor.insert("1.0", raw)

    def run_all_fixtures(self) -> None:
        report = self.controller.run_all_fixture_checks()
        lines = [f"Tổng kết: {'PASS' if report['ok'] else 'FAIL'} (errors={report['error_count']})"]
        for item in report["results"]:
            status = "OK" if item["ok"] else "FAIL"
            lines.append(f"- {item['schema_name']} [{status}] ({item['schema_id']})")
            for err in item["errors"]:
                lines.append(f"  * {err}")
        self.contract_output.delete("1.0", "end")
        self.contract_output.insert("1.0", "\n".join(lines))

    def validate_editor_json(self) -> None:
        result = self.controller.validate_custom_json(
            self.schema_var.get(), self.contract_editor.get("1.0", "end").strip()
        )
        text = "HỢP LỆ (0 lỗi)" if result["ok"] else "KHÔNG HỢP LỆ:\n- " + "\n- ".join(result["errors"])
        self.contract_output.delete("1.0", "end")
        self.contract_output.insert("1.0", text)

    def _build_assistant_tab(self, parent: Any) -> None:
        top = ctk.CTkFrame(parent)
        top.pack(fill="x", padx=10, pady=(10, 6))

        self.screen_var = ctk.StringVar(value=DEFAULT_SCREENS[0])
        self.intent_var = ctk.StringVar(value="ask_help")
        self.confidence_var = ctk.StringVar(value="0.92")

        ctk.CTkOptionMenu(top, values=list(DEFAULT_SCREENS), variable=self.screen_var).pack(
            side="left", padx=6, pady=8
        )
        ctk.CTkOptionMenu(top, values=list(SUPPORTED_INTENTS), variable=self.intent_var).pack(
            side="left", padx=6, pady=8
        )
        ctk.CTkEntry(top, textvariable=self.confidence_var, width=70).pack(side="left", padx=6, pady=8)

        self.message_entry = ctk.CTkEntry(parent, placeholder_text="Nhập yêu cầu cho Floating Assistant...")
        self.message_entry.pack(fill="x", padx=10, pady=(0, 6))
        ctk.CTkButton(parent, text="Gửi điều phối", command=self.send_assistant_request).pack(
            anchor="w", padx=10, pady=(0, 6)
        )

        self.assistant_output = ctk.CTkTextbox(parent, wrap="word")
        self.assistant_output.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.send_assistant_request()

    def send_assistant_request(self) -> None:
        try:
            confidence = float(self.confidence_var.get())
        except ValueError:
            confidence = 0.0
        result = self.controller.send_assistant_command(
            user_message=self.message_entry.get() or "Kiểm tra tiến độ hiện tại",
            intent_type=self.intent_var.get(),
            confidence=confidence,
            screen=self.screen_var.get(),
        )
        self.assistant_output.delete("1.0", "end")
        self.assistant_output.insert("1.0", json.dumps(result, ensure_ascii=False, indent=2))

    def run(self) -> int:
        self.root.mainloop()
        return 0


def create_app(*, headless: bool = False) -> VideDesktopApp | HeadlessDesktopShell:
    """Create either the interactive customtkinter app or the headless fallback shell."""
    if headless or ctk is None:
        return HeadlessDesktopShell()
    return VideDesktopApp()
