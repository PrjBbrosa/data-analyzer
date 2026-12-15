"""Time subplot scrolling changes presentation, never the underlying measurement."""

from __future__ import annotations

import numpy as np
import pytest

from mf4_analyzer.ui.chart_stack import ChartStack


def _stack(qapp, qtbot, *, split=False):
    stack = ChartStack()
    qtbot.addWidget(stack)
    stack.resize(1300 if split else 900, 530)
    stack.show()
    stack.set_mode("time")
    stack.set_source_label_resolver({"fa": "runA", "fb": "runB"}.get)
    if split:
        stack.enter_split()
    qapp.processEvents()
    return stack


def _rows(count=3):
    x = np.linspace(0., 1., 11)
    return [
        ("Speed" if i < 2 else f"Signal{i}", True, x, x + 10 * (i + 1),
         "#2672dd", "rpm", "fb" if i == 1 else "fa")
        for i in range(count)
    ]


def _keys(canvas):
    return tuple(key for key, _, _ in canvas._channel_lines.composite_items())


def _shown(pill):
    return tuple(block.identity for block in pill._display_projection.blocks)


def _no_compute(*args, **kwargs):
    pytest.fail("scrolling must reuse the current measurement")


def test_scope_filters_cached_rows_by_composite_key_in_screen_order(qapp, qtbot, monkeypatch):
    stack = _stack(qapp, qtbot)
    canvas = stack.canvas_time
    canvas.plot_channels(_rows(), mode="subplot")
    stack.set_cursor_mode_for_canvas(canvas, "single")
    a, b, c = _keys(canvas)
    scope = (b,)
    monkeypatch.setattr(canvas, "subplot_cursor_keys", lambda: scope, raising=False)
    canvas._emit_single_cursor_html(.5)
    pill = stack._pill
    assert _shown(pill) == (b,)
    assert "本屏 1/3" in pill.primary_text()
    assert "runB" in pill._detail.document.toPlainText()
    assert "20.5" in pill._detail.document.toPlainText()
    assert "固定当前 View 的测量" in pill._pin_btn.toolTip()
    snapshot = stack._cursor_rows_by_canvas[canvas]
    assert len(snapshot[2]) == 3

    monkeypatch.setattr(type(canvas._cursor), "_collect_single_cursor", _no_compute)
    monkeypatch.setattr(canvas, "plot_channels", _no_compute)
    scope = (c, a)
    stack._on_subplot_scope_changed(canvas)
    assert _shown(pill) == (c, a)
    assert "本屏 2/3" in pill.primary_text()
    assert "t=0.5000s" in pill.primary_text()
    assert "runB" not in pill._detail.document.toPlainText()
    assert stack._cursor_rows_by_canvas[canvas][2] is snapshot[2]

    scope = ()
    stack._on_subplot_scope_changed(canvas)
    assert _shown(pill) == ()
    assert "本屏无可读曲线" in pill.primary_text()
    assert "t=0.5000s" in pill.primary_text()
    assert not pill._detail.isVisible()

    scope = None
    stack._on_subplot_scope_changed(canvas)
    assert _shown(pill) == (a, b, c)
    assert "本屏" not in pill.primary_text()


def test_dual_scope_keeps_partial_and_complete_placement(qapp, qtbot, monkeypatch):
    stack = _stack(qapp, qtbot)
    canvas = stack.canvas_time
    canvas.plot_channels(_rows(), mode="subplot")
    stack.set_cursor_mode_for_canvas(canvas, "dual")
    a, b, c = _keys(canvas)
    scope = (a,)
    monkeypatch.setattr(canvas, "subplot_cursor_keys", lambda: scope, raising=False)
    canvas._cursor.ax = .2
    canvas._emit_dual_cursor_html()
    scope = (b,)
    stack._on_subplot_scope_changed(canvas)
    pill = stack._pill
    assert "A=0.2000s" in pill.primary_text()
    assert "B=" not in pill.primary_text()
    assert "本屏" not in pill.primary_text()
    assert not pill._pin_btn.isVisible()

    canvas._cursor.bx = .8
    canvas._emit_dual_cursor_html()
    assert _shown(pill) == (b,)
    snapshot = stack._cursor_rows_by_canvas[canvas]
    placement = canvas.snapshot_cursor_placement()
    extrema = tuple(canvas._cursor._dual_cursor_extreme_points)
    monkeypatch.setattr(type(canvas._cursor), "_collect_dual_cursor_rows", _no_compute)
    scope = (a, c)
    stack._on_subplot_scope_changed(canvas)
    assert _shown(pill) == (a, c)
    assert "ΔT=0.6000s" in pill.primary_text()
    assert "本屏 2/3" in pill.primary_text()
    assert snapshot[2] is stack._cursor_rows_by_canvas[canvas][2]
    assert placement == canvas.snapshot_cursor_placement()
    assert extrema == tuple(canvas._cursor._dual_cursor_extreme_points)
    assert "30.8" in pill._detail.document.toPlainText()


