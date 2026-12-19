"""Focus ownership at split and comparison boundaries, via widget signals."""
from dataclasses import replace

import pytest

from mf4_analyzer.ui.analysis_result_state import bind_result, snapshot_request
from mf4_analyzer.ui.main_window import MainWindow
from tests._helpers import multichannel_fixtures as fx


@pytest.fixture
def win(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    for fid, series in fx.two_rate_acc_sources().items():
        rpm = replace(series, name="speed", unit="rpm", values=series.values + 1000)
        fd = fx.register_series_file(window, fid, [series, rpm])
        window.navigator.add_file(fid, fd)
    return window


def _enter(win, section, *, both=True):
    win.toolbar._set_mode(section)
    win.chart_stack.ensure_analysis_page_ready(section)
    mgr = win.analysis_managers[section]
    state = mgr.get(mgr.active)
    state.attached_file_ids = list(win.files) if both else ["src_a"]
    state.panes[0].sources = [("src_a", "Acc_X")]
    state.panes[0].time_range = (1.0, 2.0)
    if section == "order":
        state.params["rpm_mode"] = "channel"
        state.panes[0].rpm_source = ("src_a", "speed")
    win._on_analysis_view_switched(section, mgr.active)
    return win._analysis_page(section), mgr, state


@pytest.mark.parametrize("section", ["fft_time", "order"])
def test_clear_focused_split_retains_first_pane(win, section, monkeypatch):
    page, mgr, host = _enter(win, section)
    page.tabbar.split_requested.emit(mgr.active)
    assert "窗格 1 · 计算整页" in win._analysis_ctx(section).selection_action.text()
    first, second = host.panes
    second.sources = [("src_b", "Acc_X")]
    second.time_range = (3.0, 4.0)
    if section == "order":
        second.rpm_source = ("src_b", "speed")
    page.set_focused_index(1)
    ctx = win._analysis_ctx(section)
    assert ctx.current_signal() == ("src_b", "Acc_X")
    assert first.sources == [("src_a", "Acc_X")]
    assert first.time_range == (1.0, 2.0)
    assert bind_result(first, snapshot_request(host, first), ("first",))
    first_remark = {"source": ["src_a", "Acc_X"], "panel": "heatmap", "x": 1.5, "y": 10.0}
    page.pane_canvas(0).restore_remarks([first_remark])
    page.pane_canvas(1).restore_remarks([dict(first_remark, source=["src_b", "Acc_X"], x=3.5)])
    binding = first.result_binding
    cancelled = []

    def record_cancel(sec, predicate):
        for view_id, idx in ((host.view_id, 0), (host.view_id, 1), ("other", 1)):
            if predicate({"view_id": view_id, "pane_idx": idx}):
                cancelled.append((sec, view_id, idx))

    monkeypatch.setattr(win._analysis_jobs, "cancel_where", record_cancel)
    page.tabbar.clear_split_requested.emit(mgr.active)
    assert host.panes == [first]
    assert first.sources == [("src_a", "Acc_X")]
    assert first.time_range == (1.0, 2.0)
    assert first.result_binding is binding
    assert first.remarks == [first_remark]
    assert page.focused_index() == 0
    assert ctx.current_signal() == ("src_a", "Acc_X")
    if section == "order":
        assert first.rpm_source == ctx.current_rpm() == ("src_a", "speed")
    assert cancelled == [(section, host.view_id, 1)]
    page.tabbar.split_requested.emit(mgr.active)
    assert host.panes[1] is not second and not host.panes[1].sources
    assert host.panes[1].time_range is None


@pytest.mark.parametrize("section", ["fft_time", "order"])
@pytest.mark.parametrize("switch_focus", [False, True])
def test_split_compute_confirms_only_focused_range(win, section, switch_focus, monkeypatch, qtbot):
    page, mgr, host = _enter(win, section)
    page.tabbar.split_requested.emit(mgr.active)
    first, second = host.panes
    second.sources = [("src_b", "Acc_X")]
    if section == "order":
        second.rpm_source = ("src_b", "speed")
    win._on_time_range_enabled_changed(False)
    win._apply_user_range_commit((1., 3.))
    page.set_focused_index(1)
    win._apply_user_range_commit((4., 6.))
    assert win._heatmap_multi.selection.active(section) is None
    ctrl = win._analysis_context.time_range
    original = ctrl.draft_for(section, host.view_id, 0)
    assert original.range == (1., 3.)
    prompts = []

    def confirm(lo, hi, conflicts):
        prompts.append((lo, hi, [item["pane_idx"] for item in conflicts]))
        if switch_focus:
            page.set_focused_index(0)
        return "local"

    monkeypatch.setattr(win, "_ask_use_local_time_range", confirm)
    ctx = win._analysis_ctx(section)
    (ctx.btn_compute if section == "fft_time" else ctx.btn_ot).click()
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy(section))
    assert prompts == [(4., 6., [1])]
    assert first.time_range is None and ctrl.draft_for(section, host.view_id, 0) == original
    if switch_focus:
        assert second.time_range is None
        assert ctrl.draft_for(section, host.view_id, 1).range == (4., 6.)
        assert all(p.result_binding is None for p in host.panes)
    else:
        assert second.time_range == (4., 6.)
        assert ctrl.draft_for(section, host.view_id, 1) is None
        assert all(p.result_binding is not None for p in host.panes)


