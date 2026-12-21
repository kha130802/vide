"""Pure-Python UI theme tokens and styling helpers for VideDesktopApp.

This module intentionally avoids external JSON/asset file dependencies so it
works reliably both from source and inside PyInstaller bundles
(``dist/VideDesktopApp/``), as well as in headless environments without a
Tkinter display or installed fonts.
"""
from __future__ import annotations

from dataclasses import dataclass
import sys
import tkinter as tk
from tkinter import font as tkfont
from typing import Any, Literal

try:
    import customtkinter as ctk
except ImportError:  # pragma: no cover
    ctk = None

ThemeMode = Literal["dark", "light"]
ButtonVariant = Literal["primary", "secondary", "ghost", "danger"]
FontRole = Literal["title", "heading", "subheading", "body", "small", "mono"]

DEFAULT_THEME_MODE: ThemeMode = "dark"


@dataclass(frozen=True)
class ColorPalette:
    """Semantic color tokens for a single appearance mode."""

    bg_app: str
    bg_sidebar: str
    bg_surface: str
    bg_surface_elevated: str
    border: str
    border_subtle: str
    text_primary: str
    text_secondary: str
    text_muted: str
    accent: str
    accent_hover: str
    accent_text: str
    success: str
    warning: str
    error: str
    info: str
    danger_hover: str = "#B91C1C"


@dataclass(frozen=True)
class SpacingShapeTokens:
    """Spacing, gap, corner radius, and border width tokens."""

    pad_xs: int = 4
    pad_sm: int = 8
    pad_md: int = 16
    pad_lg: int = 24
    gap: int = 12
    radius_sm: int = 6
    radius_md: int = 12
    radius_lg: int = 16
    border_width: int = 1


@dataclass(frozen=True)
class FontSpec:
    """Headless-safe font descriptor used for typography scale and fallback."""

    family: str
    size: int
    weight: Literal["normal", "bold"] = "normal"


@dataclass(frozen=True)
class ThemeTokens:
    """Complete theme bundle combining palette, layout, and typography scale."""

    mode: ThemeMode
    colors: ColorPalette
    layout: SpacingShapeTokens
    fonts: dict[FontRole, FontSpec]


PALETTES: dict[ThemeMode, ColorPalette] = {
    "dark": ColorPalette(
        bg_app="#0F141E",
        bg_sidebar="#151B28",
        bg_surface="#1B2230",
        bg_surface_elevated="#242D3F",
        border="#334155",
        border_subtle="#253042",
        text_primary="#F1F5F9",
        text_secondary="#CBD5E1",
        text_muted="#94A3B8",
        accent="#3B82F6",
        accent_hover="#2563EB",
        accent_text="#FFFFFF",
        success="#22C55E",
        warning="#F59E0B",
        error="#EF4444",
        info="#38BDF8",
        danger_hover="#DC2626",
    ),
    "light": ColorPalette(
        bg_app="#F4F7FB",
        bg_sidebar="#EBF0F7",
        bg_surface="#FFFFFF",
        bg_surface_elevated="#F8FAFC",
        border="#CBD5E1",
        border_subtle="#E2E8F0",
        text_primary="#0F172A",
        text_secondary="#334155",
        text_muted="#64748B",
        accent="#2563EB",
        accent_hover="#1D4ED8",
        accent_text="#FFFFFF",
        success="#16A34A",
        warning="#D97706",
        error="#DC2626",
        info="#0284C7",
        danger_hover="#B91C1C",
    ),
}

LAYOUT = SpacingShapeTokens()

UI_FONT_CANDIDATES: tuple[str, ...] = ("Segoe UI", "Roboto", "Arial", "TkDefaultFont")
MONO_FONT_CANDIDATES: tuple[str, ...] = ("Cascadia Mono", "Consolas", "Courier New", "TkFixedFont")

TYPOGRAPHY_SCALE: dict[FontRole, tuple[int, Literal["normal", "bold"], bool]] = {
    "title": (24, "bold", False),
    "heading": (18, "bold", False),
    "subheading": (15, "bold", False),
    "body": (13, "normal", False),
    "small": (11, "normal", False),
    "mono": (12, "normal", True),
}

_active_mode: ThemeMode = DEFAULT_THEME_MODE


