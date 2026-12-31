from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from PyQt5.QtCore import QEvent, QPoint, QRect, Qt
from PyQt5.QtGui import QKeyEvent
from PyQt5.QtWidgets import (
    QApplication,
    QDialog,
    QLabel,
    QPushButton,
    QScrollArea,
    QWidget,
)

from mf4_analyzer.ui.view_state import ViewState
from mf4_analyzer.ui.view_template import (
    CHANNELS_ONLY, TemplateChannel, ViewTemplate, KeepFlags, TemplateXAxis,
)
from mf4_analyzer.ui.view_template_preview import PreviewCurve, TemplatePreview
from mf4_analyzer.ui.view_template_transfer import parse_transfer, serialize_transfer
from mf4_analyzer.ui_kit.control_style import CONTROL_HEIGHTS
from mf4_analyzer.ui_kit.dialog_geometry import (
    SCREEN_MARGIN,
    FrameInsets,
    IntRect,
    as_rect,
)
from mf4_analyzer.ui.widgets.pill_switch import PillSwitch
from mf4_analyzer.ui.widgets.view_template_manager import ViewTemplateManagerDialog
from mf4_analyzer.ui.widgets.view_template_thumb import TemplateThumb


def _config(config_id, name, channels, units=None, updated="2026-07-21T10:00:00+00:00"):
    return ViewTemplate(
        config_id, name,
        tuple(TemplateChannel(ch, (units or {}).get(ch, "")) for ch in channels),
        CHANNELS_ONLY, updated_at=updated,
    )


def _names(template):
    return tuple(row.name for row in template.channels)


def _searchable_configs():
    channels = ("EPS_CRC", "Torque", *(f"Signal{i}" for i in range(11)))
    return [_config("drive", "动力分析", channels)] + [
        _config(f"other{i}", f"温度 {i}", ("Temp",)) for i in range(5)
    ]


def _action(dialog, label):
    action, = (a for a in dialog.btn_more.menu().actions() if a.text() == label)
    assert action.isEnabled()
    action.trigger()


def _remove_button(table, index):
    return table.cellWidget(index, 4)


def _detail(dialog, row, kind):
    """A widget on the second line of a channel name, if the row has one."""
    host = dialog.channel_table.cellWidget(row, 0)
    return host.findChild(QWidget, f"viewTemplateHtml{kind}") if host else None


def _dialog(qtbot, configs, selected_id=None, checked=None, default_id=None, **kwargs):
    units = checked or {"EPS_CRC": "", "Torque": "Nm"}
    files = {"fid": SimpleNamespace(
        get_signal_channels=lambda: list(units), channel_units=units, get_prefixed_channel=str,
    )}
    state = ViewState("View", "", ["fid"], [("fid", name) for name in units])
    dialog = ViewTemplateManagerDialog(
        configs, default_id, state, files, selected_id=selected_id, **kwargs,
        id_factory=iter(("new-1", "new-2", "new-3", "new-4", "new-5")).__next__,
    )
    qtbot.addWidget(dialog)
    # Dirty dialogs must not open a live modal during test teardown.
    dialog._confirm_discard_changes = lambda: True
    dialog.show()
    return dialog


def _patch_available_work_area(monkeypatch, width, height, *, insets=None):
    monkeypatch.setattr(
        "mf4_analyzer.ui_kit.dialog_geometry.resolve_available_rect",
        lambda **_kwargs: IntRect(0, 0, int(width), int(height)),
    )
    frame = insets if insets is not None else FrameInsets()
    monkeypatch.setattr(
        "mf4_analyzer.ui_kit.dialog_geometry.frame_insets_of",
        lambda _widget: frame,
    )


def _widget_rect_in(host, widget):
    top_left = widget.mapTo(host, QPoint(0, 0))
    return QRect(top_left, widget.size())


def _assert_frame_in_safe_area(widget, available: IntRect):
    safe = available.adjusted(
        SCREEN_MARGIN, SCREEN_MARGIN, -SCREEN_MARGIN, -SCREEN_MARGIN
    )
    frame = as_rect(widget.frameGeometry())
    assert safe.contains_rect(frame), f"{frame} not in safe {safe}"
    assert widget.width() <= available.width - 2 * SCREEN_MARGIN
    assert widget.height() <= available.height - 2 * SCREEN_MARGIN


def test_sidebar_and_detail_describe_the_active_template(qtbot):
    from mf4_analyzer.ui.widgets.view_template_manager import _display_updated

    config = _config("drive", "动力分析", ("EPS_CRC", "Missing", "Torque"), {"Torque": "Nm"})
    dialog = _dialog(qtbot, [config], "drive")
    row = dialog.config_row_widget("drive")
    assert dialog.sidebar.width() == 224
    assert row.accessibleName() == "动力分析"
    assert row.meta_label.text() == "3 个通道"
    small = row.findChild(TemplateThumb)
    assert (small.width(), small.height()) == (62, 38)
    assert dialog.name_edit.text() == config.name
    assert _display_updated(config.updated_at) in dialog.name_edit.toolTip()
    assert dialog.channel_table.columnCount() == 5
    assert dialog.channel_table.item(0, 0).text() == "EPS_CRC"
    assert _detail(dialog, 0, "Absent") is None
    assert dialog.channel_table.item(0, 1).text() == ""
    assert _detail(dialog, 1, "Absent").text() == "当前文件没有"
    assert dialog.channel_table.item(2, 1).text() == "Nm"
    assert "缺 1 个" in dialog.match_chip.text()
    assert set(dialog.checks) == {"x", "filter", "layout", "y"}
    assert all(isinstance(switch, PillSwitch) for switch in dialog.checks.values())
    assert dialog.btn_cancel.text() == "取消"
    assert dialog.btn_save.text() == "保存"
    assert not dialog.btn_save.isEnabled()


