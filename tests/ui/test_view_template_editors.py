"""Editing template fields by hand in the manager window."""
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PyQt5.QtCore import QEvent, QObject, QPoint, Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QWidget

from mf4_analyzer.ui.view_state import ViewState, _encode_channel_key as key, default_time_filter
from mf4_analyzer.ui.view_template import (
    CHANNELS_ONLY, KeepFlags, TemplateChannel, TemplateLayout, TemplateXAxis, ViewTemplate,
)
from mf4_analyzer.ui.view_template_preview import PreviewCurve, TemplatePreview
from mf4_analyzer.ui.widgets.view_template_editors import (
    ChoicePopup, DifferencePopup, FieldButton, FilterPopup, RangePopup,
)
from mf4_analyzer.ui.widgets.view_template_manager import ViewTemplateManagerDialog

UNITS = {"A": "Nm", "B": "Nm", "C": "rpm", "Extra": "V"}
GROUP, RANGE = 2, 3


def _template(**changes):
    value = ViewTemplate("t", "模板", (
        TemplateChannel("A", "Nm", ("Alias",), (-8., 8.)), TemplateChannel("B", "Nm", y=(0.123456789, 3.)),
        TemplateChannel("C", "rpm", y_auto=True),
    ), KeepFlags(True, True, True, True), TemplateXAxis("channel", "C", ("RPM",), "rpm"),
        dict(default_time_filter(), enabled=True), TemplateLayout("overlay"))
    return replace(value, **changes)


@pytest.fixture
def manager(qtbot):
    def make(*templates, view=True, **kwargs):
        files = {"f": SimpleNamespace(
            channels=list(UNITS), get_signal_channels=lambda: list(UNITS), channel_units=UNITS,
            get_prefixed_channel=str,
        )} if view else {}
        state = ViewState("V", "", ["f"], [("f", n) for n in UNITS],
                          ylims={key(("f", n)): (-5., 5.) for n in UNITS}) if view else None
        ids = iter(map(str, range(99)))
        dialog = ViewTemplateManagerDialog(templates or (_template(),), None, state, files,
                                           id_factory=ids.__next__, **kwargs)
        qtbot.addWidget(dialog)
        dialog._confirm_discard_changes = lambda: True
        dialog.show()
        qtbot.waitExposed(dialog)
        return dialog
    yield make
    while popup := QApplication.activePopupWidget():
        popup.close()


def _popup(kind):
    popup = QApplication.activePopupWidget()
    assert isinstance(popup, kind)
    return popup


def _cell(dialog, row, column):
    return dialog.channel_table.cellWidget(row, column)


def _pick(text):
    popup = _popup(ChoicePopup)
    items = popup.list.model()
    index, = (i for i in range(items.rowCount()) if items.item(i).text() == text)
    popup._choose(items.index(index, 0))


class _CloseWatcher(QObject):
    """Qt decides while a popup closes whether the click goes on to what is below."""

    swallowed = None

    def eventFilter(self, popup, event):  # noqa: N802
        if event.type() == QEvent.Close:
            self.swallowed = popup.testAttribute(Qt.WA_NoMouseReplay)
        return False


def _outside(popup):
    watcher = _CloseWatcher()
    popup.installEventFilter(watcher)
    QTest.mousePress(popup, Qt.LeftButton, pos=QPoint(-20, -20))
    return watcher.swallowed


def _draft(dialog):
    return dialog.drafts[0]


def _rows(dialog):
    return {row.name: (row.y, row.y_auto) for row in _draft(dialog).channels}


def test_values_and_columns_describe_the_template(manager):
    dialog = manager()
    assert [dialog.values[k].full_text() for k in ("x", "y")] == ["C", "2 轴固定"]
    assert "低通" in dialog.values["filter"].full_text()
    assert dialog.layout_choice.isVisible() and dialog.layout_choice.currentIndex() == 1
    assert [_cell(dialog, i, RANGE).full_text() for i in range(3)] == ["-8 ~ 8", "0.123457 ~ 3", "自动"]
    assert [_cell(dialog, i, GROUP).full_text() for i in range(3)] == ["独立"] * 3
    dialog.checks["layout"].click()
    dialog.checks["y"].click()
    assert dialog.values["layout"].isVisible() and not dialog.layout_choice.isVisible()
    assert {_cell(dialog, i, c).full_text() for i in range(3) for c in (GROUP, RANGE)} == {"随 View"}


def test_x_picker_searches_and_forgets_old_aliases(manager, qtbot):
    dialog = manager()
    dialog.values["x"].click()
    popup = _popup(ChoicePopup)
    texts = [popup.list.model().item(i).text() for i in range(popup.list.model().rowCount())]
    assert texts == ["时间", "A", "B", "C", "Extra"]
    _pick("Extra")
    assert _draft(dialog).x == TemplateXAxis("channel", "Extra", unit="V")
    assert not dialog.x_alias.isVisible()
    dialog.values["x"].click()
    QTest.keyClick(_popup(ChoicePopup).list, Qt.Key_Escape)
    assert _draft(dialog).x.name == "Extra"


