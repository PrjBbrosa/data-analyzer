"""Menu, status and save UI use the same time View projection as Apply."""
from types import SimpleNamespace

import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QInputMethodEvent
from PyQt5.QtTest import QSignalSpy

from mf4_analyzer.ui.time_xaxis import CHANNEL_MODE, EXACT_SOURCE, CustomXAxisSpec
from mf4_analyzer.ui.view_state import ViewState
from mf4_analyzer.ui.view_template import (
    CHANNELS_ONLY, TemplateChannel, ViewTemplate, compare, project_template,
)
from mf4_analyzer.ui.widgets.view_template_bar import ViewTemplateBar
from mf4_analyzer.ui.widgets.view_template_dialogs import ViewTemplateSaveDialog
from mf4_analyzer.ui.widgets.view_template_popups import ViewTemplateMenu, ViewTemplateStatusPopup
from mf4_analyzer.ui_kit import load_stylesheet


@pytest.fixture
def scene(qapp, qtbot):
    previous = qapp.styleSheet()
    load_stylesheet(qapp)
    bar = ViewTemplateBar()
    qtbot.addWidget(bar)
    screen = qapp.primaryScreen().availableGeometry()
    bar.resize(244, 28)
    bar.move(screen.left() + 8, screen.bottom() - 44)
    bar.show()
    qtbot.waitExposed(bar)
    source = SimpleNamespace(
        filename="drive.mf4", get_prefixed_channel=str,
        get_signal_channels=lambda: ["Speed", "A", "Torque"],
        channel_units={"Speed": "rpm", "Torque": "Nm"},
    )
    state = ViewState("Drive", "", ["f"], [("f", "Torque")])
    templates = [
        ViewTemplate(str(i), name, (TemplateChannel("A"), TemplateChannel("T", "Nm")), CHANNELS_ONLY)
        for i, name in enumerate(("Base", "Thermal", "Shift", "Brake"))
    ]
    yield bar, {"f": source}, state, templates
    qapp.setStyleSheet(previous)