def test_normal_config_switch_clears_channel_filter(qtbot):
    dialog = _dialog(qtbot, _searchable_configs(), "drive")
    assert dialog.config_search.isVisible() and dialog.channel_search.isVisible()
    dialog.channel_search.setText("Torque")
    assert dialog.channel_table.rowCount() == 1
    dialog._on_config_row_clicked("other0")
    assert dialog.active_config_id == "other0"
    assert dialog.channel_search.text() == ""
    assert not dialog.channel_search.isVisible()
    assert dialog.name_edit.text() == "温度 0"
    assert dialog.channel_table.item(0, 0).text() == "Temp"


def test_search_fields_hidden_at_five_templates_and_twelve_channels(qtbot):
    configs = _searchable_configs()[:5]
    configs[0] = replace(configs[0], channels=configs[0].channels[:12])
    dialog = _dialog(qtbot, configs)
    assert not dialog.config_search.isVisible()
    assert not dialog.channel_search.isVisible()


@pytest.mark.parametrize("search_name", ["config_search", "channel_search"])
def test_empty_search_escape_rejects_manager(qapp, qtbot, search_name):
    from PyQt5.QtTest import QSignalSpy

    dialog = _dialog(qtbot, _searchable_configs(), "drive")
    search = getattr(dialog, search_name)
    assert search.isVisible()
    search.setFocus(Qt.OtherFocusReason)
    qapp.processEvents()
    rejected = QSignalSpy(dialog.rejected)

    qtbot.keyClick(search, Qt.Key_Escape)
    qapp.processEvents()

    assert len(rejected) == 1
    assert dialog.result() == QDialog.Rejected
    assert not dialog.isVisible()


def test_settings_and_alias_edits_preserve_the_auto_template(qtbot):
    config = ViewTemplate(
        "drive", "动力分析", (TemplateChannel("EPS_CRC", also=("CRC",)),),
        KeepFlags(x=True, filter=False, layout=False), x=TemplateXAxis(),
    )
    dialog = _dialog(qtbot, [config], "drive", default_id="drive")
    before = dialog._state.to_dict()
    dialog.checks["x"].click()
    assert dialog.checks["filter"].isEnabled() and not dialog.checks["filter"].isChecked()
    assert "自动" in dialog.config_row_widget("drive").meta_label.text()
    _detail(dialog, 0, "Alias").menu().actions()[0].trigger()
    dialog.btn_update.click()
    assert not dialog.drafts[0].keep.x
    assert dialog.drafts[0].x == config.x
    assert dialog.drafts[0].channels[0].also == ()
    assert _names(dialog.drafts[0]) == ("EPS_CRC", "Torque")
    assert config.channels[0].also == ("CRC",)
    with qtbot.waitSignal(dialog.save_requested) as saved:
        dialog.btn_save.click()
    assert saved.args == [dialog.drafts, "drive", {}]
    assert dialog._state.to_dict() == before
    dialog.mark_saved()
    assert not dialog.is_dirty()
    _action(dialog, "删除")
    assert dialog.default_id is None
    assert not dialog.drafts


def test_channel_add_remove_and_undo_stay_in_draft(qtbot):
    original = _config("drive", "动力分析", ("EPS_CRC", "Torque"), {"Torque": "Nm"})
    dialog = _dialog(qtbot, [original], "drive", checked={"EPS_CRC": "", "Torque": "Nm", "New": "V"})

    dialog.btn_add_current.click()
    assert _names(dialog.drafts[0]) == ("EPS_CRC", "Torque", "New")

    _remove_button(dialog.channel_table, 0).click()
    assert _names(dialog.drafts[0]) == ("Torque", "New")
    assert _names(original) == ("EPS_CRC", "Torque")
    assert dialog.toast.isVisible()
    assert dialog.toast_action.isVisible()
    dialog.toast_action.click()

    assert _names(dialog.drafts[0]) == ("EPS_CRC", "Torque", "New")


def test_new_copy_rename_and_delete_are_draft_only(qtbot):
    dialog = _dialog(
        qtbot,
        [_config("drive", "动力分析", ("EPS_CRC",)), _config("thermal", "温度", ("Temp",))],
        "drive",
    )

    dialog.btn_new.click()
    assert dialog.active_config_id == "new-1"
    assert dialog.drafts[0].name == "未命名模板"
    assert _names(dialog.drafts[0]) == ("EPS_CRC", "Torque")
    assert dialog._rename_active_to("转向基础") is True
    _action(dialog, "复制")
    assert dialog.drafts[0].name == "转向基础 副本"

    _action(dialog, "删除")
    assert [config.name for config in dialog.drafts] == ["转向基础", "动力分析", "温度"]
    assert dialog.is_dirty() is True
    assert dialog.toast_action.isVisible()
    dialog.toast_action.click()
    assert dialog.drafts[0].name == "转向基础 副本"


def test_import_export_and_one_save_signal_use_current_draft(qtbot):
    dialog = _dialog(qtbot, [_config("drive", "动力分析", ("EPS_CRC",))], "drive")
    imported = _config("incoming", "转向基础", ("Torque",), {"Torque": "Nm"})

    result = dialog.import_payload(serialize_transfer([imported]), conflict_mode="keep")

    assert result.imported_count == 1
    assert [config.name for config in dialog.drafts] == ["动力分析", "转向基础"]
    assert b'"config_id"' not in dialog.export_payload(current_only=False)
    with qtbot.waitSignal(dialog.save_requested, timeout=200) as saved:
        dialog.btn_save.click()
    assert [item.name for item in saved.args[0]] == ["动力分析", "转向基础"]


