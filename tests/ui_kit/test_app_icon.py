"""The application icon follows the theme everywhere the program draws it."""
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PyQt5.QtGui import QImage

from mf4_analyzer.app_meta import APP_ICON_SIZES, app_icon_path, app_shortcut_icon_path
from mf4_analyzer.theme_choice import THEME_IDS, active_theme_name
from mf4_analyzer.ui_kit import app_icon, theme_runtime


def _brightness(image: QImage) -> float:
    """Mean lightness of the tile near its lower edge, clear of the wave."""
    y = int(image.height() * 0.85)
    row = [image.pixelColor(x, y).lightness()
           for x in range(image.width() // 4, image.width() * 3 // 4)]
    return sum(row) / len(row)


@pytest.mark.parametrize("theme", THEME_IDS)
@pytest.mark.parametrize("size", APP_ICON_SIZES)
def test_every_theme_ships_every_size(theme, size):
    image = QImage(str(app_icon_path(theme, size)))
    assert (image.width(), image.height()) == (size, size)
    assert image.pixelColor(0, 0).alpha() == 0
    assert image.pixelColor(size // 2, size // 4).alpha() == 255


def test_dark_theme_has_a_shortcut_icon_for_every_explorer_size():
    from PIL import Image

    assert app_shortcut_icon_path("precision_light") is None
    with Image.open(app_shortcut_icon_path("graphite")) as icon:
        assert icon.info["sizes"] == {(s, s) for s in (16, 32, 48, 64, 128, 256)}


def test_themes_have_visibly_different_icons(qapp):
    light, dark = (
        _brightness(app_icon.load_app_icon(name).pixmap(64, 64).toImage())
        for name in ("precision_light", "graphite"))
    assert light > 190 and dark < 80


def test_missing_files_keep_the_current_icon(qapp, monkeypatch, tmp_path):
    monkeypatch.setattr(app_icon, "app_icon_path", lambda theme, size: tmp_path / "none.png")
    before = qapp.windowIcon().cacheKey()
    assert app_icon.apply_app_icon(qapp) is False
    assert qapp.windowIcon().cacheKey() == before


@pytest.mark.parametrize("initial", THEME_IDS)
def test_switch_replaces_the_icon_of_open_windows(initial):
    # A switch restyles the whole process, so run it in a fresh one.
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", TRACELAB_THEME=initial,
               PYTHONPATH=str(Path(__file__).resolve().parents[2]))
    result = subprocess.run([sys.executable, __file__], env=env,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr


def _check_switch():
    from PyQt5.QtWidgets import QApplication, QDialog, QWidget

    from mf4_analyzer.ui_kit import load_stylesheet

    requested = []
    theme_runtime.windows_shortcuts.request_sync = requested.append
    theme_runtime.theme_choice.write_theme_preference = lambda name: True
    app = QApplication([])
    load_stylesheet(app)
    assert app_icon.apply_app_icon(app)
    initial = active_theme_name()
    other = next(name for name in THEME_IDS if name != initial)
    window, dialog = QWidget(), QDialog()
    for name in (other, initial):
        assert theme_runtime.switch_theme(app, name) is True
        for surface in (app, window, dialog):
            shade = _brightness(surface.windowIcon().pixmap(64, 64).toImage())
            assert (shade < 80) == (name == "graphite"), (name, shade)
    assert requested == [other, initial]


@pytest.mark.parametrize("theme", THEME_IDS)
def test_startup_panel_draws_its_theme_icon(qtbot, theme):
    from mf4_analyzer.ui.startup_splash import StartupSplash

    splash = StartupSplash(theme=theme)
    qtbot.addWidget(splash)
    splash._ensure_brand_pixmap(force=True)
    assert (_brightness(splash._brand_pix.toImage()) < 80) == (theme == "graphite")


if __name__ == "__main__":
    _check_switch()
