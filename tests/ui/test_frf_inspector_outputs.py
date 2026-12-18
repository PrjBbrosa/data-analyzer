"""T7: Inspector output multi-select, unit checks and per-pair status (S5)."""
from __future__ import annotations

import pytest
from PyQt5.QtCore import Qt

from mf4_analyzer.ui.dialogs.frf_outputs import FrfOutputsDialog, frf_output_unit_issue
from mf4_analyzer.ui.dialogs.heatmap_targets import CandidateRow

IN = ("a", "Force")
X = ("a", "Acc_X")
Y = ("a", "Acc_Y")
Z = ("a", "Acc_Z")
OTHER = ("b", "Acc_X")          # same channel name, another logical source
OTHER_IN = ("b", "Force")


@pytest.fixture
def ctx(qtbot):
    from mf4_analyzer.ui.inspector_sections.contextual_frf import FrfContextual

    widget = FrfContextual()
    qtbot.addWidget(widget)
    widget.resize(300, 900)
    widget.show()
    rows = [(f"[{key[0]}] {key[1]}", key) for key in (IN, X, Y, Z, OTHER, OTHER_IN)]
    widget.set_channel_candidates(rows, input_source=IN, output_source=None)
    widget.set_channel_meta({
        IN: ("试验 A", "N"), X: ("试验 A", "g"), Y: ("试验 A", "g"),
        Z: ("试验 A", "m/s²"), OTHER: ("试验 B", "g"), OTHER_IN: ("试验 B", "N"),
    })
    return widget


def _pick(ctx, monkeypatch, keys):
    def run(dialog):
        dialog.clear_selection()
        for key in keys:
            row = [row.key for row in dialog._candidates].index(key)
            dialog._toggle_row(row)
        return True

    monkeypatch.setattr(ctx, "_exec_outputs_dialog", run)
    seen = []
    ctx.outputs_changed.connect(seen.append)
    ctx.open_outputs_dialog()
    return seen


def test_candidates_follow_the_input_source_and_exclude_the_input(ctx):
    keys = [row.key for row in ctx.output_candidates()]
    assert keys == [X, Y, Z]                     # no input, no other source
    assert {row.key: row.unit for row in ctx.output_candidates()}[Z] == "m/s²"


def test_multi_select_keeps_check_order_and_switches_the_controls(ctx, monkeypatch):
    seen = _pick(ctx, monkeypatch, [Y, X])

    assert seen == [(Y, X)]
    assert ctx.output_sources() == (Y, X)
    assert ctx.output_source() is None           # no guessed single output
    assert ctx._output_row.isHidden() and not ctx._outputs_row.isHidden()
    assert ctx.lbl_outputs.text().startswith("Acc_Y、Acc_X")
    assert "已选 2" in ctx.lbl_outputs.text()
    assert ctx.btn_compute.text() == "计算频响 · 2 对"
    assert ctx.btn_compute.isEnabled()
    assert "请选择输入和输出" not in ctx.validation_message()
    # Swap is a single-pair action.
    assert not ctx.btn_swap.isEnabled()
    assert "多个输出" in ctx.btn_swap.toolTip()
    ctx.swap_sources()
    assert ctx.input_source() == IN and ctx.output_sources() == (Y, X)

    # Back to one output: the single combo is the truth again.
    seen = _pick(ctx, monkeypatch, [X])
    assert seen[-1] == (X,)
    assert ctx.output_source() == X and not ctx._output_row.isHidden()
    assert ctx.btn_swap.isEnabled() and ctx.btn_compute.text() == "计算频响"


def test_a_unit_conflict_blocks_compute(ctx, monkeypatch):
    _pick(ctx, monkeypatch, [X, Z])
    assert not ctx.btn_compute.isEnabled()
    assert "输出单位不一致（g、m/s²）" in ctx.validation_message()
    assert ctx.chk_confirm_units.isHidden()


def test_an_unknown_unit_needs_explicit_confirmation_once(ctx, monkeypatch, qtbot):
    ctx.set_channel_meta({IN: ("试验 A", "N"), X: ("试验 A", "g"), Y: ("试验 A", "")})
    _pick(ctx, monkeypatch, [X, Y])
    assert not ctx.chk_confirm_units.isHidden()
    assert ctx.chk_confirm_units.text() == "单位未核实，按原值绘制"
    assert not ctx.btn_compute.isEnabled()
    assert "单位缺失：Acc_Y" in ctx.validation_message()

    ctx.chk_confirm_units.setChecked(True)
    assert ctx.btn_compute.isEnabled()
    requests = []
    ctx.frf_requested.connect(lambda: requests.append(ctx.chk_confirm_units.isChecked()))
    qtbot.mouseClick(ctx.btn_compute, Qt.LeftButton)
    assert requests == [True]                    # submitted while confirmed
    assert not ctx.chk_confirm_units.isChecked() # one submission only
    assert not ctx.btn_compute.isEnabled()


def test_single_pair_keeps_its_old_unit_behaviour(ctx):
    ctx.set_channel_meta({IN: ("试验 A", ""), X: ("试验 A", "")})
    ctx.set_output_source(X)
    assert ctx.chk_confirm_units.isHidden()
    assert ctx.btn_compute.isEnabled()


