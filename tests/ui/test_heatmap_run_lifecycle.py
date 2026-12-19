"""Session and progress ownership for heatmap and FRF jobs."""
import pytest
from PyQt5 import sip
from PyQt5.QtCore import Qt

from tests.ui.test_heatmap_multichannel_views import (
    TARGETS, _register_tf_sources, _set_tf_params, _wait_run, win,
)

TF = "fft_time"


@pytest.mark.parametrize("section", [TF, "order"])
def test_close_project_revokes_single_job_and_its_progress(win, qtbot, monkeypatch, section):
    from mf4_analyzer.ui.main_window.project_dirty import DirtyGuardResult
    from tests._helpers import multichannel_fixtures as fx
    from tests.ui.test_heatmap_multichannel_views import _register_order

    if section == TF:
        _register_tf_sources(win)
        key = TARGETS[0]
        button = win.inspector.fft_time_ctx.btn_compute
    else:
        case = fx.variable_speed_order_case()
        _, _, owner = _register_order(win, case)
        name = next(iter(case.signals))
        key = owner[name], name
        button = win.inspector.order_ctx.btn_ot
    for fid, fd in win.files.items():
        win.navigator.add_file(fid, fd)
    win._on_analysis_view_switched(section, 0)
    win.channel_list._channel_item_for(*key).setCheckState(0, Qt.Checked)
    button.click()
    jobs = win._analysis_jobs
    token = jobs.progress_token(section)
    assert token is not None and jobs.outstanding(section) == 1
    assert win._heatmap_multi.run(section) is None
    monkeypatch.setattr(win, "confirm_leave_unsaved_project",
                        lambda **kw: DirtyGuardResult.CANCELLED)
    assert not win.close_project()
    assert jobs.progress_token(section) is token and jobs.outstanding(section) == 1
    assert win.close_project(already_confirmed=True)
    remaining = jobs.outstanding(section), jobs.progress_token(section)
    qtbot.waitUntil(lambda: not jobs.is_busy(section))
    assert not win.analysis_caches[section]._store
    assert win.statusBar.currentMessage() == "已关闭项目"
    assert remaining == (0, None)
    assert win._active_compute_progress_token is None
    assert getattr(win, f"_{section}_outcome") is None
    assert not win._fft_time_coordinator._pending


def _submit(win):
    _register_tf_sources(win)
    _set_tf_params(win, 1024)
    controller = win._heatmap_multi
    result = controller.submit_new(TF, controller.plan_new(TF, TARGETS, None))
    assert result.accepted
    return result


def test_cancel_twice_drops_queued_and_running_contexts(win, qtbot):
    controller = win._heatmap_multi
    first = _submit(win)
    controller.cancel_run(TF, first.run_id)
    _wait_run(qtbot, win, TF)
    assert not win._fft_time_coordinator._pending
    second = controller.compute_targets(TF, first.created)
    assert second.accepted
    controller.cancel_run(TF, second.run_id)
    _wait_run(qtbot, win, TF)
    assert not win._fft_time_coordinator._pending


def test_close_project_retires_status_before_old_callbacks(win, qtbot):
    controller = win._heatmap_multi
    first = _submit(win)
    dialog = controller.show_run_status(TF)
    assert win.close_project(already_confirmed=True)
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy(TF))
    assert sip.isdeleted(dialog) or not dialog.isVisible()
    assert controller.run(TF) is None
    assert not controller._batches and not controller._target_names
    assert win.statusBar.currentMessage() == "已关闭项目"
    next_run = _submit(win)
    assert next_run.run_id > first.run_id
    assert controller.cancel_run(TF, first.run_id) == 0
    _wait_run(qtbot, win, TF)