def test_picking_the_same_value_changes_nothing(manager):
    dialog = manager()
    dialog.values["x"].click()
    _pick("C")
    _cell(dialog, 0, GROUP).click()
    _pick("独立")
    dialog.values["y"].click()
    _popup(RangePopup).ok_button.click()
    dialog.values["filter"].click()
    _popup(FilterPopup).ok_button.click()
    assert not dialog.is_dirty() and not dialog.btn_save.isEnabled()


def test_filter_editor_keeps_unused_numbers_and_height(manager):
    dialog = manager()
    dialog.values["filter"].click()
    popup = _popup(FilterPopup)
    height = popup.height()
    popup.kind.setCurrentIndex(popup.kind.findData("band"))
    popup.numbers["cutoff_lo"].setText("20")
    popup.numbers["cutoff_hi"].setText("10")
    popup.ok_button.click()
    assert popup.isVisible() and "上限" in popup.error.full_text() and popup.height() == height
    popup.numbers["cutoff_hi"].setText("80")
    popup.ok_button.click()
    spec = _draft(dialog).filter["spec"]
    assert (spec["kind"], spec["cutoff_lo"], spec["cutoff_hi"], spec["cutoff"]) == ("band", 20., 80., 100.)
    dialog.values["filter"].click()
    popup = _popup(FilterPopup)
    popup.kind.setCurrentIndex(0)
    assert not popup.cutoffs.isEnabled() and popup.height() == height
    popup.ok_button.click()
    assert not _draft(dialog).filter["enabled"] and _draft(dialog).filter["spec"] == spec
    assert dialog.values["filter"].full_text() == "不滤波"


@pytest.mark.parametrize("text", ["", "nan", "inf", "-1", "0", "abc"])
def test_filter_editor_rejects_bad_numbers(manager, text):
    dialog = manager()
    dialog.values["filter"].click()
    popup = _popup(FilterPopup)
    popup.numbers["cutoff"].setText(text)
    popup.ok_button.click()
    assert popup.isVisible() and popup.error.full_text()
    popup.cancel_button.click()
    assert not dialog.is_dirty()


def test_range_editor_keeps_exact_numbers_and_edits_several_axes(manager):
    dialog = manager()
    _cell(dialog, 1, RANGE).click()
    popup = _popup(RangePopup)
    assert popup.axis.currentText() == "B" and popup.low.text() == "0.123457"
    popup.high.setText("4")
    popup.axis.setCurrentIndex(2)
    assert popup.auto.isChecked() and not popup.low.isEnabled()
    popup.fixed.click()
    assert (popup.low.text(), popup.high.text()) == ("-5", "5")
    popup.axis.setCurrentIndex(0)
    popup.auto.click()
    popup.ok_button.click()
    assert _rows(dialog) == {"A": (None, True), "B": ((0.123456789, 4.), False), "C": ((-5., 5.), False)}


def test_range_editor_will_not_leave_a_bad_axis(manager):
    dialog = manager(view=False)
    _cell(dialog, 2, RANGE).click()
    popup = _popup(RangePopup)
    popup.fixed.click()
    assert popup.low.text() == ""  # No View to start from, so the user types it.
    popup.axis.setCurrentIndex(0)
    assert popup.axis.currentIndex() == 2 and popup.error.full_text()
    popup.low.setText("2")
    popup.high.setText("1")
    popup.ok_button.click()
    assert popup.isVisible() and not dialog.is_dirty()


def test_clicking_elsewhere_applies_with_undo_and_swallows_the_click(manager):
    dialog = manager()
    _cell(dialog, 0, RANGE).click()
    popup = _popup(RangePopup)
    popup.low.setText("-9")
    assert _outside(popup) is True
    assert _rows(dialog)["A"] == ((-9., 8.), False)
    assert dialog.toast_action.isVisible() and dialog._toast_timer.interval() == 10000
    dialog.toast_action.click()
    assert not dialog.is_dirty()


def test_clicking_elsewhere_keeps_a_bad_editor_open(manager):
    dialog = manager()
    _cell(dialog, 0, RANGE).click()
    popup = _popup(RangePopup)
    popup.low.setText("99")
    _outside(popup)
    assert popup.isVisible() and popup.error.full_text() and not dialog.is_dirty()
    QTest.keyClick(popup, Qt.Key_Escape)
    assert not popup.isVisible() and not dialog.is_dirty()