def test_scope_does_not_revive_off_or_consumed_pill(qapp, qtbot, monkeypatch):
    stack = _stack(qapp, qtbot)
    canvas = stack.canvas_time
    canvas.plot_channels(_rows(), mode="subplot")
    a, b, c = _keys(canvas)
    scope = (a,)
    monkeypatch.setattr(canvas, "subplot_cursor_keys", lambda: scope, raising=False)
    stack.set_cursor_mode_for_canvas(canvas, "single")
    canvas._emit_single_cursor_html(.5)
    stack.set_cursor_mode_for_canvas(canvas, "off")
    scope = (b,)
    stack._on_subplot_scope_changed(canvas)
    assert not stack._pill.isVisible()

    stack.set_cursor_mode_for_canvas(canvas, "single")
    canvas._emit_single_cursor_html(.5)
    controller = stack._pinned_cursors
    controller._pin_single(controller._owner(canvas), canvas, "time", None, x=.5)
    before = stack.pinned_cursors_for_canvas(canvas)
    assert len(before.records) == 1
    assert len(before.records[0].bindings) == 3
    scope = (c,)
    stack._on_subplot_scope_changed(canvas)
    qapp.processEvents()
    assert not stack._pill.isVisible()
    assert controller.is_live_suppressed(canvas)
    assert before == stack.pinned_cursors_for_canvas(canvas)


def test_scope_rejects_expired_readout_and_does_not_mix_panes(qapp, qtbot, monkeypatch):
    stack = _stack(qapp, qtbot, split=True)
    left, right = stack.canvas_time, stack.secondary_canvas()
    for pane in left, right:
        pane.plot_channels(_rows(), mode="subplot")
        stack.set_cursor_mode_for_canvas(pane, "single")
    a, b, c = _keys(left)
    right_scope = (b,)
    monkeypatch.setattr(left, "subplot_cursor_keys", lambda: (a,))
    monkeypatch.setattr(right, "subplot_cursor_keys", lambda: right_scope)
    left._emit_single_cursor_html(.2)
    right._emit_single_cursor_html(.8)
    right_scope = (c,)
    right.subplot_scope_changed.emit()
    assert _shown(stack._pill_secondary) == (c,)
    assert _shown(stack._pill) == (a,)
    assert "0.2000s" in stack._pill.primary_text()
    assert "0.8000s" in stack._pill_secondary.primary_text()
    stack._pill.set_display_mode("mini")
    assert stack._pill._display_projection.mini
    assert not stack._pill_secondary._display_projection.mini
    left.invalidate_custom_x_path_cache()
    left.subplot_scope_changed.emit()
    assert not stack._pill.isVisible()
    assert _shown(stack._pill_secondary) == (c,)


def test_scoped_custom_x_preserves_both_branches_and_units(qapp, qtbot, monkeypatch):
    from mf4_analyzer.ui.time_xaxis import CursorXAxisContext

    stack = _stack(qapp, qtbot)
    canvas = stack.canvas_time
    x = np.r_[np.linspace(0., 10., 101), np.linspace(9.9, 0., 100)]
    y = np.arange(x.size, dtype=float)
    canvas.plot_channels(
        [(f"Force{i}", True, x, y + i, "#2473da", "N", "fa") for i in range(2)],
        mode="subplot",
        x_axis_context=CursorXAxisContext("channel", ("fa", "Travel"), "Travel", "mm"),
    )
    a, b = _keys(canvas)
    scope = (a,)
    monkeypatch.setattr(canvas, "subplot_cursor_keys", lambda: scope)
    stack.set_cursor_mode_for_canvas(canvas, "dual")
    canvas._cursor.ax, canvas._cursor.bx = 3., 7.
    canvas._emit_dual_cursor_html()
    scope = (b,)
    canvas.subplot_scope_changed.emit()
    pill = stack._pill
    assert _shown(pill) == (b,)
    assert "ΔX" in pill.primary_text() and "mm" in pill.primary_text()
    branch_rows = pill._display_projection.blocks[0].table_rows
    assert [row.branch_label for row in branch_rows] == ["X↑", "X↓"]


