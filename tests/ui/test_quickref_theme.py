"""The quick reference panel follows the theme, checked on painted pixels.

The application sheet has a bare ``QWidget`` background rule, and Qt turns
``WA_StyledBackground`` back on for every exact ``QWidget`` it polishes. A row
container therefore paints the workspace panel color over its card unless the
panel's own sheet says otherwise. Light and dark panel colors must also come
from the theme, at startup and across a hot switch.
"""
from pathlib import Path
import os
import subprocess
import sys

import pytest


@pytest.mark.parametrize("initial", ["precision_light", "graphite"])
def test_panel_and_rows_follow_the_theme(initial, tmp_path):
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", TRACELAB_THEME=initial,
               PYTHONPATH=str(Path(__file__).resolve().parents[2]), PYTHONUTF8="1")
    result = subprocess.run([sys.executable, __file__, str(tmp_path)], env=env,
                            capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr


def _run(root):
    from PyQt5.QtCore import QPoint
    from PyQt5.QtWidgets import QApplication, QLabel

    from mf4_analyzer.ui_kit.stylesheet import load_stylesheet
    from mf4_analyzer.ui_kit.theme_runtime import switch_theme
    from mf4_analyzer.ui_kit.themes.active import theme_id
    from scripts.capture_qss_offscreen_baseline import _isolate_qsettings

    app = QApplication([])
    app.setStyle("Fusion")
    _isolate_qsettings(root)
    load_stylesheet(app)

    from mf4_analyzer.ui.quickref_panel import QuickRefPanel

    panel = QuickRefPanel()
    panel.resize(940, 660)
    panel.show()

    def check():
        app.processEvents()
        light = theme_id() == "precision_light"
        card = next(c for c in panel._group_cards if not c.group.wide)
        image = card.grab().toImage()
        surface = image.pixelColor(card.width() // 2, 4)
        assert (surface.lightness() > 200) == light, (theme_id(), surface.name())
        for _, row, _ in card._row_widgets:
            # Just inside the right edge: clear of the row's labels and chips.
            corner = row.mapTo(card, QPoint(row.width() - 1, 1))
            assert image.pixelColor(corner).name() == surface.name(), (theme_id(), "row")
        for label in card.findChildren(QLabel, "quickrefDesc"):
            ink = label.palette().color(label.foregroundRole())
            assert abs(ink.lightness() - surface.lightness()) > 80, (theme_id(), ink.name())
        outer = panel.grab().toImage()
        header = outer.pixelColor(panel.width() // 3, 4)
        footer = outer.pixelColor(panel.width() - 24, panel.height() - 12)
        for name, color in (("header", header), ("footer", footer)):
            assert (color.lightness() > 200) == light, (theme_id(), name, color.name())
        pin = panel._pin_btn.icon().pixmap(18, 18).toImage()
        opaque = [pin.pixelColor(x, y) for x in range(pin.width()) for y in range(pin.height())
                  if pin.pixelColor(x, y).alpha() == 255]
        return surface.name(), {color.name() for color in opaque}

    first = check()
    initial = theme_id()
    other = "graphite" if initial == "precision_light" else "precision_light"
    assert switch_theme(app, other) is True
    second = check()
    assert first[0] != second[0]
    assert first[1] and second[1] and first[1] != second[1], "pin icon keeps the old ink"
    assert switch_theme(app, initial) is True
    assert check() == first


if __name__ == "__main__":
    _run(Path(sys.argv[1]))
