"""Heatmap submission must still reference the signals shown in preview."""
from dataclasses import replace

import pytest

from tests._helpers import multichannel_fixtures as fx
from tests.ui.test_heatmap_multichannel_views import (
    TARGETS, _register_order, _register_tf_sources, win,
)


def _configured_order(win):
    from tests.ui.test_heatmap_tree_selection import _tree

    case = fx.variable_speed_order_case()
    manager, state, owner = _register_order(win, case)
    keys = [(owner[name], name) for name in case.signals]
    state.panes[0].sources = keys[:1]
    _tree(win, "order")
    ctx = win.inspector.order_ctx
    assert ctx.btn_ot.isEnabled() and not win._heatmap_multi.selection.active("order")
    return manager, state, ctx, case, keys


@pytest.mark.parametrize("refresh", [False, True])
def test_configured_order_rechecks_same_rpm_instance_before_dispatch(win, qtbot, refresh):
    manager, state, ctx, case, _ = _configured_order(win)
    pane = state.panes[0]
    before = pane.request_revision
    fx.register_series_file(win, "speed", [case.rpm])
    if refresh:
        win._refresh_analysis_candidates("order")
    ctx.btn_ot.click()
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy("order"))
    assert manager.views == [state] and pane.request_revision == before
    assert pane.result_binding is None and not win.analysis_caches["order"]._store
    assert not ctx.btn_ot.isEnabled() and "转速" in ctx.selection_action.text()
    # QComboBox.activated fires on an explicit re-selection of the current item.
    ctx.combo_rpm.activated.emit(ctx.combo_rpm.currentIndex())
    assert ctx.btn_ot.isEnabled()
    ctx.btn_ot.click()
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy("order"))
    assert pane.result_binding and not pane.result_binding.stale


def test_never_focused_order_target_keeps_original_rpm_until_review(win, qtbot):
    manager, state, ctx, case, keys = _configured_order(win)
    ctrl = win._heatmap_multi
    plan = ctrl.plan_new("order", keys, None)
    assert manager.append_states_atomic(plan.states)
    fx.register_series_file(win, "speed", [case.rpm])
    win._on_analysis_switch("order", len(manager.views) - 1)
    assert not ctx.btn_ot.isEnabled() and "转速" in ctx.selection_action.text()
    win._on_analysis_switch("order", 0)
    assert not ctx.btn_ot.isEnabled()
    ctx.set_rpm_mode("manual")
    assert ctx.btn_ot.isEnabled()
    ctx.btn_ot.click()
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy("order"))
    assert state.panes[0].result_binding.request.rpm_source is None


@pytest.mark.parametrize("change", ["channel", "instance", "axis", "detach"])
def test_order_rpm_recheck_before_publication(win, monkeypatch, change):
    case = fx.variable_speed_order_case()
    manager, state, owner = _register_order(win, case)
    targets = [(owner[name], name) for name in case.signals]
    state.panes[0].sources = targets[:1]
    ctrl = win._heatmap_multi
    plan = ctrl.plan_new("order", targets, None)
    existing, = ctrl.plan_existing("order")
    assert plan.can_submit and existing.selectable
    monkeypatch.setattr(ctrl, "compute_targets", lambda *_: pytest.fail("unexpected dispatch"))
    if change == "axis":
        speed = win.files["speed"]
        speed.time_array = speed.time_array.copy()
    elif change == "detach":
        state.attached_file_ids.remove("speed")
    else:
        rpm = replace(case.rpm, name="other") if change == "channel" else case.rpm
        fx.register_series_file(win, "speed", [rpm])
    result = ctrl.submit_new("order", plan)
    assert not result.accepted and list(manager.views) == [state]
    updated, = ctrl.plan_existing("order")
    assert updated.fingerprint != existing.fingerprint
    can_retry = change in {"instance", "axis"}
    assert result.plan.can_submit == updated.selectable == can_retry


def test_manual_rpm_is_validated_independently_of_previous_channel(win):
    case = fx.variable_speed_order_case()
    _, state, owner = _register_order(win, case)
    targets = [(owner[name], name) for name in case.signals]
    state.panes[0].sources = targets[:1]
    ctrl = win._heatmap_multi
    state.params.update(rpm_mode="manual", manual_rpm=1000)
    plan = ctrl.plan_new("order", targets, None)
    assert plan.can_submit and all(s.panes[0].rpm_source is None for s in plan.states)
    del win.files["speed"]
    assert ctrl.plan_new("order", targets, None).fingerprint == plan.fingerprint
    assert ctrl.plan_existing("order")[0].selectable
    for value in (0, -5, float("nan"), float("inf"), None):
        state.params["manual_rpm"] = value
        assert not ctrl.plan_existing("order")[0].selectable
        assert not ctrl.plan_new("order", targets, None).can_submit


