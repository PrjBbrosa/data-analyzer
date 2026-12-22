"""Selection is transient and belongs to the focused heatmap pane."""
import pytest

from tests.ui.test_heatmap_multichannel_views import (  # noqa: F401
    TARGETS, _register_tf_sources, _wait_run, win,
)


def _tree(win, section="fft_time"):
    for fid, fd in win.files.items():
        win.navigator.add_file(fid, fd)
    win._on_analysis_view_switched(section, 0)


def _check(win, keys):
    win.navigator.set_checked_channels(keys)
    win.navigator.channels_changed.emit()


def _checked(win):
    return [tuple(item[:2]) for item in win.navigator.get_checked_channels()]


@pytest.mark.parametrize("section", ["fft_time", "order"])
def test_single_selection_collapses_routine_action_but_keeps_warnings(win, section, qapp):
    from mf4_analyzer.ui.analysis_result_state import bind_result, mark_pending, snapshot_request

    _register_tf_sources(win)
    win.toolbar._set_mode(section)
    state = win.analysis_managers[section].get(0)
    state.attached_file_ids = list(win.files)
    _tree(win, section)
    ctx = win._analysis_ctx(section)
    win.resize(1340, 910)
    win.show()
    qapp.processEvents()
    if section == "order":
        _check(win, TARGETS[:1])
        assert "转速" in ctx.selection_action.text()
        win._echo_combo_signal(ctx.combo_rpm, TARGETS[2])
    _check(win, TARGETS[:2])
    assert "新建" in ctx.selection_action.text()
    _check(win, TARGETS[:1])
    assert ctx.selection_action.isHidden()
    pane = state.panes[0]
    pane.sources = TARGETS[:1]
    assert bind_result(pane, snapshot_request(state, pane), ("result",))
    _check(win, TARGETS[1:2])
    assert "替换" in ctx.selection_action.text()
    _check(win, TARGETS[:1])
    assert ctx.selection_action.isHidden()
    qapp.processEvents()
    primary = ctx.btn_compute if section == "fft_time" else ctx.btn_ot
    compact_y = primary.y()
    mark_pending(pane)
    win._heatmap_multi.selection.project(section)
    assert ctx.selection_action.text() == "原图待更新"
    qapp.processEvents()
    assert ctx.selection_action.isVisible()
    assert primary.y() - compact_y >= ctx.selection_action.height()


def test_blank_selection_and_range_stay_transient(win, qtbot):
    manager, host = _register_tf_sources(win)
    _tree(win)
    ctx = win.inspector.fft_time_ctx
    assert host.params["overlap"] == 0.8
    assert win._heatmap_multi.can_reuse_blank("fft_time")
    assert win._projection_role() == "heatmap_sources"
    assert not _checked(win) and not ctx.btn_compute.isEnabled()
    _check(win, TARGETS)
    assert _checked(win) == TARGETS
    assert not host.panes[0].sources
    assert "（3）" in ctx.btn_compute.text()
    win._on_time_range_enabled_changed(True)
    win._apply_user_range_commit((1., 3.))
    win._capture_active_analysis_view("fft_time")
    assert host.panes[0].time_range is None
    assert ctx.btn_compute.isEnabled()
    ctx.btn_compute.click()
    assert len(manager.views) == 3
    assert manager.views[0].view_id == host.view_id
    assert [v.panes[0].sources[0] for v in manager.views] == TARGETS
    assert all(v.panes[0].time_range == (1., 3.) for v in manager.views)
    _wait_run(qtbot, win, "fft_time")
    assert _checked(win) == TARGETS[:1]


def test_order_tree_keeps_rpm_independent(win, qtbot):
    from tests._helpers import multichannel_fixtures as fx
    from tests.ui.test_heatmap_multichannel_views import _register_order
    case = fx.variable_speed_order_case()
    manager, host, owner = _register_order(win, case)
    _tree(win, "order")
    ctx = win.inspector.order_ctx
    assert _checked(win) == []
    keys = [(owner[name], name) for name in case.signals]
    _check(win, keys)
    selected = _checked(win)
    assert set(selected) == set(keys)
    assert ctx.current_rpm() == ("speed", "n_motor")
    assert ctx.btn_ot.isEnabled(), ctx.selection_action.text()
    ctx.btn_ot.click()
    run = _wait_run(qtbot, win, "order")
    assert len(run.targets) == 2
    assert len(manager.views) == 3 and manager.views[0] is host
    assert [v.panes[0].sources[0] for v in manager.views[1:]] == selected
    assert all(v.panes[0].rpm_source == ("speed", "n_motor") for v in manager.views)


