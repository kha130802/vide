from __future__ import annotations

from pathlib import Path
import sys
import pytest


@pytest.fixture(autouse=True)
def _isolate_writable_data_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    if request.node.name == "test_get_writable_data_dir_falls_back_on_permission_error":
        return
    target = tmp_path / "vide_data"
    target.mkdir(parents=True, exist_ok=True)

    from src.backend import paths

    original = paths.get_writable_data_dir
    isolated = lambda app_name="vide_desktop": target
    monkeypatch.setattr(paths, "get_writable_data_dir", isolated)

    save_root = tmp_path / "save"
    original_save_root = paths.get_save_root
    isolated_save_root = lambda: save_root
    monkeypatch.setattr(paths, "get_save_root", isolated_save_root)

    # Patch references imported before the fixture runs too (notably the
    # module-level aliases in src.frontend.app), not only the source functions.
    for module in tuple(sys.modules.values()):
        if getattr(module, "get_writable_data_dir", None) is original:
            monkeypatch.setattr(module, "get_writable_data_dir", isolated)
        if getattr(module, "get_save_root", None) is original_save_root:
            monkeypatch.setattr(module, "get_save_root", isolated_save_root)
