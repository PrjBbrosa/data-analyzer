"""Heatmap selection details, View context menus and run feedback."""
from __future__ import annotations

import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QAbstractItemView, QMenu

from mf4_analyzer.ui.analysis_run_ledger import CANCELLED, COMPUTED
from mf4_analyzer.ui.dialogs.heatmap_targets import (
    HeatmapExistingTargetsDialog,
)
from tests.ui.test_heatmap_tree_selection import _check, _checked, _tree
from tests.ui.test_heatmap_multichannel_views import (  # noqa: F401 - fixture
    TARGETS,
    _register_tf_sources,
    _set_tf_params,
    _wait_run,
    win,
)


def _view_menu(win, section, monkeypatch, index=0):
    bar = getattr(win.chart_stack, "page_" + section).tabbar
    labels = []

    def choose(menu, pos):
        labels.extend(action.text() for action in menu.actions())
        return next((a for a in menu.actions() if a.text() == "批量重算 View…"), None)

    monkeypatch.setattr(QMenu, "exec_", choose)
    tabs = bar.tabBar()
    tabs.customContextMenuRequested.emit(tabs.tabRect(index).center())
    assert "复制此 View" in labels
    return labels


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


@pytest.mark.parametrize("section", ["fft_time", "order", "fft", "frf"])
def test_batch_recompute_only_on_heatmap_view_tabs(win, section, monkeypatch):
    win.toolbar._set_mode(section)
    win.chart_stack.ensure_analysis_page_ready(section)
    manager = win.analysis_managers[section]
    manager.new_view(activate=False)
    dialogs = _drive(win, monkeypatch, lambda dialog: dialog.reject())
    labels = _view_menu(win, section, monkeypatch, 1)
    assert manager.active == 0
    if section in ("fft_time", "order"):
        assert labels.count("批量重算 View…") == 1
        assert len(dialogs) == 1 and isinstance(dialogs[0], HeatmapExistingTargetsDialog)
        assert ("阶次" if section == "order" else "时频") in dialogs[0].windowTitle()
    else:
        assert "批量重算 View…" not in labels and not dialogs


def test_selection_details_distinguish_same_named_channels_without_submitting(win, qtbot):
    from mf4_analyzer.ui.dialogs.heatmap_targets import HeatmapSelectionDialog

    manager, host = _register_tf_sources(win)
    _tree(win)
    _check(win, TARGETS)
    ctx = win.inspector.fft_time_ctx
    qtbot.keyClick(ctx.btn_selection_details, Qt.Key_Space)
    dialog = ctx.findChild(HeatmapSelectionDialog)
    assert dialog.isVisible()
    table = dialog.table
    assert table.editTriggers() == QAbstractItemView.NoEditTriggers
    assert table.rowCount() == 3
    assert [table.item(i, 1).text() for i in range(3)] == [k[1] for k in TARGETS]
    assert table.item(0, 0).toolTip() != table.item(2, 0).toolTip()
    assert table.item(2, 2).text() == "Acc_X · src_b"
    assert table.item(0, 4).text() != table.item(2, 4).text()
    assert not table.item(0, 0).flags() & Qt.ItemIsUserCheckable
    qtbot.keyClick(dialog, Qt.Key_Escape)
    assert _checked(win) == TARGETS and manager.views == [host]
    assert not host.panes[0].sources and not win._analysis_jobs.is_busy("fft_time")


def test_filter_preserves_checked_channels_and_clear_does_not_submit(win, qtbot):
    manager, host = _register_tf_sources(win)
    _tree(win)
    _pick_signal(win, TARGETS[1])
    ctx = win.inspector.fft_time_ctx
    tree = win.channel_list
    assert _checked(win) == [TARGETS[1]]
    tree.btn_all.click()
    assert _checked(win) == TARGETS
    tree.search.setText("Acc_Y")
    assert "筛选外 2" in ctx.selection_summary.accessibleName()
    assert _checked(win) == TARGETS
    tree.btn_none.click()
    assert not _checked(win)
    assert not ctx.btn_compute.isEnabled()
    assert ctx.btn_selection_details.isHidden()
    assert host.panes[0].sources == [TARGETS[1]]
    assert manager.views == [host] and not win._analysis_jobs.is_busy("fft_time")


