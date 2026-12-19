"""Native heatmaps must use the selected signal's own clock and physical bounds."""
import pytest

from mf4_analyzer.io.file_data import FileData
from mf4_analyzer.io.native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore
from mf4_analyzer.ui.analysis_run_ledger import COMPUTED, SKIPPED
from tests._helpers import multichannel_fixtures as fx
from tests.ui.test_heatmap_multichannel_views import (  # noqa: F401
    _register_tf_sources, _wait_run, win,
)
from tests.ui.test_heatmap_tree_selection import _check, _tree


@pytest.fixture(params=["fft_time", "order"])
def native_page(win, request):
    section = request.param
    _register_tf_sources(win)
    win.toolbar._set_mode(section)
    win.chart_stack.ensure_analysis_page_ready(section)
    manager = win.analysis_managers[section]
    state = manager.get(manager.active)
    signals = fx.two_rate_acc_sources()
    store = NativeSignalStore.build(
        "independent",
        tuple(AxisSpec(name, name, "time", "s", series.time) for name, series in signals.items()),
        tuple(ChannelSpec(i, 1, name, name, series.values, unit="g")
              for i, (name, series) in enumerate(signals.items())),
    )
    win.files["native"] = FileData.from_native_store("independent.mf4", store)
    state.attached_file_ids = ["native"]
    _tree(win, section)
    ctx = win._analysis_ctx(section)
    if section == "order":
        ctx.set_rpm_mode("manual")
        ctx.apply_params({"manual_rpm": 1200., "samples_per_rev": 64, "max_order": 10.})
        win._sync_active_analysis_params(section)
    button = ctx.btn_ot if section == "order" else ctx.btn_compute
    return section, manager, button, [("native", name) for name in signals]


def test_outside_native_clock_blocks_single_new_and_existing(win, native_page, monkeypatch):
    from mf4_analyzer.io import signal_access

    section, manager, button, keys = native_page
    ctrl = win._heatmap_multi
    state = manager.get(manager.active)
    pane = state.panes[0]
    with monkeypatch.context() as guard:
        def forbidden(*args, **kwargs):
            pytest.fail("preview should not read signal samples")

        guard.setattr(signal_access, "read_signal", forbidden)
        _check(win, keys[:1])
        win._on_time_range_enabled_changed(True)
        win._apply_user_range_commit((2., 15.))
        assert not button.isEnabled()
        assert "超出" in win._analysis_ctx(section).selection_action.text()
        button.click()
        assert not pane.sources and pane.time_range is None
        _check(win, keys)
        assert not button.isEnabled()
        plan = ctrl.plan_new(section, keys, (2., 15.))
        assert not plan.can_submit and len(plan.blocked_rows) == 2
        assert not ctrl.submit_new(section, plan, time_range=(2., 15.)).accepted
        assert len(manager.views) == 1
    pane.sources = keys[:1]
    pane.time_range = (2., 15.)
    row, = ctrl.plan_existing(section)
    assert not row.selectable and "超出" in row.reason
    assert not win._analysis_jobs.is_busy(section)


def test_native_physical_bounds_checked_again_at_queue_head(win, qtbot, native_page):
    section, manager, button, keys = native_page
    ctrl = win._heatmap_multi
    plan = ctrl.plan_new(section, keys, None)
    assert manager.append_states_atomic(plan.states)
    # Dispatch by ID can bypass the tree and picker. Neither endpoint of
    # the valid range is a sample; compare against the original clock.
    bad, good = plan.states
    bad.panes[0].time_range = (2., 15.)
    good.panes[0].time_range = (1.0001, 8.0001)
    assert ctrl.compute_targets(section, plan.targets).accepted
    run = _wait_run(qtbot, win, section)
    assert run.outcome(bad.view_id) == SKIPPED and "超出" in run.reason(bad.view_id)
    assert bad.panes[0].result_binding is None
    assert run.outcome(good.view_id) == COMPUTED
    assert good.panes[0].result_binding.request.time_range == (1.0001, 8.0001)


def test_native_effective_facts_use_each_signal_clock(win, qtbot, native_page):
    section, manager, button, keys = native_page
    _check(win, keys[1:])
    win._on_time_range_enabled_changed(True)
    win._apply_user_range_commit((1., 8.))
    assert button.isEnabled()
    button.click()
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy(section), timeout=10000)
    pane = manager.get(manager.active).panes[0]
    assert pane.result_binding.request.time_range == (1., 8.)
    win._sync_section_effective_facts(section)
    health, rates = win._effective_facts_health(None, "native", keys)
    assert rates == [4096., 2048.]
    assert health["fs_conflict"]


@pytest.mark.parametrize("native", [True, False])
def test_fft_time_constant_health_uses_bound_range_after_editor_changes(win, qtbot, native):
    manager, state = _register_tf_sources(win)
    series = fx.two_rate_acc_sources()["src_b"]
    series.values[(series.time >= 1.) & (series.time <= 8.)] = 3.
    if native:
        store = NativeSignalStore.build(
            "independent", (AxisSpec("t", "clk", "time", "s", series.time),),
            (ChannelSpec(0, 1, series.name, "t", series.values, unit="g"),),
        )
        win.files["test"] = FileData.from_native_store("independent.mf4", store)
    else:
        fx.register_series_file(win, "test", [series])
    state.attached_file_ids = ["test"]
    _tree(win)
    _check(win, [("test", series.name)])
    ctx = win.inspector.fft_time_ctx
    win._on_time_range_enabled_changed(True)
    win._apply_user_range_commit((1., 8.))
    ctx.btn_compute.click()
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy("fft_time"))
    pane = manager.get(manager.active).panes[0]
    win._apply_user_range_commit((9., 11.))
    assert pane.time_range == (9., 11.)
    assert pane.result_binding.request.time_range == (1., 8.)
    win._sync_section_effective_facts("fft_time")
    assert any("常值" in row for row in ctx._effective_facts_rows)


def test_reset_clock_previews_as_deferred_and_rejects_partly_covered_span():
    import numpy as np
    from mf4_analyzer.ui.main_window.heatmap_targets import (
        independent_extent, independent_range_error, independent_sampling_hz,
    )

    time = np.array([0., 1., 2., 0., 1.])
    store = NativeSignalStore.build(
        "reset", (AxisSpec("t", "clk", "time", "s", time),),
        (ChannelSpec(0, 1, "sig", "t", np.arange(len(time))),),
    )
    fd = FileData.from_native_store("reset.mf4", store)
    try:
        assert independent_extent(fd, "sig") is None
        assert independent_sampling_hz(fd, "sig") is None
        assert "超出" in independent_range_error(fd, "sig", (1.5, 3.))
    finally:
        fd.close_source()
