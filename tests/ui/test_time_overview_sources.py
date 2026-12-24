"""Which curve the strip draws, over what length, and how often it is read."""
from __future__ import annotations

import numpy as np
import pytest

from tests.ui.test_heatmap_multichannel_views import win  # noqa: F401
from tests.ui.test_heatmap_native_range import native_page  # noqa: F401
from tests.ui.test_heatmap_tree_selection import _check
from tests.ui.test_time_overview_linkage import add_file, parts, time_page  # noqa: F401


def test_native_channel_uses_its_own_clock_and_loads_after_the_page(win, native_page, qapp):  # noqa: F811
    _section, _manager, _button, keys = native_page
    overview = win._time_overview
    _top, panel, strip = parts(win)
    for key in keys:
        _check(win, [key])
        overview.refresh()
        fd, name = win.files[key[0]], key[1]
        assert panel._choices[0][0] == key
        assert strip.extent() == pytest.approx(overview._extent_of(key))
        held_before = key in overview._curves
        qapp.processEvents()
        assert key in overview._curves
        assert strip._y is not None and np.isfinite(strip._y).any()
        assert not held_before or overview._curves[key][1] is not None
        assert fd is win.files[key[0]] and name


def test_curves_are_read_once_and_reread_after_a_change(time_page, qapp, monkeypatch):  # noqa: F811
    win = time_page
    reads = []
    real = win._fft_trace_for_source
    monkeypatch.setattr(win, "_fft_trace_for_source",
                        lambda *a, **k: (reads.append(a), real(*a, **k))[1])
    overview = win._time_overview
    overview._curves.clear()
    for _ in range(5):
        overview.refresh()
    assert len(reads) == 1
    fd = win.files[win.fid]
    fd.data = fd.data.assign(torque=fd.data["torque"] * 3)
    overview.refresh()
    assert len(reads) == 2
    assert np.nanmax(parts(win)[2]._y) == pytest.approx(3, rel=.01)


def test_cache_is_bounded_and_keeps_no_view_of_the_recording(time_page):  # noqa: F811
    win = time_page
    overview = win._time_overview
    for key in ((win.fid, "torque"), (win.fid, "angle")):
        _t, y = overview._curve(key, (0.0, 120.0), read_slow=True)
        assert y.base is None
        assert len(y) <= 4 * 512
    assert len(overview._curves) <= 24


def test_an_empty_strip_reads_nothing(time_page, qapp, monkeypatch):  # noqa: F811
    win = time_page
    win.navigator.set_checked_channels([])
    win._ch_changed()
    qapp.processEvents()
    monkeypatch.setattr(win, "_fft_trace_for_source",
                        lambda *a, **k: pytest.fail("no curve is on show"))
    win._time_overview.refresh()
    assert parts(win)[2].extent() is None


def test_text_channel_keeps_a_working_box(time_page, qapp):  # noqa: F811
    win = time_page
    _top, panel, strip = parts(win)
    fd = win.files[win.fid]
    fd.data = fd.data.assign(torque=["on"] * len(fd.data))
    win._time_overview.refresh()
    assert not panel.isHidden()
    assert strip.extent() == (0.0, 120.0)
    assert not strip.grab().isNull()


def test_channel_as_x_axis_empties_the_strip(time_page, qapp, monkeypatch):  # noqa: F811
    win = time_page
    monkeypatch.setattr(win.canvas_time, "cursor_uses_time_axis", lambda: False)
    win._time_overview.refresh()
    assert parts(win)[1].isVisible() and parts(win)[2].extent() is None
    monkeypatch.undo()
    win._time_overview.refresh()
    assert parts(win)[2].extent() == (0.0, 120.0)


def test_blank_row_before_a_long_pause_splits_the_strip(time_page, qapp):  # noqa: F811
    win = time_page
    fid = add_file(win, "paused", n=10001, columns=("torque",))
    fd = win.files[fid]
    fd.data = fd.data.assign(torque=np.r_[np.zeros(5000), np.nan, np.ones(5000)])
    fd.time_array = np.r_[np.arange(5000) / 1000, 5.0, 100 + np.arange(5000) / 1000]
    t, y = win._time_overview._curve((fid, "torque"), (0.0, 104.999), read_slow=True)
    assert len(t) < 4 * 512
    between = (t >= 5.0) & (t < 100.0)
    assert between.any() and np.isnan(y[between]).all()
    strip = parts(win)[2]
    strip.set_curve(t, y, "#1769e0", (0.0, 104.999))
    lines = strip._polylines()
    assert len(lines) == 2
    assert lines[0].last().x() < strip._x(5.1) and lines[1].first().x() > strip._x(99.9)
