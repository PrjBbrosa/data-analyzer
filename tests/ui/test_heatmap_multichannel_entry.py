"""T4: multichannel heatmap menu, pickers and run feedback (spec S2/S3/S7).

Driven through the real Inspector menu actions; dialogs are captured via
the controller's ``_exec_dialog`` seam so the test interacts with the live
widget instead of a modal loop.
"""
from __future__ import annotations

import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QToolButton

from mf4_analyzer.ui.analysis_run_ledger import CANCELLED, COMPUTED
from mf4_analyzer.ui.dialogs.heatmap_targets import (
    HeatmapExistingTargetsDialog,
    HeatmapNewTargetsDialog,
)
from mf4_analyzer.ui.inspector_sections.heatmap_multi_menu import (
    EXISTING_ACTION_TEXT,
    NEW_ACTION_TEXT,
)
from mf4_analyzer.ui.view_state import MAX_VIEWS
from tests.ui.test_heatmap_multichannel_views import (  # noqa: F401 - fixture
    TARGETS,
    _register_tf_sources,
    _set_tf_params,
    _wait_run,
    win,
)


def _menu_actions(ctx):
    button = ctx.btn_multi
    return {action.text(): action for action in button.menu().actions()}


def _drive(win, monkeypatch, script):
    """Run ``script(dialog)`` inside the picker instead of a modal loop."""
    seen = []

    def fake_exec(dialog):
        seen.append(dialog)
        script(dialog)
        return dialog.result()

    monkeypatch.setattr(win._heatmap_multi, "_exec_dialog", fake_exec)
    return seen


def _pick_signal(win, key):
    """The user picks ``key`` in the FFT-vs-Time signal combo."""
    combo = win.inspector.fft_time_ctx.combo_sig
    idx = next(i for i in range(combo.count()) if combo.itemData(i) == key)
    combo.setCurrentIndex(idx)
    win._capture_active_analysis_view("fft_time")


def _snapshot_shared_state(win, host):
    ctx = win.inspector.fft_time_ctx
    return (
        [tuple(p.sources) for p in host.panes],
        [p.time_range for p in host.panes],
        ctx.combo_sig.currentIndex(),
        ctx.combo_sig.count(),
        sorted(map(tuple, win.navigator.get_checked_channels())),
        len(win.analysis_managers["fft_time"].views),
        win._analysis_jobs.is_busy("fft_time"),
    )


@pytest.mark.parametrize("section", ["fft_time", "order"])
def test_menu_sits_next_to_primary_button_and_is_keyboard_reachable(win, section, monkeypatch):
    ctx = win.inspector.fft_time_ctx if section == "fft_time" else win.inspector.order_ctx
    primary = ctx.btn_compute if section == "fft_time" else ctx.btn_ot
    button = ctx.btn_multi
    assert isinstance(button, QToolButton)
    # Directly under the primary button in the same card; the primary keeps
    # its full-width slot (test_inspector_primary_buttons_share_section_width).
    layout = primary.parentWidget().layout()
    assert layout.indexOf(button.parentWidget()) == layout.indexOf(primary) + 1
    assert button.focusPolicy() == Qt.StrongFocus
    assert "▾" not in button.text()
    assert list(_menu_actions(ctx)) == [NEW_ACTION_TEXT, EXISTING_ACTION_TEXT]
    seen = []
    win.inspector.heatmap_multichannel_requested.connect(
        lambda sec, kind: seen.append((sec, kind))
    )
    dialogs = _drive(win, monkeypatch, lambda dialog: dialog.reject())
    _menu_actions(ctx)[EXISTING_ACTION_TEXT].trigger()
    assert seen == [(section, "existing")]
    assert len(dialogs) == 1 and isinstance(dialogs[0], HeatmapExistingTargetsDialog)


def test_new_picker_filter_keyboard_and_cancel_have_no_side_effects(win, qtbot, monkeypatch):
    manager, host = _register_tf_sources(win)
    _pick_signal(win, ("src_a", "Acc_Y"))
    before = _snapshot_shared_state(win, host)
    observed = {}

    def script(dialog):
        assert isinstance(dialog, HeatmapNewTargetsDialog)
        # The template's current signal is the default selection.
        observed["default"] = dialog.selected_keys()
        assert dialog.lbl_header.text().startswith(f"模板  {host.name}")
        dialog.select_visible()
        assert dialog.selected_keys() == TARGETS
        assert "将新建 3 个 View" in dialog.lbl_summary.text()
        assert dialog.btn_ok.text() == "新建并计算 3 项"
        # Filtering hides rows but never drops selections.
        dialog.search.setText("src_b")
        hidden = [dialog.table.isRowHidden(i) for i in range(dialog.table.rowCount())]
        assert hidden == [True, True, False]
        assert dialog.lbl_hidden.text() == "另有 2 个已选项在筛选结果之外"
        # Keyboard: Space toggles the current visible row.
        dialog.table.setFocus()
        dialog.table.setCurrentCell(2, 2)
        qtbot.keyClick(dialog.table, Qt.Key_Space)
        assert dialog.selected_keys() == TARGETS[:2]
        qtbot.keyClick(dialog.table, Qt.Key_Space)
        assert dialog.selected_keys() == TARGETS
        dialog.clear_selection()
        assert dialog.selected_keys() == []
        assert not dialog.btn_ok.isEnabled()
        dialog.search.clear()
        dialog.select_visible()
        dialog.reject()

    seen = _drive(win, monkeypatch, script)
    win.inspector.fft_time_ctx.btn_multi.menu().actions()[0].trigger()
    assert len(seen) == 1
    assert observed["default"] == [("src_a", "Acc_Y")]
    assert _snapshot_shared_state(win, host) == before