def test_status_is_opt_in_and_old_dialog_cannot_cancel_next_run(win, qtbot):
    controller = win._heatmap_multi
    first = _submit(win)
    controller._after_dispatch(TF, first.run_id)
    assert controller.status_dialog(TF) is None
    progress = win._compute_progress
    assert not progress.cancel_button.isHidden()
    assert "时频图 1/3" in progress.label.toolTip()
    controller._status.details.click()
    dialog = controller.status_dialog(TF)
    assert dialog.isVisible()
    dialog.close()
    assert not controller.run(TF).is_complete
    controller._status.details.click()
    assert controller.status_dialog(TF) is dialog and dialog.isVisible()
    progress.cancel_button.click()
    _wait_run(qtbot, win, TF)
    assert not controller._status.details.isHidden()
    second = controller.compute_targets(TF, first.created)
    dialog.cancel_requested.emit()
    assert second.accepted
    run = _wait_run(qtbot, win, TF)
    assert run.counts()["cancelled"] == 0


def test_synchronous_skips_no_batch_or_modal(win, monkeypatch):
    from mf4_analyzer.ui.analysis_jobs import AnalysisJobSkipped

    def skip(*args):
        raise AnalysisJobSkipped("覆盖不足")

    monkeypatch.setattr(win, "_prepare_fft_time_target", skip)
    first = _submit(win)
    controller = win._heatmap_multi
    controller._after_dispatch(TF, first.run_id)
    assert controller.run(TF).is_complete
    assert not controller._batches
    assert controller.status_dialog(TF) is None
    assert not controller._status.details.isHidden()
    assert "跳过" in controller._status.details.text()


def test_import_owns_visible_cancel_but_panel_can_still_cancel_run(win, qtbot):
    from types import SimpleNamespace

    controller = win._heatmap_multi
    _submit(win)
    progress = win._compute_progress
    calls = []
    token = object()
    win._import_progress_token = token
    win._begin_compute_progress("正在导入", token=token, process_events=False)
    win._arm_status_import_cancel(
        SimpleNamespace(cancel_progress=calls.append), SimpleNamespace(request_id=17),
    )
    progress.show_cancel_action("取消导入", enabled=True)
    progress.cancel_button.click()
    assert calls == [17] and not controller.run(TF).is_complete
    assert controller._status.details.isHidden()
    button = win.inspector.fft_time_ctx.btn_run_details
    assert not button.isHidden()
    button.click()
    controller.status_dialog(TF).btn_cancel_run.click()
    _wait_run(qtbot, win, TF)
    assert controller.run(TF).counts()["cancelled"] == 3
    assert calls == [17] and win._active_compute_progress_token is token
    assert progress.cancel_button.text() == "取消导入"
    win._release_import_progress(token)
    qtbot.waitUntil(lambda: not controller._status.details.isHidden())


def test_simultaneous_sections_have_independent_cancel_actions(win, qtbot):
    from tests._helpers import multichannel_fixtures as fx
    from tests.ui.test_heatmap_multichannel_views import _register_order

    controller = win._heatmap_multi
    _submit(win)
    case = fx.variable_speed_order_case()
    _, _, owners = _register_order(win, case)
    keys = [(owners[name], name) for name in case.signals]
    result = controller.submit_new("order", controller.plan_new("order", keys, None))
    assert result.accepted
    progress = win._compute_progress
    assert "阶次图" in progress.label.toolTip()
    win.toolbar._set_mode(TF)
    assert "时频图" in progress.label.toolTip()
    progress.cancel_button.click()
    assert controller.run(TF).counts()["cancelled"] == 3
    win.toolbar._set_mode("order")
    assert "阶次图" in progress.label.toolTip()
    order = _wait_run(qtbot, win, "order")
    assert order.counts()["computed"] == 2
    assert "阶次" in controller._status.details.text()


def test_aborted_close_keeps_run_and_last_source_releases_it(win, qtbot, monkeypatch):
    from mf4_analyzer.ui.main_window.project_dirty import DirtyGuardResult

    controller = win._heatmap_multi
    first = _submit(win)
    dialog = controller.show_run_status(TF)
    monkeypatch.setattr(win, "confirm_leave_unsaved_project",
                        lambda **kw: DirtyGuardResult.CANCELLED)
    assert not win.close_project()
    assert controller.run(TF).run_id == first.run_id and dialog.isVisible()
    for fid in list(win.files):
        win._close(fid, force=True)
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy(TF))
    assert controller.run(TF) is None and controller.status_dialog(TF) is None
    assert controller._status.details.isHidden()
    assert win._active_compute_progress_token is None


