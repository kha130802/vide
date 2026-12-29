"""Desktop backend services for path resolution, contract validation, and assistant routing."""

from src.backend.assistant_service import (
    DEFAULT_SCREENS,
    SUPPORTED_INTENTS,
    dispatch_assistant_message,
    get_assistant_mount,
)
from src.backend.contract_service import (
    SCHEMA_NAMES,
    load_contract_schemas,
    validate_all_fixtures,
    validate_json_text,
    validate_payload_against_contract,
)
from src.backend.paths import get_bundle_root, get_save_root, get_writable_data_dir, resolve_resource
from src.backend.project_service import STANDARD_THRESHOLDS, load_workflow_summary
from src.backend.no_code_service import (
    SCREEN_LABELS,
    dispatch_no_code_assistant,
    explain_validation,
    get_sample_scenarios,
    infer_assistant_intent,
    normalize_overview,
    run_sample_scenario,
)

__all__ = [
    "DEFAULT_SCREENS",
    "SCHEMA_NAMES",
    "STANDARD_THRESHOLDS",
    "SUPPORTED_INTENTS",
    "SCREEN_LABELS",
    "dispatch_no_code_assistant",
    "explain_validation",
    "get_sample_scenarios",
    "infer_assistant_intent",
    "normalize_overview",
    "run_sample_scenario",
    "dispatch_assistant_message",
    "get_assistant_mount",
    "get_bundle_root",
    "get_save_root",
    "get_writable_data_dir",
    "load_contract_schemas",
    "load_workflow_summary",
    "resolve_resource",
    "validate_all_fixtures",
    "validate_json_text",
    "validate_payload_against_contract",
]