def test_import_preview_exposes_file_conflict_and_two_counts(qtbot):
    dialog = _dialog(qtbot, [_config("drive", "动力分析", ("EPS_CRC",))], "drive")
    incoming = _config("incoming", "动力分析", ("Torque",), {"Torque": "Nm"})

    preview, conflict_mode = dialog._build_import_preview_dialog(
        "shared.tracelab-config.json", parse_transfer(serialize_transfer([incoming]))
    )
    qtbot.addWidget(preview)

    assert conflict_mode.currentData() == "keep"
    labels = [label.text() for label in preview.findChildren(QLabel)]
    assert any("shared.tracelab-config.json" in label for label in labels)
    assert any("1 个同名模板" in label for label in labels)
    assert labels.count("1") == 2
    assert [conflict_mode.itemData(i) for i in range(conflict_mode.count())] == ["keep", "replace", "skip"]


def test_empty_draft_config_cannot_emit_save_and_uses_toast_feedback(qtbot):
    dialog = _dialog(qtbot, [_config("drive", "动力分析", ("EPS_CRC",))], "drive")
    _remove_button(dialog.channel_table, 0).click()

    with qtbot.assertNotEmitted(dialog.save_requested):
        dialog.btn_save.click()
    assert "没有通道" in dialog.toast_text.text()


def test_dirty_reject_uses_one_confirm_seam(qtbot, monkeypatch):
    dialog = _dialog(qtbot, [_config("drive", "动力分析", ("EPS_CRC",))], "drive")
    dialog.btn_new.click()
    monkeypatch.setattr(dialog, "_confirm_discard_changes", lambda: False)

    dialog.reject()
    assert dialog.isVisible()

    monkeypatch.setattr(dialog, "_confirm_discard_changes", lambda: True)
    dialog.reject()
    assert not dialog.isVisible()


def test_manager_default_geometry_and_responsive_thumbnail(qtbot, monkeypatch, qapp):
    _patch_available_work_area(monkeypatch, 1920, 1080)
    dialog = _dialog(qtbot, _searchable_configs(), "drive")
    qtbot.waitExposed(dialog)
    qapp.processEvents()
    assert (dialog.width(), dialog.height()) == (760, 540)
    assert dialog.sidebar.width() == 224
    assert dialog.thumb.isVisible()
    assert (dialog.thumb.width(), dialog.thumb.height()) == (300, 168)
    dialog.resize(940, 680)
    qapp.processEvents()
    assert (dialog.thumb.width(), dialog.thumb.height()) == (300, 168)
    dialog.resize(720, 420)
    qapp.processEvents()
    assert (dialog.thumb.width(), dialog.thumb.height()) == (240, 134)
    thumb = _widget_rect_in(dialog, dialog.thumb)
    for switch in dialog.checks.values():
        assert switch.isVisible()
        assert not thumb.intersects(_widget_rect_in(dialog, switch))


@pytest.mark.parametrize("work", [(1280, 720), (800, 600), (760, 540), (720, 420), (640, 360)])
def test_manager_fits_compact_work_area_with_visible_actions(qtbot, monkeypatch, qapp, work):
    width, height = work
    _patch_available_work_area(monkeypatch, width, height)
    dialog = _dialog(qtbot, _searchable_configs(), "drive")
    qtbot.waitExposed(dialog)
    qapp.processEvents()

    available = IntRect(0, 0, width, height)
    _assert_frame_in_safe_area(dialog, available)
    assert dialog.minimumWidth() <= dialog.width()
    assert dialog.minimumHeight() <= dialog.height()
    assert isinstance(dialog.body_scroll, QScrollArea)
    assert dialog.channel_table.verticalScrollBarPolicy() != Qt.ScrollBarAlwaysOff
    assert dialog.config_scroll is not None

    rects = []
    for button in (dialog.btn_new, dialog.btn_import, dialog.btn_cancel, dialog.btn_save):
        assert button.isVisible()
        rect = _widget_rect_in(dialog, button)
        assert dialog.rect().contains(rect)
        assert rect.height() == CONTROL_HEIGHTS["base"]
        assert rect.width() >= button.fontMetrics().horizontalAdvance(button.text())
        assert all(not rect.intersects(other) for other in rects)
        rects.append(rect)


def test_inline_dialogs_fit_injected_compact_budget(qtbot, monkeypatch, qapp):
    _patch_available_work_area(monkeypatch, 640, 360)
    dialog = _dialog(
        qtbot,
        [_config("drive", "动力分析", ("EPS_CRC", "Torque"))],
        "drive",
    )
    qtbot.waitExposed(dialog)
    qapp.processEvents()
    available = IntRect(0, 0, 640, 360)
    incoming = _config("incoming", "动力分析", ("Torque",), {"Torque": "Nm"})

    preview, combo = dialog._build_import_preview_dialog(
        "shared.tracelab-config.json", parse_transfer(serialize_transfer([incoming]))
    )
    qtbot.addWidget(preview)
    preview.show()
    qtbot.waitExposed(preview)
    qapp.processEvents()
    _assert_frame_in_safe_area(preview, available)
    assert preview.minimumWidth() <= preview.width() <= 640 - 2 * SCREEN_MARGIN
    import_confirm = next(
        btn for btn in preview.findChildren(QPushButton) if btn.text() == "导入模板"
    )
    import_cancel = next(
        btn for btn in preview.findChildren(QPushButton) if btn.text() == "取消"
    )
    _assert_unique_default(preview, import_confirm)
    assert preview.rect().contains(_widget_rect_in(preview, import_confirm))
    assert preview.rect().contains(_widget_rect_in(preview, import_cancel))
    assert combo.currentData() == "keep"

    discard = dialog._build_discard_dialog()
    qtbot.addWidget(discard)
    discard.show()
    qtbot.waitExposed(discard)
    qapp.processEvents()
    _assert_frame_in_safe_area(discard, available)
    keep = next(btn for btn in discard.findChildren(QPushButton) if btn.text() == "继续编辑")
    abandon = next(btn for btn in discard.findChildren(QPushButton) if btn.text() == "放弃修改")
    _assert_unique_default(discard, keep)
    assert not abandon.isDefault()
    assert abandon.autoDefault() is False
    assert discard.rect().contains(_widget_rect_in(discard, keep))
    assert discard.rect().contains(_widget_rect_in(discard, abandon))