def test_changing_signal_keeps_result_until_confirmed(win, qtbot, monkeypatch):
    manager, host = _register_tf_sources(win)
    _tree(win)
    ctx = win.inspector.fft_time_ctx
    _check(win, TARGETS[:1])
    ctx.btn_compute.click()
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy("fft_time"))
    pane = host.panes[0]
    assert pane.sources == TARGETS[:1]
    binding = pane.result_binding
    assert binding and not binding.stale
    _check(win, TARGETS[:2])
    _check(win, TARGETS[1:2])
    assert pane.sources == TARGETS[:1] and pane.result_binding is binding
    assert "替换" in ctx.selection_action.text() and "Acc_X" not in ctx.selection_action.text()
    win._apply_user_range_commit((1., 3.))
    assert not pane.time_range
    manager.new_view(activate=False)
    win._on_analysis_switch("fft_time", 1)
    assert not _checked(win)
    win._on_analysis_switch("fft_time", 0)
    assert _checked(win) == TARGETS[1:2]
    assert win.inspector.top.range_values() == (1., 3.)
    monkeypatch.setattr(win, "_ask_use_local_time_range", lambda *args: "cancel")
    ctx.btn_compute.click()
    assert pane.sources == TARGETS[:1] and pane.time_range is None
    monkeypatch.setattr(win, "_ask_use_local_time_range", lambda *args: "local")
    ctx.btn_compute.click()
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy("fft_time"))
    assert pane.sources == TARGETS[1:2] and pane.time_range == (1., 3.)
    assert pane.result_binding.request.sources == tuple(TARGETS[1:2])
    assert len(manager.views) == 2


def test_input_replaced_does_not_downgrade_selection(win):
    _, host = _register_tf_sources(win)
    _tree(win)
    _check(win, TARGETS[1:])
    win.files.pop("src_b")
    win._refresh_analysis_candidates("fft_time")
    ctx = win.inspector.fft_time_ctx
    assert not ctx.btn_compute.isEnabled()
    assert "重新勾选" in ctx.selection_action.text()
    assert not host.panes[0].sources
    _check(win, [])
    _check(win, TARGETS[1:2])
    assert ctx.btn_compute.isEnabled()


def test_wrong_extent_blocks_new_signal_until_explicit_full(win):
    _, host = _register_tf_sources(win)
    _tree(win)
    _check(win, TARGETS[:1])
    win._on_time_range_enabled_changed(True)
    win._apply_user_range_commit((1., 300.))
    _check(win, TARGETS)
    ctx = win.inspector.fft_time_ctx
    assert "超出" in ctx.selection_action.text()
    assert not ctx.btn_compute.isEnabled()
    assert not host.panes[0].time_range
    win._on_time_range_enabled_changed(False)
    assert ctx.btn_compute.isEnabled()


def test_split_selection_stays_with_its_owner(win, qtbot):
    manager, host = _register_tf_sources(win)
    _tree(win)
    page = win._analysis_page("fft_time")
    page.tabbar.split_requested.emit(manager.active)
    _check(win, TARGETS[:2])
    page.set_focused_index(1)
    _check(win, TARGETS[2:])
    ctx = win.inspector.fft_time_ctx
    assert "整页" in ctx.selection_action.text()
    ctx.btn_compute.click()
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy("fft_time"))
    assert host.panes[1].sources == TARGETS[2:]
    assert not host.panes[0].sources
    page.tabbar.clear_split_requested.emit(manager.active)
    assert _checked(win) == TARGETS[:2]
    assert not host.panes[0].sources


@pytest.mark.parametrize("change", ["params", "identity", "focus"])
def test_modal_mutation_aborts_whole_selection(win, monkeypatch, change):
    manager, host = _register_tf_sources(win)
    _tree(win)
    manager.new_view(activate=False)
    _check(win, TARGETS)
    win._apply_user_range_commit((1., 3.))
    def confirm(*args):
        if change == "params":
            win.inspector.fft_time_ctx.spin_overlap.setValue(20)
        elif change == "focus":
            win._on_analysis_switch("fft_time", 1)
        else:
            import copy
            win.files["src_a"] = copy.copy(win.files["src_a"])
        return "local"
    monkeypatch.setattr(win, "_ask_use_local_time_range", confirm)
    win.inspector.fft_time_ctx.btn_compute.click()
    assert len(manager.views) == 2 and manager.views[0] is host
    assert not win._analysis_jobs.is_busy("fft_time")
    assert not host.panes[0].sources


def test_project_remap_ignores_old_template_signal():
    from mf4_analyzer.ui.analysis_view_state import AnalysisViewState
    from mf4_analyzer.ui.project_io import remap_analysis_view_fids

    view = {"params": {"signal": ["old", "X"]}, "panes": [{"sources": [["old", "Y"]]}]}
    payload = {"fft_time": {"views": [view]}}
    actual = remap_analysis_view_fids(payload, {"old": "new"})["fft_time"]["views"][0]
    restored = AnalysisViewState.from_dict({"name": "V", "tab_color": "#fff", **actual})
    assert restored.panes[0].sources == [("new", "Y")]
    assert "signal" not in restored.params
    assert view["params"]["signal"] == ["old", "X"]