def test_tf_target_source_lives_on_its_pane_and_existing_requires_real_channel(win):
    _, state = _register_tf_sources(win)
    state.panes[0].sources = TARGETS[:1]
    ctrl = win._heatmap_multi
    plan = ctrl.plan_new("fft_time", TARGETS[1:], None)
    assert [s.panes[0].sources for s in plan.states] == [[key] for key in TARGETS[1:]]
    assert all("signal" not in s.params for s in (state, *plan.states))
    state.panes[0].sources = [("src_a", "missing")]
    assert not ctrl.plan_existing("fft_time")[0].selectable


def test_atomic_reuse_rejects_stale_blank_or_partial_publication():
    from mf4_analyzer.ui.analysis_view_state import AnalysisViewState
    from mf4_analyzer.ui.view_state import ViewManager

    manager = ViewManager(state_factory=AnalysisViewState, max_views=3)
    manager.new_view()
    before = tuple(manager.views)
    blank = manager.get(1)
    first = replace(blank, name="first")
    second = AnalysisViewState("second", "#fff")
    seen = []

    def snapshot():
        seen.append(tuple(manager.views))

    manager.views_changed.connect(snapshot)
    batch = [first, second]
    assert manager.append_states_atomic(batch, replace_first=replace(blank)) is None
    assert manager.append_states_atomic(batch, replace_first=blank,
                                        validate=lambda s: s is second) is None
    assert manager.append_states_atomic([second, first], replace_first=blank) is None
    assert manager.append_states_atomic([first, replace(before[0])], replace_first=blank) is None
    assert manager.append_states_atomic(batch + [AnalysisViewState("third", "#fff")],
                                        replace_first=blank) is None
    assert not seen and tuple(manager.views) == before and manager.get(1) is blank
    assert manager.append_states_atomic(batch, replace_first=blank) == [1, 2]
    assert seen == [(before[0], first, second)] and manager.active == 1


def test_reuse_rechecks_blank_then_publishes_all_and_dispatches_in_tree_order(win, monkeypatch):
    from mf4_analyzer.ui.main_window.heatmap_multichannel import SubmitResult
    from mf4_analyzer.ui.view_state import default_view_tab_color

    manager, blank = _register_tf_sources(win)
    blank.panes[0].sources = []
    ctrl = win._heatmap_multi
    for _ in range(manager.max_views - 3):
        manager.new_view(activate=False)
    before = tuple(manager.views)
    events = []
    eligible = True
    monkeypatch.setattr(ctrl, "can_reuse_blank", lambda _: eligible, raising=False)

    def changed():
        events.append(("list", tuple(manager.views)))

    original = win._on_analysis_view_switched

    def refreshed(section, idx, **kwargs):
        events.append(("refresh", idx))
        original(section, idx, **kwargs)

    def submitted(section, targets):
        events.append(("dispatch", tuple(targets)))
        return SubmitResult(True, run_id=77)

    manager.views_changed.connect(changed)
    monkeypatch.setattr(win, "_on_analysis_view_switched", refreshed)
    monkeypatch.setattr(ctrl, "compute_targets", submitted)
    plan = ctrl.plan_new("fft_time", TARGETS, None, reuse_blank=True)
    assert plan.can_submit and plan.reuse_blank
    assert plan.new_count == 2 and plan.after_count == manager.max_views
    assert plan.states[0].view_id == blank.view_id
    assert not ctrl.plan_new("fft_time", TARGETS, None).can_submit
    eligible = False
    rejected = ctrl.submit_new("fft_time", plan, reuse_blank=True)
    assert not rejected.accepted and not rejected.plan.reuse_blank
    assert not events and tuple(manager.views) == before
    eligible = True
    result = ctrl.submit_new("fft_time", plan, reuse_blank=True)
    assert result.accepted and result.run_id == 77 and len(result.created) == 2
    assert result.targets == (blank.view_id, *result.created)
    assert events == [("list", tuple(manager.views)), ("refresh", 0), ("dispatch", result.targets)]
    first, second, third = manager.views[0], *manager.views[-2:]
    assert first is not blank and first.panes[0] is not blank.panes[0]
    assert first.name == "Acc_X" and first.tab_color == blank.tab_color
    assert first.attached_file_ids == blank.attached_file_ids == ["src_a", "src_b"]
    assert second.attached_file_ids == ["src_a"] and third.attached_file_ids == ["src_b"]
    assert second.tab_color == default_view_tab_color(len(before))
    assert [s.panes[0].sources for s in (first, second, third)] == [[key] for key in TARGETS]