@pytest.mark.parametrize("section", ["fft_time", "order"])
@pytest.mark.parametrize("replace_signal", [False, True])
def test_split_blocks_uncovered_enabled_peer_range(win, section, replace_signal, monkeypatch, qtbot):
    page, mgr, host = _enter(win, section)
    page.tabbar.split_requested.emit(mgr.active)
    first, second = host.panes
    second.sources = [("src_b", "Acc_X")]
    if section == "order":
        second.rpm_source = ("src_b", "speed")
    page.set_focused_index(1)
    win._on_time_range_enabled_changed(True)
    win._apply_user_range_commit((2., 15.))
    page.set_focused_index(0)
    if replace_signal:
        win.navigator.set_checked_channels(second.sources)
        win.navigator.channels_changed.emit()
    draft = win._heatmap_multi.selection.active(section)
    assert (draft is not None) == replace_signal
    revisions = [p.request_revision for p in host.panes]
    messages = []
    monkeypatch.setattr(win, "toast", lambda message, *_: messages.append(message))
    ctx = win._analysis_ctx(section)
    button = ctx.btn_compute if section == "fft_time" else ctx.btn_ot
    assert button.isEnabled()
    button.click()
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy(section))
    assert [p.request_revision for p in host.panes] == revisions
    assert all(p.result_binding is None for p in host.panes)
    assert any("窗格 2" in msg and "范围" in msg for msg in messages)
    assert first.sources == [("src_a", "Acc_X")] and first.time_range == (1., 2.)
    assert second.time_range == (2., 15.)
    assert win._heatmap_multi.selection.active(section) is draft


@pytest.mark.parametrize("section", ["fft_time", "order"])
def test_split_after_checking_blank_updates_capacity_before_first_click(win, section, qtbot):
    win.toolbar._set_mode(section)
    win.chart_stack.ensure_analysis_page_ready(section)
    mgr = win.analysis_managers[section]
    host = mgr.get(mgr.active)
    host.attached_file_ids = list(win.files)
    win._on_analysis_view_switched(section, mgr.active)
    sources = [("src_a", "Acc_X"), ("src_b", "Acc_X")]
    win.navigator.set_checked_channels(sources)
    win.navigator.channels_changed.emit()
    ctx = win._analysis_ctx(section)
    if section == "order":
        ctx.set_rpm_mode("manual")
    assert "首项使用当前空页" in ctx.selection_action.text()
    win._analysis_page(section).tabbar.split_requested.emit(mgr.active)
    assert "新建 2 个 View" in ctx.selection_action.text()
    assert f"1 → 3 / {mgr.max_views}" in ctx._selection_notes[0]
    (ctx.btn_compute if section == "fft_time" else ctx.btn_ot).click()
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy(section))
    assert len(host.panes) == 2 and not any(p.sources for p in host.panes)
    assert [s.panes[0].sources for s in mgr.views[1:]] == [[key] for key in sources]


def _compare(win, section, *, both=True):
    page, mgr, host = _enter(win, section, both=both)
    mgr.new_view(activate=False)
    peer = mgr.get(1)
    peer.attached_file_ids = ["src_b"]
    peer.panes[0].sources = [("src_b", "Acc_X")]
    assert win.open_comparison(section, host.view_id, peer.view_id)
    assert win.focus_comparison(section, peer.view_id, 0)
    return page, mgr, host, peer


def test_order_focus_roundtrip_keeps_distinct_signal_and_rpm_pairs(win):
    page, mgr, host = _enter(win, "order")
    page.tabbar.split_requested.emit(mgr.active)
    second = host.panes[1]
    second.sources = [("src_b", "Acc_X")]
    second.rpm_source = ("src_b", "speed")
    second.time_range = (3.0, 4.0)
    expected = [(list(p.sources), p.rpm_source, p.time_range) for p in host.panes]
    ctx = win.inspector.order_ctx
    for idx in (1, 0, 1):
        page.set_focused_index(idx)
        signals, rpm, span = expected[idx]
        assert ctx.current_signal() == signals[0]
        assert ctx.current_rpm() == rpm
        assert win.inspector.top.range_values() == span
        win._capture_active_analysis_view("order")
        assert [(p.sources, p.rpm_source, p.time_range) for p in host.panes] == expected
    assert not win._analysis_jobs.is_busy("order")


