"""Unit tests for pure-Python UI theme tokens and headless-safe helpers."""
from __future__ import annotations

from dataclasses import fields
import pytest

from src.ui import theme


class _DummyWidget:
    """Minimal widget stub recording ``configure(**kwargs)`` calls."""

    def __init__(self) -> None:
        self.configured: dict[str, object] = {}

    def configure(self, **kwargs: object) -> None:
        self.configured.update(kwargs)


def test_palettes_have_all_required_tokens_and_dark_default() -> None:
    expected_keys = {
        "bg_app",
        "bg_sidebar",
        "bg_surface",
        "bg_surface_elevated",
        "border",
        "border_subtle",
        "text_primary",
        "text_secondary",
        "text_muted",
        "accent",
        "accent_hover",
        "accent_text",
        "success",
        "warning",
        "error",
        "info",
    }
    assert theme.DEFAULT_THEME_MODE == "dark"
    assert set(theme.PALETTES.keys()) == {"dark", "light"}

    for mode, palette in theme.PALETTES.items():
        field_names = {f.name for f in fields(palette)}
        assert expected_keys.issubset(field_names), f"Missing tokens in {mode}"
        for key in expected_keys:
            value = getattr(palette, key)
            assert isinstance(value, str) and value.startswith("#"), f"{mode}.{key}={value!r}"


def test_layout_tokens_present_and_positive() -> None:
    expected_layout = (
        "pad_xs",
        "pad_sm",
        "pad_md",
        "pad_lg",
        "gap",
        "radius_sm",
        "radius_md",
        "radius_lg",
        "border_width",
    )
    for name in expected_layout:
        value = getattr(theme.LAYOUT, name)
        assert isinstance(value, int) and value > 0


def test_typography_and_headless_font_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(theme, "ctk", None)
    for role in ("title", "heading", "subheading", "body", "small", "mono"):
        spec = theme.make_font(role)
        assert isinstance(spec, theme.FontSpec)
        assert spec.size > 0
        assert spec.family

    class _BrokenCtk:
        class CTkFont:
            def __init__(self, **kwargs: object) -> None:
                raise RuntimeError("no display")

    monkeypatch.setattr(theme, "ctk", _BrokenCtk)
    fallback = theme.make_font("title")
    assert isinstance(fallback, theme.FontSpec)
    assert fallback.weight == "bold"


def test_apply_appearance_mode_handles_missing_ctk(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(theme, "ctk", None)
    light = theme.apply_appearance_mode("light")
    assert light == theme.PALETTES["light"]
    assert theme.get_palette() == theme.PALETTES["light"]

    dark = theme.apply_appearance_mode("dark")
    assert dark == theme.PALETTES["dark"]
    assert theme.get_palette() == theme.PALETTES["dark"]

    with pytest.raises(ValueError):
        theme.apply_appearance_mode("sepia")


def test_widget_styling_helpers_work_without_display(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(theme, "ctk", None)
    palette = theme.apply_appearance_mode("dark")

    card = _DummyWidget()
    theme.style_card(card, elevated=False)
    assert card.configured["fg_color"] == palette.bg_surface
    assert card.configured["border_color"] == palette.border_subtle

    elevated_card = _DummyWidget()
    theme.style_card(elevated_card, elevated=True)
    assert elevated_card.configured["fg_color"] == palette.bg_surface_elevated
    assert elevated_card.configured["border_color"] == palette.border

    for variant in ("primary", "secondary", "ghost", "danger"):
        btn = _DummyWidget()
        theme.style_button(btn, variant=variant)
        assert "fg_color" in btn.configured
        assert "text_color" in btn.configured

    with pytest.raises(ValueError):
        theme.style_button(_DummyWidget(), variant="unknown")  # type: ignore[arg-type]

    entry = _DummyWidget()
    theme.style_entry(entry)
    assert entry.configured["fg_color"] == palette.bg_surface_elevated
    assert entry.configured["text_color"] == palette.text_primary

    textbox = _DummyWidget()
    theme.style_textbox(textbox, mono=True)
    assert textbox.configured["fg_color"] == palette.bg_surface_elevated
    assert textbox.configured["corner_radius"] == theme.LAYOUT.radius_sm


def test_mask_secret_preview() -> None:
    assert theme.mask_secret_preview(None) == ""
    assert theme.mask_secret_preview("") == ""
    assert theme.mask_secret_preview("   ") == ""
    assert theme.mask_secret_preview("abc") == "••••"
    assert theme.mask_secret_preview("123456") == "••••"
    assert theme.mask_secret_preview("12345678") == "12••••"
    masked = theme.mask_secret_preview("sk-proj-secret1234567890xy")
    assert masked == "sk-p••••xy"
    assert "secret1234567890" not in masked
