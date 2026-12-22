"""Split analysis panes use their own source clock, never the focused pane's."""
import json

import numpy as np
import pytest

from tests._helpers.import_tasks import wait_for_imports
from tests.ui.test_source_rate_lifecycle import _loaded, _select

# ``_loaded(..., "order")``: A/B/C are 1000/2000/4000 Hz, 100 Hz tone, 1200 rpm.
TRUE_ORDER = 5.0


def _split(win, left, right, section="order"):
    page = win._analysis_page(section)
    ctx = win._analysis_ctx(section)
    page.tabbar.split_requested.emit(win.analysis_managers[section].active)
    for idx, fid in ((0, left), (1, right)):
        page.set_focused_index(idx)
        if section == "order":
            _select(ctx.combo_rpm, (fid, "rpm"))
        _select(ctx.combo_sig, (fid, "speed"))
    return page


def _compute(win, qtbot, section="order"):
    ctx = win._analysis_ctx(section)
    (ctx.btn_ot if section == "order" else ctx.btn_compute).click()
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy(section), timeout=10000)
    return _results(win, section)


def _results(win, section="order"):
    manager = win.analysis_managers[section]
    found = []
    for pane in manager.get(manager.active).panes:
        key, = pane.result_binding.keys
        found.append(win.analysis_caches[section].get(key))
    return found


def _assert_orders(results, rates):
    assert [r.params.fs for r in results] == pytest.approx(rates)
    for result in results:
        peak = result.orders[np.argmax(result.amplitude.mean(axis=0))]
        assert peak == pytest.approx(TRUE_ORDER)


@pytest.mark.parametrize("focus", [0, 1])
def test_mixed_split_computes_each_pane_at_its_own_rate(qtbot, tmp_path, focus):
    win = _loaded(qtbot, tmp_path, "order")
    a, b, _c = win.files
    page = _split(win, b, a)
    page.set_focused_index(focus)
    _assert_orders(_compute(win, qtbot), [2000.0, 1000.0])

    path = tmp_path / "mixed.tlproj"
    assert win.save_project(path)
    page.set_focused_index(1 - focus)
    _assert_orders(_compute(win, qtbot), [2000.0, 1000.0])

    win.close_project(already_confirmed=True)
    win.open_project(path)
    wait_for_imports(win)
    _assert_orders(_compute(win, qtbot), [2000.0, 1000.0])


def test_mixed_split_matches_single_pane_views(qtbot, tmp_path):
    win = _loaded(qtbot, tmp_path, "order")
    a, b, _c = win.files
    ctx = win.inspector.order_ctx
    alone = []
    for fid in (b, a):
        _select(ctx.combo_rpm, (fid, "rpm"))
        _select(ctx.combo_sig, (fid, "speed"))
        alone += _compute(win, qtbot)
    win.analysis_caches["order"].clear()
    _split(win, b, a)
    for split, single in zip(_compute(win, qtbot), alone):
        np.testing.assert_array_equal(split.times, single.times)
        np.testing.assert_array_equal(split.orders, single.orders)
        np.testing.assert_array_equal(split.amplitude, single.amplitude)


