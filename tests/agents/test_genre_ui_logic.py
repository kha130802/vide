from __future__ import annotations

from src.frontend.app import DesktopAppController


def test_primary_and_secondary_genres_are_ordered_unique_and_never_duplicate(tmp_path):
    controller = DesktopAppController(audio_preferences_path=tmp_path / "prefs.json")
    controller.add_genre("Kinh dị")
    controller.add_genre("Tình cảm")
    controller.select_primary_genre("Kinh dị")
    assert controller.main_genre == "Kinh dị"
    assert controller.genres == ["Kinh dị", "Tình cảm"]

    controller.select_genre("KINH DỊ", True)
    assert controller.genres == ["Kinh dị", "Tình cảm"]
    assert "Kinh dị" not in controller.secondary_genre_options

    controller.select_primary_genre("Tình cảm")
    assert controller.genres == ["Tình cảm"]
    assert "Tình cảm" not in controller.secondary_genre_options
    assert controller.select_genre("tình cảm", True) == ["Tình cảm"]

    controller.select_genre("Phiêu lưu", True)
    assert controller.genres == ["Tình cảm", "Phiêu lưu"]
    controller.select_genre("TÌNH CẢM", False)
    assert controller.genres == ["Tình cảm", "Phiêu lưu"]


def test_primary_is_first_after_reopen_and_primary_deletion_promotes_next(tmp_path):
    path = tmp_path / "prefs.json"
    controller = DesktopAppController(audio_preferences_path=path)
    controller.add_genre("Kinh dị")
    controller.add_genre("Trinh thám")
    controller.select_primary_genre("Kinh dị")
    controller.select_genre("Trinh thám", True)
    controller.select_primary_genre("Trinh thám")
    controller.select_genre("Kinh dị", True)
    reopened = DesktopAppController(audio_preferences_path=path)
    assert reopened.genres == ["Trinh thám", "Kinh dị"]
    reopened.delete_genre("Trinh thám")
    assert reopened.main_genre == "Kinh dị"
    assert reopened.genres == ["Kinh dị"]
