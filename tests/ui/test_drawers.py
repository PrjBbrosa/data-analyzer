"""Tests for drawer/sheet/popover migrations."""
import numpy as np
from types import SimpleNamespace


class FakeFD:
    filename = "x.mf4"
    channels = ['a', 'b']

    def __init__(self):
        self.channel_units = {}
        self.logical_channels = {}

    class _Data:
        columns = ['a', 'b']
        values = None

    data = _Data()
    time_array = np.linspace(0, 1, 10)

    def get_signal_channels(self):
        return ['a', 'b']


def test_channel_editor_drawer_constructs(qapp):
    from mf4_analyzer.ui.drawers.channel_editor_drawer import ChannelEditorDrawer
    drawer = ChannelEditorDrawer(
        parent=None, files={"f1": FakeFD()}, active_fid="f1"
    )
    assert drawer is not None
    # The dialog exposes the currently-selected fid so the drawer's applied
    # signal can report which file was edited.
    assert drawer._inner.current_fid == "f1"


def test_channel_editor_drawer_switch_file_resets_edit(qapp):
    from mf4_analyzer.ui.drawers.channel_editor_drawer import ChannelEditorDrawer

    fd1, fd2 = FakeFD(), FakeFD()
    drawer = ChannelEditorDrawer(
        parent=None, files={"f1": fd1, "f2": fd2}, active_fid="f1"
    )
    inner = drawer._inner
    inner.new_channels["scratch"] = (np.zeros(10), "")
    # Switch the top file combo to f2 → in-flight edit must reset and the
    # active fid must follow.
    idx = inner.combo_file.findData("f2")
    inner.combo_file.setCurrentIndex(idx)
    assert inner.current_fid == "f2"
    assert inner.new_channels == {}
    assert inner.removed_channels == set()


class _LongNameFD(FakeFD):
    """FakeFD whose channels include a long name that would be cropped by the
    old 178px cap, to exercise the fill-the-row + tooltip behavior."""

    _CHS = ["nominalSteerTorque_xds16", "shortB"]

    def get_signal_channels(self):
        return list(self._CHS)

    class _Data:
        columns = ["nominalSteerTorque_xds16", "shortB"]
        values = None

    data = _Data()


def test_channel_editor_three_cards_fill_rows_and_stack_on_narrow_screen(qapp, qtbot):
    from PyQt5.QtCore import Qt
    from mf4_analyzer.ui.drawers.channel_editor_drawer import ChannelEditorDrawer
    from PyQt5.QtWidgets import QSizePolicy
    from mf4_analyzer.ui_kit import load_stylesheet

    old_sheet = qapp.styleSheet()
    load_stylesheet(qapp)
    try:
        drawer = ChannelEditorDrawer(None, {"f1": _LongNameFD()}, "f1")
        qtbot.addWidget(drawer)
        assert drawer.PANEL_WIDTH == 1000
        drawer.resize(drawer.PANEL_WIDTH, 680)
        drawer.show()
        qtbot.waitExposed(drawer)
        inner = drawer._inner
        assert inner.spin_p.isHidden()
        inner.combo_op.setCurrentIndex(4)
        qapp.processEvents()

        def pos(widget):
            return widget.mapTo(drawer, widget.rect().topLeft())

        def right(widget):
            return pos(widget).x() + widget.width()

        assert pos(inner.combo_src).y() == pos(inner.combo_op2).y()
        assert pos(inner.combo_op2).y() < pos(inner.combo_a).y() < pos(inner.combo_b).y()
        assert right(inner.combo_src) < pos(inner.combo_a).x()
        assert right(inner.combo_a) < pos(inner.list_export).x()
        assert right(inner.list_export) < drawer.width()
        for group in ((inner.combo_src, inner.combo_op, inner.spin_p, inner.btn_create_single),
                      (inner.combo_op2, inner.variables, inner.edit_unit2,
                       inner._expr_row, inner.btn_create_dual)):
            assert group[0].width() >= 270  # 1000px window, three cards incl. gutters
            assert all(abs(right(w) - right(group[0])) <= 1 for w in group)
        assert right(inner.combo_a) == right(inner.combo_b)
        assert pos(inner.edit_name2).x() == pos(inner.combo_op2).x()
        assert right(inner.edit_name2) < pos(inner.edit_unit2).x()
        assert pos(inner.edit_name2).y() == pos(inner.edit_unit2).y()
        assert pos(inner.btn_create_single).y() == pos(inner.btn_create_dual).y()
        inner.btn_add_channel.click()
        inner.variables.combos["C"].setCurrentText("shortB")
        qapp.processEvents()
        assert len({right(combo) for combo in inner.variables.combos.values()}) == 1
        for key, combo in inner.variables.combos.items():
            facts = inner.variables._metadata[key]
            assert facts.isVisible() and facts.text() == "未知"
            assert right(combo) < pos(facts).x() < right(facts) <= right(inner.combo_op2)
        inner.variables.remove_buttons["C"].click()
        qapp.processEvents()
        assert not inner._scroll.verticalScrollBar().maximum()
        assert inner.btn_param_help.text() == "参数说明"
        assert inner.btn_expr_help.text() == "表达式说明"
        assert inner.btn_expr_help.isVisible()
        assert inner.combo_src.sizePolicy().horizontalPolicy() == QSizePolicy.Expanding
        assert not drawer.windowFlags() & Qt.WindowContextHelpButtonHint
        drawer.resize(1220, 620)
        qapp.processEvents()
        assert min(inner.combo_src.width(), inner.combo_op2.width()) > 280
        assert inner.combo_a.width() > 235
        drawer.resize(580, 500)
        qapp.processEvents()
        assert pos(inner.combo_src).y() < pos(inner.combo_a).y() < pos(inner.list_export).y()
        assert inner._scroll.verticalScrollBar().maximum() > 0
        assert inner._scroll.horizontalScrollBar().maximum() == 0
        assert inner.btn_ok.visibleRegion().contains(inner.btn_ok.rect().center())
    finally:
        qapp.setStyleSheet(old_sheet)


