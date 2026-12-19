"""Exercise both themes on composed workspace surfaces in an isolated Qt app."""
import os
from pathlib import Path
import subprocess
import sys


def test_workspace_page_colors(tmp_path):
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", TRACELAB_THEME="graphite",
               PYTHONPATH=str(Path(__file__).resolve().parents[2]))
    result = subprocess.run([sys.executable, __file__, str(tmp_path)], env=env,
                            capture_output=True, text=True, timeout=45)
    assert result.returncode == 0, result.stdout + result.stderr


def _exercise(root):
    from PyQt5.QtCore import QEvent, QPoint
    from PyQt5.QtGui import QColor, QIcon
    from PyQt5.QtWidgets import QApplication
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.toolbar import Toolbar
    from mf4_analyzer.ui_kit.motion import POLICY_LIGHT, POLICY_OFF
    from mf4_analyzer.ui_kit.stylesheet import load_stylesheet
    from mf4_analyzer.ui_kit.theme_runtime import switch_theme
    from scripts.capture_qss_offscreen_baseline import _isolate_qsettings

    app = QApplication([])
    app.setStyle("Fusion")
    _isolate_qsettings(root)
    load_stylesheet(app)
    window = MainWindow()
    window.resize(1440, 880)
    window.show()
    bar = window.toolbar
    window.chart_stack.set_page_transition_motion_policy(POLICY_OFF)
    nav = window.navigator
    nav.set_auto_attach_enabled(True)
    app.processEvents()

    def fill(host, button, dx=7, y=None):
        # grab() the owner, as the selected button may sit on a sliding plate.
        point = button.mapTo(host, QPoint(dx, button.height() // 2 if y is None else y))
        image = host.grab().toImage()
        return image.pixelColor(point * image.devicePixelRatio()).name()

    pages = {"time": "#343f3c", "fft": "#333e48", "fft_time": "#46433a",
             "order": "#483b38", "frf": "#3f3c48"}
    follow_colors = set()
    for mode, button in bar._mode_button_pairs():
        bar._set_mode(mode)
        app.processEvents()
        assert bar.height() == 44 and button.isVisible() and button.isChecked()
        assert fill(bar, button) == pages[mode], mode
        follow_colors.add(fill(nav, nav.btn_auto_attach, 3))
        if mode in ("fft_time", "order"):
            card = window.chart_stack.peek_analysis_card(mode)
            toggle = card.canvas._slice_toggle
            shade = "#403e39" if mode == "fft_time" else "#423837"
            for direction, segment in (("x", toggle._btn_x), ("y", toggle._btn_y)):
                toggle.set_direction(direction)
                assert fill(toggle, segment, 3) == shade, mode
    assert len(follow_colors) == len(pages)

    card = window.chart_stack.peek_analysis_card("frf")
    card.set_cursor_mode("dual")
    app.processEvents()
    dual = card._cursor_buttons["dual"]
    selected = fill(card.toolbar, dual)
    assert selected == "#3b3943"
    card.set_cursor_mode("off")
    assert fill(card.toolbar, card._cursor_buttons["off"]) == "#36373b"
    card.set_motion_policy(POLICY_OFF)
    card.set_cursor_mode("dual")
    assert fill(card.toolbar, dual) == selected
    tools = card.toolbar
    pan = tools.widgetForAction(tools._actions_by_key["pan"])
    zoom = tools.widgetForAction(tools._actions_by_key["zoom"])
    tools.set_pan_mode()
    app.processEvents()
    assert fill(tools, pan, 3) == selected
    tools.set_zoom_mode()
    app.processEvents()
    assert fill(tools, zoom, 3) == selected
    assert fill(tools, pan, 3) != selected

    def icon_ink(button, state):
        image = button.icon().pixmap(button.iconSize(), QIcon.Normal, state).toImage()
        pixels = (image.pixelColor(x, y)
                  for x in range(image.width()) for y in range(image.height()))
        return max(pixels, key=QColor.alpha).name()

    def assert_shade(actual, ink, amount):
        rgb = QColor(actual).getRgb()[:3]
        target = [255 + (c - 255) * amount for c in QColor(ink).getRgb()[:3]]
        assert max(abs(c - t) for c, t in zip(rgb, target)) < 3, (actual, ink, amount)

    def relief(host, button):
        top = QColor(fill(host, button, y=5)).lightness()
        bottom = QColor(fill(host, button, y=button.height() - 6)).lightness()
        return top - bottom

    inks = {"time": "#416f62", "fft": "#406988", "fft_time": "#80683e",
            "order": "#8c5d50", "frf": "#6f6186"}
    switch_theme(app, "precision_light")
    app.processEvents()
    bar.set_motion_policy(POLICY_LIGHT)
    icons, idle_icons = {}, set()
    for mode, button in bar._mode_button_pairs():
        bar._set_mode(mode)
        app.processEvents()
        assert_shade(fill(bar, button), inks[mode], .10)
        assert relief(bar, button) > 0
        dot = bar._mode_active_dots[mode]
        assert dot.isVisible()
        assert fill(bar, dot, 3) == inks[mode]
        icons[mode] = icon_ink(button, QIcon.On)
        idle_icons.add(icon_ink(button, QIcon.Off))
        assert_shade(fill(nav, nav.btn_auto_attach, 3), inks[mode], .085)
    assert len(set(icons.values())) == len(idle_icons) == len(inks)

    assert_shade(fill(tools, zoom, 3), inks["frf"], .085)
    assert_shade(fill(tools, dual), inks["frf"], .085)
    card.set_motion_policy(POLICY_LIGHT)
    assert_shade(fill(tools, dual), inks["frf"], .085)
    button = bar.btn_mode_frf
    for policy in (POLICY_LIGHT, POLICY_OFF):
        bar.set_motion_policy(policy)
        assert_shade(fill(bar, button), inks["frf"], .10)
        assert relief(bar, button) > 0
        button.setDown(True)
        assert relief(bar, button) < 0
        button.setDown(False)
        assert relief(bar, button) > 0

    compact = Toolbar()
    compact.resize(980, 44)
    compact.show()
    app.processEvents()
    compact._set_mode("fft")
    app.processEvents()
    assert compact.is_mode_compact() and not compact.btn_mode_fft.icon().isNull()
    assert_shade(fill(compact, compact.btn_mode_fft, 4), inks["fft"], .10)
    assert icon_ink(compact.btn_mode_fft, QIcon.On) == icons["fft"]
    switch_theme(app, "graphite")
    app.processEvents()
    assert fill(bar, button) == pages["frf"]

    assert compact.is_mode_compact() and not compact.btn_mode_fft.icon().isNull()
    assert fill(compact, compact.btn_mode_fft, 4) == pages["fft"]
    compact.close()
    compact.deleteLater()
    window.close()
    window.deleteLater()
    app.sendPostedEvents(None, QEvent.DeferredDelete)


if __name__ == "__main__":
    _exercise(Path(sys.argv[1]))
