"""Rendered L2 and D3 colors follow the owning page, including the shared time range."""
import os
from pathlib import Path
import subprocess
import sys


def test_page_accent_inspector(tmp_path):
    # Isolate the application palette, global sheet and persistent theme choice.
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [sys.executable, __file__, str(tmp_path)], cwd=root,
        env=dict(os.environ, QT_QPA_PLATFORM="offscreen", TRACELAB_THEME="precision_light",
                 PYTHONPATH=str(root)),
        capture_output=True, text=True, timeout=40,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _run(tmp_path):
    from PyQt5.QtCore import QEvent, QPoint
    from PyQt5.QtGui import QColor, QPalette
    from PyQt5.QtWidgets import QApplication

    from mf4_analyzer.ui.inspector import Inspector
    from mf4_analyzer.ui_kit import load_stylesheet
    from mf4_analyzer.ui_kit.motion import POLICY_LIGHT, POLICY_OFF
    from mf4_analyzer.ui_kit.theme_runtime import switch_theme
    from scripts.capture_qss_offscreen_baseline import _isolate_qsettings

    app = QApplication([])
    app.setStyle("Fusion")
    _isolate_qsettings(tmp_path)
    load_stylesheet(app)
    panel = Inspector()
    frf = panel.frf_ctx
    frf.set_channel_candidates([("Input", ("fid", "in")), ("Output", ("fid", "out"))])
    frf.set_input_source(("fid", "in"))
    frf.set_output_source(("fid", "out"))
    # Standalone Inspector has no channel navigator to arm these actions.
    panel.fft_time_ctx.btn_compute.setEnabled(True)
    panel.order_ctx.btn_ot.setEnabled(True)
    panel.top.xaxis_section().set_expanded(True)
    panel.fft_ctx._axis_section.set_expanded(True)
    panel.resize(288, 960)
    panel.show()
    app.processEvents()

    def sample(widget, x=12, host=None):
        # Include the plate under the transparent checked segment.
        host = host or widget
        pos = widget.mapTo(host, QPoint(x, widget.height() // 2))
        image = host.grab().toImage()
        return image.pixelColor(pos * image.devicePixelRatio()).name()

    states = (
        ("time", panel.time_ctx.btn_plot, "#343f3c", "#333c3a"),
        ("fft", panel.fft_ctx.btn_fft, "#333e48", "#323b43"),
        ("fft_time", panel.fft_time_ctx.btn_compute, "#46433a", "#403e39"),
        ("order", panel.order_ctx.btn_ot, "#483b38", "#423837"),
        ("frf", frf.btn_compute, "#3f3c48", "#3b3943"),
    )
    shared = panel.top.choice_range
    secondary = {
        "time": (panel.top.btn_apply_xaxis,),
        "frf": (frf.btn_view_time, frf.btn_outputs, frf.btn_swap),
    }
    inks = {
        "time": "#416f62", "fft": "#406988", "fft_time": "#80683e",
        "order": "#8c5d50", "frf": "#6f6186",
    }

    def check_tint(pixel, ink, fraction):
        # Allow small differences from rounding and pixel centers in the gradient.
        expected = tuple(round(255 + (c - 255) * fraction) for c in QColor(ink).getRgb()[:3])
        actual = QColor(pixel).getRgb()[:3]
        assert max(abs(a - b) for a, b in zip(actual, expected)) <= 2, (pixel, ink, fraction)

    def stripe(button):
        image = button.grab().toImage()
        return tuple(image.pixelColor(QPoint(8, y) * image.devicePixelRatio()).name()
                     for y in (0, 2, button.height() // 2, button.height() - 3))

    def check_raised(button, ink, primary):
        assert button.isVisible() and button.isEnabled()
        normal = stripe(button)
        edge, top, mid, bottom = normal
        check_tint(edge, ink, .88 if primary else .45)
        check_tint(mid, ink, .15 if primary else .04)
        assert QColor(top).lightness() > QColor(mid).lightness() > QColor(bottom).lightness()
        button.setDown(True)
        pressed = stripe(button)
        assert QColor(pressed[1]).lightness() < QColor(pressed[-1]).lightness()
        assert QColor(pressed[2]).lightness() < QColor(mid).lightness()
        button.setDown(False)
        button.setEnabled(False)
        assert stripe(button) not in (normal, pressed)
        button.setEnabled(True)
        assert stripe(button) == normal
        return normal, button.size()

    def light_pages(policy):
        shared.set_motion_policy(policy)
        pages = []
        for mode, action, *_ in (*states, states[0]):
            panel.set_mode(mode)
            app.processEvents()
            ink = inks[mode]
            pages.append(check_raised(action, ink, True))
            for button in secondary.get(mode, ()):
                pages.append(check_raised(button, ink, False))
            check_tint(sample(shared.buttons()[0], host=shared), ink, .085)
            assert panel._scroll.horizontalScrollBar().maximum() == 0
        return pages

    try:
        original = light_pages(POLICY_LIGHT)
        switch_theme(app, "graphite")
        panel.filter_panel.set_enabled(True)
        app.processEvents()
        # x=2 avoids the antialiased check mark on 1x and 2x displays.
        assert sample(panel.filter_panel.chk_orig, x=2) == "#86a497"
        panel.filter_panel.set_enabled(False)
        assert not panel.filter_panel.chk_orig.isVisible()
        for policy in (POLICY_LIGHT, POLICY_OFF):
            shared.set_motion_policy(policy)
            for mode, action, button_bg, segment_bg in (*states, states[0]):
                panel.set_mode(mode)
                app.processEvents()
                assert action.isVisible()
                assert sample(action) == button_bg, mode
                action.setDown(True)
                pressed = sample(action)
                action.setDown(False)
                action.setEnabled(False)
                disabled = sample(action)
                action.setEnabled(True)
                assert len({button_bg, pressed, disabled}) == 3, mode
                assert sample(action) == button_bg, mode
                for button in secondary.get(mode, ()):
                    assert sample(button, x=8) == "#36373b"
                assert sample(shared.buttons()[0], host=shared) == segment_bg, mode
                assert panel._scroll.horizontalScrollBar().maximum() == 0
                if mode == "fft":
                    unit = panel.fft_ctx.choice_amp_y
                    assert sample(unit.buttons()[0], host=unit) == segment_bg
                    assert sample(panel.fft_ctx.chk_x_auto, x=2) == "#8ba0b2"
                    bar = panel.fft_ctx.preset_bar
                    custom = bar._load_btns[bar._custom_slot()]
                    assert custom.palette().color(QPalette.ButtonText).name() == "#9ab2c6"

        switch_theme(app, "precision_light")
        for policy in (POLICY_OFF, POLICY_LIGHT):
            assert light_pages(policy) == original
    finally:
        panel.close()
        panel.deleteLater()
        app.sendPostedEvents(None, QEvent.DeferredDelete)


if __name__ == "__main__":
    _run(Path(sys.argv[1]))