def test_pending_range_and_checks_do_not_dirty_or_leak_on_reopen(win, qtbot, tmp_path, monkeypatch):
    from tests.ui.test_multichannel_project_roundtrip import (
        _write_sources, _fid_of, _ComputeSpy, wait_for_imports, MainWindow,
    )
    drive, _ = _write_sources(tmp_path)
    win._load_one(str(drive))
    wait_for_imports(win)
    fid = _fid_of(win, "drive.csv")
    win.toolbar._set_mode("fft_time")
    win._attach_files_to_active_context([fid])
    _check(win, [(fid, "Acc_X")])
    ctx = win.inspector.fft_time_ctx
    ctx.btn_compute.click()
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy("fft_time"))
    path = tmp_path / "draft.tlproj"
    assert win._save_project_from_ui(path)
    assert not win._project_dirty.is_dirty
    _check(win, [(fid, "Acc_Y"), (fid, "Acc_Z")])
    win.inspector.top.set_range_enabled(True)
    win._apply_user_range_commit((1., 3.))
    assert not win._project_dirty.is_dirty
    assert win._save_project_from_ui(path)
    restored = MainWindow()
    qtbot.addWidget(restored)
    restored._fc += 7
    spy = _ComputeSpy(restored, monkeypatch)
    restored.open_project(path)
    wait_for_imports(restored)
    restored.toolbar._set_mode("fft_time")
    qtbot.wait(50)
    assert not spy.calls
    item = (_fid_of(restored, "drive.csv"), "Acc_X")
    state = restored.analysis_managers["fft_time"].get(0)
    assert state.panes[0].sources == _checked(restored) == [item]
    assert "signal" not in state.params
    assert state.panes[0].time_range is None


def test_rpm_instance_replaced_after_checks_needs_review(win):
    import copy
    from tests._helpers import multichannel_fixtures as fx
    from tests.ui.test_heatmap_multichannel_views import _register_order
    case = fx.variable_speed_order_case()
    manager, host, owner = _register_order(win, case)
    _tree(win, "order")
    ctx = win.inspector.order_ctx
    _check(win, [(owner[name], name) for name in case.signals])
    assert ctx.btn_ot.isEnabled()
    win.files["speed"] = copy.copy(win.files["speed"])
    win._refresh_analysis_candidates("order")
    assert not ctx.btn_ot.isEnabled()
    assert "转速" in ctx.selection_action.text()
    assert manager.views == [host]
    ctx.set_rpm_mode("manual")
    assert ctx.btn_ot.isEnabled(), ctx.selection_action.text()


def test_blank_order_rpm_set_after_checks_can_use_first_slot(win):
    _register_tf_sources(win)
    win.toolbar._set_mode("order")
    manager = win.analysis_managers["order"]
    host = manager.get(0)
    host.attached_file_ids = list(win.files)
    _tree(win, "order")
    ctx = win.inspector.order_ctx
    _check(win, TARGETS[:2])
    assert ctx.combo_rpm.currentText() == "请选择转速通道"
    assert not ctx.btn_ot.isEnabled() and "转速" in ctx.selection_action.text()
    win._echo_combo_signal(ctx.combo_rpm, TARGETS[2])
    assert ctx.btn_ot.isEnabled()
    assert "首项使用" in ctx.selection_action.text()


def test_reorder_updates_first_target_without_committing(win):
    manager, host = _register_tf_sources(win)
    _tree(win)
    _check(win, TARGETS)
    win.navigator.channel_list.project_channel_order("src_a", ["Acc_Y", "Acc_X"])
    win._replot_visible_time_after_order_change()
    assert win._heatmap_multi.selection.active("fft_time").keys == tuple(_checked(win))
    assert _checked(win)[0] == TARGETS[1]
    assert not host.panes[0].sources


def test_native_checks_filter_and_clear_read_no_samples(win, monkeypatch):
    from mf4_analyzer.io import signal_access
    from mf4_analyzer.io.file_data import FileData
    from mf4_analyzer.io.native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore
    from tests._helpers import multichannel_fixtures as fx

    _, host = _register_tf_sources(win)
    base = fx.two_rate_acc_sources()["src_a"]
    store = NativeSignalStore.build(
        "checks", (AxisSpec("t", "clk", "time", "s", base.time),),
        (ChannelSpec(0, 1, "first", "t", base.values, unit="g"),),
    )
    win.files["native"] = FileData.from_native_store("native.mf4", store)
    host.attached_file_ids.append("native")
    native = ("native", "first")
    host.panes[0].sources = [native]
    _tree(win)
    assert _checked(win) == [native]
    reads = []
    original = signal_access.read_signal

    def track(*args, **kwargs):
        reads.append(args[1])
        return original(*args, **kwargs)

    monkeypatch.setattr(signal_access, "read_signal", track)
    _check(win, [native, TARGETS[1]])
    win.channel_list.search.setText("first")
    ctx = win.inspector.fft_time_ctx
    ctx.btn_selection_details.click()
    from mf4_analyzer.ui.dialogs.heatmap_targets import HeatmapSelectionDialog
    ctx.findChild(HeatmapSelectionDialog).close()
    win.channel_list.btn_none.click()
    _check(win, [native])
    assert not reads


