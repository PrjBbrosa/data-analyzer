"""Order requests retain signal intent across tree, Inspector and save captures."""
from PyQt5.QtCore import Qt

from tests._helpers import multichannel_fixtures as fx
from tests.ui.test_heatmap_multichannel_views import _register_order, _wait_run, win


def _queue_order_signals(win):
    case = fx.variable_speed_order_case()
    manager, _, owner = _register_order(win, case)
    for fid, fd in win.files.items():
        win.navigator.add_file(fid, fd)
    win._on_analysis_view_switched("order", 0)
    for name in case.signals:
        win.channel_list._channel_item_for(owner[name], name).setCheckState(0, Qt.Checked)
    ctx = win.inspector.order_ctx
    ctx.btn_ot.click()
    return manager, ctx


def test_display_only_edit_does_not_skip_waiting_order_target(win, qtbot):
    manager, ctx = _queue_order_signals(win)
    waiting = manager.views[-1]
    win._on_analysis_switch("order", len(manager.views) - 1)
    before = ctx.chk_z_auto.isChecked()
    ctx.chk_z_auto.click()
    run = _wait_run(qtbot, win, "order")
    assert run.counts()["computed"] == 2, run.reason(waiting.view_id)
    assert waiting.params["z_auto"] is not before
    assert ctx.chk_z_auto.isChecked() is not before
    assert not waiting.panes[0].result_binding.stale


def test_compute_edit_still_rejects_waiting_order_target(win, qtbot):
    manager, ctx = _queue_order_signals(win)
    waiting = manager.views[-1]
    win._on_analysis_switch("order", len(manager.views) - 1)
    ctx.spin_mo.setValue(ctx.spin_mo.value() + 1)
    run = _wait_run(qtbot, win, "order")
    assert run.counts()["computed"] == 1
    assert run.outcome(waiting.view_id) in {"skipped", "stale"}
    assert waiting.panes[0].result_binding is None


def test_switch_and_save_capture_keep_signal_fs_while_order_jobs_wait(win, qtbot):
    manager, ctx = _queue_order_signals(win)
    first, second = manager.views[-2:]
    shown = [ctx.fs()]
    win._on_analysis_switch("order", len(manager.views) - 1)
    shown.append(ctx.fs())
    win._capture_active_analysis_view("order")
    win._on_analysis_switch("order", len(manager.views) - 2)
    run = _wait_run(qtbot, win, "order")
    win._capture_active_analysis_view("order")
    assert shown == [4096.0, 2048.0]
    assert ctx.fs() == first.params["fs"] == 4096.0
    assert second.params["fs"] == 2048.0
    assert run.counts()["computed"] == 2


def test_fractional_signal_fs_survives_inspector_restore_and_capture(win):
    ctx = win.inspector.order_ctx
    ctx.set_fs(100.0)
    ctx.apply_params({"fs": 499.976})
    assert ctx.get_params()["fs"] == 499.976
    ctx.spin_fs.setValue(250.0)
    assert ctx.get_params()["fs"] == 250.0