def test_manager_ordinary_controls_render_on_base_track_with_production_qss(qapp, qtbot):
    from mf4_analyzer.ui_kit import load_stylesheet

    previous = qapp.styleSheet()
    load_stylesheet(qapp)
    try:
        dialog = _dialog(qtbot, _searchable_configs(), "drive")
        qtbot.waitExposed(dialog)
        qapp.processEvents()
        controls = {
            "import": dialog.btn_import,
            "new": dialog.btn_new,
            "update": dialog.btn_update,
            "add": dialog.btn_add_current,
            "cancel": dialog.btn_cancel,
            "save": dialog.btn_save,
            "config search": dialog.config_search,
            "channel search": dialog.channel_search,
        }
        assert {name: control.height() for name, control in controls.items()} == {
            name: CONTROL_HEIGHTS["base"] for name in controls
        }
    finally:
        qapp.setStyleSheet(previous)


def test_manager_search_icons_stay_transparent_chips_under_qss(qapp, qtbot):
    """Dialog-wide QToolButton chrome must not paint white pills in SearchField."""
    from mf4_analyzer.ui_kit import load_stylesheet

    previous = qapp.styleSheet()
    load_stylesheet(qapp)
    try:
        dialog = _dialog(qtbot, _searchable_configs(), "drive")
        qtbot.waitExposed(dialog)
        qapp.processEvents()

        for field in (dialog.config_search, dialog.channel_search):
            search = field._search_button
            clear = field._clear_button
            assert search.objectName() == "searchFieldIconButton"
            assert search.width() == 18
            assert search.height() == 18
            assert search.x() < 12
            assert not clear.isVisible()
            assert search.autoRaise()
    finally:
        qapp.setStyleSheet(previous)


def test_manager_more_menu_uses_rounded_popup_shell(qapp, qtbot):
    from PyQt5.QtCore import Qt
    from mf4_analyzer.ui_kit import load_stylesheet
    from mf4_analyzer.ui_kit.popup_shell import POPUP_SHELL_FLAGS

    previous = qapp.styleSheet()
    load_stylesheet(qapp)
    try:
        dialog = _dialog(
            qtbot,
            [_config("drive", "动力分析", ("EPS_CRC",))],
            "drive",
        )
        menu = dialog.btn_more.menu()
        assert menu is not None
        assert menu.testAttribute(Qt.WA_TranslucentBackground)
        assert (menu.windowFlags() & POPUP_SHELL_FLAGS) == POPUP_SHELL_FLAGS
        labels = [action.text() for action in menu.actions() if action.text()]
        assert labels == ["复制", "导出这个模板", "导出全部", "删除"]
    finally:
        qapp.setStyleSheet(previous)


def _assert_unique_default(dialog, confirm):
    from PyQt5.QtWidgets import QPushButton

    defaults = [btn for btn in dialog.findChildren(QPushButton) if btn.isDefault()]
    assert defaults == [confirm], (
        f"expected unique default {confirm.text()!r}, got "
        f"{[btn.text() for btn in defaults]}"
    )
    for btn in dialog.findChildren(QPushButton):
        if btn is confirm:
            continue
        assert btn.autoDefault() is False, (
            f"{btn.text()!r} must not be autoDefault when {confirm.text()!r} is default"
        )


def test_view_template_manager_has_one_explicit_save_default(qtbot):
    dialog = _dialog(
        qtbot,
        [_config("drive", "动力分析", ("EPS_CRC", "Torque"))],
        "drive",
    )
    _assert_unique_default(dialog, dialog.btn_save)
    assert dialog.btn_import.autoDefault() is False


def test_dangerous_confirmation_escape_and_return_are_safe(qapp, qtbot):
    from PyQt5.QtCore import QTimer, Qt
    from PyQt5.QtTest import QSignalSpy

    dialog = ViewTemplateManagerDialog(
        [_config("drive", "动力分析", ("EPS_CRC",))],
        selected_id="drive",
        id_factory=iter(("new-1", "new-2")).__next__,
    )
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    _action(dialog, "复制")
    qapp.processEvents()
    assert dialog.is_dirty()
    drafts_before = dialog.drafts
    save_spy = QSignalSpy(dialog.save_requested)

    for key in (Qt.Key_Escape, Qt.Key_Return):
        seen = {}

        def _inspect_and_key(target_key=key, bucket=seen):
            box = next(
                widget
                for widget in dialog.findChildren(QDialog)
                if widget.isVisible()
            )
            keep = next(
                btn for btn in box.findChildren(QPushButton) if btn.text() == "继续编辑"
            )
            discard = next(
                btn for btn in box.findChildren(QPushButton) if btn.text() == "放弃修改"
            )
            bucket["keep_default"] = keep.isDefault()
            bucket["discard_default"] = discard.isDefault()
            bucket["discard_auto"] = discard.autoDefault()
            qtbot.keyClick(box, target_key)

        QTimer.singleShot(0, _inspect_and_key)
        dialog.reject()
        qapp.processEvents()
        assert seen.get("keep_default")
        assert not seen.get("discard_default")
        assert seen.get("discard_auto") is False
        assert dialog.isVisible()
        assert dialog.is_dirty()
        assert dialog.drafts == drafts_before
        assert len(save_spy) == 0

    dialog._confirm_discard_changes = lambda: True


