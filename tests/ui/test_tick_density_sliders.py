"""The chart and Batch share the same slider paint and geometry."""
import os
from pathlib import Path
import subprocess
import sys


def test_graphite_tick_density_sliders_have_visible_grooves_and_complete_handles():
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", TRACELAB_THEME="graphite",
               PYTHONPATH=str(Path(__file__).resolve().parents[2]))
    result = subprocess.run([sys.executable, __file__], env=env, capture_output=True,
                            text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr


def _check_slider(slider):
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QStyle, QStyleOptionSlider

    from mf4_analyzer.ui_kit.themes.active import CONTROL_ROLE_COLORS, WORKSPACE_COLORS

    groove_color = WORKSPACE_COLORS["WORKSPACE_TICK_DENSITY_SURFACE_SLIDER_GROOVE_BG_HORIZONTAL"]
    handle_color = WORKSPACE_COLORS["WORKSPACE_TICK_DENSITY_SURFACE_SLIDER_HANDLE_BG_HORIZONTAL"]
    middle = (slider.minimum() + slider.maximum()) // 2
    slider.clearFocus()
    for index, value in enumerate((slider.value(), slider.minimum(), middle, slider.maximum())):
        slider.setValue(value)
        option = QStyleOptionSlider()
        slider.initStyleOption(option)
        handle = slider.style().subControlRect(
            QStyle.CC_Slider, option, QStyle.SC_SliderHandle, slider)
        groove = slider.style().subControlRect(
            QStyle.CC_Slider, option, QStyle.SC_SliderGroove, slider)
        image = slider.grab().toImage()
        scale = image.devicePixelRatio()

        def pixel(x, y):
            return image.pixelColor(int((x + 0.5) * scale), int((y + 0.5) * scale)).name()

        panel = pixel(5, 2)
        y = groove.center().y()
        x = handle.center().x()
        track = {pixel(i, y) for i in range(groove.left() + 3, groove.right() - 2)
                 if not handle.left() <= i <= handle.right()}
        assert len(track) == 1 and panel not in track, (panel, track)
        assert track == {groove_color.lower()}
        assert slider.rect().contains(handle.adjusted(0, -1, 0, 1))
        assert pixel(x, y) == handle_color.lower()
        assert pixel(x, y) not in track | {panel}
        assert pixel(x, handle.top()) != panel
        assert pixel(x, handle.bottom()) != panel
        if index == 0:
            assert pixel(x, 0) == panel
            slider.setFocus(Qt.TabFocusReason)
            image = slider.grab().toImage()
            assert pixel(x, 0) == CONTROL_ROLE_COLORS["CONTROL_FOCUS_LINE"].lower()


if __name__ == "__main__":
    from PyQt5.QtCore import QEvent
    from PyQt5.QtWidgets import QApplication, QSlider, QWidget

    from mf4_analyzer.ui.chart_stack.toolbar import _TickDensityPopover
    from mf4_analyzer.ui.drawers.batch.render_style_popover import RenderStylePopover
    from mf4_analyzer.ui_kit.stylesheet import load_stylesheet

    app = QApplication([])
    app.setStyle("Fusion")
    load_stylesheet(app)
    host = QWidget()
    for cls, count in ((_TickDensityPopover, 2), (RenderStylePopover, 3)):
        popover = cls(host)
        popover.show()
        app.processEvents()
        sliders = popover.findChildren(QSlider)
        assert len(sliders) == count
        for slider in sliders:
            _check_slider(slider)
        popover.close()
    host.deleteLater()
    app.sendPostedEvents(None, QEvent.DeferredDelete)
