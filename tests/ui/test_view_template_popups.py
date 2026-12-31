"""Menu, status and save UI use the same time View projection as Apply."""
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QInputMethodEvent
from PyQt5.QtTest import QSignalSpy
from PyQt5.QtWidgets import QLabel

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
    templates.extend(replace(templates[0], id=str(i), name=str(i)) for i in range(4, 6))
    state.template_link = {"id": "0", "name": "Base"}
    menu = ViewTemplateMenu(templates, "0", state, files, bar)
    menu.popup(bar.menu_button)
    qtbot.waitExposed(menu)
    qapp.processEvents()
    assert menu.search.hasFocus()
    assert menu.width() == 320
    assert qapp.primaryScreen().availableGeometry().contains(menu.frameGeometry())
    assert not menu.rows.verticalScrollBar().isVisible()
    assert "缺 1 个" in menu.rows.model().item(0).text()
    assert menu.rows.model().item(0).data(Qt.UserRole + 1)[0]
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
    assert menu.rows.currentIndex().row() == 1
    qtbot.keyClick(menu.search, Qt.Key_Up)
    assert menu.rows.currentIndex().row() == 0
    menu.search.setText("nonexistent")
    qtbot.keyClick(menu.search, Qt.Key_Return)
    assert menu.isVisible() and not requests
    menu.search.setText("SHI")
    qtbot.keyClick(menu.search, Qt.Key_Return)
    assert list(requests) == [["2"]]
    assert not menu.isVisible()


def test_menu_auto_control_survives_search_without_an_open_file(scene, qapp, qtbot):
    bar, _, state, templates = scene
    templates.extend(replace(templates[0], id=str(i), name=str(i)) for i in range(4, 8))
    menu = ViewTemplateMenu(templates, "2", state, {}, bar)
    menu.popup(bar.menu_button)
    qtbot.waitExposed(menu)
    requests = QSignalSpy(menu.apply_requested)
    changes = QSignalSpy(menu.auto_requested)
    menu.search.setText("Shift")
    qapp.processEvents()
    index = menu.rows.model().index(0, 0)
    assert not index.flags() & Qt.ItemIsEnabled
    check = menu.rows.indexWidget(index)
    row = menu.rows.visualRect(index)
    assert check.isChecked() and check.isEnabled()
    assert row.contains(check.geometry()) and check.x() > row.center().x()
    assert menu.rows.viewport().childAt(check.geometry().center()) is check
    qtbot.mouseClick(check, Qt.LeftButton)
    assert not requests and list(changes) == [[None]]
    assert not menu.isVisible()


def test_empty_menu_points_to_save_on_rail(scene, qtbot):
    bar, files, state, _ = scene
    bar.set_context(None, None, can_save=True)
    menu = ViewTemplateMenu([], None, state, files, bar)
    menu.popup(bar.menu_button)
    qtbot.waitExposed(menu)
    assert bar.status_button.text() in menu.rows.model().item(0).text()
    assert not menu.multi_button.isEnabled()
    qtbot.keyClick(menu.rows, Qt.Key_Escape)
    with qtbot.waitSignal(bar.status_requested):
        bar.status_button.click()


def test_click_applies_once_and_empty_source_cannot_apply(qtbot, scene):
    bar, files, state, templates = scene
    menu = ViewTemplateMenu(templates, None, state, files, bar)
    menu.popup(bar.menu_button)
    requests = QSignalSpy(menu.apply_requested)
    qtbot.mouseClick(menu.rows.viewport(), Qt.LeftButton, pos=menu.rows.visualRect(menu.rows.model().index(1, 0)).center())
    assert list(requests) == [["1"]]
    state.attached_file_ids.clear()
    menu = ViewTemplateMenu(templates, None, state, files, bar)
    menu.popup(bar.menu_button)
    assert not menu.rows.model().item(0).flags() & Qt.ItemIsEnabled
    assert "先打开文件" in menu.rows.model().item(0).text()
    requests = QSignalSpy(menu.apply_requested)
    qtbot.keyClick(menu.rows, Qt.Key_Return)
    qtbot.keyClick(menu.rows, Qt.Key_Escape)
    assert not requests and not menu.isVisible()