@pytest.mark.parametrize("trigger", ["click", Qt.Key_Return, Qt.Key_Space])
def test_select_then_delete_targets_template_and_undo_restores_channels(qapp, qtbot, trigger):
    configs = tuple(_config(name, name, ("A", "B")) for name in ("first", "middle", "last"))
    dialog = _dialog(qtbot, configs)
    qtbot.waitExposed(dialog)
    qapp.processEvents()
    row = dialog.config_row_widget("middle")
    if trigger == "click":
        qtbot.mouseClick(row, Qt.LeftButton)
    else:
        row.setFocus(Qt.TabFocusReason)
        qtbot.keyClick(row, trigger)
    qapp.processEvents()
    assert dialog.active_config_id == "middle"
    qtbot.keyClick(qapp.focusWidget(), Qt.Key_Delete)
    qapp.processEvents()
    assert dialog.drafts == (configs[0], configs[2])
    assert qapp.focusWidget() is dialog.config_row_widget("last")
    assert dialog.active_config_id == "last"
    qtbot.mouseClick(dialog.toast_action, Qt.LeftButton)
    assert dialog.drafts == configs
    assert dialog.active_config_id == "middle"


def test_initial_template_focus_then_delete_last_and_empty(qapp, qtbot):
    dialog = _dialog(qtbot, _searchable_configs()[:2], "other0")
    qtbot.waitExposed(dialog)
    qapp.processEvents()
    assert qapp.focusWidget() is dialog.config_row_widget("other0")
    qtbot.keyClick(qapp.focusWidget(), Qt.Key_Delete)
    qapp.processEvents()
    assert qapp.focusWidget() is dialog.config_row_widget("drive")
    qtbot.keyClick(qapp.focusWidget(), Qt.Key_Delete)
    qapp.processEvents()
    assert not dialog.drafts
    assert qapp.focusWidget() is dialog.btn_new


def test_delete_follows_visible_neighbour_across_search_threshold(qapp, qtbot):
    configs = _searchable_configs()
    configs[2] = replace(configs[2], name="压力", channels=(TemplateChannel("Pressure"),))
    dialog = _dialog(qtbot, configs)
    qtbot.waitExposed(dialog)
    dialog.config_search.setText("温度")
    qapp.processEvents()
    qtbot.mouseClick(dialog.config_row_widget("other0"), Qt.LeftButton)
    qapp.processEvents()
    qtbot.keyClick(qapp.focusWidget(), Qt.Key_Delete)
    qapp.processEvents()
    assert dialog.config_search.isHidden()
    assert dialog.active_config_id == "other2"
    assert qapp.focusWidget() is dialog.config_row_widget("other2")


@pytest.mark.parametrize("key", [Qt.Key_Delete, Qt.Key_Backspace])
@pytest.mark.parametrize("target", ["table", "remove"])
def test_holding_remove_only_changes_one_draft_row(qapp, qtbot, key, target):
    original = _config("drive", "动力分析", ("A", "B", "C", "D"), {"A": "V", "C": "A"})
    dialog = _dialog(qtbot, [original], "drive")
    qtbot.waitExposed(dialog)
    table = dialog.channel_table
    table.setCurrentCell(0, 0)
    focus = table if target == "table" else _remove_button(table, 0)
    focus.setFocus(Qt.TabFocusReason)
    qapp.processEvents()
    assert qapp.focusWidget() is focus
    # A key already held when focus arrives must not remove this row either.
    qapp.sendEvent(focus, QKeyEvent(QEvent.KeyPress, key, Qt.NoModifier, "", True))
    assert dialog.drafts[0] == original
    for repeat in (False, True, True):
        # Rebuilding the rows can move focus to the next row or clear it.
        qapp.sendEvent(qapp.focusWidget() or dialog, QKeyEvent(
            QEvent.KeyPress, key, Qt.NoModifier, "", repeat,
        ))
        qapp.processEvents()
    qapp.sendEvent(qapp.focusWidget() or dialog, QKeyEvent(QEvent.KeyRelease, key, Qt.NoModifier))
    assert _names(dialog.drafts[0]) == ("B", "C", "D")
    dialog.toast_action.click()
    assert dialog.drafts[0] == original
    assert table.item(0, 0).text() == "A"
    assert table.item(0, 1).text() == "V"
    table.setCurrentCell(0, 0)
    table.setFocus()
    qtbot.keyClick(table, key)
    assert _names(dialog.drafts[0]) == ("B", "C", "D")


def test_channel_search_allows_repeated_backspace(qapp, qtbot):
    original = _searchable_configs()[0]
    dialog = _dialog(qtbot, [original], "drive")
    qtbot.waitExposed(dialog)
    search = dialog.channel_search
    search.setFocus()
    search.setText("ABCD")
    for repeat in (False, True, True):
        qapp.sendEvent(search, QKeyEvent(
            QEvent.KeyPress, Qt.Key_Backspace, Qt.NoModifier, "", repeat,
        ))
    assert search.text() == "A"
    assert dialog.drafts[0] == original