def _scrolling_stack(qapp, qtbot, rows, mode="single"):
    stack = _stack(qapp, qtbot)
    canvas = stack.canvas_time
    canvas._subplot_viewport.enabled = True
    canvas.plot_channels(rows, mode="subplot")
    stack.set_cursor_mode_for_canvas(canvas, mode)
    qapp.processEvents()
    assert canvas._subplot_viewport.bar.maximum() > 0
    return stack, canvas


def test_scroll_coalesces_keyboard_readout_without_resampling(qapp, qtbot, monkeypatch):
    stack, canvas = _scrolling_stack(qapp, qtbot, _rows(16))
    pill = stack._pill
    viewport = canvas._subplot_viewport
    bar = viewport.bar
    writes = []
    commit = pill.set_display_projection

    def count_write(projection):
        writes.append(tuple(block.identity for block in projection.blocks))
        commit(projection)

    monkeypatch.setattr(pill, "set_display_projection", count_write)
    assert canvas.step_single_cursor(1)
    canvas.finish_keyboard_cursor_step()
    held = canvas.keyboard_cursor_x()
    reference = canvas._cursor._keyboard.reference_key
    before = stack._cursor_rows_by_canvas[canvas]
    initial = canvas.subplot_cursor_keys()
    assert writes == [initial]
    monkeypatch.setattr(type(canvas._cursor), "_collect_single_cursor", _no_compute)
    monkeypatch.setattr(canvas, "plot_channels", _no_compute)
    qtbot.waitUntil(lambda: not viewport._frame.isActive())
    assert writes == [initial]
    pill.mark_user_placed()
    pill.move(260, 85)
    anchor = pill.geometry().topRight()

    for frac in (.1, .44, .48, .51, .49):
        bar.setValue(round(viewport.row_height * frac))
    assert canvas.subplot_cursor_keys() == initial
    for pos in range(bar.value(), bar.maximum(), 29):
        bar.setValue(pos)
    bar.setValue(bar.maximum())
    qtbot.waitUntil(lambda: not viewport._idle.isActive() and not viewport._frame.isActive())
    final = canvas.subplot_cursor_keys()
    assert writes == [initial, final]
    assert _keys(canvas)[-1] == final[-1]
    assert canvas.keyboard_cursor_x() == held
    assert canvas._cursor._keyboard.reference_key == reference
    assert stack._cursor_rows_by_canvas[canvas][2] is before[2]
    assert "步长" in pill.primary_text()
    assert pill.geometry().topRight() == anchor
    assert pill.safe_rect().contains(pill.geometry())
    assert pill.safe_rect().right() < bar.mapTo(stack.stack, bar.rect().topLeft()).x()
    assert not pill.grab().isNull()
    assert pill._detail.document.size().height() <= pill._detail.height() + 1
    assert "Signal15" in pill._detail.document.toPlainText()


def test_scope_tracks_hidden_curves_and_shared_axis_in_real_scroll(qapp, qtbot):
    rows = _rows(16)
    rows[0] += ({"axis_group": 4},)
    rows[4] += ({"axis_group": 4},)
    rows[5] = (*rows[5][:1], False, *rows[5][2:])
    rows[6] += ({"companion_of": "Signal5"},)
    stack, canvas = _scrolling_stack(qapp, qtbot, rows, "dual")
    canvas._cursor.ax, canvas._cursor.bx = .1, .9
    canvas._emit_dual_cursor_html()
    pill = stack._pill
    qtbot.waitUntil(lambda: _shown(pill) == canvas.subplot_cursor_keys())
    channels = stack._cursor_rows_by_canvas[canvas][2]
    assert len(channels) == 15
    key_by_name = {c.channel_label: c.identity for c in channels}
    assert "Signal5" not in key_by_name
    assert _shown(pill)[:2] == (channels[0].identity, key_by_name["Signal4"])
    assert "本屏 " in pill.primary_text() and "/15" in pill.primary_text()
    canvas._subplot_viewport.bar.setValue(canvas._subplot_viewport.bar.maximum())
    qtbot.waitUntil(lambda: _shown(pill) == canvas.subplot_cursor_keys())
    assert _shown(pill)[-1] == key_by_name["Signal15"]