def test_missing_and_differences_with_explicit_alias_pick(qtbot, scene):
    bar, files, state, templates = scene
    template = templates[0]
    status = compare(state, project_template(template, state.attached_file_ids, files))
    popup = ViewTemplateStatusPopup(template, status, state, files, bar)
    popup.popup(bar.status_button)
    labels = [label.text() for label in popup.findChildren(QLabel)]
    assert "− A" in labels and "+ Torque" in labels
    assert popup.restore.isEnabled()
    combo, = popup.replacements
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
    assert dialog.save_button.text() == "替换"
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
    expected, actual = "MotorTorque", "SteeringAngle"
    diff = TemplateDifference("通道", expected, actual, removed=(expected,), added=(actual,))
    popup = ViewTemplateStatusPopup(templates[0], TemplateStatus((), (diff,)), state, files, bar)
    popup.popup(bar.status_button)
    qtbot.waitExposed(popup)
    labels = [row.text() for row in popup.findChildren(QLabel)]
    assert "− MotorTorque" in labels and "+ SteeringAngle" in labels
    assert popup.width() == 424 and not popup.scroll.horizontalScrollBar().isVisible()
    popup.close()


def test_many_changes_without_drawn_data_keep_names_and_actions(scene, qtbot):
    from mf4_analyzer.ui.view_template import TemplateStatus, TemplateDifference
    from mf4_analyzer.ui.widgets.view_template_thumb import TemplateThumb

    bar, files, state, templates = scene
    removed = tuple(f"Removed_{i}" for i in range(30))
    added = tuple(f"Added_{i}" for i in range(30))
    diff = TemplateDifference("通道", "", "", removed=removed, added=added)
    template = replace(templates[0], channels=tuple(TemplateChannel(n) for n in removed))
    current = replace(template, channels=tuple(TemplateChannel(n) for n in added))
    popup = ViewTemplateStatusPopup(template, TemplateStatus((), (diff,)), state, files, bar,
                                    current=current)
    popup.popup(bar.status_button)
    qtbot.waitExposed(popup)
    assert len(popup.findChildren(TemplateThumb)) == 2
    for role, names in (("viewTemplateRemoved", removed), ("viewTemplateAdded", added)):
        rows = popup.findChildren(QLabel, role)
        assert len(rows) == 3 and "等 30 个" in rows[-1].text()
        assert names[-1] in rows[-1].toolTip()
    assert popup.rect().contains(popup.restore.geometry())
    popup.close()


@pytest.mark.parametrize("count", [1, 5, 30])
def test_missing_rows_scroll_and_prioritize_x(scene, qtbot, count):
    from mf4_analyzer.ui.view_template import MissingChannel, TemplateStatus
    bar, files, state, templates = scene
    rows = tuple(MissingChannel("f", str(i), is_x=i == count-1) for i in range(count))
    popup = ViewTemplateStatusPopup(templates[0], TemplateStatus(rows), state, files, bar)
    popup.popup(bar.status_button)
    qtbot.waitExposed(popup)
    assert len(popup.replacements) == count
    assert str(count-1) in popup.replacements[0].accessibleName()
    for combo in popup.replacements:
        assert combo.parentWidget().rect().contains(combo.geometry())
    assert any("横坐标没有换" in item.text() for item in popup.findChildren(QLabel))
    assert not popup.restore.isEnabled()
    if count > 4:
        assert popup.scroll.verticalScrollBar().maximum() > 0
    popup.close()


def test_menu_five_rows_focus_enabled_and_preserve_full_name(scene, qtbot):
    bar, files, state, templates = scene
    templates.insert(0, replace(templates[0], id="missing", channels=(TemplateChannel("Z"),)))
    templates[1] = replace(templates[1], name="完整的名称" * 40, channels=(TemplateChannel("A"),))
    menu = ViewTemplateMenu(templates, "0", state, files, bar)
    menu.popup(bar.menu_button)
    qtbot.waitExposed(menu)
    assert menu.search.isHidden() and menu.rows.hasFocus()
    assert menu.rows.currentIndex().row() == 1
    assert "没有匹配通道" in menu.rows.model().item(0).toolTip()
    assert templates[1].name in menu.rows.currentIndex().data(Qt.ToolTipRole)
    assert "自动" in menu.rows.currentIndex().data()
    requests = QSignalSpy(menu.apply_requested)
    qtbot.keyClick(menu.rows, Qt.Key_Return)
    assert list(requests) == [["0"]]


def test_save_axis_toggle_repaints_without_resampling(scene, qtbot, qapp):
    from mf4_analyzer.ui.view_template_preview import PreviewCurve, TemplatePreview
    bar, files, state, templates = scene
    preview = TemplatePreview(("time", ""), (PreviewCurve("Torque", bytes([0, 0, 254, 254])),))
    dialog = ViewTemplateSaveDialog(templates, state, files, bar, previews=(preview, preview, {}))
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    assert dialog.width() == 560 and dialog.height() < 720
    qapp.processEvents()
    assert dialog.name_edit.hasFocus(), (dialog.focusWidget(), qapp.focusWidget(), qapp.activeWindow())
    before = dialog.thumb.grab().toImage()
    dialog.checks["x"].click()
    assert dialog.thumb.toolTip() == "横坐标随当前 View"
    assert dialog.thumb.grab().toImage() != before
    dialog.checks["x"].click()
    assert dialog.thumb.grab().toImage() == before


