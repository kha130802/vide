"""Desktop frontend package using customtkinter with a headless fallback."""

from src.frontend.app import TAB_TITLES, DesktopAppController, VideDesktopApp, create_app
from src.frontend.main import main

__all__ = [
    "DesktopAppController",
    "TAB_TITLES",
    "VideDesktopApp",
    "create_app",
    "main",
]