def test_unchanged_editor_closes_without_a_message(manager):
    dialog = manager()
    _cell(dialog, 0, RANGE).click()
    popup = _popup(RangePopup)
    popup.axis.setCurrentIndex(1)
    # Nothing to apply, so the press may go on to the control under it.
    assert _outside(popup) is False
    assert not dialog.is_dirty() and not dialog.toast.isVisible()


def test_enter_confirms_and_escape_discards_without_closing_the_manager(manager):
    dialog = manager()
    for accept, low in ((False, -8.), (True, -7.)):
        _cell(dialog, 0, RANGE).click()
        popup = _popup(RangePopup)
        popup.low.setText("-7")
        QTest.keyClick(popup.low, Qt.Key_Return if accept else Qt.Key_Escape)
        assert not popup.isVisible() and dialog.isVisible()
        assert _rows(dialog)["A"][0][0] == low


def test_losing_focus_keeps_a_valid_edit(manager):
    dialog = manager()
    _cell(dialog, 0, RANGE).click()
    popup = _popup(RangePopup)
    popup.low.setText("-9")
    popup.close()
    assert _rows(dialog)["A"] == ((-9., 8.), False) and dialog.toast_action.isVisible()


def test_joining_and_leaving_a_group_is_not_an_edit(manager):
    dialog = manager()
    _cell(dialog, 0, GROUP).click()
    _pick("新建 A 组")
    _cell(dialog, 1, GROUP).click()
    _pick("A 组")
    assert _draft(dialog).layout.axis_groups == (("A", "B"),)
    assert _rows(dialog)["B"] == ((-8., 8.), False) and "-8 ~ 8" in dialog.toast_text.toolTip()
    _cell(dialog, 2, GROUP).click()
    assert "单位不同" in _popup(ChoicePopup).list.model().item(1).data(Qt.UserRole)[1]
    _pick("A 组")
    assert _cell(dialog, 2, GROUP).property("tone") == "warning"
    for row in (2, 1):
        _cell(dialog, row, GROUP).click()
        _pick("独立")
    assert _rows(dialog)["B"] == ((0.123456789, 3.), False) and _rows(dialog)["C"] == (None, True)
    assert not dialog.is_dirty()


def test_undo_restores_the_range_memory_too(manager):
    dialog = manager()
    _cell(dialog, 0, GROUP).click()
    _pick("新建 A 组")
    _cell(dialog, 1, GROUP).click()
    _pick("A 组")
    _cell(dialog, 1, GROUP).click()
    _pick("独立")
    dialog.toast_action.click()
    assert _draft(dialog).layout.axis_groups == (("A", "B"),)
    _cell(dialog, 1, GROUP).click()
    _pick("独立")
    assert _rows(dialog)["B"] == ((0.123456789, 3.), False)


def _delete(dialog):
    action, = (a for a in dialog.btn_more.menu().actions() if a.text() == "删除")
    action.trigger()


def _join(dialog):
    _cell(dialog, 1, GROUP).click()
    _pick("新建 A 组")


def _forget_alias(dialog):
    host = dialog.channel_table.cellWidget(0, 0)
    host.findChild(QWidget, "viewTemplateHtmlAlias").menu().actions()[0].trigger()


def _leave_filter(dialog):
    dialog.values["filter"].click()
    popup = _popup(FilterPopup)
    popup.numbers["cutoff"].setText("33")
    _outside(popup)


@pytest.mark.parametrize("act", [
    lambda d: _cell(d, 0, 4).click(), _delete, _join, _forget_alias,
    lambda d: d.x_alias.menu().actions()[0].trigger(), lambda d: d.btn_update.click(), _leave_filter,
], ids=["remove", "delete", "group", "alias", "x-alias", "update", "leave-editor"])
def test_every_direct_action_undoes_to_the_same_draft(manager, act):
    preview = TemplatePreview(("channel", "C"), (PreviewCurve("A", bytes((0, 0, 254, 254))),))
    dialog = manager(_template(), _template(id="u", name="另一个"), previews={"t": preview},
                     capture_preview=lambda template: None)
    dialog.checks["layout"].click()  # An earlier unsaved edit must survive the undo.
    before = dialog._snapshot()
    act(dialog)
    assert dialog._snapshot() != before and dialog.toast_action.isVisible()
    assert dialog._toast_timer.interval() == 10000
    dialog.toast_action.click()
    assert dialog._snapshot() == before


def test_later_edit_drops_an_older_undo(manager):
    dialog = manager()
    _cell(dialog, 2, 4).click()
    assert dialog.toast_action.isVisible()
    dialog.checks["x"].click()
    assert not dialog.toast.isVisible()
    dialog._run_undo()
    assert len(_draft(dialog).channels) == 2 and not _draft(dialog).keep.x