def test_alias_comparison_keeps_one_legend_entry_and_distinguishes_empty_plots(scene, qtbot):
    from mf4_analyzer.ui.view_template import TemplateStatus, TemplateXAxis
    from mf4_analyzer.ui.widgets.view_template_thumb import TemplateLegend, TemplateThumb

    bar, files, state, templates = scene
    template = ViewTemplate("saved", "Torque", (TemplateChannel("T", also=("Torque",)),),
                            x=TemplateXAxis())
    current = replace(template, channels=(TemplateChannel("Torque"),))
    popup = ViewTemplateStatusPopup(template, TemplateStatus(), state, files, bar, current=current,
                                    colors={"Torque": "green"})
    popup.popup(bar.status_button)
    qtbot.waitExposed(popup)
    legend = popup.findChild(TemplateLegend)
    assert list(legend._colors) == ["T"]
    assert "图上是 Torque" in legend.toolTip()
    saved, now = popup.findChildren(TemplateThumb)
    assert saved._colors["T"] == now._colors["Torque"] == "green"
    assert saved.toolTip() == "套用一次后显示真实曲线"
    assert now.toolTip() == "当前图还没画完"
    popup.close()

    save = ViewTemplateSaveDialog(templates, state, files, bar)
    qtbot.addWidget(save)
    assert save.thumb.toolTip() == "当前图还没画完"
    save.checks["x"].click()
    assert save.thumb.toolTip() == "横坐标随当前 View"


@pytest.mark.parametrize("theme", ["precision_light", "graphite"])
def test_status_popup_aligns_footer_and_thumbnails(scene, qapp, qtbot, theme):
    from PyQt5.QtCore import QPoint
    from PyQt5.QtWidgets import QPushButton
    from mf4_analyzer.ui.view_template import TemplateStatus, TemplateDifference
    from mf4_analyzer.ui.widgets.view_template_thumb import TemplateThumb
    from mf4_analyzer.ui_kit import theme_runtime
    from mf4_analyzer.ui_kit.themes.active import theme_id

    original = theme_id()
    bar, files, state, templates = scene
    try:
        theme_runtime._activate(theme)
        load_stylesheet(qapp)
        diff = TemplateDifference("通道", "A", "Torque", removed=("A",), added=("Torque",))
        popup = ViewTemplateStatusPopup(templates[0], TemplateStatus((), (diff,)), state, files, bar)
        popup.popup(bar.status_button)
        qtbot.waitExposed(popup)
        qapp.processEvents()
        buttons = popup.findChildren(QPushButton)
        assert len(buttons) == 3 and {b.height() for b in buttons} == {32}
        assert [b for b in buttons if b.property("role") == "primary"] == [popup.restore]
        assert all(b.property("role") != "quiet" for b in buttons)
        heading = popup.findChild(QLabel, "viewTemplateHeading")
        left, right = popup.findChildren(TemplateThumb)
        assert abs(left.width() - right.width()) <= 1
        assert abs(left.mapTo(popup, QPoint()).x() - heading.mapTo(popup, QPoint()).x()) <= 1
        assert abs(right.geometry().right() - popup.scroll.viewport().rect().right()) <= 1
        popup.close()
    finally:
        theme_runtime._activate(original)
        load_stylesheet(qapp)


def test_status_popup_shows_changed_fields_and_unabridged_numbers(scene, qtbot, qapp):
    from mf4_analyzer.ui.view_template import TemplateStatus, TemplateDifference

    bar, files, state, templates = scene
    before, after = "-1.235e+04 ~ 9877", "-9.877e+05 ~ 1.234e+05"
    differences = (
        TemplateDifference("滤波", "低通 10 Hz", "低通 10 Hz", field="filter",
                           changes=(("阶数", "4", "2"),)),
        TemplateDifference("纵轴范围", "", "", field="y", changes=(("Torque", before, after),)),
    )
    popup = ViewTemplateStatusPopup(templates[0], TemplateStatus((), differences), state, files, bar)
    popup.panel_width = 336
    popup.popup(bar.status_button)
    qtbot.waitExposed(popup)
    qapp.processEvents()
    labels = {label.text(): label for label in popup.findChildren(QLabel) if label.isVisible()}
    for text in ("阶数", "4", "2", "Torque", before, after):
        label = labels[text]
        assert label.width() >= label.fontMetrics().horizontalAdvance(text)
        assert label.parentWidget().rect().contains(label.geometry())
    assert labels["4"].font().strikeOut() and labels[before].font().strikeOut()
    assert not labels["2"].font().strikeOut()
    assert labels["2"].x() - labels["4"].geometry().right() < 50
    assert popup.scroll.horizontalScrollBar().maximum() == 0
    assert popup.scroll.verticalScrollBar().maximum() == 0
    popup.close()


