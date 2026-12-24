"""Ticking the range box must fill in a range that can be computed as is."""
import numpy as np
import pytest

from mf4_analyzer.io.file_data import FileData
from mf4_analyzer.io.native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore
from tests.ui.test_heatmap_multichannel_views import (  # noqa: F401
    _register_tf_sources, _wait_run, win,
)
from tests.ui.test_heatmap_tree_selection import _check, _tree

FAST, SLOW = ("native", "fast"), ("native", "slow")


def _page(win, section):
    """Two channels of one recording: the slow one is shorter at both ends."""
    _register_tf_sources(win)
    win.toolbar._set_mode(section)
    win.chart_stack.ensure_analysis_page_ready(section)
    clocks = {"fast": 0.005 + np.arange(20000) * 0.001, "slow": 0.026 + np.arange(1990) * 0.01}
    store = NativeSignalStore.build(
        "independent",
        tuple(AxisSpec(name, name, "time", "s", t) for name, t in clocks.items()),
        tuple(ChannelSpec(i, 1, name, name, np.sin(2 * np.pi * 5.0 * t), unit="Nm")
              for i, (name, t) in enumerate(clocks.items())),
    )
    win.files["native"] = FileData.from_native_store("independent.mf4", store)
    manager = win.analysis_managers[section]
    state = manager.get(manager.active)
    state.attached_file_ids = ["native"]
    _tree(win, section)
    common = (float(clocks["slow"][0]), float(clocks["slow"][-1]))
    return manager, state, common


def test_heatmap_range_box_fills_in_the_common_period(win, qtbot):
    manager, state, common = _page(win, "fft_time")
    _check(win, [FAST, SLOW])
    win._on_time_range_enabled_changed(True)
    button = win._analysis_ctx("fft_time").btn_compute
    assert win.inspector.top.range_values() == pytest.approx(common)
    assert button.isEnabled(), win._analysis_ctx("fft_time").selection_action.text()
    button.click()
    _wait_run(qtbot, win, "fft_time")
    drawn = [v.panes[0] for v in manager.views if v.panes[0].result_binding is not None]
    assert {pane.sources[0] for pane in drawn} == {FAST, SLOW}
    assert all(pane.time_range == pytest.approx(common) for pane in drawn)


def test_filled_in_range_follows_a_channel_added_later(win):
    _page(win, "fft_time")
    _check(win, [FAST])
    win._on_time_range_enabled_changed(True)
    _check(win, [FAST, SLOW])
    assert win._analysis_ctx("fft_time").btn_compute.isEnabled()


def test_a_range_the_user_typed_is_never_trimmed(win):
    _page(win, "fft_time")
    _check(win, [FAST])
    win._on_time_range_enabled_changed(True)
    win._apply_user_range_commit((0.01, 19.9))
    _check(win, [FAST, SLOW])
    assert win.inspector.top.range_values() == pytest.approx((0.01, 19.9))
    assert not win._analysis_ctx("fft_time").btn_compute.isEnabled()


def test_spectrum_range_box_fills_in_the_common_period(win):
    _manager, state, common = _page(win, "fft")
    _check(win, [FAST, SLOW])
    win._on_time_range_enabled_changed(True)
    assert state.panes[0].time_range == pytest.approx(common)