def normalize_mode(mode: str | None) -> ThemeMode:
    """Normalize an appearance mode string to ``'dark'`` or ``'light'``."""
    if mode is None:
        return _active_mode
    normalized = str(mode).strip().lower()
    if normalized not in PALETTES:
        raise ValueError(f"Unsupported theme mode: {mode!r}. Expected 'dark' or 'light'.")
    return normalized  # type: ignore[return-value]


def get_palette(mode: str | None = None) -> ColorPalette:
    """Return the ``ColorPalette`` for the given (or active) mode."""
    return PALETTES[normalize_mode(mode)]


def _available_font_families() -> set[str]:
    """Query installed Tk font families only when a Tk root is already active."""
    if getattr(tk, "_default_root", None) is None:
        return set()
    try:
        return set(tkfont.families())
    except Exception:
        return set()


def resolve_font_family(*, mono: bool = False) -> str:
    """Pick the best Vietnamese-capable font family with safe fallbacks."""
    candidates = MONO_FONT_CANDIDATES if mono else UI_FONT_CANDIDATES
    installed = _available_font_families()
    if installed:
        for family in candidates:
            if family in installed:
                return family
    if sys.platform.startswith("win"):
        return candidates[0]
    return candidates[1] if len(candidates) > 1 else candidates[0]


def get_font_spec(
    role: FontRole = "body",
    *,
    size: int | None = None,
    weight: Literal["normal", "bold"] | None = None,
    family: str | None = None,
) -> FontSpec:
    """Return a ``FontSpec`` for the requested typography role."""
    if role not in TYPOGRAPHY_SCALE:
        raise ValueError(f"Unsupported font role: {role!r}.")
    default_size, default_weight, is_mono = TYPOGRAPHY_SCALE[role]
    resolved_family = family or resolve_font_family(mono=is_mono)
    return FontSpec(
        family=resolved_family,
        size=size if size is not None else default_size,
        weight=weight if weight is not None else default_weight,
    )


def make_font(
    role: FontRole = "body",
    *,
    size: int | None = None,
    weight: Literal["normal", "bold"] | None = None,
    family: str | None = None,
) -> Any:
    """Create a ``ctk.CTkFont`` for ``role``, falling back to ``FontSpec`` if headless."""
    spec = get_font_spec(role, size=size, weight=weight, family=family)
    if ctk is not None:
        try:
            return ctk.CTkFont(family=spec.family, size=spec.size, weight=spec.weight)
        except Exception:
            pass
    return spec


def _is_ctk_font(value: Any) -> bool:
    return ctk is not None and isinstance(value, ctk.CTkFont)


def get_theme(mode: str | None = None) -> ThemeTokens:
    """Return the full ``ThemeTokens`` bundle for the given (or active) mode."""
    resolved = normalize_mode(mode)
    fonts: dict[FontRole, FontSpec] = {
        role: get_font_spec(role) for role in TYPOGRAPHY_SCALE
    }
    return ThemeTokens(
        mode=resolved,
        colors=PALETTES[resolved],
        layout=LAYOUT,
        fonts=fonts,
    )


def apply_appearance_mode(mode: str = DEFAULT_THEME_MODE) -> ColorPalette:
    """Set active appearance mode and sync CustomTkinter when available."""
    global _active_mode
    resolved = normalize_mode(mode)
    _active_mode = resolved
    if ctk is not None:
        try:
            ctk.set_appearance_mode("Dark" if resolved == "dark" else "Light")
        except Exception:
            pass
    return PALETTES[resolved]


def style_card(frame: Any, elevated: bool = False, *, mode: str | None = None) -> Any:
    """Apply consistent surface card styling to a ``CTkFrame``-like widget."""
    palette = get_palette(mode)
    frame.configure(
        fg_color=palette.bg_surface_elevated if elevated else palette.bg_surface,
        border_color=palette.border if elevated else palette.border_subtle,
        border_width=LAYOUT.border_width,
        corner_radius=LAYOUT.radius_md,
    )
    return frame


