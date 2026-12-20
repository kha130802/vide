from __future__ import annotations

from pathlib import Path
import pytest


@pytest.fixture(autouse=True)
def _isolate_writable_data_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    if request.node.name == "test_get_writable_data_dir_falls_back_on_permission_error":
        return
    target = tmp_path / "vide_data"
    target.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr("src.backend.paths.get_writable_data_dir", lambda app_name="vide_desktop": target)
    monkeypatch.setattr("src.backend.get_writable_data_dir", lambda app_name="vide_desktop": target)