def test_new_picker_submit_creates_views_and_shows_status(win, qtbot, monkeypatch):
    manager, host = _register_tf_sources(win)
    _set_tf_params(win, 1024)

    def script(dialog):
        dialog.select_visible()
        qtbot.mouseClick(dialog.btn_ok, Qt.LeftButton)

    _drive(win, monkeypatch, script)
    win.inspector.fft_time_ctx.btn_multi.menu().actions()[0].trigger()
    assert len(manager.views) == 4
    created = [s for s in manager.views if s is not host]
    assert [s.name for s in created] == ["Acc_X", "Acc_Y", "Acc_X · src_b"]
    assert [tuple(s.panes[0].sources[0]) for s in created] == TARGETS
    status = win._heatmap_multi.status_dialog("fft_time")
    assert status is not None and status.isVisible()
    run = _wait_run(qtbot, win, "fft_time")
    assert run.counts()[COMPUTED] == 3
    assert status.table.rowCount() == 3
    assert [status.table.item(i, 1).text() for i in range(3)] == ["已完成"] * 3
    assert not status.btn_cancel_run.isEnabled()
    assert "3/3 完成" in status.lbl_summary.text()
    assert "3/3 完成" in win.statusBar.currentMessage()
    status.close()


def test_status_window_cancel_affects_only_this_run(win, qtbot, monkeypatch):
    manager, host = _register_tf_sources(win)
    _set_tf_params(win, 1024)

    def script(dialog):
        dialog.select_visible()
        dialog.btn_ok.click()

    _drive(win, monkeypatch, script)
    win.inspector.fft_time_ctx.btn_multi.menu().actions()[0].trigger()
    status = win._heatmap_multi.status_dialog("fft_time")
    assert status.btn_cancel_run.isEnabled()
    status.btn_cancel_run.click()
    run = _wait_run(qtbot, win, "fft_time")
    assert sum(run.counts().values()) == 3
    assert run.counts()[CANCELLED] >= 2
    statuses = [status.table.item(i, 1).text() for i in range(3)]
    assert statuses.count("已取消") == run.counts()[CANCELLED]
    # The new Views stay, ready to be recomputed.
    assert len(manager.views) == 4
    status.close()


def test_capacity_refusal_is_shown_in_the_picker(win, monkeypatch):
    manager, host = _register_tf_sources(win)
    for _ in range(MAX_VIEWS - 3):
        manager.new_view()
    assert len(manager.views) == MAX_VIEWS - 2
    win._on_analysis_switch("fft_time", 0)
    assert manager.get(manager.active) is host
    texts = {}

    def script(dialog):
        dialog.select_visible()
        texts["summary"] = dialog.lbl_summary.text()
        texts["enabled"] = dialog.btn_ok.isEnabled()
        dialog.reject()

    _drive(win, monkeypatch, script)
    win._heatmap_multi.open_picker("fft_time", "new")
    assert "仅剩 2 个位置，请减少 1 个通道或先关闭 View" in texts["summary"]
    assert texts["enabled"] is False
    assert len(manager.views) == MAX_VIEWS - 2


def test_local_range_draft_applies_to_new_views_only(win, monkeypatch):
    manager, host = _register_tf_sources(win)
    _set_tf_params(win, 1024)
    _pick_signal(win, ("src_a", "Acc_X"))
    template_range = host.panes[0].time_range
    ctrl = win._analysis_context.time_range
    signature = win._analysis_source_signature_for_pane("fft_time", host.panes[0], host)
    ctrl.apply_user_edit("fft_time", host.view_id, 0, (1.0, 3.0), signature)
    asked = []
    monkeypatch.setattr(
        win, "_ask_use_local_time_range",
        lambda lo, hi, conflicts=None: asked.append((lo, hi)) or "local",
    )
    monkeypatch.setattr(win._analysis_jobs, "submit_batch", lambda *a, **k: 1)

    def script(dialog):
        assert "区间  1–3 s" in dialog.lbl_header.text()
        dialog.btn_ok.click()

    _drive(win, monkeypatch, script)
    win._heatmap_multi.open_picker("fft_time", "new")
    assert asked == [(pytest.approx(1.0), pytest.approx(3.0))]
    created = manager.views[-1]
    assert created.panes[0].time_range == pytest.approx((1.0, 3.0))
    # The template keeps its committed range and its draft.
    assert host.panes[0].time_range == template_range
    assert ctrl.draft_for("fft_time", host.view_id, 0) is not None