def test_deferred_activation_rechecks_mode_and_pending_request(win, monkeypatch):
    from mf4_analyzer.ui.main_window import view_activation

    manager, origin = _register_tf_sources(win)
    monkeypatch.setattr(view_activation, "defer_new_view_activation_after_pointer_release", lambda: True)
    ctrl = win._heatmap_multi
    targets = ctrl.publish("fft_time", ctrl.plan_new("fft_time", TARGETS, None).states)
    ctrl._activate_deferred("fft_time", "stale", origin.view_id)
    assert ctrl.activation_pending("fft_time")
    win.toolbar._set_mode("time")
    ctrl._activate_deferred("fft_time", targets[0], origin.view_id)
    assert manager.get(manager.active) is origin
    assert not ctrl.activation_pending("fft_time")


@pytest.mark.parametrize("section", ["fft_time", "order"])
def test_only_queue_head_reads_samples_and_resolves_cached_results(win, qtbot, monkeypatch, section):
    from mf4_analyzer.io.file_data import FileData
    from mf4_analyzer.io.native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore
    from mf4_analyzer.spectrogram_resources import spectrogram_resources
    from mf4_analyzer.ui.main_window import _fft_time_mixin
    from tests.ui.test_heatmap_multichannel_views import (
        _contains_array, _set_tf_params, _wait_run, COMPUTED, HIT,
    )

    if section == "order":
        case = fx.variable_speed_order_case()
        manager, _, owner = _register_order(win, case)
        targets = [(owner[name], name) for name in case.signals]
        site, method = win, "_order_rpm_for"
    else:
        manager, host = _register_tf_sources(win)
        _set_tf_params(win, None)
        base = fx.two_rate_acc_sources()["src_a"]
        store = NativeSignalStore.build(
            "tf-targets", (AxisSpec("t", "clk", "time", "s", base.time),),
            tuple(ChannelSpec(0, idx, name, "t", base.values * idx, unit="g")
                  for idx, name in enumerate(["first", "second"], 1)),
        )
        win.files["native"] = FileData.from_native_store("native.mf4", store)
        host.attached_file_ids.append("native")
        targets = [("native", name) for name in ["first", "second"]]
        site, method = _fft_time_mixin, "read_signal"
    ctrl = win._heatmap_multi
    plan = ctrl.plan_new(section, targets, None)
    assert manager.append_states_atomic(plan.states)
    reads, queue = [], []
    original = getattr(site, method)
    submit = win._analysis_jobs.submit_batch

    def counted(*args, **kwargs):
        reads.append(args[1])
        return original(*args, **kwargs)

    def submitted(section, jobs, **kwargs):
        queue.append((len(reads), list(jobs)))
        return submit(section, jobs, **kwargs)

    monkeypatch.setattr(site, method, counted)
    monkeypatch.setattr(win._analysis_jobs, "submit_batch", submitted)
    assert ctrl.compute_targets(section, plan.targets).accepted
    immediate_reads = len(reads)
    run = _wait_run(qtbot, win, section)
    assert run.counts()[COMPUTED] == 2
    assert (queue[0][0], immediate_reads, len(reads)) == (0, 1, 2)
    for job, ctx in queue[0][1]:
        assert not _contains_array(job.prepare.args)
        assert not _contains_array(ctx)
    assert spectrogram_resources.in_flight_bytes() == 0

    # Independent pages have no prior binding. Their actual key is resolved
    # at the queue head, where a hit must finish without starting a worker.
    matching = ctrl.plan_new(section, targets, None)
    assert manager.append_states_atomic(matching.states)
    assert ctrl.compute_targets(section, matching.targets).accepted
    assert ctrl.run(section).counts()[HIT] == 2
    assert all(s.panes[0].result_binding for s in matching.states)
    assert not win._analysis_jobs.is_running(section)
    assert not win._fft_time_coordinator._pending
    assert spectrogram_resources.in_flight_bytes() == 0