def test_selection_respects_blank_name_and_capacity_and_full_single(win, qtbot):
    manager, host = _register_tf_sources(win)
    _tree(win)
    for _ in range(manager.max_views - 3):
        manager.new_view(activate=False)
    _check(win, TARGETS)
    ctx = win.inspector.fft_time_ctx
    assert ctx.btn_compute.isEnabled()
    host.name = "保留我的设置"
    ctx.btn_compute.click()
    assert len(manager.views) == manager.max_views - 2
    assert not ctx.btn_compute.isEnabled()
    assert _checked(win) == TARGETS
    manager.new_view(activate=False)
    manager.new_view(activate=False)
    _check(win, TARGETS[1:2])
    assert ctx.btn_compute.isEnabled()
    ctx.btn_compute.click()
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy("fft_time"))
    assert host.panes[0].sources == TARGETS[1:2]
    assert len(manager.views) == manager.max_views


def test_comparison_compute_consumes_peer_selection_only(win, qtbot):
    mgr, host = _register_tf_sources(win)
    _tree(win)
    _check(win, TARGETS[:2])
    peer = mgr.get(mgr.new_view(activate=False))
    peer.attached_file_ids = ["src_b"]
    assert win.open_comparison("fft_time", host.view_id, peer.view_id)
    assert win.focus_comparison("fft_time", peer.view_id, 0)
    _check(win, TARGETS[2:])
    win.inspector.fft_time_ctx.btn_compute.click()
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy("fft_time"))
    assert peer.panes[0].sources == TARGETS[2:]
    assert peer.panes[0].result_binding and not host.panes[0].result_binding
    assert not host.panes[0].sources
    assert win.focus_comparison("fft_time", host.view_id, 0)
    assert _checked(win) == TARGETS[:2]


@pytest.mark.parametrize("edit", ["after_clear", "after_check", "custom_fs"])
def test_blank_reuse_preserves_independent_configuration(win, qtbot, edit):
    manager, host = _register_tf_sources(win)
    _tree(win)
    ctx = win.inspector.fft_time_ctx
    if edit == "after_clear":
        win.channel_list.btn_none.click()
        ctx.spin_overlap.setValue(30)
    elif edit == "after_check":
        _check(win, TARGETS[:2])
        ctx.chk_y_auto.setChecked(False)
        ctx.spin_y_max.setValue(108)
    else:
        ctx.spin_fs.setValue(317)
    if edit != "after_check":
        _check(win, TARGETS[:2])
    assert not win._heatmap_multi.can_reuse_blank("fft_time")
    assert "保留" in ctx.selection_action.text()
    ctx.btn_compute.click()
    assert len(manager.views) == 3 and manager.views[0] is host
    assert not host.panes[0].sources
    if edit == "after_clear":
        assert host.params["overlap"] == pytest.approx(.3)
    elif edit == "after_check":
        assert not host.params["y_auto"] and host.params["y_max"] == 108
    else:
        assert host.params["fs"] == 317
    _wait_run(qtbot, win, "fft_time")


@pytest.mark.parametrize("section", ["fft_time", "order"])
@pytest.mark.parametrize("fs", [1024., 4096.])
def test_automatic_file_rate_keeps_unedited_page_reusable(win, tmp_path, section, fs, monkeypatch):
    from tests.ui import test_multichannel_project_roundtrip as project
    monkeypatch.setattr(project, "FS", fs)
    from tests.ui.test_multichannel_project_roundtrip import (
        _write_sources, _fid_of, wait_for_imports,
    )
    drive, _ = _write_sources(tmp_path)
    win._load_one(str(drive))
    wait_for_imports(win)
    fid = _fid_of(win, "drive.csv")
    win.toolbar._set_mode(section)
    win._attach_files_to_active_context([fid])
    win.toolbar._set_mode("time")
    win.toolbar._set_mode(section)
    _check(win, [(fid, "Acc_X"), (fid, "Acc_Y")])
    assert win._heatmap_multi.can_reuse_blank(section)
    assert win._heatmap_multi.selection.active(section).reuse_shown