@pytest.mark.parametrize("section", ["fft_time", "order"])
def test_closing_unrelated_source_keeps_focused_peer_projection_and_save(win, section, tmp_path):
    import json

    extra = fx.register_series_file(win, "extra", [fx.two_rate_acc_sources()["src_a"]])
    win.navigator.add_file("extra", extra)
    _, mgr, host, peer = _compare(win, section, both=False)
    assert host.panes[0].time_range == (1.0, 2.0)
    assert peer.panes[0].time_range is None
    original_range = win.inspector.top.range_values()
    win._close("extra", force=True)
    assert mgr.get(mgr.active) is host and win._analysis_state_for_dispatch(section) is peer
    assert win.navigator.get_attached_file_ids() == ["src_b"]
    assert [row[:2] for row in win.navigator.get_checked_channels()] == [("src_b", "Acc_X")]
    assert not win.inspector.top.range_enabled()
    assert win.inspector.top.range_values() == original_range
    path = tmp_path / "peer.tlproj"
    assert win.save_project(path)
    views = json.loads(path.read_text(encoding="utf-8"))["analysis_views"][section]["views"]
    assert views[0]["panes"][0]["time_range"] == [1.0, 2.0]
    assert views[1]["panes"][0].get("time_range") is None
    assert views[1]["panes"][0]["sources"] == [["src_b", "Acc_X"]]


@pytest.mark.parametrize("section", ["fft_time", "order", "fft", "frf"])
def test_attach_goes_to_focused_comparison_peer(win, section, monkeypatch):
    _, _, host, peer = _compare(win, section, both=False)
    messages = []
    monkeypatch.setattr(win, "toast", lambda message, *_: messages.append(message))
    win.navigator.files_attach_requested.emit(("src_a",))
    assert peer.attached_file_ids == ["src_b", "src_a"]
    assert host.attached_file_ids == ["src_a"]
    assert peer.name in messages[-1]
    assert win._analysis_scope_fids(section) == peer.attached_file_ids
    assert set(win.navigator.get_attached_file_ids()) == set(peer.attached_file_ids)


@pytest.mark.parametrize("confirm", [True, False, "switch"])
def test_detach_rechecks_comparison_target(win, monkeypatch, confirm):
    section = "fft_time"
    _, _, host, peer = _compare(win, section)
    seen = []

    def decide(_section, state, _label, _impact):
        seen.append(state.view_id)
        if confirm == "switch":
            win.focus_comparison(section, host.view_id, 0)
        return bool(confirm)

    monkeypatch.setattr(win, "_confirm_analysis_detach", decide)
    win.navigator.files_detach_requested.emit(("src_b",), "src_b")
    assert host.attached_file_ids == ["src_a", "src_b"]
    assert host.panes[0].sources == [("src_a", "Acc_X")]
    assert seen == [peer.view_id]
    assert peer.attached_file_ids == ([] if confirm is True else ["src_b"])
    assert peer.panes[0].sources == ([] if confirm is True else [("src_b", "Acc_X")])
    assert set(win.navigator.get_attached_file_ids()) == set(win._analysis_scope_fids(section))


@pytest.mark.parametrize("finish", ["switch", "delete", "end", "others"])
def test_import_attaches_to_original_view_only(win, finish, monkeypatch):
    section = "fft_time"
    _, mgr, host, peer = _compare(win, section, both=False)
    win.navigator.set_auto_attach_enabled(True)
    target = win._imports.capture_target()
    assert target == (section, peer.view_id, 0)
    if finish == "switch":
        win.focus_comparison(section, host.view_id, 0)
    elif finish == "delete":
        win._on_analysis_delete(section, 1)
    elif finish == "others":
        monkeypatch.setattr(win, "_confirm_close_other_views", lambda *a, **kw: True)
        win._on_analysis_close_others(section, host.view_id)
    else:
        win.close_comparison(section)
    assert mgr.get(mgr.active) is host
    assert win.navigator.get_attached_file_ids() == ["src_a"]
    fd = fx.register_series_file(win, "new", [fx.two_rate_acc_sources()["src_a"]])
    win.navigator.add_file("new", fd)
    added = win._finish_import_attachment(target, ["new"])
    assert added == (() if finish in ("delete", "others") else ("new",))
    assert host.attached_file_ids == ["src_a"]
    assert win.navigator.get_attached_file_ids() == ["src_a"]
    assert peer.attached_file_ids == ["src_b", *added]


@pytest.mark.parametrize("section", ["fft_time", "order"])
def test_clear_split_retains_first_draft_and_drops_second(win, section):
    page, mgr, host = _enter(win, section)
    page.tabbar.split_requested.emit(mgr.active)
    pending = [("src_a", "Acc_X"), ("src_b", "Acc_X")]
    first, second = host.panes
    second.sources = pending[1:]
    win.navigator.set_checked_channels(pending)
    win.navigator.channels_changed.emit()
    page.set_focused_index(1)
    win.navigator.channel_list.btn_none.click()
    assert win._heatmap_multi.selection.active(section).keys == ()
    page.tabbar.clear_split_requested.emit(mgr.active)
    assert first.sources == pending[:1]
    assert [row[:2] for row in win.navigator.get_checked_channels()] == pending
    assert win._heatmap_multi.selection.active(section).keys == tuple(pending)
    page.tabbar.split_requested.emit(mgr.active)
    page.set_focused_index(1)
    assert win._heatmap_multi.selection.active(section) is None
    assert win.navigator.get_checked_channels() == []