def test_menu_keyboard_search_and_actual_render(qapp, qtbot, scene):
    bar, files, state, templates = scene
    menu = ViewTemplateMenu(templates, "0", state, files, bar)
    menu.popup(bar.menu_button)
    qtbot.waitExposed(menu)
    qapp.processEvents()
    assert menu.search.hasFocus()
    assert menu.frameGeometry().bottom() < bar.mapToGlobal(bar.rect().topLeft()).y()
    assert qapp.primaryScreen().availableGeometry().contains(menu.frameGeometry())
    assert not menu.rows.verticalScrollBar().isVisible()
    assert "自动" in menu.rows.item(0).text() and "缺 1 个" in menu.rows.item(0).text()
    # The frameless host must be transparent only outside the rounded surface.
    image = menu.grab().toImage()
    assert image.pixelColor(0, 0).alpha() == 0
    assert image.pixelColor(image.width() // 2, 6).alpha() == 255
    requests = QSignalSpy(menu.apply_requested)
    qapp.sendEvent(menu.search, QInputMethodEvent("zhi", []))
    qtbot.keyClick(menu.search, Qt.Key_Return)
    assert not requests
    qapp.sendEvent(menu.search, QInputMethodEvent("", []))
    qtbot.keyClick(menu.search, Qt.Key_Down)
    assert menu.rows.currentRow() == 1
    qtbot.keyClick(menu.search, Qt.Key_Up)
    assert menu.rows.currentRow() == 0
    menu.search.setText("nonexistent")
    qtbot.keyClick(menu.search, Qt.Key_Return)
    assert menu.isVisible() and not requests
    menu.search.setText("SHI")
    qtbot.keyClick(menu.search, Qt.Key_Return)
    assert list(requests) == [["2"]]
    assert not menu.isVisible()


def test_click_applies_once_and_empty_source_cannot_apply(qtbot, scene):
    bar, files, state, templates = scene
    menu = ViewTemplateMenu(templates, None, state, files, bar)
    menu.popup(bar.menu_button)
    requests = QSignalSpy(menu.apply_requested)
    qtbot.mouseClick(menu.rows.viewport(), Qt.LeftButton, pos=menu.rows.visualItemRect(menu.rows.item(1)).center())
    assert list(requests) == [["1"]]
    state.attached_file_ids.clear()
    menu = ViewTemplateMenu(templates, None, state, files, bar)
    menu.popup(bar.menu_button)
    assert not menu.rows.item(0).flags() & Qt.ItemIsEnabled
    assert "先打开文件" in menu.rows.item(0).text()
    requests = QSignalSpy(menu.apply_requested)
    qtbot.keyClick(menu.search, Qt.Key_Return)
    menu.search.setText("brake")
    qtbot.keyClick(menu.search, Qt.Key_Escape)
    assert not requests and not menu.isVisible()


def test_missing_and_differences_with_explicit_alias_pick(qtbot, scene):
    bar, files, state, templates = scene
    template = templates[0]
    status = compare(state, project_template(template, state.attached_file_ids, files))
    popup = ViewTemplateStatusPopup(template, status, state, files, bar)
    popup.popup(bar.status_button)
    assert popup.rows.count() == 2
    assert "缺通道" in popup.rows.item(0).text()
    assert "少了 A，多了 Torque" in popup.rows.item(1).text()
    assert "模板 → 当前" in popup.rows.item(1).toolTip()
    combo = popup.replacement
    assert combo.currentIndex() == -1
    assert [combo.itemData(i) for i in range(combo.count())] == ["Torque", "Speed"]
    assert "Nm → rpm" in combo.itemText(1)
    requests = QSignalSpy(popup.replace_requested)
    combo.showPopup()
    view = combo.view()
    qtbot.waitExposed(view.window())
    qtbot.mouseClick(view.viewport(), Qt.LeftButton, pos=view.visualRect(combo.model().index(1, 0)).center())
    assert list(requests) == [[status.missing[0], "Speed"]]


def test_save_marks_overwrite_and_blocks_multifile_exact_source(qtbot, scene):
    bar, files, state, templates = scene
    files["b"] = files["f"]
    state.attached_file_ids.append("b")
    state.axis_opts["x_axis"] = CustomXAxisSpec(
        mode=CHANNEL_MODE, resolver=EXACT_SOURCE, source_fid="f", channel="Speed",
    ).to_axis_opts()
    dialog = ViewTemplateSaveDialog(templates, state, files, bar)
    qtbot.addWidget(dialog)
    dialog.show()
    assert not dialog.save_button.isEnabled()
    assert not dialog.checks["x"].isEnabled() and not dialog.keep().x
    assert not dialog.keep().y and dialog.keep().filter and dialog.keep().layout
    dialog.name_edit.setText("base")
    assert dialog.save_button.text() == "覆盖同名模板"
    assert "替换" in dialog.hint.text()
    dialog.name_edit.setText("Other")
    assert dialog.save_button.text() == "保存"


@pytest.mark.parametrize("other, checked, warn", [
    (("A", "Torque"), ("A",), True),
    (("Torque",), ("Torque",), False),
    (("B",), ("B",), False),
    (("Torque",), (), True),
])
def test_save_warns_only_if_reprojection_changes_selection(qtbot, scene, other, checked, warn):
    from PyQt5.QtWidgets import QLabel

    bar, files, state, templates = scene
    files["b"] = SimpleNamespace(get_signal_channels=lambda: other, get_prefixed_channel=str)
    state.attached_file_ids.append("b")
    state.checked.extend(("b", name) for name in checked)
    dialog = ViewTemplateSaveDialog(templates, state, files, bar, name="Base")
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.save_button.isEnabled()
    assert "替换" in dialog.hint.text()
    assert any(
        "按通道名" in label.text() and label.isVisible()
        for label in dialog.findChildren(QLabel)
    ) == warn


def test_save_long_local_name_without_silent_truncation(qtbot, scene):
    bar, files, state, templates = scene
    name = "超长测试名称" * 18
    dialog = ViewTemplateSaveDialog(templates, state, files, bar, name=name)
    qtbot.addWidget(dialog)
    assert dialog.name() == name


def test_difference_summary_and_full_detail_visible_in_narrow_popup(qtbot, scene):
    from mf4_analyzer.ui.view_template import TemplateStatus, TemplateDifference

    bar, files, state, templates = scene
    expected, actual = "旧" * 90, "新" * 96
    summary = f"少了 {expected}，多了 {actual}"
    diff = TemplateDifference("通道", expected, actual, summary=summary)
    popup = ViewTemplateStatusPopup(templates[0], TemplateStatus((), (diff,)), state, files, bar)
    popup.popup(bar.status_button)
    row = popup.rows.item(0)
    assert "少了" in row.text()
    assert expected in row.toolTip() and actual in row.toolTip()
    assert popup.frameGeometry().width() < 500
    assert not popup.rows.horizontalScrollBar().isVisible()
    popup.close()
