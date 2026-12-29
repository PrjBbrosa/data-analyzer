"""Exercise the live Time View, its real controls, and delayed rendering."""
from copy import deepcopy
import json
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from PyQt5.QtCore import QPointF, Qt

from mf4_analyzer.ui.main_window import MainWindow
from mf4_analyzer.ui.time_xaxis import CustomXAxisSpec
from mf4_analyzer.ui_kit import load_stylesheet


def recording(delay, n=501, dt=.01):
    time = np.arange(n) * dt
    return pd.DataFrame(dict(Time=time, torque=np.exp(-((time - 2 - delay) / .25)**2)))


@pytest.fixture
def host(qtbot, qapp, tmp_path, monkeypatch):
    w = MainWindow()
    qtbot.addWidget(w)
    w.resize(1420, 900)
    w.show()
    monkeypatch.setattr(w, "_prompt_unsaved_project", lambda: "discard")
    for i, delay in enumerate((0., 1.16, .42)):
        path = tmp_path / f"sample_{i}.csv"
        frame = recording(delay)
        frame.to_csv(path, index=False)
        w._register_file_data(str(path), frame, list(frame), {})
    w._on_source_load_finished(list(w.files))
    view = w.view_manager.get(0)
    view.checked = [(f, "torque") for f in w.files]
    view.remarks = [dict(source=[view.checked[1][0], "torque"], x=3.16, y=1.,
                         label_dx=12., label_dy=12.)]
    w._apply_active_view(0)
    qapp.processEvents()
    w._capture_focused_view()
    messages = []
    monkeypatch.setattr(w, "toast", lambda text, *a, **kw: messages.append((text, kw)))
    return w, view, w._time_align, tuple(w.files), messages


def click_sample(qtbot, canvas, index, t):
    _, _, (axis, _) = list(canvas._channel_lines.composite_items())[index]
    scene = axis.view_box.mapViewToScene(QPointF(t, 1))
    qtbot.mouseClick(canvas._glw.viewport(), Qt.LeftButton, pos=canvas._glw.mapFromScene(scene))


@pytest.mark.parametrize("reverse", [False, True])
def test_click_both_orders_nudge_finish_and_undo(host, qtbot, qapp, reverse):
    w, view, c, (a, b, _), messages = host
    canvas = w.canvas_time
    original = deepcopy(view.remarks)
    before = canvas.get_visible_xlim()
    panel = w.inspector.align_panel
    panel.start_button.click()
    qapp.processEvents()
    points = [(0, 2.), (1, 3.16)]
    for i, x in reversed(points) if reverse else points:
        click_sample(qtbot, canvas, i, x)
    qapp.processEvents()
    assert view.time_alignment["reference"] == a
    assert view.time_alignment["shifts"][b] == pytest.approx(-1.16, abs=.02)
    initial = view.time_alignment["shifts"][b]
    assert view.remarks[0]["x"] == pytest.approx(3.16 + initial)
    assert canvas.get_visible_xlim() == pytest.approx(before)
    assert "以 sample_0 为准" in canvas.axes_list[-1].get_xlabel()
    qtbot.keyClick(canvas, Qt.Key_Right, modifier=Qt.ShiftModifier)
    qtbot.keyClick(canvas, Qt.Key_Left)
    qapp.processEvents()
    assert view.time_alignment["shifts"][b] == pytest.approx(initial + .09)
    panel.finish_button.click()
    assert not c.active and not canvas.align_pick.active
    label, undo = messages[-1][1]["actions"][0]
    assert label == "撤销"
    undo()
    qapp.processEvents()
    assert not view.time_alignment and view.remarks == original