@pytest.mark.parametrize("section", ["fft_time", "order"])
def test_scrolled_selection_opens_matching_source_and_preserves_draft(win, qtbot, section):
    from dataclasses import replace

    from mf4_analyzer.ui.dialogs.heatmap_targets import HeatmapSelectionDialog
    from tests._helpers import multichannel_fixtures as fx

    signals = fx.two_rate_acc_sources()
    first = signals["src_a"]
    names = ["Acc_X", *(f"Motor_{i}" for i in range(6))]
    fx.register_series_file(win, "src_a", [replace(first, name=name) for name in names])
    fx.register_series_file(win, "src_b", [signals["src_b"]])
    win.toolbar._set_mode(section)
    win.chart_stack.ensure_analysis_page_ready(section)
    manager = win.analysis_managers[section]
    host = manager.get(manager.active)
    host.attached_file_ids = ["src_a", "src_b"]
    win._refresh_analysis_candidates(section)
    _tree(win, section)
    keys = [("src_a", name) for name in names] + [("src_b", "Acc_X")]
    ctx = win._analysis_ctx(section)
    win.show()
    qtbot.waitExposed(win)
    _check(win, keys)
    selected = _checked(win)
    assert selected == keys
    preview = ctx.selection_preview
    qtbot.waitUntil(lambda: preview.verticalScrollBar().maximum() > 0)
    bar = preview.verticalScrollBar()
    bar.setValue(bar.maximum())
    win.channel_list.search.setText("Motor")
    assert [i for i, row in enumerate(ctx._selection_rows) if row.filtered_out] == [0, 7]
    assert "筛选外 2" in ctx.selection_summary.accessibleName()
    assert bar.value() == bar.maximum() > 0
    rect = preview.visualItemRect(preview.item(7))
    qtbot.mouseClick(preview.viewport(), Qt.LeftButton, pos=rect.center())
    dialog = ctx.findChild(HeatmapSelectionDialog)
    assert dialog.isVisible()
    assert dialog.table.currentRow() == 7
    assert "src_b" in dialog.table.item(7, 0).toolTip()
    qtbot.keyClick(dialog, Qt.Key_Escape)
    qtbot.waitUntil(lambda: not ctx.findChildren(HeatmapSelectionDialog))
    assert bar.value() == bar.maximum() > 0
    assert _checked(win) == selected and manager.views == [host]
    assert not host.panes[0].sources and not win._analysis_jobs.is_busy(section)


def test_primary_creates_views_status_is_on_demand(win, qtbot):
    manager, host = _register_tf_sources(win)
    _tree(win)
    _set_tf_params(win, 1024)
    _check(win, TARGETS)
    ctx = win.inspector.fft_time_ctx
    qtbot.mouseClick(ctx.btn_compute, Qt.LeftButton)
    assert win._heatmap_multi.status_dialog("fft_time") is None
    ctx.btn_run_details.click()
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


def test_status_window_cancel_affects_only_this_run(win, qtbot):
    manager, host = _register_tf_sources(win)
    _tree(win)
    _set_tf_params(win, 1024)
    _check(win, TARGETS)
    ctx = win.inspector.fft_time_ctx
    ctx.btn_compute.click()
    ctx.btn_run_details.click()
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


def test_capacity_refusal_leaves_existing_menu_enabled(win, monkeypatch):
    manager, host = _register_tf_sources(win)
    _tree(win)
    _pick_signal(win, TARGETS[0])
    for _ in range(manager.max_views - 3):
        manager.new_view(activate=False)
    _check(win, TARGETS)
    ctx = win.inspector.fft_time_ctx
    assert "仅剩 2 个位置，请减少 1 个通道或先关闭 View" in ctx.selection_action.text()
    assert not ctx.btn_compute.isEnabled()
    dialogs = _drive(win, monkeypatch, lambda dialog: dialog.reject())
    _view_menu(win, "fft_time", monkeypatch)
    assert dialogs and dialogs[0].btn_ok.isEnabled()
    assert len(manager.views) == manager.max_views - 2


def test_local_range_draft_applies_to_new_views_only(win, monkeypatch):
    manager, host = _register_tf_sources(win)
    _tree(win)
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

    _check(win, TARGETS)
    win.inspector.fft_time_ctx.btn_compute.click()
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
    _view_menu(win, "fft_time", monkeypatch)
    assert rows["Acc_Y"] == "可计算"
    assert len(manager.views) == count
    run = controller.run("fft_time")
    assert run.targets == (created[1],)
    _wait_run(qtbot, win, "fft_time")


# -- column layout (T4 follow-up) --------------------------------------------

_LONG = "Lenkradmoment_Sensor_Rohwert_mit_sehr_langem_Kanalnamen"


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