def test_save_overwrite_hint_does_not_shift_options(scene, qtbot, qapp):
    from PyQt5.QtCore import QPoint
    from PyQt5.QtWidgets import QPushButton

    bar, files, state, templates = scene
    dialog = ViewTemplateSaveDialog(templates, state, files, bar)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    qapp.processEvents()
    positions = [box.mapTo(dialog, QPoint()) for box in dialog.checks.values()]
    for name in ("Base", "Other"):
        dialog.name_edit.setText(name)
        qapp.processEvents()
        assert [box.mapTo(dialog, QPoint()) for box in dialog.checks.values()] == positions
    assert {button.height() for button in dialog.findChildren(QPushButton)} == {32}


def test_menu_action_icons_follow_disabled_text_on_theme_change(scene, qapp):
    from PyQt5.QtGui import QColor, QIcon
    from PyQt5.QtWidgets import QToolButton
    from mf4_analyzer.ui_kit import theme_runtime
    from mf4_analyzer.ui_kit.themes.active import SURFACE_COLORS, theme_id

    bar, files, state, templates = scene
    menu = ViewTemplateMenu(templates, None, state, files, bar)
    menu.popup(bar.menu_button)
    original = theme_id()
    try:
        for theme in ("graphite", "precision_light"):
            theme_runtime._activate(theme)
            load_stylesheet(qapp)
            qapp.processEvents()
            expected = QColor(SURFACE_COLORS["SURFACE_DISABLED_TEXT"])
            buttons = menu.findChildren(QToolButton, "viewTemplateAction")
            assert [b.text() for b in buttons] == ["套用到多个文件…", "管理模板…"]
            assert abs(buttons[0].width() - buttons[1].width()) <= 1
            assert all(b.width() >= b.fontMetrics().horizontalAdvance(b.text()) for b in buttons)
            for button in buttons:
                icon = button.icon()
                disabled = icon.pixmap(button.iconSize(), QIcon.Disabled).toImage()
                assert disabled != icon.pixmap(button.iconSize(), QIcon.Normal).toImage()
                pixels = (disabled.pixelColor(x, y) for x in range(disabled.width())
                          for y in range(disabled.height()))
                ink = max(pixels, key=QColor.alpha)
                assert ink.alpha() >= 200
                assert max(abs(a-b) for a, b in zip(ink.getRgb()[:3], expected.getRgb()[:3])) <= 2
    finally:
        theme_runtime._activate(original)
        load_stylesheet(qapp)
        menu.close()


def test_save_three_line_legend_fits_without_scrolling(scene, qapp, qtbot):
    from PyQt5.QtCore import QPoint
    from PyQt5.QtWidgets import QScrollArea

    bar, files, state, templates = scene
    state.checked = [("f", f"Steering_Long_Channel_Name_{i}") for i in range(33)]
    files["f"].get_signal_channels = lambda: [name for _, name in state.checked]
    dialog = ViewTemplateSaveDialog(templates, state, files, bar)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    qapp.processEvents()
    scroll = dialog.findChild(QScrollArea)
    legend = dialog.legend
    assert len(legend._colors) == 33
    assert legend.height() >= legend.heightForWidth(legend.width())
    assert scroll.viewport().rect().contains(legend.mapTo(scroll.viewport(), legend.rect().bottomRight()))
    assert scroll.verticalScrollBar().maximum() == 0


def test_menu_badge_of_the_current_template_agrees_with_the_status(qtbot, scene):
    bar, files, state, templates = scene
    files["g"] = SimpleNamespace(
        filename="other.mf4", get_prefixed_channel=str, channel_units={},
        get_signal_channels=lambda: ["Torque"],
    )
    channels = (TemplateChannel("Torque"), TemplateChannel("A"))
    current, other = (replace(row, channels=channels) for row in templates[:2])
    state = replace(state, attached_file_ids=["f", "g"], checked=[("f", "Torque"), ("f", "A")],
                    template_link={"id": current.id, "name": current.name})
    menu = ViewTemplateMenu([current, other], None, state, files, bar)
    qtbot.addWidget(menu)
    texts = [menu.rows.model().item(row).text() for row in range(2)]
    # The second row tells what applying it to every attached file would miss.
    assert "缺" not in texts[0] and "缺 1 个" in texts[1]