@pytest.mark.parametrize("outputs", [1, 3])
def test_close_project_revokes_frf_jobs_and_progress(win, qtbot, monkeypatch, outputs):
    from mf4_analyzer.ui.main_window.project_dirty import DirtyGuardResult
    from tests._helpers import multichannel_fixtures as fx
    from tests.ui.test_frf_multichannel import GROUP, _select_group

    case = fx.frf_broadband_case()
    fd = fx.register_series_file(win, "hammer", [case.input, *case.outputs.values()])
    win.navigator.add_file("hammer", fd)
    win.toolbar._set_mode("frf")
    state = win.analysis_managers["frf"].get(0)
    state.attached_file_ids = ["hammer"]
    win._refresh_analysis_candidates("frf")
    _select_group(win, state, GROUP[:outputs])
    assert win.do_frf()
    jobs = win._analysis_jobs
    token = jobs.progress_token("frf")
    assert token is not None and jobs.outstanding("frf") == outputs
    monkeypatch.setattr(win, "confirm_leave_unsaved_project",
                        lambda **kw: DirtyGuardResult.CANCELLED)
    assert not win.close_project()
    assert jobs.progress_token("frf") is token and jobs.outstanding("frf") == outputs
    assert win.close_project(already_confirmed=True)
    remaining = jobs.outstanding("frf"), jobs.progress_token("frf"), win._active_compute_progress_token
    qtbot.waitUntil(lambda: not jobs.is_busy("frf"))
    assert remaining == (0, None, None)
    assert not win.analysis_caches["frf"]._store
    assert win.statusBar.currentMessage() == "已关闭项目"
    assert win._compute_progress.cancel_button.isHidden()
    assert win._frf_coordinator.pending_group() is None


@pytest.mark.parametrize("target", ["pane", "view", "view_with_new_message"])
@pytest.mark.parametrize("section", [TF, "order"])
def test_closing_last_computing_target_retires_message(win, qtbot, target, section):
    from tests._helpers import multichannel_fixtures as fx
    from tests.ui.test_heatmap_multichannel_views import _register_order

    if section == TF:
        manager, state = _register_tf_sources(win)
        key = TARGETS[0]
        button = win.inspector.fft_time_ctx.btn_compute
    else:
        case = fx.variable_speed_order_case()
        manager, state, owner = _register_order(win, case)
        name = next(iter(case.signals))
        key = owner[name], name
        button = win.inspector.order_ctx.btn_ot
    for fid, fd in win.files.items():
        win.navigator.add_file(fid, fd)
    win._on_analysis_view_switched(section, 0)
    if target == "pane":
        win._on_analysis_split(section, True)
        if section == "order":
            state.panes[1].rpm_source = state.panes[0].rpm_source
        win._analysis_page(section).set_focused_index(1)
    else:
        manager.new_view(activate=False)
    win.channel_list._channel_item_for(*key).setCheckState(0, Qt.Checked)
    button.click()
    jobs = win._analysis_jobs
    assert jobs.outstanding(section) == 1
    message = win.statusBar.currentMessage()
    assert "计算" in message
    if target == "pane":
        win._on_analysis_split(section, False)
    else:
        win._on_analysis_delete(section, 0)
    remaining = jobs.outstanding(section)
    if target == "view_with_new_message":
        win.statusBar.showMessage("已切换 View")
    qtbot.waitUntil(lambda: not jobs.is_busy(section))
    if target == "view_with_new_message":
        assert win.statusBar.currentMessage() == "已切换 View"
    assert remaining == 0
    assert jobs.progress_token(section) is None
    assert win.statusBar.currentMessage() != message