def test_half_rows_settle_inclusively_after_direction_reversal(qapp, qtbot):
    stack, canvas = _scrolling_stack(qapp, qtbot, _rows(12))
    viewport = canvas._subplot_viewport
    canvas._emit_single_cursor_html(.5)
    # Give both edges an exact 50% intersection independent of font or DPR.
    viewport._spans = tuple((i * 100, i * 100 + 96) for i in range(12))
    viewport.bar.setPageStep(300)
    viewport.bar.setValue(1)
    viewport._finish_scroll()
    viewport.bar.setValue(48)
    assert canvas.subplot_cursor_keys() == _keys(canvas)[:3]
    viewport.bar.setValue(56)
    viewport.bar.setValue(48)
    assert canvas.subplot_cursor_keys() == _keys(canvas)[1:4]
    qtbot.waitUntil(lambda: not viewport._idle.isActive() and not viewport._frame.isActive())
    assert _shown(stack._pill) == _keys(canvas)[:4]


def test_two_scrolling_panes_keep_independent_readouts(qapp, qtbot):
    stack = _stack(qapp, qtbot, split=True)
    left, right = stack.canvas_time, stack.secondary_canvas()
    for pane, x in ((left, .2), (right, .8)):
        pane._subplot_viewport.enabled = True
        pane.plot_channels(_rows(16), mode="subplot")
        stack.set_cursor_mode_for_canvas(pane, "single")
        pane._emit_single_cursor_html(x)
    initial = _shown(stack._pill)
    bar = right._subplot_viewport.bar
    bar.setValue(bar.maximum())
    qtbot.waitUntil(lambda: _shown(stack._pill_secondary) == right.subplot_cursor_keys())
    assert _shown(stack._pill_secondary)[-1] == _keys(right)[-1]
    assert left._subplot_viewport.bar.value() == 0
    assert _shown(stack._pill) == initial == left.subplot_cursor_keys()
    assert "0.2000s" in stack._pill.primary_text()
    assert "0.8000s" in stack._pill_secondary.primary_text()


def test_selection_delta_refreshes_live_x_and_drops_old_curves(qapp, qtbot):
    rows = _rows(12)
    stack, canvas = _scrolling_stack(qapp, qtbot, rows)
    canvas._cursor.sync_single_cursor_line(.5)
    canvas._emit_single_cursor_html(.5)
    first = _keys(canvas)[0]
    assert first in _shown(stack._pill)
    assert canvas.try_apply_selection_delta(rows[1:], mode="subplot")["applied"]
    qtbot.waitUntil(lambda: _shown(stack._pill) == canvas.subplot_cursor_keys())
    assert first not in _shown(stack._pill)
    assert "0.5000s" in stack._pill.primary_text()
    assert "/11" in stack._pill.primary_text()
    assert all(item.value() == .5 for item in canvas._cursor.line_items)
    assert len(canvas._cursor.line_items) == 11
    assert canvas.try_apply_selection_delta(rows[-2:], mode="subplot")["applied"]
    qtbot.waitUntil(lambda: "本屏" not in stack._pill.primary_text())
    assert len(_shown(stack._pill)) == 2


def test_all_placeholder_screen_keeps_time_and_clears_values(qapp, qtbot):
    rows = _rows(16)
    for i in range(7, len(rows)):
        rows[i] += ({"placeholder": True, "placeholder_reason": "无记录"},)
    stack, canvas = _scrolling_stack(qapp, qtbot, rows)
    canvas._emit_single_cursor_html(.3)
    assert _shown(stack._pill)
    bar = canvas._subplot_viewport.bar
    bar.setValue(bar.maximum())
    qtbot.waitUntil(lambda: "本屏无可读曲线" in stack._pill.primary_text())
    assert "t=0.3000s" in stack._pill.primary_text()
    assert not stack._pill._detail.isVisible()
    assert "Speed" not in stack._pill.toolTip()


def test_hover_after_scroll_supersedes_pending_viewport_refresh(qapp, qtbot, monkeypatch):
    stack, canvas = _scrolling_stack(qapp, qtbot, _rows(16))
    pill = stack._pill
    viewport = canvas._subplot_viewport
    canvas._emit_single_cursor_html(.2)
    viewport.bar.setValue(viewport.bar.maximum())
    canvas._emit_single_cursor_html(.7)
    assert _shown(pill) == canvas.subplot_cursor_keys()
    writes = []
    monkeypatch.setattr(pill, "set_display_projection", writes.append)
    qtbot.waitUntil(lambda: not viewport._idle.isActive() and not viewport._frame.isActive())
    assert writes == []


