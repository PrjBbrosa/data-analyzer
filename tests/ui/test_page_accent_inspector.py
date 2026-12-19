"""Rendered D3 colors follow the owning page, even for the reparented time range."""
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
    from PyQt5.QtGui import QPalette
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
        ("frf", panel.frf_ctx.btn_compute, "#3f3c48", "#3b3943"),
    )
    shared = panel.top.choice_range
    initial = panel.time_ctx.btn_plot
    original = sample(initial), sample(shared.buttons()[0], host=shared), initial.size()
    try:
        switch_theme(app, "graphite")
        panel.filter_panel.set_enabled(True)
        app.processEvents()
        # x=2 avoids the antialiased check mark on 1x and 2x displays.
        assert sample(panel.filter_panel.chk_orig, x=2) == "#86a497"
        panel.filter_panel.set_enabled(False)
        assert sample(panel.filter_panel.chk_orig, x=2) != "#86a497"
        for policy in (POLICY_LIGHT, POLICY_OFF):
            shared.set_motion_policy(policy)
            for mode, action, button_bg, segment_bg in (*states, states[0]):
                panel.set_mode(mode)
                action.setEnabled(True)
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
                assert sample(shared.buttons()[0], host=shared) == segment_bg, mode
                assert panel._scroll.horizontalScrollBar().maximum() == 0
                if mode == "fft":
                    unit = panel.fft_ctx.choice_amp_y
                    assert sample(unit.buttons()[0], host=unit) == segment_bg
                    assert sample(panel.fft_ctx.chk_x_auto, x=2) == "#8ba0b2"
                    bar = panel.fft_ctx.preset_bar
                    custom = bar._load_btns[bar._custom_slot()]
                    assert custom.palette().color(QPalette.ButtonText).name() == "#9ab2c6"

        shared.set_motion_policy(POLICY_LIGHT)
        switch_theme(app, "precision_light")
        app.processEvents()
        assert (sample(initial), sample(shared.buttons()[0], host=shared), initial.size()) == original
    finally:
        panel.close()
        panel.deleteLater()
        app.sendPostedEvents(None, QEvent.DeferredDelete)


if __name__ == "__main__":
    _run(Path(sys.argv[1]))