def style_button(
    btn: Any,
    variant: ButtonVariant = "primary",
    *,
    mode: str | None = None,
) -> Any:
    """Apply consistent button styling for ``primary|secondary|ghost|danger``."""
    palette = get_palette(mode)
    variant_styles: dict[ButtonVariant, dict[str, Any]] = {
        "primary": {
            "fg_color": palette.accent,
            "hover_color": palette.accent_hover,
            "text_color": palette.accent_text,
            "border_width": 0,
            "border_color": palette.accent,
        },
        "secondary": {
            "fg_color": palette.bg_surface_elevated,
            "hover_color": palette.border,
            "text_color": palette.text_primary,
            "border_width": LAYOUT.border_width,
            "border_color": palette.border,
        },
        "ghost": {
            "fg_color": "transparent",
            "hover_color": palette.bg_surface_elevated,
            "text_color": palette.text_secondary,
            "border_width": 0,
            "border_color": palette.border_subtle,
        },
        "danger": {
            "fg_color": palette.error,
            "hover_color": palette.danger_hover,
            "text_color": palette.accent_text,
            "border_width": 0,
            "border_color": palette.error,
        },
    }
    if variant not in variant_styles:
        raise ValueError(
            f"Unsupported button variant: {variant!r}. "
            "Expected 'primary', 'secondary', 'ghost', or 'danger'."
        )
    kwargs: dict[str, Any] = {
        **variant_styles[variant],
        "corner_radius": LAYOUT.radius_sm,
    }
    font_obj = make_font("body", weight="bold" if variant in {"primary", "danger"} else "normal")
    if _is_ctk_font(font_obj):
        kwargs["font"] = font_obj
    btn.configure(**kwargs)
    return btn


def style_checkbox(checkbox: Any, *, mode: str | None = None) -> Any:
    """Apply semantic palette tokens to a ``CTkCheckBox``-like widget."""
    palette = get_palette(mode)
    checkbox.configure(
        fg_color=palette.accent,
        hover_color=palette.accent_hover,
        text_color=palette.text_primary,
        checkmark_color=palette.accent_text,
        border_color=palette.border,
        border_width=LAYOUT.border_width,
        corner_radius=LAYOUT.radius_sm,
    )
    return checkbox


def style_entry(entry: Any, *, mode: str | None = None) -> Any:
    """Apply consistent styling to a ``CTkEntry``-like widget."""
    palette = get_palette(mode)
    kwargs: dict[str, Any] = {
        "fg_color": palette.bg_surface_elevated,
        "border_color": palette.border,
        "border_width": LAYOUT.border_width,
        "text_color": palette.text_primary,
        "placeholder_text_color": palette.text_muted,
        "corner_radius": LAYOUT.radius_sm,
    }
    font_obj = make_font("body")
    if _is_ctk_font(font_obj):
        kwargs["font"] = font_obj
    entry.configure(**kwargs)
    return entry


def style_textbox(textbox: Any, mono: bool = False, *, mode: str | None = None) -> Any:
    """Apply consistent styling to a ``CTkTextbox``-like widget."""
    palette = get_palette(mode)
    kwargs: dict[str, Any] = {
        "fg_color": palette.bg_surface_elevated,
        "border_color": palette.border,
        "border_width": LAYOUT.border_width,
        "text_color": palette.text_primary,
        "corner_radius": LAYOUT.radius_sm,
    }
    font_obj = make_font("mono" if mono else "body")
    if _is_ctk_font(font_obj):
        kwargs["font"] = font_obj
    textbox.configure(**kwargs)
    return textbox


def mask_secret_preview(
    value: str | None,
    *,
    visible_prefix: int = 4,
    visible_suffix: int = 2,
) -> str:
    """Return a masked preview of a secret/API key without exposing raw credentials."""
    if not value:
        return ""
    cleaned = str(value).strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 6:
        return "••••"
    if len(cleaned) <= visible_prefix + visible_suffix + 2:
        return f"{cleaned[:2]}••••"
    return f"{cleaned[:visible_prefix]}••••{cleaned[-visible_suffix:]}"


__all__ = [
    "ButtonVariant",
    "ColorPalette",
    "DEFAULT_THEME_MODE",
    "FontRole",
    "FontSpec",
    "LAYOUT",
    "PALETTES",
    "SpacingShapeTokens",
    "TYPOGRAPHY_SCALE",
    "ThemeMode",
    "ThemeTokens",
    "apply_appearance_mode",
    "get_font_spec",
    "get_palette",
    "get_theme",
    "make_font",
    "mask_secret_preview",
    "normalize_mode",
    "resolve_font_family",
    "style_button",
    "style_card",
    "style_checkbox",
    "style_entry",
    "style_textbox",
]
