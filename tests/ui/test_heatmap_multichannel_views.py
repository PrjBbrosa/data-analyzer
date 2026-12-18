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