def _reopen_with_saved_rate(win, path, section, rate):
    """Older versions stored the focused pane's rate for the whole View."""
    assert win.save_project(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["analysis_views"][section]["views"][0]["params"]["fs"] = rate
    path.write_text(json.dumps(data), encoding="utf-8")
    win.close_project(already_confirmed=True)
    win.open_project(path)
    wait_for_imports(win)


def test_wrong_rate_saved_by_an_older_version_is_not_used(qtbot, tmp_path):
    win = _loaded(qtbot, tmp_path, "order")
    a, b, _c = win.files
    _split(win, b, a)
    _reopen_with_saved_rate(win, tmp_path / "old.tlproj", "order", 1000.0)
    _assert_orders(_compute(win, qtbot), [2000.0, 1000.0])


@pytest.mark.parametrize("section", ["order", "fft_time"])
def test_unvisited_old_view_drops_the_closed_pane_rate(qtbot, tmp_path, section):
    win = _loaded(qtbot, tmp_path, section)
    a, b, c = win.files
    _split(win, b, a, section)
    win._on_analysis_new(section)
    win._attach_files_to_active_context([c])
    ctx = win._analysis_ctx(section)
    _select(ctx.combo_sig, (c, "speed"))
    _reopen_with_saved_rate(win, tmp_path / "old.tlproj", section, 1000.0)
    slow, fast = (
        next(fid for fid, fd in win.files.items() if fd.fs == pytest.approx(rate))
        for rate in (1000.0, 2000.0)
    )
    win._close(slow, force=True)
    win._on_analysis_switch(section, 0)
    assert ctx.current_signal() == (fast, "speed")
    assert ctx.fs() == pytest.approx(2000.0)


@pytest.mark.parametrize("section", ["order", "fft_time"])
def test_mixed_split_shows_read_only_summary_for_either_focus(qtbot, tmp_path, section):
    win = _loaded(qtbot, tmp_path, section)
    a, b, _c = win.files
    page = _split(win, b, a, section)
    field = win._analysis_ctx(section).spin_fs
    for idx in (0, 1, 0):
        page.set_focused_index(idx)
        assert field.text() == "多采样率"
        assert field.isReadOnly()
        assert "2000 Hz" in field.toolTip() and "1000 Hz" in field.toolTip()
    results = _compute(win, qtbot, section)
    assert [r.params.fs for r in results] == pytest.approx([2000.0, 1000.0])
    page.set_focused_index(1)
    assert win._build_current_batch_preset().params["fs"] == pytest.approx(1000.0)


@pytest.mark.parametrize("section", ["order", "fft_time"])
@pytest.mark.parametrize("focus", [0, 1])
def test_leaving_split_restores_the_remaining_source_rate(qtbot, tmp_path, section, focus):
    win = _loaded(qtbot, tmp_path, section)
    a, b, _c = win.files
    page = _split(win, b, a, section)
    page.set_focused_index(focus)
    win._on_analysis_split(section, False)
    ctx = win._analysis_ctx(section)
    assert ctx.current_signal() == (b, "speed")
    assert not ctx.spin_fs.isReadOnly()
    assert ctx.fs() == pytest.approx(2000.0)
    assert [r.params.fs for r in _compute(win, qtbot, section)] == pytest.approx([2000.0])


@pytest.mark.parametrize("section", ["order", "fft_time"])
@pytest.mark.parametrize("visible", [True, False])
def test_closing_one_source_restores_the_other_rate(qtbot, tmp_path, section, visible):
    win = _loaded(qtbot, tmp_path, section)
    a, b, c = win.files
    page = _split(win, b, a, section)
    page.set_focused_index(1)
    if not visible:
        # Another View leaves its own editable rate in the shared widget.
        win._on_analysis_new(section)
        win._attach_files_to_active_context([c])
        _select(win._analysis_ctx(section).combo_sig, (c, "speed"))
    win._close(a, force=True)
    if not visible:
        win._on_analysis_switch(section, 0)
        page = win._analysis_page(section)
    page.set_focused_index(0)
    ctx = win._analysis_ctx(section)
    assert ctx.current_signal() == (b, "speed")
    assert ctx.fs() == pytest.approx(2000.0)
    assert not ctx.spin_fs.isReadOnly()


def test_equal_rate_split_keeps_the_manual_rate_for_both_panes(qtbot, tmp_path):
    win = _loaded(qtbot, tmp_path, "order")
    _a, b, _c = win.files
    page = _split(win, b, b)
    ctx = win.inspector.order_ctx
    ctx.spin_fs.setValue(1900.0)
    page.set_focused_index(0)
    assert ctx.fs() == pytest.approx(1900.0)
    assert not ctx.spin_fs.isReadOnly()
    assert [r.params.fs for r in _compute(win, qtbot)] == pytest.approx([1900.0, 1900.0])


def test_cross_view_comparison_keeps_each_view_rate(qtbot, tmp_path):
    win = _loaded(qtbot, tmp_path, "order")
    a, b, _c = win.files
    ctx = win.inspector.order_ctx
    _select(ctx.combo_rpm, (b, "rpm"))
    _select(ctx.combo_sig, (b, "speed"))
    win._on_analysis_new("order")
    win._attach_files_to_active_context([a, b])
    _select(ctx.combo_rpm, (a, "rpm"))
    _select(ctx.combo_sig, (a, "speed"))
    manager = win.analysis_managers["order"]
    left, right = (view.view_id for view in manager.views)
    assert win.open_comparison("order", left, right) is not False
    for view_id in (left, right, left):
        win._on_comparison_focus_requested("order", view_id, 0)
        ctx.btn_ot.click()
        qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy("order"), timeout=10000)
    results = []
    for view in manager.views:
        key, = view.panes[0].result_binding.keys
        results.append(win.analysis_caches["order"].get(key))
    _assert_orders(results, [2000.0, 1000.0])


def test_native_pane_does_not_lend_its_clock_to_a_table_pane(qtbot, tmp_path):
    from tests._helpers.mf4_factory import write_signal_groups_mf4

    win = _loaded(qtbot, tmp_path, "order")
    a, _b, _c = win.files
    t = np.arange(9001) / 500
    path = write_signal_groups_mf4(tmp_path / "native.mf4", [
        [("speed", np.sin(2 * np.pi * 100 * t), t, "Nm")],
        [("rpm", np.full(t.size, 1200.0), t, "rpm")],
    ])
    win.request_explicit_native_import(path)
    wait_for_imports(win)
    native = next(reversed(win.files))
    win._attach_files_to_active_context([native])
    page = _split(win, a, native)
    for focus in (1, 0):
        page.set_focused_index(focus)
        _assert_orders(_compute(win, qtbot), [1000.0, 500.0])


@pytest.mark.parametrize("section", ["order", "fft_time"])
def test_empty_focused_pane_does_not_keep_the_closed_rate(qtbot, tmp_path, section):
    win = _loaded(qtbot, tmp_path, section)
    a, b, _c = win.files
    _split(win, b, a, section)
    path = tmp_path / "closed.tlproj"
    assert win.save_project(path)
    win.close_project(already_confirmed=True)
    win.open_project(path)
    wait_for_imports(win)
    slow = next(fid for fid, fd in win.files.items() if fd.fs == pytest.approx(1000.0))
    page = win._analysis_page(section)
    page.set_focused_index(1)
    win._close(slow, force=True)  # Focus stays on the pane that just lost its file.
    assert win.save_project(path)
    win.close_project(already_confirmed=True)
    win.open_project(path)
    wait_for_imports(win)
    ctx = win._analysis_ctx(section)
    (ctx.btn_ot if section == "order" else ctx.btn_compute).click()
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy(section), timeout=10000)
    key, = win.analysis_managers[section].get(0).panes[0].result_binding.keys
    result = win.analysis_caches[section].get(key)
    assert (ctx.fs(), result.params.fs) == pytest.approx((2000.0, 2000.0))
    if section == "order":
        _assert_orders([result], [2000.0])