def test_channel_table_delete_modifies_draft_only(qapp, qtbot):
    original = _config("drive", "动力分析", ("EPS_CRC", "Torque", "Temp"))
    dialog = _dialog(
        qtbot,
        [original, *_searchable_configs()[1:]],
        "drive",
    )
    qtbot.waitExposed(dialog)
    table = dialog.channel_table
    row = dialog.config_row_widget("drive")
    remove = _remove_button(table, 0)

    assert table.focusPolicy() & Qt.TabFocus
    assert table.selectionMode() == table.SingleSelection
    assert row is not None
    assert row.focusPolicy() & Qt.TabFocus
    assert row.accessibleName() == "动力分析"
    assert remove.focusPolicy() & Qt.TabFocus
    assert "EPS_CRC" in remove.accessibleName()
    assert _names(original) == ("EPS_CRC", "Torque", "Temp")
    assert dialog.is_dirty() is False

    table.setCurrentCell(0, 0)
    table.setFocus(Qt.TabFocusReason)
    qapp.processEvents()
    qtbot.keyClick(table, Qt.Key_Delete)
    qapp.processEvents()

    assert dialog.drafts[0].id == "drive"
    assert _names(dialog.drafts[0]) == ("Torque", "Temp")
    assert _names(original) == ("EPS_CRC", "Torque", "Temp")
    assert dialog.is_dirty() is True
    assert dialog.btn_save.isDefault()

    dialog.config_search.setFocus(Qt.TabFocusReason)
    qapp.processEvents()
    before = _names(dialog.drafts[0])
    qtbot.keyClick(dialog.config_search, Qt.Key_Delete)
    qapp.processEvents()
    assert _names(dialog.drafts[0]) == before
    assert QApplication.focusWidget() is dialog.config_search or dialog.config_search.hasFocus()


def test_unrecorded_fields_upgrade_independently_and_persist(qtbot, tmp_path):
    from PyQt5.QtCore import QSettings
    from mf4_analyzer.ui.view_state import _encode_channel_key
    from mf4_analyzer.ui.view_template_store import ViewTemplateStore

    original = ViewTemplate(
        "old", "旧模板", (TemplateChannel("T", also=("Torque",)), TemplateChannel("Missing")),
        CHANNELS_ONLY,
    )
    dialog = _dialog(qtbot, [original])
    dialog._state.ylims[_encode_channel_key(("fid", "Torque"))] = (-1.5, 2.0)
    dialog._state.plot_mode = "overlay"
    before = dialog._state.to_dict()
    for key in ("filter", "x", "layout", "y"):
        check = dialog.checks[key]
        assert check.isEnabled() and not check.isChecked()
        check.click()
        assert check.isChecked() and getattr(dialog.drafts[0].keep, key)
        assert _names(dialog.drafts[0]) == ("T", "Missing")
        assert dialog.drafts[0].channels[0].also == ("Torque",)
    assert dialog.drafts[0].channels[0].y == (-1.5, 2.0)
    assert dialog.drafts[0].layout.plot_mode == "overlay"
    assert original.keep == CHANNELS_ONLY and dialog._state.to_dict() == before
    settings = QSettings(str(tmp_path / "store.ini"), QSettings.IniFormat)
    store = ViewTemplateStore(settings)

    def commit(drafts, default, previews):
        store.commit_snapshot(drafts, default)

    dialog.save_requested.connect(commit)
    dialog.btn_save.click()
    reopened = ViewTemplateStore(settings).get("old")
    assert reopened.keep == KeepFlags(y=True)
    other = _dialog(qtbot, [reopened])
    other.checks["layout"].click()
    other.checks["layout"].click()
    assert other.drafts[0].layout == reopened.layout
    other.checks["y"].click()
    other.reject()
    assert ViewTemplateStore(settings).get("old") == reopened


def test_unavailable_field_restores_switch_and_explains(qtbot):
    original = _config("drive", "动力分析", ("Torque",))
    dialog = _dialog(qtbot, [original])
    check = dialog.checks["y"]
    assert check.isEnabled()
    check.click()
    assert not check.isChecked()
    assert not dialog.is_dirty() and dialog.drafts == (original,)
    assert dialog.toast.isVisible() and "纵轴" in dialog.toast_text.text()


def test_long_local_name_survives_rename_and_copy(qtbot):
    name = "动力分析" * 25
    dialog = _dialog(qtbot, [_config("drive", name, ("Torque",))])
    edit = dialog.name_edit
    assert edit.text() == name
    edit.setText(name + " 2")
    qtbot.keyClick(edit, Qt.Key_Return)
    assert dialog.drafts[0].name == name + " 2"
    _action(dialog, "复制")
    assert dialog.drafts[0].name.startswith(name + " 2")


def test_load_warning_survives_filter_and_edit(qtbot):
    warning = "2 个模板无法显示，版本过高。"
    dialog = ViewTemplateManagerDialog(
        _searchable_configs(), load_warning=warning,
    )
    qtbot.addWidget(dialog)
    dialog._confirm_discard_changes = lambda: True
    dialog.show()
    dialog.config_search.setText("动力")
    _action(dialog, "复制")
    dialog.toast.hide()
    assert any(
        label.text() == warning and label.isVisible()
        for label in dialog.findChildren(QLabel)
    )


def test_local_time_display_and_invalid_dates():
    from datetime import datetime
    from mf4_analyzer.ui.widgets.view_template_manager import _display_updated

    for stamp in ("2026-12-31T23:38:00+00:00", "2026-12-31T23:38:00-10:00"):
        local = datetime.fromisoformat(stamp).astimezone()
        assert _display_updated(stamp) == local.strftime("%Y-%m-%d %H:%M")
    assert _display_updated("2026-12-31T23:38:00") == "2026-12-31 23:38"
    assert _display_updated("legacy") == "legacy"


