"""Resource and writable path resolution for source runs and PyInstaller bundles."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path


def get_source_root() -> Path:
    """Return the repository root when running from source."""
    return Path(__file__).resolve().parents[2]


def get_bundle_root() -> Path:
    """Return sys._MEIPASS (or executable dir when frozen) by PyInstaller, otherwise the repository root."""
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        return Path(sys.executable).resolve().parent
    return get_source_root()


def resolve_resource(relative_path: str | os.PathLike[str]) -> Path:
    """Resolve a bundled resource path, falling back to the source tree if needed."""
    rel = Path(relative_path)
    bundled = get_bundle_root() / rel
    if bundled.exists():
        return bundled
    return get_source_root() / rel


def _try_writable_dir(target: Path) -> bool:
    try:
        target.mkdir(parents=True, exist_ok=True)
        probe = target / ".write_probe"
        probe.write_text("", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def get_save_root() -> Path:
    """Return the user-facing export mirror root for source or frozen runs."""
    if getattr(sys, "frozen", False):
        return get_writable_data_dir() / "save"
    return get_source_root() / "save"


def get_writable_data_dir(app_name: str = "vide_desktop") -> Path:
    """Return a writable directory, falling back across safe locations on PermissionError."""
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            candidates.append(Path(local_app_data) / app_name)
        candidates.append(Path(sys.executable).resolve().parent / ".vide_data" / app_name)
        candidates.append(Path(tempfile.gettempdir()) / app_name)
        candidates.append(Path.cwd() / ".vide_data" / app_name)
    else:
        candidates.append(get_source_root() / ".vide_data" / app_name)
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            candidates.append(Path(local_app_data) / app_name)
        candidates.append(Path(tempfile.gettempdir()) / app_name)
        candidates.append(Path.cwd() / ".vide_data" / app_name)

    for candidate in candidates:
        if _try_writable_dir(candidate):
            return candidate

    raise PermissionError(f"Unable to create a writable data directory for {app_name}")