def test_cancel_exact_and_coalesced_replot(host, monkeypatch, qapp, qtbot):
    w, view, c, (a, b, d), messages = host
    before = view.to_dict()
    others = {k: deepcopy(m.views) for k, m in w.analysis_managers.items()}
    draws = []
    def rebuilt(*args):
        draws.append(1)
    w.canvas_time.chart_rebuilt.connect(rebuilt)
    assert c.start()
    for index in range(6):
        c.set_shift(b, -.12345678901 * (index + 1))
    c.set_shift(d, .002)
    qapp.processEvents()
    assert len(draws) == 1
    assert view.time_alignment["shifts"][b] == -.12345678901 * 6
    assert view.time_alignment["shifts"][d] == .002
    c.set_shift(b, 1e30)
    assert "平移量超出时间轴精度" in messages[-1][0]
    assert not c.set_shift(b, float("inf"))
    assert view.time_alignment["shifts"][b] == -.12345678901 * 6
    qtbot.keyClick(w.canvas_time, Qt.Key_Escape)
    qapp.processEvents()
    assert not c.active
    assert view.to_dict() == before
    assert all(m.views == others[k] for k, m in w.analysis_managers.items())


def test_save_keeps_session_page_change_ends_it_and_stale_undo_refuses(host, qapp, tmp_path):
    w, view, c, (a, b, _), messages = host
    assert c.start()
    c.set_shift(b, -.02)
    assert w.save_project(tmp_path / "x.tlproj")
    payload = json.loads((tmp_path / "x.tlproj").read_text())
    assert payload["views"][0]["time_alignment"] == view.time_alignment
    assert payload["views"][0]["remarks"][0]["x"] == pytest.approx(3.14)
    assert c.active
    w.toolbar._set_mode("fft")
    qapp.processEvents()
    assert not c.active and view.time_alignment["shifts"][b] == -.02
    undo = next(opts["actions"][0][1] for _, opts in messages if "actions" in opts)
    w.toolbar._set_mode("time")
    qapp.processEvents()
    assert c.start()
    c.set_shift(b, -.05)
    c.finish()
    undo()
    assert view.time_alignment["shifts"][b] == -.05
    assert "无法撤销" in messages[-1][0]


def test_repick_restricts_source_and_keyboard_edit_is_local(host, qtbot, qapp):
    w, view, c, (_, b, _), _ = host
    assert c.start()
    click_sample(qtbot, w.canvas_time, 1, 3.16)
    click_sample(qtbot, w.canvas_time, 2, 2.42)
    assert not view.time_alignment
    qtbot.keyClick(w.canvas_time, Qt.Key_Escape)
    assert c.active
    editor = w.inspector.align_panel.editors[b]
    editor.setFocus()
    qtbot.keyClick(editor, Qt.Key_Right)
    assert not view.time_alignment
    w.chart_stack.set_plot_mode("overlay")
    w._on_plot_mode_changed("overlay")
    qapp.processEvents()
    assert c.active
    c.set_shift(b, -.1)
    w.navigator.set_checked_channels(view.checked[:2])
    w.navigator.channels_changed.emit()
    qapp.processEvents()
    assert c.active
    c.finish()
    assert c.reset_file(b)
    assert not view.time_alignment


@pytest.mark.parametrize("operation", ["view", "focus", "detach", "close", "channel"])
def test_leave_preserves_result_for_original_owner(host, operation, monkeypatch, qapp):
    w, view, c, (a, b, d), _ = host
    if operation == "focus":
        w._on_view_new()
        w._switch_view(0)
        w.view_tabbar.split_requested.emit(1)
        qapp.processEvents()
    assert c.start()
    c.set_shift(b, -.05)
    if operation == "view":
        w._on_view_new()
    elif operation == "focus":
        w.chart_stack.set_focused_card(w.chart_stack._secondary_card)
    elif operation == "detach":
        monkeypatch.setattr(w, "_confirm_detach_files", lambda *_: True)
        w._detach_files_from_focused_view([d])
    elif operation == "close":
        monkeypatch.setattr(w, "_confirm_global_file_close", lambda *a, **kw: True)
        w._close_files([d])
    else:
        w.apply_time_xaxis_spec(CustomXAxisSpec(mode="channel", resolver="per_source_name",
                                               channel="torque", label="T"))
        assert not c.reset_file(b)
    qapp.processEvents()
    assert not c.active and view.time_alignment["shifts"][b] == -.05
    assert all(not other.time_alignment for other in w.view_manager.views if other is not view)