def test_active_template_reports_equal_and_different(qtbot):
    dialog = _dialog(qtbot, [
        _config("same", "相同", ("EPS_CRC", "Torque")),
        _config("diff", "不同", ("Torque",)),
    ])
    assert "一致" in dialog.match_chip.text()
    dialog._on_config_row_clicked("diff")
    assert "1 处不同" in dialog.match_chip.text()
    dialog._on_config_row_clicked("same")
    assert "一致" in dialog.match_chip.text()


@pytest.mark.parametrize("invalid", ["  ", " dive "])
def test_inline_rename_cannot_submit_blank_or_duplicate_names(qtbot, qapp, invalid):
    dialog = _dialog(qtbot, [
        _config("drive", "动力分析", ("Torque",)), _config("other", "Dive", ("Torque",)),
    ])
    dialog.checks["layout"].click()
    assert dialog.btn_save.isEnabled()
    edit = dialog.name_edit
    edit.setFocus()
    edit.setText(invalid)
    with qtbot.assertNotEmitted(dialog.save_requested):
        qtbot.keyClick(edit, Qt.Key_Return)
        assert not dialog.btn_save.isEnabled()
        assert edit.property("invalid") and dialog.name_error.isVisible()
        assert dialog.name_error.text()
        assert dialog.drafts[0].name == "动力分析"
        dialog.checks["filter"].click()
        assert edit.text() == invalid
        assert not dialog.btn_save.isEnabled()
        dialog.btn_save.click()
        edit.setText("  转向  ")
        qtbot.keyClick(edit, Qt.Key_Return)
    assert dialog.drafts[0].name == "转向"
    assert not edit.property("invalid") and not dialog.name_error.isVisible()
    assert dialog.btn_save.isEnabled()

    edit.setFocus()
    qapp.processEvents()
    edit.setText("转向 2")
    dialog.btn_cancel.setFocus()
    qapp.processEvents()
    assert dialog.drafts[0].name == "转向 2"


def _recorded():
    return ViewTemplate(
        "drive", "动力分析", (TemplateChannel("EPS_CRC"), TemplateChannel("Torque", "Nm")),
        KeepFlags(filter=False, layout=False), x=TemplateXAxis(),
    )


def _shape(points):
    return TemplatePreview(("time", ""), (PreviewCurve("Torque", bytes(points)),))


def test_cancel_does_not_commit_new_updated_or_copied_previews(qtbot):
    original = _recorded()
    old = _shape([0, 0, 254, 254])
    current = _shape([0, 254, 254, 0])
    cache = {original.id: old}
    dialog = _dialog(qtbot, [original], previews=cache, capture_preview=lambda template: current)
    with qtbot.assertNotEmitted(dialog.save_requested):
        dialog.btn_update.click()
        assert dialog.thumb._preview == current
        _action(dialog, "复制")
        assert dialog.thumb._preview == current
        _action(dialog, "删除")
        dialog.toast_action.click()
        assert dialog.thumb._preview == current
        dialog.btn_new.click()
        assert dialog.thumb._preview == current
        dialog.btn_cancel.click()
    assert not dialog.isVisible()
    assert cache == {original.id: old}


def test_preview_only_update_and_undo_delete_persist_on_save(qtbot):
    original = _recorded()
    old = _shape([0, 0, 254, 254])
    new = _shape([0, 254, 254, 0])
    cache = {original.id: old}
    dialog = _dialog(qtbot, [original], default_id=original.id, previews=cache, capture_preview=lambda template: new)
    assert dialog.thumb._preview == old
    dialog.btn_update.click()
    assert dialog.drafts == (original,)
    assert dialog.is_dirty() and dialog.btn_save.isEnabled()
    _action(dialog, "复制")
    copy_id = dialog.active_config_id
    _action(dialog, "删除")
    dialog.toast_action.click()
    assert dialog.active_config_id == copy_id and dialog.thumb._preview == new
    dialog.btn_new.click()
    new_id = dialog.active_config_id
    with qtbot.waitSignal(dialog.save_requested, timeout=200) as saved:
        dialog.btn_save.click()
    assert saved.args == [dialog.drafts, original.id, {original.id: new, copy_id: new, new_id: new}]
    assert cache == {original.id: old}
    dialog.mark_saved()
    assert not dialog.is_dirty()
    assert not dialog.btn_save.isEnabled()


def test_delete_and_undo_preserve_default_and_preview(qtbot):
    original = _recorded()
    old = _shape([0, 0, 254, 254])
    dialog = _dialog(qtbot, [original], default_id=original.id, previews={original.id: old})
    _action(dialog, "删除")
    assert not dialog.drafts and dialog.default_id is None
    dialog.toast_action.click()
    assert dialog.drafts == (original,) and dialog.default_id == original.id
    assert dialog.thumb._preview == old
    assert not dialog.is_dirty() and not dialog.btn_save.isEnabled()
    dialog.checks["x"].click()
    with qtbot.waitSignal(dialog.save_requested, timeout=200) as saved:
        dialog.btn_save.click()
    assert saved.args[1:] == [original.id, {}]


def test_export_omits_preview_and_replace_import_discards_old_shape(qtbot):
    original = _recorded()
    old = _shape([0, 0, 254, 254])
    cache = {original.id: old}
    dialog = _dialog(qtbot, [original], previews=cache)
    for current_only in (True, False):
        payload = dialog.export_payload(current_only=current_only)
        exported_at = json.loads(payload)["exported_at"]
        assert payload == serialize_transfer([original], exported_at=exported_at)
        assert b'"preview' not in payload and b'"curves"' not in payload
    incoming = replace(original, id="from-other-machine", channels=(TemplateChannel("Torque"),))
    result = dialog.import_payload(serialize_transfer([incoming]), conflict_mode="replace")
    assert result.replaced_count == 1
    assert dialog.active_config_id == original.id
    assert dialog.thumb._preview is None
    assert cache == {original.id: old}
    with qtbot.waitSignal(dialog.save_requested, timeout=200) as saved:
        dialog.btn_save.click()
    assert saved.args[2] == {original.id: None}


