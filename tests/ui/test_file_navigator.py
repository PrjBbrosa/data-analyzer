import json
from pathlib import Path

import pytest
from PyQt5.QtCore import QMimeData, QPoint, QPointF, Qt
from PyQt5.QtGui import QCursor, QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent
from PyQt5.QtWidgets import QApplication, QToolButton

from mf4_analyzer.ui.file_navigator import FileNavigator, _FileRow
from tests._helpers.wwt_record_tree import (
    item_holds_ndarray,
    iter_record_tree_items,
    make_record_row,
    record_binding_roles,
)


def test_file_navigator_constructs(qapp):
    nav = FileNavigator()
    assert nav.channel_list is not None


def test_file_navigator_signals_exist(qapp):
    nav = FileNavigator()
    assert hasattr(nav, 'file_activated')
    assert hasattr(nav, 'file_close_requested')
    assert hasattr(nav, 'close_all_requested')
    assert hasattr(nav, 'channels_changed')
    assert hasattr(nav, 'visibility_changed')
    assert hasattr(nav, 'file_order_requested')


def test_navigator_close_project_available_without_rows(qapp):
    nav = FileNavigator()
    assert nav._close_project_available is False
    nav.set_close_project_available(True)
    assert nav._close_project_available is True


def test_navigator_kebab_offers_close_project(qapp, qtbot, monkeypatch):
    from PyQt5.QtWidgets import QMenu

    nav = FileNavigator()
    qtbot.addWidget(nav)
    labels = []
    enabled = []

    def fake_exec(self, *args, **kwargs):
        for action in self.actions():
            labels.append(action.text())
            enabled.append(action.isEnabled())
        return None

    monkeypatch.setattr(QMenu, "exec_", fake_exec)
    monkeypatch.setattr(QMenu, "exec", fake_exec)
    nav.set_close_project_available(True)
    nav._open_kebab()
    assert "关闭项目…" in labels
    assert "全部关闭…" not in labels
    assert True in enabled


class FakeFd:
    def __init__(self, filename="sample.csv", short_name="sample", rows=100, fs=1000.0, duration=5.0, filepath=None, label_suffix=""):
        self.filename = filename
        self.short_name = short_name
        self.filepath = Path(filepath) if filepath is not None else None
        self.label_suffix = label_suffix
        self.fs = fs
        self._rows = rows
        self._dur = duration
    @property
    def data(self):
        class _L:
            def __init__(self, n): self._n = n
            def __len__(self): return self._n
        return _L(self._rows)
    @property
    def time_array(self):
        import numpy as np
        return np.linspace(0, self._dur, self._rows)
    def get_signal_channels(self): return ["speed", "torque"]
    def get_color_palette(self): return ["#1f77b4", "#ff7f0e"]
    @property
    def channel_units(self): return {}


def _add_attached(nav, fid, fd):
    nav.add_file(fid, fd)
    nav.set_attached_file_ids([*nav.get_attached_file_ids(), fid])


def test_file_row_added(qapp):
    nav = FileNavigator()
    nav.add_file("f0", FakeFd())
    assert nav.file_list_count() == 1


def test_file_card_spacing_preserves_row_allocation_and_scroll_reach(qapp, qtbot):
    from PyQt5.QtGui import QWheelEvent
    from PyQt5.QtWidgets import QFrame, QScrollArea, QVBoxLayout, QWidget
    from mf4_analyzer.ui_kit import load_stylesheet

    load_stylesheet(qapp)
    nav = _shown_file_nav(qtbot, *((str(i), FakeFd()) for i in range(3)))
    scroll = nav._file_scroll
    # Recreate the previous allocator, including its trailing stretch. Row
    # heights depend on font metrics and rounding, so don't pin them to macOS.
    old = QScrollArea()
    qtbot.addWidget(old)
    old.setObjectName("fileScroll")
    old.setFrameShape(QFrame.NoFrame)
    old.setWidgetResizable(True)
    holder = QWidget()
    layout = QVBoxLayout(holder)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(2)
    reference = [_FileRow(str(i), FakeFd()) for i in range(3)]
    for row in reference:
        layout.addWidget(row)
    layout.addStretch()
    old.setWidget(holder)
    old.show()
    qapp.processEvents()

    # Size the pane, not the scroll widget, so it can use the bottom padding.
    nav.resize(320, 800)
    qapp.processEvents()
    area = scroll.parentWidget()
    splitter = area.parentWidget()
    critical = layout.sizeHint().height() + 7
    for height in (174, critical - 1, critical, critical + 1, 321, critical, 174):
        pane_height = scroll.y() + height + 8
        splitter.setSizes([pane_height, sum(splitter.sizes()) - pane_height])
        old.resize(scroll.width(), height)
        for _ in range(4):
            qapp.processEvents()
        borrowed = int(height == critical)
        assert area.layout().contentsMargins().bottom() == 8 - borrowed
        assert scroll.viewport().width() == old.viewport().width()
        assert scroll.viewport().height() == height + borrowed
        rows = nav._ordered_file_rows()
        for i, (row, before) in enumerate(zip(rows, reference)):
            assert row.geometry() == before.geometry().translated(0, 4 * i)
            assert row._btn_close.geometry() == before._btn_close.geometry()
        bottom = rows[-1].geometry().bottom() + 1
        assert nav._file_holder.height() == max(scroll.viewport().height(), bottom)
        bar = scroll.verticalScrollBar()
        viewport = scroll.viewport()
        if height == critical:
            assert bar.maximum() == 0
        if height == critical - 1:
            assert bar.maximum() == 2 and not bar.isVisible()
            pos = viewport.rect().center()
            qapp.sendEvent(viewport, QWheelEvent(
                QPointF(pos), QPointF(viewport.mapToGlobal(pos)), QPoint(), QPoint(0, -120),
                Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False,
            ))
            assert bar.value() == bar.maximum()
            bar.setValue(0)
        qtbot.keyClick(scroll, Qt.Key_PageDown)
        assert viewport.rect().contains(rows[-1].mapTo(viewport, rows[-1].rect().bottomLeft()))
        bar.setValue(0)

    nav.remove_file("1")
    for _ in range(4):
        qapp.processEvents()
    assert scroll.verticalScrollBar().maximum() == 0
    nav.add_file("3", FakeFd())
    for _ in range(4):
        qapp.processEvents()
    assert scroll.verticalScrollBar().isVisible()