def test_reason_priority(host):
    w, v, c, (a, b, d), _ = host
    v.attached_file_ids = [a]
    assert c.reason() == "当前 View 里只有一份文件"
    v.attached_file_ids = [a, b, d]
    w._custom_xaxis_spec = CustomXAxisSpec(mode="channel", channel="torque")
    assert c.reason() == "横坐标不是时间，不用对齐"
    w._custom_xaxis_spec = CustomXAxisSpec()
    v.curve_bindings = [SimpleNamespace(binding_id="x")]
    assert c.reason() == "曲线自带横坐标，不能对齐"
    v.curve_bindings = []
    v.checked = [(b, "torque")]
    w._apply_active_view(0)
    assert c.reason() == "至少要有两份文件的曲线在图上"
    v.checked.append((d, "torque"))
    v.time_alignment = {"reference": a, "shifts": {b: -.05}}
    w._apply_active_view(0)
    assert c.reason() == "先勾选基准 sample_0 的一条曲线"


def test_batch_uses_original_range_and_discloses_alignment(host, qapp):
    w, view, c, (_, b, _), _ = host
    assert c.start()
    c.set_shift(b, -.25)
    c.finish()
    w.inspector.top.set_range_from_span(.5, 2.5)
    preset = w._build_current_batch_preset()
    assert preset.params["time_range"] == (.5, 2.5)
    assert "time_alignment" not in preset.params
    w.open_batch()
    qapp.processEvents()
    sheet = w._batch_sheet
    assert sheet._handoff_notice.isVisibleTo(sheet)
    assert "按文件原始时间取范围" in sheet._handoff_notice.text()
    sheet.close()


def test_nudging_keeps_selected_seconds_even_when_zoomed(host, qapp):
    w, view, c, (_, b, _), _ = host
    view.axis_opts["range_filter"] = {"enabled": True, "start": .5, "end": 4.}
    view.xlim = (1., 3.5)
    w._apply_active_view(0)
    qapp.processEvents()
    before = w.inspector.top.range_values()
    assert c.start()
    c.set_shift(b, -.21)
    qapp.processEvents()
    assert w.inspector.top.range_values() == before
    assert w.canvas_time.get_visible_xlim() == pytest.approx((1., 3.5))
    c.cancel()


def test_declining_overlay_replot_cannot_save_a_shift_that_was_not_drawn(host, monkeypatch, qapp):
    from mf4_analyzer.ui.plot_risk import PlotRiskLevel
    w, state, c, (_, b, _), _ = host
    w.chart_stack.set_plot_mode("overlay")
    w._on_plot_mode_changed("overlay")
    before = deepcopy(state.remarks)
    assert c.start()
    monkeypatch.setattr(w, "_estimate_current_time_overlay_risk",
                        lambda *a, **kw: SimpleNamespace(level=PlotRiskLevel.DANGER))
    monkeypatch.setattr(w, "_confirm_overlay_risk", lambda *_: False)
    c.set_shift(b, .1)
    qapp.processEvents()
    assert not state.time_alignment
    assert state.remarks == before
    c.cancel()


def test_undo_clear_after_detach_does_not_restore_retired_source(host, qapp, monkeypatch):
    w, state, c, (_, b, _), messages = host
    assert c.start()
    c.set_shift(b, -.1)
    c.finish()
    c.reset_file(b)
    undo = messages[-1][1]["actions"][0][1]
    monkeypatch.setattr(w, "_confirm_detach_files", lambda *_: True)
    w._detach_files_from_focused_view([b])
    qapp.processEvents()
    assert not undo()
    assert not state.time_alignment


def _live_undo(host, monkeypatch):
    """Finish one alignment with the real toast instead of the recorded one."""
    w, _, c, (_, b, _), _ = host
    monkeypatch.setattr(w, "toast", MainWindow.toast.__get__(w))
    assert c.start()
    c.set_shift(b, -.1)
    c.finish()
    assert w._toast.isVisible() and w._toast.action_labels() == ["撤销"]
    return w._toast