def test_confirmed_order_replan_after_speed_reload_cannot_hit_old_speed(win, qtbot):
    from tests.ui.test_heatmap_multichannel_views import _wait_run, COMPUTED

    case = fx.variable_speed_order_case()
    manager, _, owner = _register_order(win, case)
    ctrl = win._heatmap_multi
    targets = [(owner[name], name) for name in case.signals]
    for factor in (1.0, 1.1):
        fx.register_series_file(win, "speed", [replace(case.rpm, values=case.rpm.values * factor)])
        plan = ctrl.plan_new("order", targets, None)
        assert manager.append_states_atomic(plan.states)
        assert ctrl.compute_targets("order", plan.targets).accepted
        assert _wait_run(qtbot, win, "order").counts()[COMPUTED] == 2


def test_native_order_queue_head_reads_once_preserving_single_result(win, qtbot, monkeypatch):
    import numpy as np

    from mf4_analyzer import analysis_signal_prepare
    from mf4_analyzer.io.file_data import FileData
    from mf4_analyzer.io.native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore
    from tests.ui.test_heatmap_multichannel_views import _bound_result, _wait_run, COMPUTED
    from tests.ui.test_multichannel_single_compute_gui_baseline import _worker

    case = fx.variable_speed_order_case()
    manager, host, _ = _register_order(win, case)
    base = next(iter(case.signals.values()))
    store = NativeSignalStore.build(
        "native-order", (AxisSpec("t", "clk", "time", "s", base.time),),
        (ChannelSpec(0, 1, "sig", "t", base.values, unit="g"),),
    )
    win.files["native"] = FileData.from_native_store("native.mf4", store)
    host.attached_file_ids.append("native")
    host.params.update(nfft=None, nfft_mode="auto")
    ctrl = win._heatmap_multi
    plan = ctrl.plan_new("order", [("native", "sig")], (1., 8.))
    assert manager.append_states_atomic(plan.states)
    target, = plan.states
    single, ctx = win._build_order_job(
        0, "native", "sig", ("speed", "n_motor"), state=target, warn=False,
    )
    reference = single(_worker())
    reads = []
    load = analysis_signal_prepare.load_native_channel

    def counted(fd, name, span):
        reads.append((name, span))
        return load(fd, name, span)

    monkeypatch.setattr(analysis_signal_prepare, "load_native_channel", counted)
    assert ctrl.compute_targets("order", plan.targets).accepted
    assert _wait_run(qtbot, win, "order").counts()[COMPUTED] == 1
    actual = _bound_result(win, "order", target.view_id)
    assert target.panes[0].result_binding.keys == (ctx["analysis_key"],)
    np.testing.assert_array_equal(actual.amplitude, reference.amplitude)
    np.testing.assert_array_equal(actual.orders, reference.orders)
    np.testing.assert_array_equal(actual.times, reference.times)
    assert reads == [("sig", (1., 8.))]


@pytest.mark.parametrize("multi", [False, True])
def test_order_rejects_replaced_rpm_before_binding_inflight_result(win, qtbot, multi):
    manager, state, ctx, case, keys = _configured_order(win)
    if multi:
        from tests.ui.test_heatmap_tree_selection import _check
        _check(win, keys)
    ctx.btn_ot.click()
    assert win._analysis_jobs.is_busy("order")
    fx.register_series_file(win, "speed", [case.rpm])
    win._refresh_analysis_candidates("order")
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy("order"))
    assert all(view.panes[0].result_binding is None for view in manager.views)
    assert not win.analysis_caches["order"]._store
    if multi:
        run = win._heatmap_multi.run("order")
        assert run.counts()["computed"] == 0 and run.is_complete


def test_order_peer_rpm_replaced_during_range_confirm_aborts_signal_change(win, qtbot, monkeypatch):
    from tests.ui.test_heatmap_tree_selection import _check

    manager, state, ctx, case, keys = _configured_order(win)
    fx.register_series_file(win, "second_speed", [case.rpm])
    state.attached_file_ids.append("second_speed")
    win._refresh_analysis_candidates("order")
    page = win._analysis_page("order")
    page.tabbar.split_requested.emit(manager.active)
    first, second = state.panes
    second.sources = keys[1:]
    second.rpm_source = ("second_speed", "n_motor")
    _check(win, keys[1:])
    win._apply_user_range_commit((1., 3.))
    asked = []

    def confirm(*args):
        asked.append(args)
        fx.register_series_file(win, "second_speed", [case.rpm])
        return "local"

    monkeypatch.setattr(win, "_ask_use_local_time_range", confirm)
    ctx.btn_ot.click()
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy("order"))
    assert len(asked) == 1
    assert first.sources == keys[:1] and first.time_range is None
    assert not first.result_binding and not second.result_binding
    assert win._heatmap_multi.selection.active("order").span == (1., 3.)
