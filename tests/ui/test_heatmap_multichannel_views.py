"""Multichannel heatmap Views: planning, atomic creation, activation (plan T2).

Spec ``2026-12-18-multichannel-heatmap-views-and-frf-overlay-spec.md`` S2/S3,
acceptance A1 (three targets incl. same-name different sources, started from
the right comparison pane) and A2 (capacity, cancel, changed source, exactly
full).  Compute dispatch (A4) is covered further down once T3 wires it.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from mf4_analyzer.ui.analysis_view_state import AnalysisViewState, PaneState
from mf4_analyzer.ui.main_window import MainWindow
from mf4_analyzer.ui.main_window.heatmap_targets import (
    HeatmapSourceInfo,
    HeatmapTemplate,
    capacity_error,
    plan_existing_heatmap_views,
    plan_new_heatmap_views,
    unique_target_names,
)
from mf4_analyzer.ui.view_state import MAX_VIEWS, ViewManager
from tests._helpers import multichannel_fixtures as fx


# -- pure planning -------------------------------------------------------------


def _info(fid, ch, label, *, extent=(0.0, 12.0), fs=4096.0):
    return HeatmapSourceInfo(fid=fid, channel=ch, source_label=label, unit="g",
                             fs=fs, extent=extent)


def _template(section="fft_time", **overrides):
    base = dict(
        section=section, view_id="tmpl", view_name="电机测点", pane_index=0,
        params={"nfft": 1024, "overlap": 0.5, "x_auto": False, "x_min": 1.0,
                "x_max": 2.0, "cmap": "turbo", "fs": 1000.0},
        time_range=None,
    )
    base.update(overrides)
    return HeatmapTemplate(**base)


def test_same_channel_name_from_two_sources_gets_distinct_targets():
    names = unique_target_names(
        [(("a", "Acc_X"), "试验 A"), (("a", "Acc_Y"), "试验 A"), (("b", "Acc_X"), "试验 B")],
    )
    assert names == ["Acc_X", "Acc_Y", "Acc_X · 试验 B"]
    # A clash with an existing View name falls back to the source label, then a number.
    again = unique_target_names([(("a", "Acc_X"), "试验 A")], ["Acc_X", "Acc_X · 试验 A"])
    assert again == ["Acc_X · 试验 A (2)"]


def test_capacity_error_names_the_exact_shortfall():
    assert capacity_error(10, 12, 3) == "仅剩 2 个位置，请减少 1 个通道或先关闭 View"
    assert capacity_error(9, 12, 3) == ""
    assert capacity_error(12, 12, 1).startswith("已达 12 个 View 上限")


def test_plan_builds_one_independent_single_pane_state_per_signal():
    sources = {
        ("a", "Acc_X"): _info("a", "Acc_X", "试验 A"),
        ("b", "Acc_X"): _info("b", "Acc_X", "试验 B", fs=2048.0),
    }
    template = _template()
    plan = plan_new_heatmap_views(
        template, [("a", "Acc_X"), ("b", "Acc_X"), ("a", "Acc_X")], sources,
        view_count=5, max_views=12,
    )
    assert plan.can_submit
    assert [row.key for row in plan.rows] == [("a", "Acc_X"), ("b", "Acc_X")]
    assert plan.summary() == "将新建 2 个 View，当前 5 / 12，完成后 7 / 12"
    first, second = plan.states
    assert first.view_id != second.view_id
    assert [p.sources for p in first.panes] == [[("a", "Acc_X")]]
    assert [p.sources for p in second.panes] == [[("b", "Acc_X")]]
    assert first.attached_file_ids == ["a"] and second.attached_file_ids == ["b"]
    # Fs follows each target's own source; display range resets to full.
    assert first.params["fs"] == 4096.0 and second.params["fs"] == 2048.0
    assert first.params["x_auto"] is True and first.params["cmap"] == "turbo"
    # Independent deep copies: editing one never reaches the other or the template.
    first.params["nfft"] = 4096
    assert second.params["nfft"] == 1024 and template.params["nfft"] == 1024
    assert first.panes[0].heatmap_color_basis is None
    assert first.panes[0].remarks == []


def test_order_plan_copies_rpm_identity_and_manual_mode_drops_the_channel():
    sources = {("v", "vib"): _info("v", "vib", "振动")}
    channel = _template(
        "order", params={"rpm_mode": "channel", "rpm_factor": 2.0, "fs": 1000.0},
        rpm_mode="channel", rpm_source=("speed", "n_motor"), rpm_label="转速 / n_motor",
    )
    plan = plan_new_heatmap_views(channel, [("v", "vib")], sources, view_count=1, max_views=12)
    state = plan.states[0]
    assert state.panes[0].rpm_source == ("speed", "n_motor")
    assert state.attached_file_ids == ["v", "speed"]
    assert plan.rows[0].rpm_text == "转速 / n_motor × 2"

    manual = replace(channel, params={"rpm_mode": "manual", "manual_rpm": 1200.0},
                     rpm_mode="manual")
    plan = plan_new_heatmap_views(manual, [("v", "vib")], sources, view_count=1, max_views=12)
    assert plan.states[0].panes[0].rpm_source is None
    assert plan.states[0].attached_file_ids == ["v"]
    assert plan.rows[0].rpm_text == "手动 1200 rpm"

    missing = replace(channel, rpm_source=None)
    plan = plan_new_heatmap_views(missing, [("v", "vib")], sources, view_count=1, max_views=12)
    assert not plan.can_submit and plan.rows[0].blockers == ("未指定转速通道",)


def test_plan_blocks_missing_source_and_uncovered_range_but_defers_unknown_extent():
    sources = {
        ("a", "short"): _info("a", "short", "A", extent=(0.0, 5.0)),
        ("n", "native"): HeatmapSourceInfo(
            fid="n", channel="native", source_label="N", fs=None,
            fs_status="deferred", extent=None,
        ),
    }
    template = _template(time_range=(1.0, 8.0))
    plan = plan_new_heatmap_views(
        template, [("a", "short"), ("gone", "x"), ("n", "native")], sources,
        view_count=1, max_views=12,
    )
    short, gone, native = plan.rows
    assert short.blockers == ("区间超出该信号覆盖（允许 0–5 s）",)
    assert gone.blockers == ("来源已移除",)
    assert native.ok and native.notes == ("采样率计算前检查", "区间计算前检查")
    assert not plan.can_submit


def test_existing_plan_explains_unselectable_views():
    single = AnalysisViewState("A", "#fff", panes=[PaneState(sources=[("a", "Acc_X")])],
                               params={"nfft": 1024}, attached_file_ids=["a"])
    dual = AnalysisViewState("B", "#fff", panes=[
        PaneState(sources=[("a", "Acc_X")]), PaneState(sources=[("a", "Acc_X")])],
        attached_file_ids=["a"])
    empty = AnalysisViewState("C", "#fff")
    gone = AnalysisViewState("D", "#fff", panes=[PaneState(sources=[("x", "y")])],
                             attached_file_ids=["x"])
    drafted = AnalysisViewState("E", "#fff", panes=[PaneState(sources=[("a", "Acc_X")])],
                                attached_file_ids=["a"])
    rows = plan_existing_heatmap_views(
        "fft_time", [single, dual, empty, gone, drafted],
        {("a", "Acc_X"): _info("a", "Acc_X", "试验 A")},
        loaded_fids=["a"], draft_view_ids=[drafted.view_id],
    )
    assert [row.reason for row in rows] == [
        "", "双窗格 View，请用主按钮计算", "尚未选择信号", "来源已移除",
        "有未确认的区间草稿，请先在该 View 中确认或取消",
    ]
    assert rows[0].signal_text == "试验 A / Acc_X" and rows[0].range_text == "全段"


# -- ViewManager transaction ----------------------------------------------------


def _states(n):
    return [AnalysisViewState(f"S{i}", "#000") for i in range(n)]


def test_append_states_atomic_is_all_or_nothing(qtbot):
    manager = ViewManager(state_factory=AnalysisViewState)
    for _ in range(MAX_VIEWS - 4):
        manager.new_view(activate=False)
    assert len(manager.views) == MAX_VIEWS - 3
    counts = {"views": 0, "active": 0}

    def on_views():
        counts["views"] += 1

    def on_active(_idx):
        counts["active"] += 1

    manager.views_changed.connect(on_views)
    manager.active_changed.connect(on_active)
    before = list(manager.views)
    active = manager.active

    # Over capacity, duplicate id, an already-listed object, a validator veto.
    assert manager.append_states_atomic(_states(4)) is None
    twins = _states(2)
    twins[1].view_id = twins[0].view_id
    assert manager.append_states_atomic(twins) is None
    assert manager.append_states_atomic([before[0]]) is None
    assert manager.append_states_atomic(_states(2), validate=lambda _s: ["bad"]) is None
    assert manager.views == before and manager.active == active
    assert counts == {"views": 0, "active": 0}

    # Exactly filling the remaining slots: one publish, no activation.
    fresh = _states(3)
    assert manager.append_states_atomic(fresh) == [MAX_VIEWS - 3, MAX_VIEWS - 2, MAX_VIEWS - 1]
    assert manager.views[-3:] == fresh and len(manager.views) == MAX_VIEWS
    assert counts == {"views": 1, "active": 0}


# -- MainWindow: A1 / A2 --------------------------------------------------------


@pytest.fixture
def win(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    window.files.clear()
    return window


def _register_tf_sources(win):
    sources = fx.two_rate_acc_sources()
    a = sources["src_a"]
    acc_y = replace(a, name="Acc_Y", values=0.5 * a.values)
    fx.register_series_file(win, "src_a", [a, acc_y])
    fx.register_series_file(win, "src_b", [sources["src_b"]])
    win.toolbar._set_mode("fft_time")
    win.chart_stack.ensure_analysis_page_ready("fft_time")
    manager = win.analysis_managers["fft_time"]
    host = manager.get(manager.active)
    host.attached_file_ids = ["src_a", "src_b"]
    win._refresh_analysis_candidates("fft_time")
    # The menu entry settles the Inspector into the template first.
    win._capture_active_analysis_view("fft_time")
    return manager, host


TARGETS = [("src_a", "Acc_X"), ("src_a", "Acc_Y"), ("src_b", "Acc_X")]


def _signal_counter(manager):
    counts = {"views": 0, "active": 0}

    def on_views():
        counts["views"] += 1

    def on_active(_idx):
        counts["active"] += 1

    manager.views_changed.connect(on_views)
    manager.active_changed.connect(on_active)
    return counts


def _no_dispatch(win, monkeypatch):
    calls = []
    original = win._analysis_jobs.submit_batch

    def spy(section, jobs, **kwargs):
        calls.append((section, list(jobs)))
        return original(section, jobs, **kwargs)

    monkeypatch.setattr(win._analysis_jobs, "submit_batch", spy)
    return calls


def test_a1_three_targets_from_right_comparison_pane(win, monkeypatch):
    manager, host = _register_tf_sources(win)
    manager.new_view(activate=False)
    peer = manager.get(1)
    peer.attached_file_ids = ["src_a", "src_b"]
    peer.panes[0].sources = [("src_b", "Acc_X")]
    peer.params = dict(win.inspector.fft_time_ctx.current_params(), nfft=1024)
    assert win.open_comparison("fft_time", host.view_id, peer.view_id)
    assert win.focus_comparison("fft_time", peer.view_id, 0)

    controller = win._heatmap_multi
    template_state, pane_idx = controller.template_state("fft_time")
    assert template_state is peer and pane_idx == 0
    plan = controller.plan_new("fft_time", TARGETS, None)
    assert plan.template_view_id == peer.view_id
    assert [row.target_name for row in plan.rows] == ["Acc_X", "Acc_Y", "Acc_X · src_b"]
    host_before = host.to_dict()
    peer_sources = list(peer.panes[0].sources)
    counts = _signal_counter(manager)

    result = controller.submit_new("fft_time", plan)

    assert result.accepted, result.message
    assert len(result.created) == 3 and len(set(result.created)) == 3
    assert len(manager.views) == 5
    new_states = manager.views[2:]
    assert [s.view_id for s in new_states] == list(result.created)
    assert [s.panes[0].sources for s in new_states] == [[key] for key in TARGETS]
    assert all(len(s.panes) == 1 for s in new_states)
    assert [s.attached_file_ids for s in new_states] == [["src_a"], ["src_a"], ["src_b"]]
    # One list publish, one activation of the first new View.
    assert counts == {"views": 1, "active": 1}
    assert manager.get(manager.active).view_id == result.created[0]
    # The template Views survive intact.
    assert host.to_dict()["panes"] == host_before["panes"]
    assert peer.panes[0].sources == peer_sources
    assert {host.view_id, peer.view_id} <= {s.view_id for s in manager.views}
    # Editing one generated View never reaches its siblings.
    new_states[1].params["nfft"] = 4096
    new_states[1].panes[0].time_range = (1.0, 2.0)
    assert new_states[2].params["nfft"] == 1024
    assert new_states[2].panes[0].time_range is None


def test_a2_capacity_cancel_and_changed_source_create_nothing(win, monkeypatch):
    manager, _host = _register_tf_sources(win)
    for _ in range(MAX_VIEWS - 3):
        manager.new_view(activate=False)
    assert len(manager.views) == MAX_VIEWS - 2
    dispatched = _no_dispatch(win, monkeypatch)
    counts = _signal_counter(manager)
    controller = win._heatmap_multi

    over = controller.plan_new("fft_time", TARGETS, None)
    assert over.capacity_error == "仅剩 2 个位置，请减少 1 个通道或先关闭 View"
    assert not controller.submit_new("fft_time", over).accepted

    # A plan that is never submitted (the user cancels) touches nothing.
    controller.plan_new("fft_time", TARGETS[:2], None)

    # The previewed source disappears before the click: refuse, re-plan.
    two = controller.plan_new("fft_time", TARGETS[:2], None)
    assert two.can_submit
    removed = win.files.pop("src_a")
    refused = controller.submit_new("fft_time", two)
    win.files["src_a"] = removed
    assert not refused.accepted and "已变化" in refused.message
    assert refused.plan.rows[0].blockers == ("来源已移除",)

    # A busy section refuses before any View exists.
    monkeypatch.setattr(win._analysis_jobs, "is_busy", lambda _section: True)
    assert not controller.submit_new("fft_time", two).accepted
    monkeypatch.undo()

    assert len(manager.views) == MAX_VIEWS - 2
    assert counts == {"views": 0, "active": 0}
    assert dispatched == []

    # Exactly filling the section: one publish, no half group, no overflow.
    counts = _signal_counter(manager)
    fill = controller.plan_new("fft_time", TARGETS[:2], None)
    result = controller.submit_new("fft_time", fill)
    assert result.accepted
    assert len(manager.views) == MAX_VIEWS
    assert counts["views"] == 1
    assert manager.new_view() == -1


def test_deferred_activation_yields_to_a_user_tab_switch(win, monkeypatch):
    from mf4_analyzer.ui.main_window import view_activation

    manager, _host = _register_tf_sources(win)
    manager.new_view(activate=False)
    monkeypatch.setattr(
        view_activation, "defer_new_view_activation_after_pointer_release", lambda: True,
    )
    controller = win._heatmap_multi
    result = controller.submit_new("fft_time", controller.plan_new("fft_time", TARGETS[:1], None))
    assert result.accepted
    # The state is published synchronously; activation waits one turn.
    assert manager.get(manager.active).view_id != result.created[0]
    win._on_analysis_switch("fft_time", 1)
    user_choice = manager.get(manager.active).view_id
    controller._activate_deferred("fft_time", result.created[0], manager.get(0).view_id)
    assert manager.get(manager.active).view_id == user_choice


# -- T3: per-target compute (A3, A4, A8, A10) ----------------------------------

import numpy as np  # noqa: E402

from mf4_analyzer.spectrogram_resources import (  # noqa: E402
    AnalysisBudgetError,
    spectrogram_resources,
)
from mf4_analyzer.ui.analysis_jobs import DeferredAnalysisJob  # noqa: E402
from mf4_analyzer.ui.analysis_run_ledger import (  # noqa: E402
    CANCELLED, COMPUTED, HIT, SKIPPED, STALE,
)
from tests.ui.test_multichannel_single_compute_gui_baseline import (  # noqa: E402
    single_compute_fft_time,
    single_compute_order,
)


def _wait_run(qtbot, win, section, timeout=60000):
    controller = win._heatmap_multi

    def done():
        run = controller.run(section)
        return run is not None and run.is_complete and not win._analysis_jobs.is_busy(section)

    qtbot.waitUntil(done, timeout=timeout)
    return controller.run(section)


def _bound_result(win, section, view_id):
    state = win._analysis_state_by_id(section, view_id)
    binding = state.panes[0].result_binding
    assert binding is not None and not binding.stale
    return win.analysis_caches[section].get(binding.keys[0])


def _set_tf_params(win, nfft):
    ctx = win.inspector.fft_time_ctx
    params = dict(ctx.get_params())
    if nfft is None:
        params.update(nfft=None, nfft_mode="auto", nfft_effective=None)
    else:
        params.update(nfft=int(nfft), nfft_mode="fixed", nfft_effective=int(nfft))
    params["overlap"] = 0.5
    ctx.apply_params(params)
    win._sync_active_analysis_params("fft_time")


def _contains_array(value, depth=0):
    if isinstance(value, np.ndarray):
        return value.size > 16
    if depth > 4:
        return False
    if isinstance(value, dict):
        return any(_contains_array(v, depth + 1) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(_contains_array(v, depth + 1) for v in value)
    return False


@pytest.mark.parametrize("nfft", [1024, None])
def test_fft_time_targets_match_single_compute_value_for_value(win, qtbot, nfft):
    manager, host = _register_tf_sources(win)
    host.panes[0].sources = [("src_a", "Acc_X")]
    _set_tf_params(win, nfft)
    controller = win._heatmap_multi
    targets = [("src_a", "Acc_X"), ("src_b", "Acc_X")]
    result = controller.submit_new("fft_time", controller.plan_new("fft_time", targets, None))
    assert result.accepted, result.message
    run = _wait_run(qtbot, win, "fft_time")
    assert run.counts()[COMPUTED] == 2
    for view_id, (fid, ch) in zip(result.created, targets):
        batch = _bound_result(win, "fft_time", view_id)
        single, _ctx = single_compute_fft_time(win, fid, ch, nfft=nfft)
        assert batch.params.fs == single.params.fs == win.files[fid].fs
        assert batch.params.nfft == single.params.nfft
        assert batch.amplitude.dtype == single.amplitude.dtype
        np.testing.assert_array_equal(batch.amplitude, single.amplitude)
        np.testing.assert_array_equal(batch.times, single.times)
        np.testing.assert_array_equal(batch.frequencies, single.frequencies)
    assert spectrogram_resources.in_flight_bytes() == 0


def test_queued_fft_time_targets_hold_no_sample_arrays(win, qtbot, monkeypatch):
    _register_tf_sources(win)
    _set_tf_params(win, 1024)
    seen = []
    original = win._analysis_jobs.submit_batch

    def spy(section, jobs, **kwargs):
        jobs = list(jobs)
        seen.extend(jobs)
        return original(section, jobs, **kwargs)

    monkeypatch.setattr(win._analysis_jobs, "submit_batch", spy)
    controller = win._heatmap_multi
    assert controller.submit_new(
        "fft_time", controller.plan_new("fft_time", TARGETS, None),
    ).accepted
    assert len(seen) == 3
    for job, ctx in seen:
        assert isinstance(job, DeferredAnalysisJob)
        assert not _contains_array(job.prepare.args)
        assert not _contains_array(job.prepare.keywords)
        assert not _contains_array(ctx)
    _wait_run(qtbot, win, "fft_time")


def _register_order(win, case, *, extra=None):
    signals = list(case.signals.values())
    by_fs = {}
    for item in signals:
        by_fs.setdefault(item.fs, []).append(item)
    owner = {}
    for index, (_fs, group) in enumerate(sorted(by_fs.items(), reverse=True)):
        fid = f"drive{index}"
        fx.register_series_file(win, fid, group)
        owner.update({item.name: fid for item in group})
    for fid, series in (extra or {}).items():
        fx.register_series_file(win, fid, [series])
        owner[series.name] = fid
    fx.register_series_file(win, "speed", [case.rpm])
    win.toolbar._set_mode("order")
    win.chart_stack.ensure_analysis_page_ready("order")
    ctx = win.inspector.order_ctx
    ctx.apply_params({
        "samples_per_rev": 64, "nfft": 512, "max_order": 10.0,
        "order_res": 0.05, "time_res": 0.5, "rpm_factor": 1.0,
        "rpm_mode": "channel",
    })
    manager = win.analysis_managers["order"]
    state = manager.get(manager.active)
    state.attached_file_ids = sorted(set(owner.values())) + ["speed"]
    state.panes[0].rpm_source = ("speed", "n_motor")
    win._refresh_analysis_candidates("order")
    ctx.set_rpm_candidates(win._candidate_rows_for_fids(state.attached_file_ids),
                           selected=("speed", "n_motor"))
    win._sync_active_analysis_params("order")
    return manager, state, owner


def test_order_targets_use_each_signals_own_fs_and_speed_alignment(win, qtbot):
    case = fx.variable_speed_order_case()
    manager, state, owner = _register_order(win, case)
    # The Inspector's single Fs field shows a value that fits neither signal.
    win.inspector.order_ctx.set_fs(1000.0)
    win._sync_active_analysis_params("order")
    controller = win._heatmap_multi
    targets = [(owner[name], name) for name in case.signals]
    plan = controller.plan_new("order", targets, None)
    assert plan.can_submit, [row.blockers for row in plan.rows]
    result = controller.submit_new("order", plan)
    assert result.accepted, result.message
    run = _wait_run(qtbot, win, "order")
    assert run.counts()[COMPUTED] == 2
    for view_id, (fid, ch) in zip(result.created, targets):
        batch = _bound_result(win, "order", view_id)
        single, _ctx = single_compute_order(win, fid, ch, ("speed", "n_motor"))
        assert batch.times.shape == single.times.shape
        np.testing.assert_array_equal(batch.amplitude, single.amplitude)
        np.testing.assert_array_equal(batch.times, single.times)
        np.testing.assert_array_equal(batch.orders, single.orders)
    assert spectrogram_resources.in_flight_bytes() == 0


def test_order_manual_rpm_targets_need_no_channel(win, qtbot):
    case = fx.constant_speed_order_case()
    _manager, state, owner = _register_order(win, case)
    win.inspector.order_ctx.apply_params({"rpm_mode": "manual", "manual_rpm": fx.MANUAL_RPM})
    win._sync_active_analysis_params("order")
    controller = win._heatmap_multi
    targets = [(owner[name], name) for name in case.signals]
    result = controller.submit_new("order", controller.plan_new("order", targets, None))
    assert result.accepted, result.message
    created = [win._analysis_state_by_id("order", vid) for vid in result.created]
    assert all(s.panes[0].rpm_source is None for s in created)
    assert all("speed" not in s.attached_file_ids for s in created)
    run = _wait_run(qtbot, win, "order")
    assert run.counts()[COMPUTED] == 2
    for view_id, name in zip(result.created, case.signals):
        batch = _bound_result(win, "order", view_id)
        peak = batch.orders[int(np.argmax(batch.amplitude.mean(axis=0)))]
        assert peak == pytest.approx(case.expected_orders[name], abs=1e-9)


def test_order_short_speed_fails_only_the_target_outside_it(win, qtbot):
    case = fx.constant_speed_order_case(rpm_short_by_s=fx.RPM_SHORT_BY_S)
    vib = case.signals["vib_60hz"]
    speed_end = float(case.rpm.time[-1])

    def cut(name, keep):
        return replace(vib, name=name, time=vib.time[keep].copy(), values=vib.values[keep].copy())

    short, late = cut("vib_short", vib.time < 10.0), cut("vib_late", vib.time > speed_end)
    _manager, _state, owner = _register_order(win, case, extra={"short": short, "late": late})
    controller = win._heatmap_multi
    targets = [(owner["vib_60hz"], "vib_60hz"), ("short", "vib_short"), ("late", "vib_late")]
    result = controller.submit_new("order", controller.plan_new("order", targets, None))
    assert result.accepted, result.message
    run = _wait_run(qtbot, win, "order")
    long_id, short_id, late_id = result.created
    # The speed ends one second early: the covered part is computed and named.
    assert run.outcome(long_id) == COMPUTED
    assert f"0.000–{speed_end:.3f} s" in run.reason(long_id)
    assert run.outcome(short_id) == COMPUTED and not run.reason(short_id)
    assert run.outcome(late_id) == SKIPPED and "没有共同时段可计算" in run.reason(late_id)
    # The failed target keeps its page and has no applied result.
    assert win._analysis_state_by_id("order", late_id).panes[0].result_binding is None


def test_a4_recompute_existing_uses_each_views_own_intent(win, qtbot, monkeypatch):
    manager, _host = _register_tf_sources(win)
    _set_tf_params(win, 1024)
    controller = win._heatmap_multi
    created = controller.submit_new(
        "fft_time", controller.plan_new("fft_time", TARGETS, None),
    ).created
    _wait_run(qtbot, win, "fft_time")
    count = len(manager.views)
    # Edit one View's own request; reorder the tabs; switch pages.
    edited = win._analysis_state_by_id("fft_time", created[1])
    edited.params["nfft"] = 2048
    manager.reorder(len(manager.views) - 1, 0)
    win._on_analysis_switch("fft_time", 1)
    calls = _no_dispatch(win, monkeypatch)

    result = controller.compute_targets("fft_time", list(created))
    assert result.accepted
    run = _wait_run(qtbot, win, "fft_time")
    assert len(manager.views) == count
    assert run.outcome(created[0]) == HIT and run.outcome(created[2]) == HIT
    assert run.outcome(created[1]) == COMPUTED
    # Only the edited View reached a worker.
    assert [len(jobs) for _section, jobs in calls] == [1]
    assert _bound_result(win, "fft_time", created[1]).params.nfft == 2048
    assert _bound_result(win, "fft_time", created[0]).params.nfft == 1024


def test_a4_closing_a_queued_target_has_no_late_effects(win, qtbot):
    manager, _host = _register_tf_sources(win)
    _set_tf_params(win, 1024)
    controller = win._heatmap_multi
    created = controller.submit_new(
        "fft_time", controller.plan_new("fft_time", TARGETS, None),
    ).created
    # created[0] is already running on the worker; created[2] is still queued.
    assert win._analysis_jobs.is_running("fft_time")
    for closed in (created[2], created[0]):
        idx = next(i for i, s in enumerate(manager.views) if s.view_id == closed)
        win._on_analysis_delete("fft_time", idx)
    count = len(manager.views)
    run = _wait_run(qtbot, win, "fft_time")
    for closed in (created[0], created[2]):
        assert run.outcome(closed) == STALE
        assert win._analysis_state_by_id("fft_time", closed) is None
        assert ("fft_time", closed, 0) not in win._analysis_pins
    assert len(manager.views) == count
    assert sum(run.counts().values()) == run.total == 3
    assert run.outcome(created[1]) == COMPUTED


def test_a8_cancel_settles_every_target_once_and_keeps_finished_results(win, qtbot):
    _register_tf_sources(win)
    _set_tf_params(win, 1024)
    controller = win._heatmap_multi
    result = controller.submit_new(
        "fft_time", controller.plan_new("fft_time", TARGETS, None),
    )
    finished = []
    controller.run_finished.connect(lambda section, run_id: finished.append(run_id))
    controller.cancel_run("fft_time", result.run_id)
    run = _wait_run(qtbot, win, "fft_time")
    counts = run.counts()
    assert sum(counts.values()) == run.total == 3
    assert counts[CANCELLED] >= 2
    assert finished == [result.run_id]
    qtbot.waitUntil(lambda: win._analysis_jobs.progress_token("fft_time") is None, timeout=10000)
    assert spectrogram_resources.in_flight_bytes() == 0
    # Re-submitting the same Views is allowed and completes them.
    assert controller.compute_targets("fft_time", result.created).accepted
    run = _wait_run(qtbot, win, "fft_time")
    assert run.counts()[COMPUTED] + run.counts()[HIT] == 3


def test_a8_all_cache_hits_settle_without_a_progress_bar(win, qtbot):
    _register_tf_sources(win)
    _set_tf_params(win, 1024)
    controller = win._heatmap_multi
    created = controller.submit_new(
        "fft_time", controller.plan_new("fft_time", TARGETS, None),
    ).created
    _wait_run(qtbot, win, "fft_time")
    qtbot.waitUntil(lambda: win._analysis_jobs.progress_token("fft_time") is None, timeout=10000)
    tokens = []
    original = win._begin_compute_progress

    def spy(*args, **kwargs):
        tokens.append(args)
        return original(*args, **kwargs)

    win._begin_compute_progress = spy
    try:
        assert controller.compute_targets("fft_time", created).accepted
    finally:
        del win._begin_compute_progress
    run = controller.run("fft_time")
    assert run.is_complete and run.counts()[HIT] == 3
    assert tokens == []


def test_a10_budget_refusal_fails_one_order_target_before_allocation(win, qtbot, monkeypatch):
    case = fx.variable_speed_order_case()
    _manager, _state, owner = _register_order(win, case)
    controller = win._heatmap_multi
    targets = [(owner[name], name) for name in case.signals]
    original = spectrogram_resources.admit_peak

    def admit(peak_bytes, *, label):
        if "vib_order5" in label:
            raise AnalysisBudgetError("内存额度不足（测试注入）", needed=peak_bytes, remaining=0)
        return original(peak_bytes, label=label)

    monkeypatch.setattr(spectrogram_resources, "admit_peak", admit)
    result = controller.submit_new("order", controller.plan_new("order", targets, None))
    run = _wait_run(qtbot, win, "order")
    refused = result.created[1]
    assert run.outcome(refused) == SKIPPED
    assert "内存额度不足" in run.reason(refused)
    assert run.outcome(result.created[0]) == COMPUTED
    assert spectrogram_resources.in_flight_bytes() == 0


def test_source_invalidated_mid_run_marks_only_its_target_stale(win, qtbot):
    _register_tf_sources(win)
    _set_tf_params(win, 1024)
    controller = win._heatmap_multi
    created = controller.submit_new(
        "fft_time", controller.plan_new("fft_time", TARGETS, None),
    ).created
    # src_b's target is still queued when its data changes.
    win._invalidate_all_analysis_caches_for_fid("src_b")
    run = _wait_run(qtbot, win, "fft_time")
    assert run.outcome(created[2]) == STALE
    assert win._analysis_state_by_id("fft_time", created[2]).panes[0].result_binding is None
    assert run.outcome(created[0]) == COMPUTED and run.outcome(created[1]) == COMPUTED


# -- saved params missing display keys (T4 follow-up) ------------------------

_DISPLAY_KEYS_DROPPED = ("amplitude_mode", "dynamic", "cmap", "freq_auto", "z_auto")


def _strip_display_keys(state):
    """A View never shown in the Inspector (e.g. an older project) can lack
    display keys; its compute keys stay as saved."""
    for key in _DISPLAY_KEYS_DROPPED:
        state.params.pop(key, None)


def _render_each(win, section, view_ids):
    manager = win.analysis_managers[section]
    for view_id in view_ids:
        idx = next(i for i, v in enumerate(manager.views) if v.view_id == view_id)
        win._on_analysis_switch(section, idx)
        win._render_analysis_view_from_cache(section, manager.get(idx))


def test_fft_time_target_with_incomplete_saved_params_computes_and_renders(win, qtbot):
    manager, _host = _register_tf_sources(win)
    _set_tf_params(win, 1024)
    controller = win._heatmap_multi
    created = controller.submit_new(
        "fft_time", controller.plan_new("fft_time", TARGETS[:2], None),
    ).created
    _wait_run(qtbot, win, "fft_time")
    stripped = win._analysis_state_by_id("fft_time", created[1])
    _strip_display_keys(stripped)
    stripped.params["nfft"] = 2048

    result = controller.compute_targets("fft_time", [created[1]])
    assert result.accepted, result.message
    run = _wait_run(qtbot, win, "fft_time")
    assert run.outcome(created[1]) == COMPUTED
    assert _bound_result(win, "fft_time", created[1]).params.nfft == 2048
    _render_each(win, "fft_time", [created[1]])
    # Missing keys show what the Inspector shows for this View. Activation
    # stores them in the View; saved keys win.
    shown = win._analysis_bound_display_params("fft_time", stripped, stripped.panes[0])
    live = win.inspector.fft_time_ctx.display_params()
    assert shown["amplitude_mode"] == live["amplitude_mode"]
    assert shown["nfft"] == 2048
    assert stripped.params["amplitude_mode"] == live["amplitude_mode"]
    assert stripped.params["nfft"] == 2048


def test_order_target_with_incomplete_saved_params_computes_and_renders(win, qtbot):
    case = fx.constant_speed_order_case()
    _manager, _state, owner = _register_order(win, case)
    controller = win._heatmap_multi
    targets = [(owner[name], name) for name in case.signals]
    created = controller.submit_new("order", controller.plan_new("order", targets, None)).created
    _wait_run(qtbot, win, "order")
    stripped = win._analysis_state_by_id("order", created[1])
    _strip_display_keys(stripped)
    stripped.params["max_order"] = 8.0

    result = controller.compute_targets("order", [created[1]])
    assert result.accepted, result.message
    run = _wait_run(qtbot, win, "order")
    assert run.outcome(created[1]) == COMPUTED, run.reason(created[1]) if hasattr(run, "reason") else ""
    _render_each(win, "order", [created[1]])


@pytest.mark.parametrize("mode", ["auto", "manual"])
def test_order_targets_show_their_own_auto_db_reference(win, mode):
    """Spec S3: an Auto dB reference is resolved per channel, Manual is copied.

    Switching order Views replays the saved value without a signal change, so
    a Nm target built from a g template used to show the template's reference.
    """
    case = fx.constant_speed_order_case()
    _manager, _state, owner = _register_order(win, case)
    targets = [(owner[name], name) for name in case.signals]
    for (fid, ch), unit in zip(targets, ("g", "Nm")):
        win.files[fid].channel_units[ch] = unit
    win.inspector.order_ctx.apply_params(
        {"db_reference_mode": mode, "db_reference": 0.25},
    )
    win._sync_active_analysis_params("order")

    plan = win._heatmap_multi.plan_new("order", targets, None)
    views = plan.states
    expected = [
        win._resolve_db_reference_for_source("order", key, params={"db_reference_mode": "auto"}).value
        for key in targets
    ]
    assert expected[0] != expected[1]
    shown = [view.params["db_reference"] for view in views]
    assert shown == (expected if mode == "auto" else [0.25, 0.25])
    assert [view.params["db_reference_mode"] for view in views] == [mode, mode]