def test_file_card_edge_and_close_button_states(qapp, qtbot):
    from PyQt5.QtCore import QEvent
    from PyQt5.QtGui import QColor, QFocusEvent
    from mf4_analyzer.ui_kit import load_stylesheet
    from mf4_analyzer.ui_kit.control_style import CONTROL_QSS_TOKENS as colors

    load_stylesheet(qapp)
    nav = _shown_file_nav(qtbot, ("a", FakeFd()), ("b", FakeFd()))
    nav.activateWindow()
    row, other = nav._ordered_file_rows()
    button = row._btn_close
    other.setFocus(Qt.TabFocusReason)
    qapp.processEvents()

    def card_colors():
        image = row.grab().toImage()
        y = image.height() // 2
        return image.pixelColor(0, y), image.pixelColor(round(4 * image.devicePixelRatio()), y)

    def check_icon(key):
        target = QColor(colors[key])
        image = button.grab().toImage()
        # Read the glyph itself, not the QIcon mode Qt might elect to use.
        # At 1x the 1.7 px strokes blend slightly with the button background.
        ink = target.getRgb()[:3]
        closest = min(
            max(abs(a - b) for a, b in zip(image.pixelColor(x, y).getRgb(), ink))
            for y in range(image.height() // 3, 2 * image.height() // 3)
            for x in range(image.width() // 3, 2 * image.width() // 3)
        )
        assert closest <= 10, (key, closest)

    qapp.sendEvent(row, QEvent(QEvent.Leave))
    assert card_colors()[0] == QColor(colors["FILE_CARD_EDGE"])
    qapp.sendEvent(row, QEvent(QEvent.Enter))
    hover = card_colors()[0]
    assert hover == QColor(colors["FILE_CARD_HOVER_EDGE"])
    qapp.sendEvent(row, QEvent(QEvent.Leave))
    row.set_active(True)
    selected, fill = card_colors()
    assert selected == QColor(colors["FILE_CARD_SELECTED_EDGE"])
    assert fill == QColor(colors["FILE_CARD_SELECTED_BG"])
    row.setFocus(Qt.TabFocusReason)
    focus = card_colors()[0]
    assert focus == QColor(colors["CONTROL_ACCENT"])
    assert len({c.name() for c in (selected, hover, focus)}) == 3

    qapp.sendEvent(button, QEvent(QEvent.Leave))
    check_icon("ICON_CLOSE_QUIET")
    qapp.sendEvent(button, QEvent(QEvent.Enter))
    check_icon("ICON_CLOSE_ACTIVE")
    qapp.sendEvent(button, QEvent(QEvent.Leave))
    check_icon("ICON_CLOSE_QUIET")
    qtbot.mousePress(button, Qt.LeftButton)
    assert button.isDown()
    check_icon("ICON_CLOSE_ACTIVE")
    qtbot.mouseRelease(button, Qt.LeftButton)
    row.setFocus(Qt.TabFocusReason)
    button.setFocus(Qt.TabFocusReason)
    check_icon("ICON_CLOSE_ACTIVE")
    row.setFocus(Qt.TabFocusReason)
    check_icon("ICON_CLOSE_QUIET")

    # Clicking × and cancelling the confirmation hands focus back to the
    # button. Only a keyboard user still needs the red cue at that point.
    qapp.sendEvent(button, QEvent(QEvent.Leave))
    for reason, key in (
        (Qt.MouseFocusReason, "ICON_CLOSE_QUIET"),
        (Qt.TabFocusReason, "ICON_CLOSE_ACTIVE"),
    ):
        row.setFocus(Qt.TabFocusReason)
        button.setFocus(reason)
        check_icon(key)
        qapp.sendEvent(button, QFocusEvent(QEvent.FocusOut, Qt.ActiveWindowFocusReason))
        check_icon("ICON_CLOSE_QUIET")
        qapp.sendEvent(button, QFocusEvent(QEvent.FocusIn, Qt.ActiveWindowFocusReason))
        check_icon(key)


def test_can_dbc_chip_keeps_file_rows_compact_and_actions_visible(qapp, qtbot, tmp_path):
    from PyQt5.QtCore import QPoint
    from mf4_analyzer.ui_kit import load_stylesheet

    load_stylesheet(qapp)
    nav = FileNavigator()
    qtbot.addWidget(nav)
    nav.resize(nav.default_expanded_width(), 700)
    nav.show()
    files = [str(tmp_path / f"{'VeryLongPublicCanBusName_' * 4}{i}.dbc") for i in range(6)]
    plain = FakeFd(filepath=tmp_path / "a.csv")
    single = FakeFd(filepath=tmp_path / "a.blf")
    single.source_metadata = {"dbc_paths": files[:1]}
    multi = FakeFd(filepath=tmp_path / "b.blf", label_suffix="CAN1")
    multi.source_metadata = {"dbc_paths": files, "dbc_auto": True, "dbc_match": "weak",
                             "dbc_coverage": 0.5, "dbc_rule_id": "rule-1",
                             "dbc_match_label": "部分覆盖 50%",
                             "dbc_match_detail": "帧键 1/2 · 帧 50/100 · 抽样 50/100"}
    nav.add_file("plain", plain)
    nav.add_file("single", single)
    nav.add_file("multi", multi)
    nav.add_file("second", multi)
    nav.set_attached_file_ids(["multi"])
    nav.set_attachment_context(view_name="View 1")
    qapp.processEvents()
    scroll = nav._file_scroll
    viewport = scroll.viewport()
    row = nav._rows[str(multi.filepath)]
    if row.fontMetrics().horizontalAdvance(Path(files[0]).stem) <= viewport.width():
        pytest.skip("no usable font")
    for width in (nav.default_expanded_width(), 1400, nav.default_expanded_width()):
        nav.resize(width, 700)
        qapp.processEvents()
        assert scroll.horizontalScrollBar().maximum() == 0
        for can_row in (nav._rows["single"], row):
            assert abs(can_row.height() - nav._rows["plain"].height()) <= 2
            for widget in (can_row._btn_dbc, can_row._btn_close, can_row._btn_attach,
                           can_row._btn_import_details):
                x = widget.mapTo(viewport, QPoint()).x()
                assert widget.width() > 0 and 0 <= x <= viewport.width() - widget.width()
    assert nav._rows["single"]._btn_dbc.icon().isNull()
    assert not row._btn_dbc.icon().isNull()
    assert "自动" in row._btn_dbc.accessibleName()
    menu = row._btn_dbc.menu()
    assert menu.actions()[0].text() == "部分覆盖 50%"
    assert "抽样 50/100" in row._btn_dbc.toolTip()
    revoke = next(action for action in menu.actions() if action.text() == "不再自动")
    with qtbot.waitSignal(nav.file_dbc_rule_remove_requested) as rule:
        revoke.trigger()
    assert rule.args == ["rule-1", str(tmp_path)]
    assert not revoke.isVisible()
    with qtbot.waitSignal(nav.file_dbc_change_requested) as signal:
        menu.actions()[-1].trigger()
    assert signal.args == [("multi", "second")]


def test_channel_visibility_delegates_and_signal_bubbles(qapp, qtbot):
    nav = FileNavigator()
    qtbot.addWidget(nav)
    _add_attached(nav, "f0", FakeFd())
    nav.set_checked_channels([("f0", "speed")])

    nav.set_hidden_channels([("f0", "speed")])

    assert nav.get_hidden_channels() == [("f0", "speed")]
    assert nav.get_visible_checked_channels() == []
    with qtbot.waitSignal(nav.visibility_changed, timeout=200) as blocker:
        assert nav.set_channel_visible("f0", "speed", True)
    assert blocker.args == ["f0", "speed", True]


def test_time_visibility_toggle_keeps_file_remove_column_available(qapp):
    nav = FileNavigator()
    _add_attached(nav, "f0", FakeFd())
    tree = nav.channel_list.tree
    parent = nav.channel_list._file_items["f0"]
    channel = parent.child(0)
    nav.set_checked_channels([("f0", "speed")])

    nav.set_time_visibility_available(False)
    assert not tree.isColumnHidden(2)
    assert channel.icon(2).isNull()

    nav.set_time_visibility_available(True)
    assert not tree.isColumnHidden(2)
    assert not channel.icon(2).isNull()


def test_channel_tree_file_parent_uses_full_filename_stem(qapp):
    nav = FileNavigator()
    full = "PK2C_VehSpd_0_TAS_0123456789abcdef.csv"
    nav.add_file("f0", FakeFd(filename=full, short_name="PK2C_VehSpd_0_TAS"))

    item = nav.channel_list._file_items["f0"]

    assert item.text(0) == "PK2C_VehSpd_0_TAS_0123456789abcdef"
    assert item.toolTip(0) == full


def test_file_row_close_emits(qapp, qtbot):
    nav = FileNavigator()
    nav.add_file("f0", FakeFd())
    with qtbot.waitSignal(nav.file_close_requested, timeout=200) as blocker:
        nav._request_close("f0")
    assert blocker.args == ["f0"]


def test_group_close_emits_all_fids_once(qapp, qtbot):
    nav = FileNavigator()
    source = "C:/data/grouped.hdf"
    nav.add_file("f0", FakeFd(filepath=source, label_suffix="1 kHz"))
    nav.add_file("f1", FakeFd(filepath=source, label_suffix="2 kHz"))
    rows_key = nav._fid_to_key["f0"]
    with qtbot.waitSignal(nav.file_group_close_requested, timeout=200) as blocker:
        nav._request_close_group(rows_key)
    assert set(blocker.args[0]) == {"f0", "f1"}
    with qtbot.assertNotEmitted(nav.file_close_requested):
        nav._request_close_group(rows_key)


def test_file_row_click_emits_activated(qapp, qtbot):
    nav = FileNavigator()
    # Initial add_file auto-activates f0 (emits). Add a second file so that
    # switching back to f0 produces an observable signal.
    nav.add_file("f0", FakeFd(short_name="one"))
    nav.add_file("f1", FakeFd(short_name="two"))
    with qtbot.waitSignal(nav.file_activated, timeout=200) as blocker:
        nav._activate("f0")
    assert blocker.args == ["f0"]


def test_file_card_attach_button_projects_all_attachment_states(qapp, qtbot):
    nav = FileNavigator()
    qtbot.addWidget(nav)
    source = "C:/data/grouped.hdf"
    nav.add_file("f0", FakeFd(filepath=source, label_suffix="1 kHz"))
    nav.add_file("f1", FakeFd(filepath=source, label_suffix="2 kHz"))
    row = nav._rows[str(source)]

    nav.set_attachment_context(section_label="时域", view_name="View 2")
    nav.set_attached_file_ids([])
    assert row._btn_attach.isEnabled()
    assert row._btn_attach.property("attachmentState") == "available"
    assert row._lbl_attachment.isHidden()
    assert "时域 · View 2" in row._btn_attach.toolTip()

    nav.set_attached_file_ids(["f0"])
    assert row._btn_attach.isEnabled()
    assert row._btn_attach.property("attachmentState") == "partial"
    assert row._lbl_attachment.text() == "已加入 1/2 轨"
    assert "补齐剩余 1 轨" in row._btn_attach.toolTip()

    nav.set_attached_file_ids(["f0", "f1"])
    assert not row._btn_attach.isEnabled()
    assert row._btn_attach.property("attachmentState") == "attached"
    assert row._btn_attach.toolTip() == "已加入 时域 · View 2"

    nav.remove_file("f0")
    remaining = nav._rows[str(source)]
    assert remaining._btn_attach.property("attachmentState") == "attached"
    assert remaining._btn_attach.toolTip() == "已加入 时域 · View 2"

    nav.set_attachment_context(available=False)
    assert not remaining._btn_attach.isEnabled()
    assert remaining._btn_attach.property("attachmentState") == "unavailable"
    assert "没有可接收的 View" in remaining._btn_attach.toolTip()


def test_file_card_attach_button_emits_group_without_activating_card(qapp, qtbot):
    nav = FileNavigator()
    qtbot.addWidget(nav)
    source = "C:/data/grouped.hdf"
    nav.add_file("f0", FakeFd(filepath=source, label_suffix="1 kHz"))
    nav.add_file("f1", FakeFd(filepath=source, label_suffix="2 kHz"))
    nav.set_attachment_context(section_label="频谱", view_name="View 1")
    row = nav._rows[str(source)]

    with qtbot.assertNotEmitted(nav.file_activated):
        with qtbot.waitSignal(nav.files_attach_requested, timeout=200) as emitted:
            row._btn_attach.click()

    assert emitted.args == [("f0", "f1")]


def test_file_card_actions_do_not_expand_into_empty_file_list(qapp, qtbot):
    nav = FileNavigator()
    qtbot.addWidget(nav)
    nav.add_file("f0", FakeFd())
    nav.resize(520, 420)
    nav.show()
    qapp.processEvents()
    row = nav._rows["f0"]

    assert row.height() <= row.sizeHint().height() + 2


from unittest.mock import patch
from PyQt5.QtCore import Qt
from tests.ui_kit._qss_parse import load_style_qss


def test_channel_search_filters(qapp, qtbot):
    nav = FileNavigator()
    qtbot.addWidget(nav)
    _add_attached(nav, "f0", FakeFd())
    # "speed" matches channel named "speed"; "xyz" matches nothing
    nav.channel_list.search.setText("xyz")
    fi = nav.channel_list._file_items["f0"]
    for i in range(fi.childCount()):
        assert fi.child(i).isHidden()
    nav.channel_list.search.setText("speed")
    visible = [not fi.child(i).isHidden() for i in range(fi.childCount())]
    assert any(visible)


def test_channel_all_button_checks(qapp, qtbot):
    nav = FileNavigator()
    qtbot.addWidget(nav)
    _add_attached(nav, "f0", FakeFd())
    nav.channel_list._all()
    fi = nav.channel_list._file_items["f0"]
    for i in range(fi.childCount()):
        assert fi.child(i).checkState(0) == Qt.Checked


def test_channel_none_button_clears(qapp, qtbot):
    nav = FileNavigator()
    qtbot.addWidget(nav)
    _add_attached(nav, "f0", FakeFd())
    nav.channel_list._all()
    nav.channel_list._none()
    fi = nav.channel_list._file_items["f0"]
    for i in range(fi.childCount()):
        assert fi.child(i).checkState(0) == Qt.Unchecked


def test_channel_selected_button_filters_to_checked(qapp, qtbot):
    nav = FileNavigator()
    qtbot.addWidget(nav)
    _add_attached(nav, "f0", FakeFd())
    fi = nav.channel_list._file_items["f0"]
    fi.child(0).setCheckState(0, Qt.Checked)
    nav.channel_list.btn_selected_only.click()
    assert nav.channel_list.btn_selected_only.isChecked()
    assert not fi.child(0).isHidden()
    assert fi.child(1).isHidden()


def test_selected_channel_keeps_the_same_checkbox_origin(qapp, qtbot):
    """Channel-leaf controls keep one anchor in selected and normal rows."""
    from mf4_analyzer.ui_kit import load_stylesheet

    old_sheet = qapp.styleSheet()
    old_style = qapp.style().objectName()
    try:
        qapp.setStyle("Fusion")
        load_stylesheet(qapp)
        nav = FileNavigator()
        qtbot.addWidget(nav)
        _add_attached(nav, "f0", FakeFd())
        nav.resize(520, 420)
        nav.show()
        qtbot.waitExposed(nav)
        tree = nav.channel_list.tree
        tree.expandAll()
        qapp.processEvents()

        parent = nav.channel_list._file_items["f0"]
        selected = parent.child(0)
        normal = parent.child(1)
        tree.setCurrentItem(selected)
        selected.setSelected(True)
        qapp.processEvents()

        selected_index = tree.indexFromItem(selected, 0)
        normal_index = tree.indexFromItem(normal, 0)
        delegate = tree.itemDelegate()
        selected_check, selected_swatch, selected_text = delegate.channel_geometry(
            tree.visualRect(selected_index)
        )
        normal_check, normal_swatch, normal_text = delegate.channel_geometry(
            tree.visualRect(normal_index)
        )

        # These anchors used to be delegated to the macOS native tree style,
        # which shifted only the selected checkbox.  Keep all three column-0
        # primitives explicitly invariant now.
        assert selected_check.x() == normal_check.x()
        assert selected_swatch.x() == normal_swatch.x()
        assert selected_text.x() == normal_text.x()
        assert selected_check.width() == normal_check.width() == 18
        assert tree._check_hit_rect(selected, selected_index).left() == (
            selected_check.left() - tree.HIT_PAD
        )

        selected_eye_index = tree.indexFromItem(selected, 2)
        normal_eye_index = tree.indexFromItem(normal, 2)
        assert delegate._is_channel(selected_eye_index)
        selected_eye = delegate.eye_geometry(tree.visualRect(selected_eye_index))
        normal_eye = delegate.eye_geometry(tree.visualRect(normal_eye_index))
        assert selected_eye.center().x() == tree.visualRect(selected_eye_index).center().x()
        assert normal_eye.center().x() == tree.visualRect(normal_eye_index).center().x()

        # Painted checkbox borders must share the same left edge — geometry
        # helpers alone previously stayed green while macOS QSS still nudged
        # the visible box on the selected row. Unselected AA borders sit on
        # white and read lighter than selected ones on the blue tint.
        image = tree.viewport().grab().toImage()

        def _checkbox_border_left(check_rect):
            xs = []
            for y in range(check_rect.top(), check_rect.bottom() + 1):
                for x in range(check_rect.left() - 1, check_rect.right() + 2):
                    pixel = image.pixelColor(x, y)
                    if pixel.lightness() < 235 and pixel.lightness() > 160:
                        xs.append(x)
            assert xs, "checkbox border missing in rendered viewport"
            return min(xs)

        assert _checkbox_border_left(selected_check) == _checkbox_border_left(
            normal_check
        )

        # The visual anchor and click anchor must be the same rect; a delegate
        # fix must not make the manually painted checkbox decorative only.
        qtbot.mouseClick(tree.viewport(), Qt.LeftButton, pos=selected_check.center())
        qapp.processEvents()
        assert selected.checkState(0) == Qt.Checked
    finally:
        qapp.setStyleSheet(old_sheet)
        qapp.setStyle(old_style)


def test_pts_column_stays_right_anchored_when_selection_changes(qapp, qtbot):
    """Pts numbers must not jump sideways when a neighbouring row is selected."""
    from mf4_analyzer.ui_kit import load_stylesheet
    from PyQt5.QtWidgets import QHeaderView

    old_sheet = qapp.styleSheet()
    old_style = qapp.style().objectName()
    try:
        qapp.setStyle("Fusion")
        load_stylesheet(qapp)
        nav = FileNavigator()
        qtbot.addWidget(nav)
        _add_attached(nav, "f0", FakeFd())
        nav.resize(520, 420)
        nav.show()
        qtbot.waitExposed(nav)
        channel_list = nav.channel_list
        tree = channel_list.tree
        tree.expandAll()
        qapp.processEvents()

        header = tree.header()
        assert header.sectionResizeMode(1) == QHeaderView.Fixed
        width_before = header.sectionSize(1)
        assert width_before >= 52

        parent = channel_list._file_items["f0"]
        first = parent.child(0)
        second = parent.child(1)
        first.setText(1, "8140")
        second.setText(1, "32053")
        qapp.processEvents()

        delegate = tree.itemDelegate()

        def _pts_anchor_and_ink(item):
            cell = tree.visualRect(tree.indexFromItem(item, 1))
            assert cell.isValid() and cell.width() > 0, (
                f"Pts cell missing for {item.text(0)}"
            )
            band = delegate.pts_geometry(cell)
            image = tree.viewport().grab().toImage()
            xs = []
            for y in range(band.top() + 2, band.bottom() - 1):
                for x in range(band.left(), band.right() + 1):
                    if image.pixelColor(x, y).lightness() < 200:
                        xs.append(x)
            assert xs, f"Pts ink missing for {item.text(0)}"
            return max(xs), band.right()

        tree.clearSelection()
        qapp.processEvents()
        first_right, first_anchor = _pts_anchor_and_ink(first)
        second_right, second_anchor = _pts_anchor_and_ink(second)
        assert first_anchor == second_anchor

        tree.setCurrentItem(second)
        second.setSelected(True)
        qapp.processEvents()
        assert header.sectionSize(1) == width_before

        first_right_sel, first_anchor_sel = _pts_anchor_and_ink(first)
        second_right_sel, second_anchor_sel = _pts_anchor_and_ink(second)
        assert first_anchor_sel == first_anchor == second_anchor_sel
        assert abs(first_right_sel - first_right) <= 1
        assert abs(second_right_sel - second_right) <= 1
    finally:
        qapp.setStyleSheet(old_sheet)
        qapp.setStyle(old_style)


def test_projection_roles_share_channel_leaf_anchors(qapp, qtbot):
    """time / fft_sources / analysis_candidates keep one column-0 layout."""
    nav = FileNavigator()
    qtbot.addWidget(nav)
    _add_attached(nav, "f0", FakeFd())
    nav.resize(520, 420)
    nav.show()
    qtbot.waitExposed(nav)
    tree = nav.channel_list.tree
    tree.expandAll()
    qapp.processEvents()

    parent = nav.channel_list._file_items["f0"]
    item = parent.child(0)
    tree.setCurrentItem(item)
    item.setSelected(True)
    qapp.processEvents()
    delegate = tree.itemDelegate()

    anchors = {}
    for role in ("time", "fft_sources", "heatmap_sources", "analysis_candidates"):
        nav.set_projection_role(role)
        qapp.processEvents()
        cell = tree.visualRect(tree.indexFromItem(item, 0))
        check, swatch, text = delegate.channel_geometry(
            cell, with_checkbox=(role != "analysis_candidates"),
        )
        anchors[role] = (check.x() if check.isValid() else None, swatch.x(), text.x())

    assert anchors["time"] == anchors["fft_sources"] == anchors["heatmap_sources"]
    # Candidate mode drops the checkbox but keeps swatch/text on one band.
    assert anchors["analysis_candidates"][0] is None


def test_time_mode_file_row_paints_checkbox_like_channels(qapp, qtbot):
    """File parents must keep a visible checkbox in time/fft_sources roles."""
    from mf4_analyzer.ui_kit import load_stylesheet

    old_sheet = qapp.styleSheet()
    old_style = qapp.style().objectName()
    try:
        qapp.setStyle("Fusion")
        load_stylesheet(qapp)
        nav = FileNavigator()
        qtbot.addWidget(nav)
        _add_attached(nav, "f0", FakeFd(filename="tiaodamping.csv", short_name="tiaodamping"))
        nav.resize(520, 420)
        nav.show()
        qtbot.waitExposed(nav)
        tree = nav.channel_list.tree
        tree.expandAll()
        qapp.processEvents()

        file_item = nav.channel_list._file_items["f0"]
        channel_item = file_item.child(0)
        delegate = tree.itemDelegate()

        def _checkbox_ink(item):
            idx = tree.indexFromItem(item, 0)
            cell = tree.visualRect(idx)
            data = item.data(0, Qt.UserRole)
            if data and data[0] == "channel":
                box = delegate.channel_geometry(cell)[0]
            else:
                box = delegate.parent_geometry(cell)[0]
            image = tree.viewport().grab().toImage()
            return sum(
                1
                for y in range(box.top(), box.bottom() + 1)
                for x in range(box.left(), box.right() + 1)
                if image.pixelColor(x, y).lightness() < 235
            ), box.left()

        nav.set_projection_role("time")
        qapp.processEvents()
        file_ink, file_left = _checkbox_ink(file_item)
        channel_ink, channel_left = _checkbox_ink(channel_item)
        assert file_ink > 20, "time-mode file row lost its checkbox"
        assert channel_ink > 20, "time-mode channel row lost its checkbox"
        assert file_left < channel_left

        nav.set_projection_role("analysis_candidates")
        qapp.processEvents()
        assert not (file_item.flags() & Qt.ItemIsUserCheckable)
        assert not (channel_item.flags() & Qt.ItemIsUserCheckable)
        ch_cell = tree.visualRect(tree.indexFromItem(channel_item, 0))
        check, swatch, _text = delegate.channel_geometry(
            ch_cell, with_checkbox=False,
        )
        assert check.isNull() or check.width() == 0
        assert swatch.left() == ch_cell.left() + delegate.LEFT_INSET
    finally:
        qapp.setStyleSheet(old_sheet)
        qapp.setStyle(old_style)


def test_file_detach_icon_is_centered_in_display_column(qapp, qtbot):
    """The file-row close icon shares the display-column center with eyes."""
    nav = FileNavigator()
    qtbot.addWidget(nav)
    _add_attached(nav, "f0", FakeFd())
    nav.resize(520, 420)
    nav.show()
    qapp.processEvents()

    channel_list = nav.channel_list
    tree = channel_list.tree
    parent = channel_list._file_items["f0"]
    channel_list._on_item_entered(parent, 2)
    qapp.processEvents()

    cell = tree.visualRect(tree.indexFromItem(parent, 2))
    image = tree.viewport().grab().toImage()
    red_x = []
    for y in range(cell.top(), cell.bottom() + 1):
        for x in range(cell.left(), cell.right() + 1):
            pixel = image.pixelColor(x, y)
            if pixel.red() >= 180 and pixel.green() <= 120 and pixel.blue() <= 120:
                red_x.append(x)

    assert red_x, "file detach icon did not render"
    painted_center_x = (min(red_x) + max(red_x)) / 2.0
    assert abs(painted_center_x - cell.center().x()) <= 1.0


def test_navigator_tool_buttons_outer_size_compact(qapp):
    """fix-4 — file-navigator close + kebab buttons must shrink their
    outer chrome to <=24px on both axes (icon size kept at 16px)."""
    nav = FileNavigator()
    nav.add_file("f0", FakeFd())
    row = nav._rows["f0"]
    # Close button on a file row.
    assert row._btn_close.maximumWidth() <= 24, (
        f"_btn_close maxWidth={row._btn_close.maximumWidth()} > 24"
    )
    assert row._btn_close.maximumHeight() <= 24, (
        f"_btn_close maxHeight={row._btn_close.maximumHeight()} > 24"
    )
    # Kebab button in the file-area header.
    assert nav._btn_kebab.maximumWidth() <= 24, (
        f"_btn_kebab maxWidth={nav._btn_kebab.maximumWidth()} > 24"
    )
    assert nav._btn_kebab.maximumHeight() <= 24, (
        f"_btn_kebab maxHeight={nav._btn_kebab.maximumHeight()} > 24"
    )


def test_channel_over_threshold_warns(qapp, qtbot, monkeypatch):
    # Craft a FakeFd with many channels to trigger the >8 warn.
    class WideFd(FakeFd):
        def get_signal_channels(self):
            return [f"ch{i}" for i in range(20)]
        def get_color_palette(self):
            return ["#000"] * 20
    nav = FileNavigator()
    qtbot.addWidget(nav)
    _add_attached(nav, "f0", WideFd())
    with patch('mf4_analyzer.ui.widgets.QMessageBox.question',
               return_value=False) as q:
        nav.channel_list._all()
    assert q.called


def test_channel_tree_projects_only_attached_files(qapp):
    nav = FileNavigator()
    nav.add_file("f0", FakeFd(short_name="one"))
    nav.add_file("f1", FakeFd(short_name="two"))

    nav.set_attached_file_ids(["f1"])

    assert nav.get_attached_file_ids() == ["f1"]
    assert nav.channel_list._file_items["f0"].isHidden()
    assert not nav.channel_list._file_items["f1"].isHidden()


def test_explicit_empty_attachment_shows_real_empty_state(qapp, qtbot):
    nav = FileNavigator()
    qtbot.addWidget(nav)
    nav.add_file("f0", FakeFd())
    nav.show()

    nav.set_attached_file_ids([])

    assert nav.channel_list.empty_state.isVisible()
    assert not nav.channel_list.search.isEnabled()
    assert not nav.channel_list.btn_selected_only.isEnabled()
    assert not nav.channel_list.config_bar.status_button.isEnabled()


def test_attachment_projection_does_not_emit_channel_change(qapp, qtbot):
    nav = FileNavigator()
    nav.add_file("f0", FakeFd())

    with qtbot.assertNotEmitted(nav.channels_changed):
        nav.set_attached_file_ids(["f0"])


def test_group_projection_hides_source_when_no_raster_is_attached(qapp):
    nav = FileNavigator()
    source = "C:/data/grouped.hdf"
    nav.add_file(
        "f0",
        FakeFd(filepath=source, label_suffix="1 kHz", fs=1000.0),
    )
    nav.add_file(
        "f1",
        FakeFd(filepath=source, label_suffix="2 kHz", fs=2000.0),
    )

    nav.set_attached_file_ids(["f1"])

    parent = nav.channel_list._source_items[str(Path(source))]
    assert not parent.isHidden()
    assert nav.channel_list._raster_items["f0"].isHidden()
    assert not nav.channel_list._raster_items["f1"].isHidden()
    nav.set_attached_file_ids([])
    assert parent.isHidden()


def test_detach_parent_bubbles_all_attached_group_fids_once(qapp, qtbot):
    nav = FileNavigator()
    source = "C:/data/grouped.hdf"
    nav.add_file("f0", FakeFd(filepath=source, label_suffix="1 kHz"))
    nav.add_file("f1", FakeFd(filepath=source, label_suffix="2 kHz"))
    nav.set_attached_file_ids(["f0", "f1"])
    parent = nav.channel_list._source_items[str(Path(source))]

    with (qtbot.waitSignal(nav.files_detach_requested, timeout=200) as emitted,
          qtbot.assertNotEmitted(nav.file_close_requested),
          qtbot.assertNotEmitted(nav.file_group_close_requested)):
        nav.channel_list._on_item_clicked(parent, 2)

    assert emitted.args == [("f0", "f1"), parent.text(0)]


def test_group_parent_checkbox_changes_only_attached_rasters(qapp):
    nav = FileNavigator()
    source = "C:/data/grouped.hdf"
    nav.add_file("f0", FakeFd(filepath=source, label_suffix="1 kHz"))
    nav.add_file("f1", FakeFd(filepath=source, label_suffix="2 kHz"))
    nav.set_attached_file_ids(["f1"])
    parent = nav.channel_list._source_items[str(Path(source))]

    parent.setCheckState(0, Qt.Checked)

    assert all(
        nav.channel_list._raster_items["f0"].child(idx).checkState(0)
        == Qt.Unchecked
        for idx in range(nav.channel_list._raster_items["f0"].childCount())
    )
    assert all(
        nav.channel_list._raster_items["f1"].child(idx).checkState(0)
        == Qt.Checked
        for idx in range(nav.channel_list._raster_items["f1"].childCount())
    )


def test_parent_detach_hover_does_not_clear_checked_channels(qapp, qtbot):
    nav = FileNavigator()
    source = "C:/data/grouped.hdf"
    nav.add_file("f0", FakeFd(filepath=source, label_suffix="1 kHz"))
    nav.set_attached_file_ids(["f0"])
    nav.set_checked_channels([("f0", "speed")])
    parent = nav.channel_list._source_items[str(Path(source))]

    with qtbot.assertNotEmitted(nav.channels_changed):
        nav.channel_list._on_item_entered(parent, 2)

    assert [(fid, channel) for fid, channel, _color in nav.get_checked_channels()] == [
        ("f0", "speed")
    ]


def test_file_row_drag_payload_contains_every_group_fid(qapp):
    row = _FileRow("f0", FakeFd())
    row.add_fid("f1", FakeFd())

    mime = row._build_drag_mime()

    assert json.loads(bytes(mime.data(row.MIME_TYPE))) == ["f0", "f1"]


def test_follow_link_menu_is_compact_and_emits_prefs(qapp, qtbot):
    from mf4_analyzer.ui.main_window.file_scope_follow import FollowPrefs

    nav = FileNavigator()
    qtbot.addWidget(nav)

    assert nav.btn_auto_attach.maximumWidth() <= 24
    # Icon-only chrome like the kebab: no InstantPopup/setMenu triangle.
    assert nav.btn_auto_attach.menu() is None
    assert nav.btn_auto_attach.popupMode() != QToolButton.InstantPopup
    assert nav._follow_menu is not None
    assert nav.auto_attach_enabled() is True
    assert nav.follow_prefs() == FollowPrefs(True, False, False)
    enabled_icon_key = nav.btn_auto_attach.icon().cacheKey()
    assert "已启用 1 项" in nav.btn_auto_attach.toolTip()
    assert nav.btn_auto_attach.property("active") == "true"
    assert not nav.btn_auto_attach.isCheckable()

    with qtbot.waitSignal(nav.follow_prefs_changed, timeout=200) as emitted:
        nav._act_attach_on_load.setChecked(False)

    assert emitted.args[0] == FollowPrefs(False, False, False)
    assert nav.auto_attach_enabled() is False
    assert nav.btn_auto_attach.icon().cacheKey() != enabled_icon_key
    assert nav.btn_auto_attach.toolTip().startswith("未启用文件范围跟随")
    assert "View 模板的自动套用优先" in nav.btn_auto_attach.toolTip()
    assert nav.btn_auto_attach.property("active") == "false"

    with qtbot.waitSignal(nav.follow_prefs_changed, timeout=200) as emitted:
        nav._act_inherit_on_new_view.setChecked(True)
    assert emitted.args[0].inherit_on_new_view is True
    assert "已启用 1 项" in nav.btn_auto_attach.toolTip()
    assert nav.btn_auto_attach.property("active") == "true"

    nav.set_follow_prefs(FollowPrefs(True, True, True))
    assert nav.follow_prefs().enabled_count() == 3
    assert "已启用 3 项" in nav.btn_auto_attach.toolTip()


def test_mf4_multirate_option_is_independent_of_file_follow(qapp, qtbot):
    nav = FileNavigator()
    qtbot.addWidget(nav)
    before = nav.follow_prefs()
    action = nav._act_mf4_multirate
    assert action in nav._follow_menu.actions()
    assert action.isCheckable()
    assert not nav.mf4_multirate_enabled()
    with qtbot.assertNotEmitted(nav.follow_prefs_changed):
        with qtbot.waitSignal(nav.mf4_multirate_changed, timeout=200) as emitted:
            action.trigger()
    assert emitted.args == [True]
    assert nav.mf4_multirate_enabled()
    assert nav.follow_prefs() == before
    assert "MF4" in nav.btn_auto_attach.toolTip()
    with qtbot.assertNotEmitted(nav.mf4_multirate_changed):
        nav.set_mf4_multirate_enabled(False)
    assert not nav.mf4_multirate_enabled()


def test_multirate_retry_points_to_the_link_without_moving_it(qapp, qtbot):
    from mf4_analyzer.ui_kit import load_stylesheet

    load_stylesheet(qapp)
    nav = FileNavigator()
    qtbot.addWidget(nav)
    nav.resize(288, 600)
    nav.show()
    qapp.processEvents()
    link = nav.btn_auto_attach
    original = link.geometry()
    with qtbot.waitSignal(nav.mf4_multirate_changed, timeout=200):
        nav.enable_multirate_for_retry()
    qapp.processEvents()
    hint = nav._multirate_hint
    assert hint.isVisible() and hint.text() == hint.full_text()
    assert hint.geometry().right() < link.x() and link.geometry() == original
    nav._act_mf4_multirate.trigger()
    assert not hint.isVisible() and not nav._multirate_hint_timer.isActive()


def _follow_pixel(btn):
    """Read the middle of the time page's gradient beside the glyph."""
    image = btn.grab().toImage()
    return image.pixelColor(round(3 * image.devicePixelRatio()), image.height() // 2)


def _is_time_wash(color):
    # Resting #eff3f2 and its slightly deeper hover share the green hue.
    return (227 <= color.red() <= 241 and
            color.green() > color.blue() > color.red())


def test_follow_link_active_chrome_survives_hover_and_idle_stays_plain(qapp, qtbot):
    """Active follow link keeps its wash; idle never flashes a pressed wash."""
    from mf4_analyzer.ui_kit import load_stylesheet
    from mf4_analyzer.ui.main_window.file_scope_follow import FollowPrefs
    from PyQt5.QtGui import QHoverEvent
    from PyQt5.QtCore import QEvent

    old_sheet = qapp.styleSheet()
    old_style = qapp.style().objectName()
    try:
        qapp.setStyle("Fusion")
        load_stylesheet(qapp)
        nav = FileNavigator()
        qtbot.addWidget(nav)
        nav.resize(320, 240)
        nav.show()
        qtbot.waitExposed(nav)
        btn = nav.btn_auto_attach

        nav.set_follow_prefs(FollowPrefs(True, False, False))
        qapp.processEvents()
        assert btn.property("active") == "true"
        active_idle = _follow_pixel(btn)
        assert _is_time_wash(active_idle), (
            f"active follow link should keep a wash, got {active_idle.name()}"
        )

        # Hover must not erase the active tint (generic role=icon:hover used to).
        enter = QHoverEvent(
            QEvent.HoverEnter, btn.rect().center(), btn.rect().center(),
        )
        qapp.sendEvent(btn, enter)
        qapp.processEvents()
        active_hover = _follow_pixel(btn)
        assert _is_time_wash(active_hover), (
            f"hover cleared active follow wash to {active_hover.name()}"
        )

        nav.set_follow_prefs(FollowPrefs(False, False, False))
        qapp.processEvents()
        assert btn.property("active") == "false"
        idle = _follow_pixel(btn)
        assert idle.alpha() == 0, (
            f"idle follow link should be plain, got {idle.name()}"
        )

        # Pressed/hover on the all-off icon must stay plain — a wash looked
        # like "enabled" and contradicted the link-off glyph.
        press = QHoverEvent(
            QEvent.HoverMove, btn.rect().center(), btn.rect().center(),
        )
        qapp.sendEvent(btn, press)
        btn.setDown(True)
        qapp.processEvents()
        idle_pressed = _follow_pixel(btn)
        btn.setDown(False)
        qapp.processEvents()
        assert idle_pressed.alpha() == 0, (
            f"idle follow press flashed wash {idle_pressed.name()}"
        )
    finally:
        qapp.setStyleSheet(old_sheet)
        qapp.setStyle(old_style)


def test_internal_file_drop_emits_known_fids_once(qapp, qtbot):
    nav = FileNavigator()
    nav.add_file("f0", FakeFd())
    nav.add_file("f1", FakeFd())
    assert nav.channel_list.acceptDrops()

    mime = QMimeData()
    mime.setData(
        _FileRow.MIME_TYPE,
        json.dumps(["f0", "f1", "f0", "missing"]).encode("utf-8"),
    )
    drag_event = QDragEnterEvent(
        QPoint(4, 4), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier
    )
    nav.channel_list.dragEnterEvent(drag_event)

    assert drag_event.isAccepted()
    assert nav.channel_list.property("dropActive") is True

    event = QDropEvent(
        QPointF(4, 4), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier
    )

    with qtbot.waitSignal(nav.files_attach_requested, timeout=200) as emitted:
        nav.channel_list.dropEvent(event)

    assert emitted.args == [("f0", "f1")]
    assert event.isAccepted()
    assert nav.channel_list.property("dropActive") is False


def test_malformed_internal_file_drop_is_ignored(qapp, qtbot):
    nav = FileNavigator()
    mime = QMimeData()
    mime.setData(_FileRow.MIME_TYPE, b"not-json")
    event = QDropEvent(
        QPointF(4, 4), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier
    )

    with qtbot.assertNotEmitted(nav.files_attach_requested):
        nav.channel_list.dropEvent(event)

    assert not event.isAccepted()


def _file_mime(fids):
    mime = QMimeData()
    mime.setData(_FileRow.MIME_TYPE, json.dumps(list(fids)).encode("utf-8"))
    return mime


def _shown_file_nav(qtbot, *entries):
    nav = FileNavigator()
    qtbot.addWidget(nav)
    for fid, fd in entries:
        nav.add_file(fid, fd)
    nav.resize(320, 480)
    nav.show()
    qtbot.waitExposed(nav)
    nav._file_holder.adjustSize()
    return nav


def _pos_on_row(row, *, after=False):
    geo = row.geometry()
    y = geo.bottom() - 1 if after else geo.top() + 1
    return QPoint(max(4, geo.center().x()), y)


def _file_list_drop(nav, mime, pos, action=Qt.MoveAction):
    event = QDropEvent(
        pos, action | Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier
    )
    event._mime_ref = mime
    nav._handle_file_list_drop(event, nav._file_holder)
    return event


def test_file_list_drop_moves_first_card_to_end(qapp, qtbot):
    nav = _shown_file_nav(
        qtbot,
        ("f0", FakeFd(filename="a.csv")),
        ("f1", FakeFd(filename="b.csv")),
        ("f2", FakeFd(filename="c.csv")),
    )
    mime = _file_mime(["f0"])
    captured = []
    nav.file_order_requested.connect(
        lambda fids, target, placement: captured.append(
            (list(fids), list(target), placement)
        )
    )

    with qtbot.assertNotEmitted(nav.files_attach_requested):
        with qtbot.assertNotEmitted(nav.file_close_requested):
            event = _file_list_drop(
                nav, mime, _pos_on_row(nav._ordered_file_rows()[-1], after=True)
            )

    assert event.isAccepted()
    assert event.dropAction() == Qt.MoveAction
    assert captured == [(["f0"], ["f2"], "after")]
    nav.project_file_order(["f1", "f2", "f0"])
    assert nav.ordered_file_fids() == ["f1", "f2", "f0"]
    assert [
        nav.channel_list.tree.topLevelItem(idx).data(0, Qt.UserRole)[1]
        for idx in range(nav.channel_list.tree.topLevelItemCount())
    ] == ["f1", "f2", "f0"]


def test_file_list_drop_moves_last_card_to_front(qapp, qtbot):
    nav = _shown_file_nav(
        qtbot,
        ("f0", FakeFd(filename="a.csv")),
        ("f1", FakeFd(filename="b.csv")),
        ("f2", FakeFd(filename="c.csv")),
    )
    mime = _file_mime(["f2"])
    captured = []
    nav.file_order_requested.connect(
        lambda fids, target, placement: captured.append(
            (list(fids), list(target), placement)
        )
    )

    event = _file_list_drop(
        nav, mime, _pos_on_row(nav._ordered_file_rows()[0], after=False)
    )

    assert event.dropAction() == Qt.MoveAction
    assert captured == [(["f2"], ["f0"], "before")]
    nav.project_file_order(["f2", "f0", "f1"])
    assert nav.ordered_file_fids() == ["f2", "f0", "f1"]


def test_file_list_same_slot_drop_is_noop(qapp, qtbot):
    nav = _shown_file_nav(
        qtbot,
        ("f0", FakeFd()),
        ("f1", FakeFd()),
    )
    mime = _file_mime(["f0"])
    with qtbot.assertNotEmitted(nav.file_order_requested):
        event = _file_list_drop(
            nav, mime, _pos_on_row(nav._ordered_file_rows()[0], after=True)
        )
    assert event.isAccepted()
    assert nav.ordered_file_fids() == ["f0", "f1"]


def test_file_list_group_card_moves_as_one_block(qapp, qtbot):
    source = "C:/data/grouped.hdf"
    nav = _shown_file_nav(
        qtbot,
        ("f0", FakeFd(filepath=source, label_suffix="1 kHz")),
        ("f1", FakeFd(filepath=source, label_suffix="2 kHz")),
        ("f2", FakeFd(filename="other.csv")),
    )
    mime = _file_mime(["f1", "f0"])
    captured = []
    nav.file_order_requested.connect(
        lambda fids, target, placement: captured.append(
            (list(fids), list(target), placement)
        )
    )

    event = _file_list_drop(
        nav, mime, _pos_on_row(nav._ordered_file_rows()[-1], after=True)
    )

    assert event.dropAction() == Qt.MoveAction
    assert captured == [(["f0", "f1"], ["f2"], "after")]
    nav.project_file_order(["f2", "f0", "f1"])
    assert nav.ordered_file_fids() == ["f2", "f0", "f1"]
    tree = nav.channel_list.tree
    assert tree.topLevelItemCount() == 2
    assert tree.topLevelItem(0).data(0, Qt.UserRole)[0] == "file"
    assert tree.topLevelItem(1).data(0, Qt.UserRole)[0] == "source"


def test_channel_tree_file_order_uses_whole_physical_file_block(qapp, qtbot):
    source = "C:/data/grouped.hdf"
    nav = _shown_file_nav(
        qtbot,
        ("f0", FakeFd(filepath=source, label_suffix="1 kHz")),
        ("f1", FakeFd(filepath=source, label_suffix="2 kHz")),
        ("f2", FakeFd(filename="other.csv")),
    )
    captured = []
    nav.file_order_requested.connect(
        lambda fids, target, placement: captured.append(
            (list(fids), list(target), placement)
        )
    )

    nav.channel_list.file_tree_order_requested.emit("f1", "f2", "after")

    assert captured == [(["f0", "f1"], ["f2"], "after")]


def test_tree_reorder_inside_one_physical_file_is_a_noop(qapp, qtbot):
    """Two logical sources of one file cannot be swapped from the navigator."""
    source = "C:/data/grouped.hdf"
    nav = _shown_file_nav(
        qtbot,
        ("f0", FakeFd(filepath=source, label_suffix="1 kHz")),
        ("f1", FakeFd(filepath=source, label_suffix="2 kHz")),
        ("f2", FakeFd(filename="other.csv")),
    )
    before = nav.ordered_file_fids()
    with qtbot.assertNotEmitted(nav.file_order_requested):
        nav._on_tree_file_order_requested("f1", "f0", "before")
    assert nav.ordered_file_fids() == before


def test_file_list_unknown_or_malformed_mime_is_ignored(qapp, qtbot):
    nav = _shown_file_nav(qtbot, ("f0", FakeFd()), ("f1", FakeFd()))
    last = _pos_on_row(nav._ordered_file_rows()[-1], after=True)
    with qtbot.assertNotEmitted(nav.file_order_requested):
        bad = QMimeData()
        bad.setData(_FileRow.MIME_TYPE, b"not-json")
        event = _file_list_drop(nav, bad, last)
        assert not event.isAccepted()

        missing = _file_mime(["missing"])
        event = _file_list_drop(nav, missing, last)
        assert not event.isAccepted()

        mixed = _file_mime(["f0", "f1"])
        event = _file_list_drop(nav, mixed, last)
        assert not event.isAccepted()
    assert nav.ordered_file_fids() == ["f0", "f1"]


def test_file_insert_line_clears_on_leave_drop_and_noop(qapp, qtbot):
    nav = _shown_file_nav(qtbot, ("f0", FakeFd()), ("f1", FakeFd()))
    mime = _file_mime(["f0"])
    move = QDragMoveEvent(
        _pos_on_row(nav._ordered_file_rows()[-1], after=True),
        Qt.MoveAction | Qt.CopyAction,
        mime,
        Qt.LeftButton,
        Qt.NoModifier,
    )
    move._mime_ref = mime
    nav._handle_file_list_drag_move(move, nav._file_holder)
    assert nav._file_insert_line.isVisible()

    leave = QDragLeaveEvent()
    nav.eventFilter(nav._file_holder, leave)
    assert not nav._file_insert_line.isVisible()

    nav._handle_file_list_drag_move(move, nav._file_holder)
    assert nav._file_insert_line.isVisible()
    _file_list_drop(
        nav, mime, _pos_on_row(nav._ordered_file_rows()[-1], after=True)
    )
    assert not nav._file_insert_line.isVisible()

    nav._handle_file_list_drag_move(
        QDragMoveEvent(
            _pos_on_row(nav._ordered_file_rows()[0], after=True),
            Qt.MoveAction | Qt.CopyAction,
            mime,
            Qt.LeftButton,
            Qt.NoModifier,
        ),
        nav._file_holder,
    )
    assert not nav._file_insert_line.isVisible()


def test_file_list_and_channel_pane_keep_move_vs_copy_actions(qapp, qtbot):
    nav = _shown_file_nav(qtbot, ("f0", FakeFd()), ("f1", FakeFd()))
    mime = _file_mime(["f0"])

    file_event = _file_list_drop(
        nav, mime, _pos_on_row(nav._ordered_file_rows()[-1], after=True)
    )
    assert file_event.dropAction() == Qt.MoveAction

    channel_event = QDropEvent(
        QPointF(4, 4), Qt.CopyAction | Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier
    )
    channel_event._mime_ref = mime
    nav.channel_list.dropEvent(channel_event)
    assert channel_event.dropAction() == Qt.CopyAction
    assert channel_event.isAccepted()


def test_file_row_drag_parent_is_stable_host(qapp, qtbot, monkeypatch):
    nav = _shown_file_nav(qtbot, ("f0", FakeFd()))
    parents = []

    class _FakeDrag:
        def __init__(self, parent):
            parents.append(parent)

        def setMimeData(self, mime):
            self.mime = mime

        def exec_(self, *args, **kwargs):
            return Qt.CopyAction

    monkeypatch.setattr("mf4_analyzer.ui.file_navigator.QDrag", _FakeDrag)
    row = nav._ordered_file_rows()[0]
    row._drag_start = QPoint(0, 0)
    from PyQt5.QtGui import QMouseEvent
    from PyQt5.QtCore import QEvent

    event = QMouseEvent(
        QEvent.MouseMove,
        QPoint(40, 40),
        Qt.NoButton,
        Qt.LeftButton,
        Qt.NoModifier,
    )
    row.mouseMoveEvent(event)
    assert parents == [nav.window()]


def test_file_navigator_forwards_record_curve_rows_and_visibility_signal(qapp, qtbot):
    nav = FileNavigator()
    qtbot.addWidget(nav)
    _add_attached(nav, "f0", FakeFd())
    assert hasattr(nav, "set_record_curve_rows")
    assert hasattr(nav, "clear_record_curve_rows")
    assert hasattr(nav, "record_curve_visibility_toggled")
    assert not hasattr(nav, "_hidden_curve_binding_ids")
    assert not hasattr(nav, "_record_visibility")

    rows = [make_record_row(owner_fid="f0", binding_id="b-nav")]
    nav.set_record_curve_rows("view-1", rows)
    qtbot.wait(0)
    assert record_binding_roles(nav) == [
        ("record_binding", "view-1", "b-nav", "f0", 5),
    ]
    for item, _data in iter_record_tree_items(nav):
        assert not item_holds_ndarray(item)

    emitted = []
    nav.record_curve_visibility_toggled.connect(
        lambda view_id, binding_id, visible: emitted.append(
            (view_id, binding_id, visible)
        )
    )
    nav.channel_list.record_curve_visibility_toggled.emit("view-1", "b-nav", False)
    qtbot.wait(0)
    assert emitted == [("view-1", "b-nav", False)]
    nav.clear_record_curve_rows()
    qtbot.wait(0)
    assert record_binding_roles(nav) == []


def test_file_rows_are_keyboard_reachable_and_use_existing_intents(qapp, qtbot):
    nav = _shown_file_nav(
        qtbot,
        ("f0", FakeFd(filename="alpha.csv")),
        ("f1", FakeFd(filename="beta.csv")),
    )
    nav.activateWindow()
    rows = nav._ordered_file_rows()
    first, second = rows
    assert first.focusPolicy() & Qt.TabFocus
    assert first.accessibleName() == "alpha.csv"
    assert first._btn_close.focusPolicy() & Qt.TabFocus
    assert first._btn_close.focusPolicy() != Qt.NoFocus

    first.setFocus(Qt.TabFocusReason)
    qapp.processEvents()
    with qtbot.waitSignal(nav.file_activated, timeout=200) as activated:
        qtbot.keyClick(first, Qt.Key_Return)
    assert activated.args == ["f0"]

    second.setFocus(Qt.TabFocusReason)
    qapp.processEvents()
    with qtbot.waitSignal(nav.file_activated, timeout=200) as activated:
        qtbot.keyClick(second, Qt.Key_Space)
    assert activated.args == ["f1"]

    first.setFocus(Qt.TabFocusReason)
    qapp.processEvents()
    qtbot.keyClick(first, Qt.Key_Down)
    qapp.processEvents()
    focused = QApplication.focusWidget()
    assert second.hasFocus() or focused is second

    with qtbot.waitSignal(nav.file_group_close_requested, timeout=200) as closer:
        qtbot.keyClick(second, Qt.Key_Delete)
    assert closer.args[0] == ["f1"]
    assert nav.ordered_file_fids() == ["f0", "f1"]
    assert nav.file_list_count() == 2


def test_file_delete_cancel_is_zero_mutation(qapp, qtbot):
    nav = _shown_file_nav(qtbot, ("f0", FakeFd(filename="keep.csv")))
    row = nav._ordered_file_rows()[0]
    row.setFocus(Qt.TabFocusReason)
    qapp.processEvents()
    before = nav.ordered_file_fids()
    with qtbot.waitSignal(nav.file_group_close_requested, timeout=200) as closer:
        with qtbot.assertNotEmitted(nav.file_order_requested):
            with qtbot.assertNotEmitted(nav.channels_changed):
                qtbot.keyClick(row, Qt.Key_Delete)
    assert closer.args[0] == ["f0"]
    assert nav.ordered_file_fids() == before
    assert nav.file_list_count() == 1
    assert "f0" in nav._rows or nav._fid_to_key.get("f0") in nav._rows


def test_alt_up_down_reorder_preserves_stable_identity(qapp, qtbot):
    nav = _shown_file_nav(
        qtbot,
        ("fid-aaa", FakeFd(filename="zeta.csv", short_name="zeta")),
        ("fid-bbb", FakeFd(filename="alpha.csv", short_name="alpha")),
        ("fid-ccc", FakeFd(filename="mid.csv", short_name="mid")),
    )
    captured = []

    def _capture(fids, target, placement):
        captured.append((list(fids), list(target), placement))

    nav.file_order_requested.connect(_capture)
    rows = nav._ordered_file_rows()
    assert [row.fid for row in rows] == ["fid-aaa", "fid-bbb", "fid-ccc"]
    rows[0].setFocus(Qt.TabFocusReason)
    qapp.processEvents()

    qtbot.keyClick(rows[0], Qt.Key_Down, Qt.AltModifier)
    qapp.processEvents()
    assert captured == [(["fid-aaa"], ["fid-bbb"], "after")]
    assert nav.ordered_file_fids() == ["fid-aaa", "fid-bbb", "fid-ccc"]

    nav.project_file_order(["fid-bbb", "fid-aaa", "fid-ccc"])
    assert nav.ordered_file_fids() == ["fid-bbb", "fid-aaa", "fid-ccc"]
    moved = {row.fid: row._rows_key for row in nav._ordered_file_rows()}
    assert moved["fid-aaa"] == "fid-aaa"
    assert moved["fid-bbb"] == "fid-bbb"

    captured.clear()
    source = "C:/data/grouped.hdf"
    grouped = _shown_file_nav(
        qtbot,
        ("g0", FakeFd(filepath=source, label_suffix="1 kHz")),
        ("g1", FakeFd(filepath=source, label_suffix="2 kHz")),
        ("g2", FakeFd(filename="other.csv")),
    )
    grouped.file_order_requested.connect(_capture)
    group_row = grouped._ordered_file_rows()[0]
    group_row.setFocus(Qt.TabFocusReason)
    qapp.processEvents()
    qtbot.keyClick(group_row, Qt.Key_Down, Qt.AltModifier)
    qapp.processEvents()
    assert captured == [(["g0", "g1"], ["g2"], "after")]
    assert grouped.ordered_file_fids() == ["g0", "g1", "g2"]


def test_focus_ring_is_visible_for_keyboard_focus(qapp):
    row = _FileRow("f0", FakeFd(filename="focus-me.csv"))
    assert row.focusPolicy() & Qt.TabFocus
    assert row.accessibleName() == "focus-me.csv"
    qss = load_style_qss()
    focus_idx = qss.find("#fileRow:focus")
    assert focus_idx != -1
    focus_block = qss[focus_idx:focus_idx + 240]
    assert "border-color:" in focus_block
    assert "border:" not in focus_block.split("{", 1)[1].split("}", 1)[0]


def _chrome_pixel(button):
    dpr = float(button.devicePixelRatioF() or 1.0)
    image = button.grab().toImage()
    x = min(image.width() - 1, max(0, round(2 * dpr)))
    y = min(image.height() - 1, max(0, round(2 * dpr)))
    return image.pixelColor(x, y)


def _is_accent_wash(color):
    return color.blue() >= color.red() + 10 and color.green() > color.red()


def _stub_menu_exec(monkeypatch, qapp, *, away, how, pointer_on_trigger=None):
    from PyQt5.QtTest import QTest
    from PyQt5.QtWidgets import QMenu

    def fake_exec(menu, *_args, **_kwargs):
        if pointer_on_trigger is not None:
            QCursor.setPos(pointer_on_trigger.mapToGlobal(pointer_on_trigger.rect().center()))
        else:
            QCursor.setPos(away)
        qapp.processEvents()
        chosen = None
        if how == "escape":
            QTest.keyClick(menu, Qt.Key_Escape)
        elif how == "action":
            actions = [action for action in menu.actions() if action.isEnabled()]
            if actions:
                chosen = actions[0]
                chosen.trigger()
        menu.hide()
        qapp.processEvents()
        return chosen

    monkeypatch.setattr(QMenu, "exec_", fake_exec)
    monkeypatch.setattr(QMenu, "exec", fake_exec)


@pytest.mark.parametrize("how", ["close", "escape", "action"])
def test_kebab_menu_dismiss_clears_stale_hover_without_mousemove(
    qapp, qtbot, monkeypatch, how,
):
    from mf4_analyzer.ui_kit import load_stylesheet

    old_sheet = qapp.styleSheet()
    old_style = qapp.style().objectName()
    try:
        qapp.setStyle("Fusion")
        load_stylesheet(qapp)
        nav = FileNavigator()
        qtbot.addWidget(nav)
        nav.resize(320, 360)
        nav.show()
        qtbot.waitExposed(nav)
        qapp.processEvents()
        if how == "action":
            nav.add_file("f0", FakeFd())

        btn = nav._btn_kebab
        idle = _chrome_pixel(btn)
        btn.setAttribute(Qt.WA_UnderMouse, True)
        away = btn.mapToGlobal(QPoint(btn.width() + 90, btn.height() // 2))
        QCursor.setPos(away)
        _stub_menu_exec(monkeypatch, qapp, away=away, how=how)
        nav._open_kebab()
        qapp.processEvents()

        local = btn.mapFromGlobal(QCursor.pos())
        assert not btn.rect().contains(local)
        assert not btn.testAttribute(Qt.WA_UnderMouse)
        assert not btn.underMouse()
        assert not btn.isDown()
        assert not btn.isChecked()
        dismissed = _chrome_pixel(btn)
        assert not _is_accent_wash(dismissed), dismissed.name()
        assert abs(dismissed.red() - idle.red()) <= 24
    finally:
        qapp.setStyleSheet(old_sheet)
        qapp.setStyle(old_style)


def test_kebab_menu_keeps_hover_when_pointer_stays_on_trigger(qapp, qtbot, monkeypatch):
    from mf4_analyzer.ui_kit import load_stylesheet

    old_sheet = qapp.styleSheet()
    try:
        qapp.setStyle("Fusion")
        load_stylesheet(qapp)
        nav = FileNavigator()
        qtbot.addWidget(nav)
        nav.resize(320, 360)
        nav.show()
        qtbot.waitExposed(nav)
        btn = nav._btn_kebab
        btn.setAttribute(Qt.WA_UnderMouse, True)
        away = btn.mapToGlobal(QPoint(btn.width() + 90, btn.height() // 2))
        QCursor.setPos(btn.mapToGlobal(btn.rect().center()))
        _stub_menu_exec(
            monkeypatch, qapp, away=away, how="close", pointer_on_trigger=btn,
        )
        nav._open_kebab()
        qapp.processEvents()
        assert btn.rect().contains(btn.mapFromGlobal(QCursor.pos()))
        assert btn.testAttribute(Qt.WA_UnderMouse)
        assert not btn.isChecked()
    finally:
        qapp.setStyleSheet(old_sheet)


def test_follow_menu_dismiss_does_not_clear_active_chrome(qapp, qtbot, monkeypatch):
    from mf4_analyzer.ui.main_window.file_scope_follow import FollowPrefs
    from mf4_analyzer.ui_kit import load_stylesheet

    old_sheet = qapp.styleSheet()
    try:
        qapp.setStyle("Fusion")
        load_stylesheet(qapp)
        nav = FileNavigator()
        qtbot.addWidget(nav)
        nav.resize(320, 360)
        nav.show()
        qtbot.waitExposed(nav)
        nav.set_follow_prefs(FollowPrefs(True, False, False))
        qapp.processEvents()
        btn = nav.btn_auto_attach
        assert btn.property("active") == "true"
        btn.setAttribute(Qt.WA_UnderMouse, True)
        away = btn.mapToGlobal(QPoint(btn.width() + 90, btn.height() // 2))
        QCursor.setPos(away)
        _stub_menu_exec(monkeypatch, qapp, away=away, how="close")
        nav._open_follow_menu()
        qapp.processEvents()

        assert btn.property("active") == "true"
        assert not btn.isChecked()
        assert not btn.testAttribute(Qt.WA_UnderMouse)
        assert _is_time_wash(_follow_pixel(btn))
        assert not btn.rect().contains(btn.mapFromGlobal(QCursor.pos()))
    finally:
        qapp.setStyleSheet(old_sheet)


def test_channel_tip_appends_the_recipe_summary():
    import pandas as pd
    from mf4_analyzer.io.file_data import FileData
    from mf4_analyzer.signal.channel_recipe import make_single
    from mf4_analyzer.ui.widgets.channel_tree import _channel_tip

    frame = pd.DataFrame({"time": [0.0, 0.1, 0.2], "speed": [1.0, 2.0, 4.0]})
    fd = FileData("steer.csv", frame, list(frame.columns), {"speed": "rpm"})
    fd.channel_edits.record_derive(
        make_single("d_dt_speed", "rpm", "derivative", "speed", None)
    )
    fd.channel_units["d_dt_speed"] = "rpm"
    assert _channel_tip("d_dt_speed", fd) == "d_dt_speed [rpm]\nd/dt(speed)"
    assert _channel_tip("speed", fd) == "speed [rpm]"


def test_file_card_shows_the_mean_rate_of_a_receive_stamped_clock(qapp, qtbot):
    """Spec 2026-12-05 D2/D5: 1/1/4 ms stamps of a 2 ms source read 500.0 Hz, no suffix."""
    import numpy as np
    import pandas as pd

    from mf4_analyzer.io.file_data import FileData

    dt = np.resize(np.array([0.001, 0.001, 0.004]), 3000)
    time = np.concatenate([[0.0], np.cumsum(dt)])
    frame = pd.DataFrame({"time": time, "sig": np.zeros(time.size)})
    fd = FileData("burst.csv", frame, list(frame.columns), {"sig": ""})
    nav = FileNavigator()
    qtbot.addWidget(nav)
    nav.add_file("f0", fd)
    texts = [row._lbl_meta.text() for row in nav.findChildren(_FileRow)]
    assert texts and "500.0 Hz" in texts[0]
    assert "（" not in texts[0]


@pytest.mark.parametrize("dbc", [False, True])
def test_alignment_labels_follow_the_grouped_file_and_only_show_in_time(qapp, qtbot, tmp_path, dbc):
    from mf4_analyzer.ui_kit import load_stylesheet

    load_stylesheet(qapp)
    nav = FileNavigator()
    qtbot.addWidget(nav)
    nav.resize(nav.default_expanded_width(), 700)
    nav.show()
    nav.add_file("a", FakeFd(filepath=tmp_path / "a.csv"))
    for fid in ("x", "y"):
        fd = FakeFd(filepath=tmp_path / ("can.blf" if dbc else "multi.wwt"), label_suffix=fid)
        if dbc:
            fd.source_metadata = {"dbc_paths": ["vehicle.dbc"], "dbc_auto": True}
        nav.add_file(fid, fd)
    nav.set_attached_file_ids(["a", "y"])
    nav.set_attachment_context(view_name="View 1")
    nav.set_alignment_labels({"y": "左移 1.152 s"})
    qapp.processEvents()
    qapp.processEvents()
    button = nav.file_row_for("x")._btn_alignment
    assert not nav.file_row_for("a")._btn_alignment.isVisible()
    assert button.isVisible() and button.text() == "左移 1.152 s"
    assert "重新对齐" in button.accessibleName()
    assert nav._file_scroll.horizontalScrollBar().maximum() == 0
    with qtbot.waitSignal(nav.alignment_requested) as hit:
        button.click()
    assert hit.args == ["y"]
    nav.set_page_mode("fft")
    assert not button.isVisible()
    nav.set_page_mode("time")
    nav.set_alignment_labels({})
    assert not button.isVisible()