def test_channel_editor_and_import_details_keep_close_without_context_help(qtbot):
    from PyQt5.QtCore import Qt
    from mf4_analyzer.ui.drawers.channel_editor_drawer import ChannelEditorDrawer
    from mf4_analyzer.ui.widgets.import_diagnostics import ImportDiagnosticsDialog

    for dialog in (ChannelEditorDrawer(None, {}, None), ImportDiagnosticsDialog([])):
        qtbot.addWidget(dialog)
        assert not dialog.windowFlags() & Qt.WindowContextHelpButtonHint
        assert dialog.windowFlags() & Qt.WindowCloseButtonHint


def test_channel_editor_combos_have_full_name_tooltip(qapp, qtbot):
    """Hover tooltip on the source/A/B combos shows the full current channel
    name, so a name cropped by the box width is still readable on hover."""
    from PyQt5.QtCore import QCoreApplication
    from mf4_analyzer.ui.drawers.channel_editor_drawer import ChannelEditorDrawer

    drawer = ChannelEditorDrawer(
        parent=None, files={"f1": _LongNameFD()}, active_fid="f1"
    )
    qtbot.addWidget(drawer)
    inner = drawer._inner
    QCoreApplication.processEvents()

    # Initial selection (first channel) gets a seeded tooltip even though
    # signals were blocked during the populate refill.
    for combo in (inner.combo_src, inner.combo_a, inner.combo_b):
        assert combo.toolTip().splitlines()[0] == "nominalSteerTorque_xds16", (
            f"{type(combo).__name__} initial tooltip={combo.toolTip()!r} should "
            f"be the full current channel name"
        )

    for combo in (inner.combo_a, inner.combo_b):
        assert combo.toolTip().splitlines()[1] == "x · 未知"

    # Changing the selection updates the tooltip via currentTextChanged.
    inner.combo_src.setCurrentText("shortB")
    QCoreApplication.processEvents()
    assert inner.combo_src.toolTip() == "shortB"


def test_export_sheet_constructs(qapp):
    from mf4_analyzer.ui.drawers.export_sheet import ExportSheet
    sheet = ExportSheet(parent=None, chs=["speed", "torque"])
    assert sheet.get_selected() == ["speed", "torque"]  # default all-checked
