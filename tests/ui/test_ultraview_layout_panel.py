"""Layout controls use the same Board intents and policy as the canvas menu."""
from __future__ import annotations

from PyQt5.QtCore import QSettings, Qt
from PyQt5.QtTest import QSignalSpy
from PyQt5.QtWidgets import QCheckBox, QMessageBox, QToolButton

from mf4_analyzer.ui.chart_stack.ultraview.chrome_popovers import LayoutPicker
from mf4_analyzer.ui.chart_stack.ultraview.page import UltraViewPage
from mf4_analyzer.ui.chart_stack.ultraview.smart_layout_settings import (
    KEY_DENSITY,
    KEY_MODE,
    KEY_PRESERVE_LOCKED,
    load_smart_layout_policy,
    set_smart_layout_density,
)
from mf4_analyzer.ui.chart_stack.ultraview.widgets import CompareRail, LAYOUT_LABELS_ZH
from mf4_analyzer.ui.ultraview_state import add_ref, default_board, make_ref


def test_layout_settings_project_without_writes_then_persist_on_click(qtbot):
    settings = QSettings()
    for key in (KEY_MODE, KEY_DENSITY, KEY_PRESERVE_LOCKED):
        settings.remove(key)
    picker = LayoutPicker(LAYOUT_LABELS_ZH)
    qtbot.addWidget(picker)
    picker.set_current("grid_2x2", free_grid=True)
    picker.show()
    assert not any(settings.contains(key) for key in (KEY_MODE, KEY_DENSITY, KEY_PRESERVE_LOCKED))
    assert picker.findChild(QToolButton, "ultraViewLayoutMode_balanced").isChecked()
    assert not picker.findChild(QToolButton, "ultraViewLayoutPopoverOrganize").isEnabled()
    assert not picker.findChild(QToolButton, "ultraViewLayoutPopoverUndo").isEnabled()
    picker.findChild(QToolButton, "ultraViewLayoutMode_equal_grid").click()
    picker.findChild(QToolButton, "ultraViewLayoutDensity_compact").click()
    picker.findChild(QCheckBox, "ultraViewLayoutPreserveLocked").click()
    policy = load_smart_layout_policy()
    assert (policy.mode, policy.density, policy.preserve_locked) == ("equal_grid", "compact", False)
    set_smart_layout_density("comfortable")
    picker.set_current("grid_2x2", free_grid=True)
    assert picker.findChild(QToolButton, "ultraViewLayoutDensity_comfortable").isChecked()


def test_free_to_template_cancel_restores_layout_and_arrange_controls(qtbot, monkeypatch):
    page = UltraViewPage()
    qtbot.addWidget(page)
    page.resize(1100, 740)
    page.show()
    board = default_board()
    for i in range(13):
        add_ref(board, make_ref("time", f"view-{i}"))
    before = tuple(board.free_grid)
    assert len(before) == 13
    page.can_undo_auto_arrange = lambda: True
    page.set_board(board)
    page.tool_rail().panel_button("layout").click()
    picker = page._layout_popover
    toggle = QSignalSpy(page.free_grid_toggled)
    asked = []

    def cancel(parent, title, text, *args):
        asked.append(text)
        return QMessageBox.Cancel

    monkeypatch.setattr(QMessageBox, "question", cancel)
    template = picker.findChild(QToolButton, "ultraViewLayoutPopoverTemplate")
    assert template is not None and template.isVisible()
    qtbot.mouseClick(template, Qt.LeftButton)
    assert len(asked) == 1 and "1 张卡片" in asked[0]
    assert not toggle and tuple(board.free_grid) == before
    assert picker.findChild(QToolButton, "ultraViewLayoutPopoverFreeGrid").isChecked()
    assert picker.thumb_button("grid_4x3").isVisible() is False
    for command, signal in (
        ("Organize", page.auto_arrange_requested),
        ("Compact", page.compact_arrange_requested),
        ("Undo", page.free_grid_undo_requested),
    ):
        button = picker.findChild(QToolButton, "ultraViewLayoutPopover" + command)
        assert button.isVisible() and button.isEnabled()
        with qtbot.waitSignal(signal, timeout=200):
            qtbot.mouseClick(button, Qt.LeftButton)


def test_compare_counts_track_only_matching_placed_axis_kinds(qtbot):
    rail = CompareRail()
    qtbot.addWidget(rail)
    events = QSignalSpy(rail.compare_filter_changed)
    rail.set_axis_kinds(iter(["frequency", None, "frequency", "order"]))
    rail.set_axis_warning("X 范围不一致")
    rail.show()
    assert rail._warning.isVisible()
    assert rail._buttons["frequency"].accessibleName() == "频率轴，2 张卡片"
    assert rail._buttons["time"].accessibleName() == "时间轴，0 张卡片"
    assert rail._buttons["all"].accessibleName() == "全部，4 张卡片"
    rail._buttons["frequency"].click()
    rail.set_axis_kinds(["time"])
    assert rail._buttons["frequency"].isChecked()
    assert rail._buttons["frequency"].accessibleName() == "频率轴，0 张卡片"
    assert list(events) == [["frequency"]]