@pytest.mark.parametrize("operation", ["realign", "view", "page", "channel", "plot"])
def test_undo_offer_leaves_with_the_next_operation(host, qtbot, qapp, monkeypatch, operation):
    w, view, c, _, _ = host
    toast = _live_undo(host, monkeypatch)
    qtbot.wait(50)  # Queued refreshes of finishing itself must not take it down.
    assert toast.action_labels() == ["撤销"]
    if operation == "realign":
        w.inspector.align_panel.start_button.click()
    elif operation == "view":
        w._on_view_new()
    elif operation == "page":
        w.toolbar._set_mode("fft")
    elif operation == "channel":
        w.navigator.set_checked_channels(view.checked[:2])
        w.navigator.channels_changed.emit()
    else:
        w.inspector.time_ctx.btn_plot.click()
    assert not toast.action_labels()
    qtbot.waitUntil(lambda: not toast.isVisible(), timeout=2000)


def test_a_newer_message_survives_the_end_of_the_undo_offer(host, qtbot, monkeypatch):
    w, _, c, _, _ = host
    toast = _live_undo(host, monkeypatch)
    w.toast("别的事", "warning")
    assert c.start()
    qtbot.wait(300)
    assert toast.isVisible() and toast._msg.text() == "别的事"


def test_toast_stays_inside_the_bottom_bar(host, qapp, monkeypatch):
    w = host[0]
    # The offscreen screen is shorter than the window. Keep its bottom visible:
    # a toast stays on screen even where the bar is not.
    load_stylesheet(qapp)
    area = w.screen().availableGeometry()
    w.move(area.right() - w.width() - 40, area.bottom() - w.height() - 40)
    toast = _live_undo(host, monkeypatch)
    qapp.processEvents()
    bar = w.statusBar
    top = bar.mapTo(w, bar.rect().topLeft()).y()
    assert top <= toast.y() and toast.geometry().bottom() < top + bar.height()
    # A message without buttons keeps its size and its place above the tabs.
    w.toast("没有按钮的提示", "warning")
    qapp.processEvents()
    assert toast.geometry().bottom() < top and toast.height() > 30


def test_steps_name_the_file_and_finish_needs_a_change(host, qtbot, qapp):
    w, view, c, (a, b, d), _ = host
    panel, pick = w.inspector.align_panel, w.canvas_time.align_pick
    panel.start_button.click()
    qapp.processEvents()
    one, two = panel.steps
    assert (one.badge.state, two.badge.state) == ("now", "idle")
    assert not panel.finish_button.isEnabled()
    click_sample(qtbot, w.canvas_time, 1, 3.16)
    assert (one.badge.state, two.badge.state) == ("ok", "now")
    assert two.text.full_text() == "再点 sample_0 里的同一处" == pick._prompt
    click_sample(qtbot, w.canvas_time, 0, 2.)
    qapp.processEvents()
    assert (one.badge.state, two.badge.state) == ("ok", "ok")
    assert one.time.text() == "3.160 s" and two.time.text() == "2.000 s"
    assert panel.finish_button.isEnabled()
    # The mark sits on the fixed file's instant; no prompt covers the curves.
    assert pick._mark == pytest.approx(2.) and not pick._prompt
    c.set_shift(b, 0.)
    assert not panel.finish_button.isEnabled()
    c.cancel()
    assert pick._mark is None
    # Three files: a point on the fixed one leaves two candidates.
    assert c.start()
    click_sample(qtbot, w.canvas_time, 0, 2.)
    assert two.text.full_text() == "再点要移动的那份里的同一处"
    c.cancel()


def test_panel_dots_use_the_drawn_curve_colors(host, qapp):
    w, view, c, (a, b, d), _ = host
    assert c.start()
    dots = w.inspector.align_panel.dots
    canvas = w.canvas_time
    drawn = [canvas.channel_data[key][2] for key, _, _ in canvas._channel_lines.composite_items()]
    assert len(set(drawn)) == 3
    assert [dots[f].color for f in (a, b, d)] == drawn
    c.cancel()


def test_file_card_label_says_why_it_cannot_start(host, qtbot, qapp):
    w, view, c, (a, b, d), messages = host
    assert c.start()
    c.set_shift(b, -.05)
    c.finish()
    view.checked = [(b, "torque")]
    w._apply_active_view(0)
    qapp.processEvents()
    qtbot.mouseClick(w.navigator.file_row_for(b)._btn_alignment, Qt.LeftButton)
    assert not c.active
    assert messages[-1][0] == "至少要有两份文件的曲线在图上"