def test_layout_choice_and_opening_a_disabled_field(manager):
    dialog = manager(replace(_template(), keep=CHANNELS_ONLY, x=None, filter=None, layout=None))
    dialog.values["layout"].click()
    _pick("叠加")
    assert _draft(dialog).keep.layout and dialog.layout_choice.isVisible()
    dialog.layout_choice.buttons()[0].click()
    assert _draft(dialog).layout.plot_mode == "subplot"
    dialog.values["filter"].click()
    popup = _popup(FilterPopup)
    assert popup.kind.currentData() == "" and not dialog.checks["filter"].isChecked()
    popup.ok_button.click()
    assert dialog.checks["filter"].isChecked()


def test_without_a_view_a_blank_field_asks_for_its_value(manager):
    dialog = manager(replace(_template(), keep=CHANNELS_ONLY, x=None, filter=None), view=False)
    assert dialog.match_chip.full_text() == "没有可用的 View，仍可修改模板"
    for button in (dialog.btn_new, dialog.btn_update, dialog.btn_add_current):
        assert not button.isEnabled() and "打开文件" in button.toolTip()
    dialog.checks["x"].click()
    assert not dialog.checks["x"].isChecked()
    popup = _popup(ChoicePopup)
    assert [popup.list.model().item(i).text() for i in range(popup.list.model().rowCount())] == ["时间", "A", "B", "C"]
    popup.close()
    assert not dialog.checks["x"].isChecked() and not dialog.is_dirty()
    dialog.checks["x"].click()
    _pick("时间")
    assert dialog.checks["x"].isChecked()


def test_status_opens_the_differences(manager):
    dialog = manager()
    assert dialog.match_chip.isEnabled()
    dialog.match_chip.click()
    assert _popup(DifferencePopup).height() > 60


def test_new_channels_join_as_automatic_and_update_keeps_automatic(manager):
    dialog = manager()
    dialog.btn_add_current.click()
    assert _rows(dialog)["Extra"] == (None, True)
    dialog.btn_update.click()
    rows = _rows(dialog)
    assert rows["A"] == ((-5., 5.), False) and rows["C"] == (None, True)
    assert dialog.toast_action.isVisible()


def test_changing_the_auto_template_names_the_old_one(manager):
    dialog = manager(_template(), _template(id="u", name="另一个"))
    dialog.default_id = "u"
    dialog.auto.click()
    assert dialog.default_id == "t" and "另一个" in dialog.toast_text.toolTip()
    dialog.toast_action.click()
    assert dialog.default_id == "u"


def test_template_search_matches_learned_names(manager):
    others = [ViewTemplate(str(i), f"N{i}", (TemplateChannel("Z"),), CHANNELS_ONLY) for i in range(6)]
    dialog = manager(_template(), *others)
    dialog.config_search.setText("alias")
    assert [config.id for config in dialog._visible_configs()] == ["t"]


def test_edit_marks_old_curves_until_it_is_reverted(manager):
    preview = TemplatePreview(("channel", "C"), (PreviewCurve("A", bytes((0, 0, 254, 254))),))
    dialog = manager(previews={"t": preview})
    dialog.layout_choice.buttons()[0].click()
    assert not dialog._preview_changes()
    _cell(dialog, 0, RANGE).click()
    popup = _popup(RangePopup)
    popup.auto.click()
    popup.ok_button.click()
    assert dialog._preview_changes() == {"t": replace(preview, stale=True)}
    dialog.toast.hide()
    _cell(dialog, 0, RANGE).click()
    popup = _popup(RangePopup)
    popup.fixed.click()
    popup.low.setText("-8")
    popup.high.setText("8")
    popup.ok_button.click()
    assert not dialog._preview_changes()
    _cell(dialog, 0, RANGE).click()
    popup = _popup(RangePopup)
    popup.auto.click()
    popup.ok_button.click()
    with_edit = dialog._preview_changes()
    dialog.mark_saved()
    assert not dialog.is_dirty() and dialog._previews == with_edit


def test_cell_editors_fill_their_cells(manager, qapp):
    from mf4_analyzer.ui_kit import load_stylesheet

    old = qapp.styleSheet()
    load_stylesheet(qapp)
    try:
        dialog = manager()
        qapp.processEvents()
        for column in (GROUP, RANGE):
            assert _cell(dialog, 0, column).width() == dialog.channel_table.columnWidth(column)
    finally:
        qapp.setStyleSheet(old)


def test_field_button_elides_and_shows_ampersands(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    button = FieldButton(host)
    button.resize(400, 30)
    host.show()
    button.set_value("P&Q")
    assert button.text() == "P&&Q" and button.toolTip() == ""
    button.resize(80, 30)
    button.set_value("LongChannelName_Filtered")
    assert "…" in button.text() and button.toolTip() == button.full_text()