def test_filtered_channel_remove_targets_the_visible_name_then_undo(qtbot):
    configs = _searchable_configs()
    dialog = _dialog(qtbot, configs)
    dialog.channel_search.setText("Signal8")
    table = dialog.channel_table
    assert table.rowCount() == 1
    assert table.item(0, 0).text() == "Signal8"
    _remove_button(table, 0).click()
    assert _names(dialog.drafts[0]) == tuple(n for n in _names(configs[0]) if n != "Signal8")
    assert not dialog.channel_search.isVisible()
    assert table.rowCount() == 12
    dialog.toast_action.click()
    assert dialog.drafts == tuple(configs)
    assert dialog.channel_search.isVisible()


def test_save_button_commits_the_name_still_being_edited(qtbot, qapp):
    dialog = _dialog(qtbot, [_recorded()])
    dialog.name_edit.setFocus()
    qapp.processEvents()
    dialog.name_edit.selectAll()
    qtbot.keyClicks(dialog.name_edit, "Review")
    assert dialog.btn_save.isEnabled()
    with qtbot.waitSignal(dialog.save_requested, timeout=200) as saved:
        qtbot.mouseClick(dialog.btn_save, Qt.LeftButton)
    assert saved.args[0][0].name == "Review"


def test_no_view_explains_why_update_is_unavailable(qtbot):
    dialog = ViewTemplateManagerDialog([_recorded()])
    qtbot.addWidget(dialog)
    dialog.show()
    assert not dialog.btn_new.isEnabled()
    assert not dialog.btn_update.isEnabled()
    assert "View" in dialog.match_chip.text()
    assert _detail(dialog, 0, "Absent") is None


@pytest.mark.parametrize("work", [(760, 540), (720, 420)])
def test_manager_undo_and_errors_stay_in_footer(qapp, qtbot, monkeypatch, work):
    from mf4_analyzer.ui_kit import load_stylesheet

    previous = qapp.styleSheet()
    load_stylesheet(qapp)
    try:
        _patch_available_work_area(monkeypatch, *work)
        drafts = [_config("long", "长名称" * 30, ("A",)), _config("short", "短名称", ("B",))]
        dialog = _dialog(qtbot, drafts)
        qtbot.waitExposed(dialog)
        qapp.processEvents()
        original_height = dialog.body_scroll.height()
        _action(dialog, "删除")
        qapp.processEvents()
        assert dialog.body_scroll.height() == original_height
        toast = _widget_rect_in(dialog, dialog.toast)
        assert toast.left() > _widget_rect_in(dialog, dialog.btn_import).right()
        assert toast.right() < _widget_rect_in(dialog, dialog.btn_cancel).left()
        assert not toast.intersects(_widget_rect_in(dialog, dialog.body_scroll))
        assert dialog.toast.isVisible() and dialog.toast_action.isVisible()
        assert toast.contains(_widget_rect_in(dialog, dialog.toast_action))
        assert drafts[0].name in dialog.toast_text.toolTip()
        qtbot.mouseClick(dialog.toast_action, Qt.LeftButton)
        assert dialog.drafts == tuple(drafts)
        dialog.set_error("保存失败")
        assert dialog.toast.isVisible() and not dialog._toast_timer.isActive()
        dialog.checks["layout"].click()
        assert not dialog.toast.isVisible()
    finally:
        qapp.setStyleSheet(previous)


def test_empty_library_hides_controls_until_created(qtbot, qapp):
    dialog = _dialog(qtbot, [])
    qtbot.waitExposed(dialog)
    labels = {label.text() for label in dialog.findChildren(QLabel) if label.isVisible()}
    assert {"还没有模板", "在左下角新建，或导入模板文件"} <= labels
    assert not any(box.isVisible() for box in dialog.checks.values())
    assert not dialog.btn_more.isVisible() and not dialog.btn_update.isVisible()
    dialog.btn_new.click()
    qapp.processEvents()
    assert all(box.isVisible() for box in dialog.checks.values())
    assert dialog.btn_more.isVisible() and dialog.btn_update.isVisible()


def test_no_search_hits_keep_active_template_details(qtbot, qapp):
    dialog = _dialog(qtbot, _searchable_configs())
    dialog.config_search.setText("no hits")
    qapp.processEvents()
    assert any(label.isVisible() and label.text() == "没有匹配的模板"
               for label in dialog.sidebar.findChildren(QLabel))
    assert dialog.name_edit.isVisible() and dialog.name_edit.text() == "动力分析"
    assert all(box.isVisible() for box in dialog.checks.values())


def test_alias_counts_fit_and_menu_retains_full_names(qtbot, qapp):
    aliases = ("LongSteeringTorqueName_A", "LongSteeringTorqueName_B")
    template = ViewTemplate("a", "A", (TemplateChannel("Torque", also=aliases),),
                            x=TemplateXAxis("channel", "Angle", also=("LongAngleA", "LongAngleB")))
    dialog = _dialog(qtbot, [template])
    qtbot.waitExposed(dialog)
    qapp.processEvents()
    for button, names, text in ((dialog.x_alias, template.x.also, "横坐标也认 2 个"),
                                (_detail(dialog, 0, "Alias"), aliases, "也认 2 个")):
        assert button.text() == text
        assert button.width() >= button.sizeHint().width()
        assert [action.text() for action in button.menu().actions()] == [f"去掉 {n}" for n in names]