def test_native_scrolled_readout_keeps_measured_samples(qapp, qtbot, monkeypatch):
    from mf4_analyzer.io.file_data import FileData
    from mf4_analyzer.io.native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore
    from mf4_analyzer.ui.time_curve_bindings import native_plot_rows

    x = np.array([0., .11, 1.])
    axis = AxisSpec("a", "device", "time", "s", x)
    names = [f"Burst{i}" for i in range(12)]
    specs = tuple(
        ChannelSpec(i, 1, name, "a", np.array([0., 35. + i, 0.]), unit="Nm")
        for i, name in enumerate(names)
    )
    store = NativeSignalStore.build("scope", (axis,), specs)
    source = FileData.from_native_store(
        "scope.mf4", store, source_metadata={"source_kind": "mdf", "layout": "native"},
    )
    try:
        stack, canvas = _scrolling_stack(
            qapp, qtbot, native_plot_rows(source, names, fid="fa"),
        )
        canvas._emit_single_cursor_html(.11)
        monkeypatch.setattr(type(canvas._cursor), "_cursor_sample", _no_compute)
        bar = canvas._subplot_viewport.bar
        bar.setValue(bar.maximum())
        qtbot.waitUntil(lambda: _shown(stack._pill) == canvas.subplot_cursor_keys())
        last = stack._pill._display_projection.blocks[-1]
        assert last.channel_label == names[-1]
        assert last.metric_texts == ("46",)
        assert last.unit_text.strip() == "Nm"
        assert "0.1100s" in stack._pill.primary_text()
    finally:
        source.close_source()


def test_narrow_dual_pill_keeps_title_and_values_inside_screen(qapp, qtbot):
    stack, canvas = _scrolling_stack(qapp, qtbot, _rows(16), "dual")
    stack.resize(550, 450)
    qapp.processEvents()
    canvas._cursor.ax, canvas._cursor.bx = .2, .8
    canvas._emit_dual_cursor_html()
    pill = stack._pill
    bar = canvas._subplot_viewport.bar
    bar.setValue(bar.maximum())
    qtbot.waitUntil(lambda: _shown(pill) == canvas.subplot_cursor_keys())
    assert not pill.grab().isNull()
    assert pill.safe_rect().contains(pill.geometry())
    for label in (pill._primary, pill._detail):
        assert label.isVisible()
        assert label.document.size().height() <= label.height() + 1
        assert label.document.idealWidth() <= label.contentsRect().width() + 1
        assert pill.rect().contains(label.geometry())
    assert "本屏" in pill._primary.document.toPlainText()
    assert "ΔT" in pill._primary.document.toPlainText()
    # With the scope as a fifth field the header still breaks at field
    # boundaries, never between "1/" and "ΔT" or "本屏" and its count.
    assert "<br>" in pill.primary_text()
    block = pill._primary.document.begin()
    layout = block.layout()
    lines = [block.text()[line.textStart():line.textStart() + line.textLength()]
             for line in (layout.lineAt(i) for i in range(layout.lineCount()))]
    assert any("1/ΔT" in line for line in lines)
    assert any("本屏" in line and "/16" in line for line in lines)


def test_fixed_axis_cannot_sample_the_scrolled_row_behind_it(qapp, qtbot):
    from PyQt5.QtCore import QPoint

    stack, canvas = _scrolling_stack(qapp, qtbot, _rows(16))
    strip = canvas.subplot_axis_rect()
    assert strip.height() > 10
    for y in range(strip.top(), strip.bottom() + 1):
        assert canvas.data_x_from_viewport_pos(QPoint(strip.center().x(), y)) is None


def test_final_readout_precedes_scroll_settled_signal(qapp, qtbot):
    stack, canvas = _scrolling_stack(qapp, qtbot, _rows(12))
    viewport = canvas._subplot_viewport
    canvas._emit_single_cursor_html(.5)
    viewport._spans = tuple((i * 100, i * 100 + 96) for i in range(12))
    viewport.bar.setPageStep(300)
    viewport.bar.setValue(1)
    viewport._finish_scroll()
    qtbot.waitUntil(lambda: not viewport._frame.isActive())
    received = []

    def record():
        received.append(_shown(stack._pill))

    canvas.subplot_position_settled.connect(record)
    viewport.bar.setValue(48)
    qtbot.waitUntil(lambda: bool(received))
    assert received[-1] == _keys(canvas)[:4]
    assert not viewport._frame.isActive()