def test_existing_picker_lists_views_and_computes_selection(win, qtbot, monkeypatch):
    manager, host = _register_tf_sources(win)
    _set_tf_params(win, 1024)
    controller = win._heatmap_multi
    created = controller.submit_new(
        "fft_time", controller.plan_new("fft_time", TARGETS, None),
    ).created
    _wait_run(qtbot, win, "fft_time")
    status = controller.status_dialog("fft_time")
    if status is not None:
        status.close()
    count = len(manager.views)
    rows = {}

    def script(dialog):
        assert isinstance(dialog, HeatmapExistingTargetsDialog)
        for i in range(dialog.table.rowCount()):
            rows[dialog.table.item(i, 1).text()] = dialog.table.item(i, 6).text()
        dialog.clear_selection()
        assert not dialog.btn_ok.isEnabled()
        dialog.table.setFocus()
        target_row = [
            i for i in range(dialog.table.rowCount())
            if dialog.table.item(i, 1).text() == "Acc_Y"
        ][0]
        dialog.table.setCurrentCell(target_row, 1)
        qtbot.keyClick(dialog.table, Qt.Key_Space)
        assert dialog.selected_view_ids() == [created[1]]
        dialog.btn_ok.click()

    _drive(win, monkeypatch, script)
    win.inspector.fft_time_ctx.btn_multi.menu().actions()[1].trigger()
    assert rows["Acc_Y"] == "可计算"
    assert len(manager.views) == count
    run = controller.run("fft_time")
    assert run.targets == (created[1],)
    _wait_run(qtbot, win, "fft_time")


# -- column layout (T4 follow-up) --------------------------------------------

_LONG = "Lenkradmoment_Sensor_Rohwert_mit_sehr_langem_Kanalnamen"


def _fake_plan(keys):
    from types import SimpleNamespace

    rows = [
        SimpleNamespace(
            key=key, target_name=f"{key[1]} · 试验 {key[0]}",
            full_label=f"{key[0]} / {key[1]}", blockers=(), notes=("计算前检查",),
        )
        for key in keys
    ]
    return SimpleNamespace(
        rows=rows, capacity_error="", blocked_rows=(), can_submit=bool(rows),
        summary=lambda: f"将新建 {len(rows)} 个 View",
    )


def _assert_columns_fit(qtbot, dialog, width, column):
    dialog.resize(width, 460)
    dialog.show()
    qtbot.waitExposed(dialog)
    table = dialog.table
    header = table.horizontalHeader()
    viewport_w = table.viewport().width()
    right = header.sectionViewportPosition(column) + header.sectionSize(column)
    assert not table.horizontalScrollBar().isVisible(), (width, header.length(), viewport_w)
    assert header.length() <= viewport_w, (width, header.length(), viewport_w)
    assert 0 <= header.sectionViewportPosition(column) and right <= viewport_w, (width, right)
    # The target column is not squeezed to nothing.
    assert header.sectionSize(column) >= 60


@pytest.mark.parametrize("width", [780, 560])
def test_new_picker_target_column_visible_without_horizontal_scroll(qtbot, width):
    from mf4_analyzer.ui.dialogs.heatmap_targets import CandidateRow

    candidates = [
        CandidateRow(("src_a", "Acc_X"), "Acc_X", "试验 A · 很长的来源名称_SFNS_40_X04", "g", "4096 Hz"),
        CandidateRow(("src_a", _LONG), _LONG, "试验 A · 很长的来源名称_SFNS_40_X04", "Nm", "4096 Hz"),
        CandidateRow(("src_b", "Acc_X"), "Acc_X", "试验 B", "g", "2048 Hz"),
    ]
    dialog = HeatmapNewTargetsDialog(
        None, section_label="时频", header_lines=["模板  T"], candidates=candidates,
        selected=[c.key for c in candidates], planner=_fake_plan,
        submitter=lambda plan: None,
    )
    qtbot.addWidget(dialog)
    _assert_columns_fit(qtbot, dialog, width, column=5)
    # Long names elide in place; the full identity stays in the tooltip.
    assert _LONG in dialog.table.item(1, 2).toolTip()


@pytest.mark.parametrize("width", [780, 560])
def test_existing_picker_columns_fit_without_horizontal_scroll(qtbot, width):
    from types import SimpleNamespace

    rows = [
        SimpleNamespace(
            view_id=f"v{i}", view_name=f"{_LONG} {i}", signal_text=f"试验 A / {_LONG}",
            range_text="10.000–35.000 s", rpm_text="试验 A / Motor_RPM × 1",
            params_text="NFFT 1024 · 重叠 50% · Hanning · dB", reason="", selectable=True,
        )
        for i in range(3)
    ]
    dialog = HeatmapExistingTargetsDialog(
        None, section_label="阶次", rows=rows, submitter=lambda ids: None,
    )
    qtbot.addWidget(dialog)
    _assert_columns_fit(qtbot, dialog, width, column=6)
