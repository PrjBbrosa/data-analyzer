"""Multi-rate MF4 sources have no shared table; overlay must still open."""
import numpy as np
import pytest

from mf4_analyzer.ui.main_window import MainWindow
from tests._helpers.import_tasks import wait_for_imports
from tests._helpers.mf4_factory import write_signal_groups_mf4
from tests.ui.test_view_switch_integration import _set_channel_xaxis


@pytest.fixture
def native_window(qapp, qtbot, tmp_path):
    win = MainWindow()
    qtbot.addWidget(win)
    win.resize(1400, 820)
    win.show()
    qtbot.waitExposed(win)
    for i, name in enumerate(("run-1.mf4", "run-2.mf4")):
        t = np.arange(2000) / 100.0
        angle = (100 + 50 * i) * np.sin(2 * np.pi * 0.2 * t)
        slow = np.arange(400) / 20.0
        path = write_signal_groups_mf4(tmp_path / name, [
            [("angle", angle, t, "deg"), ("torque", np.cos(2 * np.pi * 0.2 * t), t, "Nm")],
            [("speed", np.cos(slow), slow, "rpm")],
        ])
        win.request_explicit_native_import(path)
        wait_for_imports(win)
    assert len(win.files) == 2 and all(fd.is_native for fd in win.files.values())
    win.navigator.set_checked_channels([(fid, "torque") for fid in win.files])
    win.plot_time()
    qapp.processEvents()
    return win


@pytest.mark.parametrize("custom_x", [False, True])
def test_two_native_files_switch_to_overlay_and_back(qapp, native_window, custom_x):
    win = native_window
    if custom_x:
        _set_channel_xaxis(win, next(iter(win.files)), "angle", "angle")
    card = win.chart_stack._time_card
    for button, mode in (
        (card.btn_overlay, "overlay"), (card.btn_subplot, "subplot"),
        (card.btn_overlay, "overlay"),
    ):
        button.click()
        qapp.processEvents()
        assert win._last_plot_mode == mode
        assert win.canvas_time.has_plotted_result()


def test_native_custom_x_label_drops_its_rendered_unit(native_window):
    win = native_window
    _set_channel_xaxis(win, next(iter(win.files)), "angle", "angle")
    assert win._strip_rendered_xaxis_label("转角 (deg)") == "转角"