def test_input_change_lists_removed_outputs_and_never_renames(ctx, monkeypatch):
    _pick(ctx, monkeypatch, [X, Y])
    seen = []
    ctx.outputs_changed.connect(seen.append)
    ctx.set_input_source(OTHER_IN)               # emits through currentIndexChanged

    assert seen[-1] == ()                        # (b, Acc_X) is NOT substituted
    assert ctx.output_sources() == ()
    assert "已移除与新输入不兼容的输出：Acc_X、Acc_Y" in ctx.validation_message()
    assert "请选择输入和输出" in ctx.validation_message()
    assert not ctx.btn_compute.isEnabled()


def test_dialog_search_clear_and_unit_preview(qtbot):
    rows = [
        CandidateRow(key=X, signal="Acc_X", source="试验 A", unit="g"),
        CandidateRow(key=Y, signal="Acc_Y", source="试验 A", unit=""),
        CandidateRow(key=Z, signal="Acc_Z", source="试验 A", unit="m/s²"),
    ]
    dialog = FrfOutputsDialog(None, input_text="输入 x：Force", candidates=rows,
                              selected=[Z, X], input_unit="N")
    qtbot.addWidget(dialog)
    assert dialog.selected_keys() == [Z, X]
    assert dialog.table.item(2, 1).text() == "1" and dialog.table.item(0, 1).text() == "2"
    assert "输出单位不一致" in dialog.lbl_units.text()
    dialog.search.setText("acc_y")
    assert dialog.table.isRowHidden(0) and not dialog.table.isRowHidden(1)
    assert "筛选结果之外" in dialog.lbl_selected.text()
    dialog.clear_selection()
    assert dialog.selected_keys() == [] and not dialog.btn_ok.isEnabled()


def test_unit_issue_is_pure():
    assert frf_output_unit_issue("N", [("a", "g"), ("b", "g")]) == ("", "")
    assert frf_output_unit_issue("N", [("a", "g"), ("b", "m/s²")])[0] == "conflict"
    kind, message = frf_output_unit_issue("", [("a", "g"), ("b", "")])
    assert kind == "unknown" and message == "单位缺失：输入、b"


# -- window wiring -----------------------------------------------------------

H_IN = ("hammer", "Hammer_Force")
H_2F = ("hammer", "resp_2f")
H_HALF = ("hammer", "resp_half")
H_DELAY = ("hammer", "resp_delay")


@pytest.fixture
def frf_win(qtbot):
    from mf4_analyzer.ui.main_window import MainWindow
    from tests._helpers import multichannel_fixtures as fx

    window = MainWindow()
    qtbot.addWidget(window)
    window.files.clear()
    case = fx.frf_broadband_case()
    fx.register_series_file(window, "hammer", [case.input, *case.outputs.values()])
    window.toolbar._set_mode("frf")
    manager = window.analysis_managers["frf"]
    state = manager.get(manager.active)
    state.attached_file_ids = ["hammer"]
    window._refresh_analysis_candidates("frf")
    return window, state


def test_window_writes_outputs_marks_pending_and_shows_pair_status(frf_win, qtbot, monkeypatch):
    win, state = frf_win
    pane = state.panes[0]
    ctx = win.inspector.frf_ctx
    ctx.set_input_source(H_IN)
    # The fixture's outputs are g and the input N: no unit prompt.
    _pick(ctx, monkeypatch, [H_HALF, H_2F, H_DELAY])
    assert pane.output_sources == (H_HALF, H_2F, H_DELAY)
    assert pane.input_source == H_IN
    assert ctx.btn_compute.isEnabled(), ctx.validation_message()

    assert win.do_frf() is True
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy("frf"), timeout=10000)
    qtbot.wait(5)
    status = ctx.pair_status_text()
    assert "当前输出：resp_half" in status
    assert "resp_2f：完成" in status and "resp_delay：完成" in status

    # A new output set is a pending intent: the overlay says 上次结果.
    _pick(ctx, monkeypatch, [H_HALF, H_2F])
    canvas = win.chart_stack.page_frf.pane_canvas(0)
    assert canvas.overlay_status()[0].startswith("上次结果")
    assert canvas.pair_outputs() == (H_HALF, H_2F, H_DELAY)   # old labels kept


def test_siso_badge_names_per_pair_siso_for_several_outputs(ctx, monkeypatch, qtbot):
    """T8: the header badge says "逐对 SISO × N", never a multi-input model."""
    from PyQt5.QtWidgets import QLabel

    badge = ctx.findChild(QLabel, "frfSisoBadge")
    assert badge.text() == "SISO"
    _pick(ctx, monkeypatch, [X, Y, Z])
    qtbot.wait(10)
    assert badge.text() == "逐对 SISO × 3"
    assert "不做多输入" in badge.toolTip()
    # The longer text fits next to the header title at the Inspector width.
    title = badge.parentWidget().findChild(QLabel, "inspectorGroupTitle")
    assert badge.width() >= badge.sizeHint().width()
    assert title.geometry().right() < badge.geometry().left()
    _pick(ctx, monkeypatch, [X])
    assert badge.text() == "SISO"
