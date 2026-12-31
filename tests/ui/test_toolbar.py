from PyQt5.QtWidgets import QWidget

from mf4_analyzer.ui.toolbar import Toolbar
from mf4_analyzer.ui_kit.motion import DURATION_MS
from tests.ui_kit._qss_parse import load_style_qss


def test_toolbar_constructs(qapp):
    tb = Toolbar()
    assert isinstance(tb, QWidget)


def test_toolbar_mode_changed_emits(qapp, qtbot):
    tb = Toolbar()
    qtbot.addWidget(tb)
    with qtbot.waitSignal(tb.mode_changed, timeout=200) as blocker:
        tb.btn_mode_fft.click()
    assert blocker.args == ['fft']
    assert tb.btn_mode_fft.isChecked()


def test_toolbar_enabled_matrix(qapp):
    tb = Toolbar()
    # Construction is the empty-session row: 保存 stays off until a file lands.
    # Recent-open caret does not depend on the current session.
    assert tb.btn_add.isEnabled()
    assert tb.btn_open_caret.isEnabled()
    assert not tb.btn_save_project.isEnabled()
    assert not tb.btn_save_caret.isEnabled()
    assert not tb.btn_save_project_as.isEnabled()
    assert not hasattr(tb, "btn_new_project")
    assert not tb.btn_close_project.isEnabled()
    assert tb.btn_batch.isEnabled()
    tb.set_enabled_for_mode('time', has_file=True)
    assert tb.btn_batch.isEnabled()
    assert tb.btn_save_project.isEnabled()
    assert tb.btn_save_caret.isEnabled()
    tb.set_enabled_for_mode('fft', has_file=True)
    assert tb.btn_batch.isEnabled()
    tb.set_enabled_for_mode('time', has_file=False)
    assert not tb.btn_save_project.isEnabled()
    assert not tb.btn_save_caret.isEnabled()
    assert not tb.btn_save_project_as.isEnabled()
    assert not tb.btn_close_project.isEnabled()
    assert tb.btn_batch.isEnabled()


def test_toolbar_batch_requested_emits(qapp, qtbot):
    tb = Toolbar()
    qtbot.addWidget(tb)
    with qtbot.waitSignal(tb.batch_requested, timeout=200):
        tb.btn_batch.click()


def test_toolbar_ultraview_requested_emits(qapp, qtbot):
    """Open intent now comes from the View-rail Dock, not a Toolbar 总览 chip."""
    from mf4_analyzer.ui.chart_stack import ChartStack
    from mf4_analyzer.ui.view_state import ViewManager

    tb = Toolbar()
    qtbot.addWidget(tb)
    assert not hasattr(tb, "btn_mode_ultraview")
    assert not hasattr(tb, "btn_ultraview") or tb.btn_ultraview.isHidden()
    assert not hasattr(tb, "ultraview_requested")

    cs = ChartStack()
    qtbot.addWidget(cs)
    cs.attach_view_tabbar(ViewManager())
    with qtbot.waitSignal(cs.open_ultraview_requested, timeout=200):
        cs.ultraview_entry.click()


def test_toolbar_batch_icon_is_distinct_from_export(qapp, qtbot):
    tb = Toolbar()
    qtbot.addWidget(tb)

    assert not tb.btn_batch.icon().isNull()
    assert tb.btn_batch.icon().cacheKey() != tb.btn_add.icon().cacheKey()


def test_toolbar_exposes_fft_time_mode(qtbot):
    from mf4_analyzer.ui.toolbar import Toolbar

    tb = Toolbar()
    qtbot.addWidget(tb)
    seen = []
    tb.mode_changed.connect(seen.append)
    tb.btn_mode_fft_time.click()

    assert tb.current_mode() == 'fft_time'
    assert seen[-1] == 'fft_time'
    assert tb.btn_mode_fft_time.text() == '时频'


def test_toolbar_exposes_five_exact_mode_names_and_keys(qtbot):
    tb = Toolbar()
    qtbot.addWidget(tb)

    buttons = [
        tb.btn_mode_time,
        tb.btn_mode_fft,
        tb.btn_mode_fft_time,
        tb.btn_mode_order,
        tb.btn_mode_frf,
    ]
    assert [button.text() for button in buttons] == [
        "时域", "频谱", "时频", "阶次", "频响",
    ]
    assert [button.property("segment") for button in buttons] == [
        "time", "fft", "fft_time", "order", "frf",
    ]
    assert "FFT" in tb.btn_mode_fft.toolTip()
    assert "FRF" in tb.btn_mode_frf.toolTip()
    assert not hasattr(tb, "btn_mode_ultraview")
    assert not hasattr(tb, "btn_ultraview") or tb.btn_ultraview.isHidden()

    seen = []
    tb.mode_changed.connect(seen.append)
    tb.btn_mode_frf.click()
    assert tb.current_mode() == "frf"
    assert seen == ["frf"]
    assert tb.btn_mode_frf.isChecked()
    assert sum(button.isChecked() for button in buttons) == 1


def test_toolbar_frf_unselected_uses_the_same_segment_style_as_other_modes():

    qss = load_style_qss()
    selector = qss[qss.index('Toolbar QPushButton[segment="time"]'):qss.index('Toolbar QPushButton[segment]:hover')]
    assert 'Toolbar QPushButton[segment="frf"]' in selector
    assert 'Toolbar QPushButton[segment="ultraview"]' not in selector


def test_toolbar_mode_zone_keeps_button_positions_without_dividers(qtbot, qapp):
    from PyQt5.QtCore import QPoint

    tb = _show_main_toolbar(qtbot, qapp, width=980, load_qss=True)
    zone = tb._mode_zone
    # Preserve the original zone width. The checked border no longer shifts siblings.
    for width, zone_width, button_lefts in (
        (980, 268, [385, 427, 469, 511, 553]),
        (1440, 468, [515, 597, 679, 761, 843]),
    ):
        tb.resize(width, 44)
        qapp.processEvents()
        assert tb.height() == 44
        assert abs(zone.geometry().center().x() - tb.rect().center().x()) <= 1
        assert zone.width() == zone_width
        assert [b.mapTo(tb, QPoint()).x() for b in _mode_buttons(tb)] == button_lefts
        assert tb._mode_segment.x() == zone.width() - tb._mode_segment.geometry().right() - 1 == 26
    assert zone.findChild(QWidget, "modeZoneDivider") is None
    assert zone.findChild(QWidget, "modeZoneDividerTick") is None
    assert tb._mode_active_dots["time"].isVisible()
    assert not tb._mode_active_dots["fft"].isVisible()

    tb.btn_mode_fft.click()
    assert not tb._mode_active_dots["time"].isVisible()
    assert tb._mode_active_dots["fft"].isVisible()


def test_toolbar_mode_compact_threshold_keeps_previous_chrome_budget(qtbot, qapp, monkeypatch):
    tb = _show_main_toolbar(qtbot, qapp, load_qss=True)
    metrics = tb.fontMetrics()
    # The old chrome consumed 2 × (6 margin + 8 marker + 12 gap) + 4 segment padding.
    threshold = 56 + sum(
        max(60, 40 + metrics.horizontalAdvance(b.text())) + 2 for b in _mode_buttons(tb)
    )
    monkeypatch.setattr(tb, "_mode_zone_budget", lambda: threshold - 1)
    tb._apply_mode_compact()
    assert tb.is_mode_compact()
    monkeypatch.setattr(tb, "_mode_zone_budget", lambda: threshold)
    tb._apply_mode_compact()
    assert not tb.is_mode_compact()


def test_toolbar_theme_toggle_keeps_its_square_under_the_icon_role_qss(qtbot, qapp):
    """The role QSS min-size replaces setFixedSize on polish; sizeHint holds 28 px."""
    from PyQt5.QtWidgets import QToolButton
    from mf4_analyzer.ui_kit import load_stylesheet

    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    tb = Toolbar()
    qtbot.addWidget(tb)
    tb.resize(1440, 44)
    tb.show()
    qtbot.wait(20)
    toggle = tb.findChild(QToolButton, "toolbarThemeToggle")
    assert toggle.property("role") == "icon"
    assert (toggle.width(), toggle.height()) == (28, 28)
    assert toggle.geometry().right() < tb._logo_label.mapTo(
        toggle.parentWidget(), tb._logo_label.rect().topLeft()).x()


def test_toolbar_checked_segment_size_follows_the_click(qtbot, qapp):
    """:checked adds a border, so the newly checked segment must be re-measured.

    Without a repolish on the mode change the old segment kept the checked size
    and the new one its unchecked size until a global repolish (theme switch)
    moved them, so the same screen rendered differently before and after.
    """
    from mf4_analyzer.ui_kit import load_stylesheet

    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    tb = Toolbar()
    qtbot.addWidget(tb)
    tb.resize(1440, 44)
    tb.show()
    qtbot.wait(20)
    checked_size = tb.btn_mode_time.size()
    unchecked_size = tb.btn_mode_fft.size()
    assert checked_size != unchecked_size

    tb.btn_mode_fft.click()
    qtbot.wait(20)

    assert tb.btn_mode_fft.size() == checked_size
    assert tb.btn_mode_time.size() == unchecked_size


def test_toolbar_mode_zone_recenters_when_top_actions_change(qtbot, qapp):
    """Future additions on either side must rebalance the mirrored hosts."""
    from PyQt5.QtWidgets import QPushButton

    tb = Toolbar()
    qtbot.addWidget(tb)
    tb.resize(1440, 44)
    tb.show()
    qtbot.wait(20)

    extra = QPushButton("临时功能", tb._left_widget)
    tb._left_layout.addWidget(extra)
    qtbot.wait(30)

    expected_width = max(
        tb._left_layout.sizeHint().width(),
        tb._right_layout.sizeHint().width(),
        1,
    )
    assert tb._left_widget.width() == tb._right_widget.width() == expected_width
    assert abs(tb._mode_zone.geometry().center().x() - tb.rect().center().x()) <= 1

    tb._left_layout.removeWidget(extra)
    extra.deleteLater()
    qtbot.wait(30)
    assert abs(tb._mode_zone.geometry().center().x() - tb.rect().center().x()) <= 1

    # Deliberately exceed the normal left group: this proves a future right
    # action can grow the mirror width instead of shifting the center zone.
    right_extra = QPushButton("右侧临时功能" * 10, tb._right_widget)
    tb._right_layout.addWidget(right_extra)
    qtbot.wait(30)

    expected_width = max(
        tb._left_layout.sizeHint().width(),
        tb._right_layout.sizeHint().width(),
        1,
    )
    assert expected_width > tb._left_layout.sizeHint().width()
    assert tb._left_widget.width() == tb._right_widget.width() == expected_width
    assert abs(tb._mode_zone.geometry().center().x() - tb.rect().center().x()) <= 1

    tb._right_layout.removeWidget(right_extra)
    right_extra.deleteLater()
    qtbot.wait(30)
    assert abs(tb._mode_zone.geometry().center().x() - tb.rect().center().x()) <= 1



def test_toolbar_open_save_split_and_no_export(qtbot):
    from mf4_analyzer.ui.toolbar import Toolbar, _SAVE_CARET_WIDTH
    tb = Toolbar(); qtbot.addWidget(tb)
    assert tb.btn_add.text() == "打开"
    assert tb.btn_add.objectName() == "toolbarOpenMain"
    assert tb._open_split.objectName() == "toolbarOpenSplit"
    assert tb.btn_open_caret.objectName() == "toolbarOpenCaret"
    assert tb.btn_open_caret.text() == ""
    assert tb.btn_open_caret.width() == _SAVE_CARET_WIDTH
    assert tb.btn_add.property("role") == "primary"
    assert tb.btn_open_caret.property("role") == "primary"
    assert hasattr(tb, "btn_save_project")
    assert tb.btn_save_project.text() == "保存"
    assert hasattr(tb, "btn_save_caret")
    assert tb.btn_save_caret.text() == ""
    assert hasattr(tb, "btn_save_project_as")
    assert tb.btn_save_project_as.text() == "另存为…"
    assert tb.btn_save_project_as.parent() is tb._save_menu
    assert not hasattr(tb, "btn_export")
    assert hasattr(tb, "open_requested")
    assert hasattr(tb, "recent_menu_about_to_show")
    assert hasattr(tb, "recent_open_requested")
    assert hasattr(tb, "recent_clear_requested")
    assert hasattr(tb, "save_project_requested")
    assert hasattr(tb, "save_project_as_requested")
    assert not hasattr(tb, "export_requested")


def test_toolbar_open_keeps_primary_entry_cue_and_other_file_actions_are_secondary(qtbot):
    tb = Toolbar()
    qtbot.addWidget(tb)

    assert tb.btn_add.property("role") == "primary"
    assert tb.btn_open_caret.property("role") == "primary"
    assert [button.property("role") for button in (
        tb.btn_save_project, tb.btn_save_caret, tb.btn_batch,
    )] == ["secondary"] * 3


def test_toolbar_primary_open_matches_secondary_file_action_height(qtbot, qapp):
    from mf4_analyzer.ui_kit import load_stylesheet

    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    tb = Toolbar()
    qtbot.addWidget(tb)
    tb.resize(720, 44)
    tb.show()
    qtbot.wait(20)

    assert (
        tb.btn_add.height()
        == tb.btn_open_caret.height()
        == tb.btn_save_project.height()
        == tb.btn_save_caret.height()
        == tb.btn_batch.height()
    )
    assert abs(tb._open_split.height() - tb._save_split.height()) <= 2
    assert abs(tb._save_split.height() - tb.btn_batch.height()) <= 2
    assert tb.btn_save_caret.width() < tb.btn_save_project.width()


def test_toolbar_open_uses_the_same_weight_as_save_and_batch(qtbot, qapp):
    from PyQt5.QtGui import QFont
    from mf4_analyzer.ui_kit import load_stylesheet

    previous = qapp.styleSheet()
    try:
        load_stylesheet(qapp)
        tb = Toolbar()
        qtbot.addWidget(tb)
        tb.show()
        qapp.processEvents()
        # 打开 has the same light surface as its neighbours; bold belongs to
        # titles, the current selection and solid primary buttons only.
        weights = {b.text(): b.font().weight() for b in (tb.btn_add, tb.btn_save_project, tb.btn_batch)}
        assert set(weights.values()) == {QFont.Normal}, weights
    finally:
        qapp.setStyleSheet(previous)


def test_toolbar_open_stays_content_sized_and_secondary_file_actions_match(qtbot, qapp):
    from mf4_analyzer.ui.toolbar import _SAVE_CARET_WIDTH
    from mf4_analyzer.ui_kit import load_stylesheet

    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    tb = Toolbar()
    qtbot.addWidget(tb)
    tb.resize(1280, 44)
    tb.show()
    qtbot.wait(20)

    assert tb._open_split.width() <= tb.btn_batch.width()
    assert abs(tb._open_split.height() - tb.btn_batch.height()) <= 2
    assert abs(tb._open_split.height() - tb._save_split.height()) <= 2
    assert tb._open_split.width() <= tb._open_split.sizeHint().width() + 1
    assert abs(tb._save_split.width() - tb.btn_batch.width()) <= 1
    assert tb.btn_open_caret.width() == _SAVE_CARET_WIDTH
    assert tb.btn_save_caret.width() == _SAVE_CARET_WIDTH
    assert tb.btn_save_caret.width() < tb.btn_save_project.width()


def test_toolbar_save_split_emits_save_and_save_as(qtbot):
    tb = Toolbar()
    qtbot.addWidget(tb)
    tb.set_enabled_for_mode("time", has_file=True)
    with qtbot.waitSignal(tb.save_project_requested, timeout=200):
        tb.btn_save_project.click()
    with qtbot.waitSignal(tb.save_project_as_requested, timeout=200):
        tb.btn_save_project_as.trigger()


def test_toolbar_save_caret_opens_rounded_save_as_menu(qtbot, qapp):
    from mf4_analyzer.ui_kit import load_stylesheet

    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    tb = Toolbar()
    qtbot.addWidget(tb)
    tb.set_enabled_for_mode("time", has_file=True)
    tb.show()
    qtbot.waitExposed(tb)
    tb.btn_save_caret.click()
    qapp.processEvents()
    assert tb._save_menu.isVisible()
    texts = [action.text() for action in tb._save_menu.actions() if action.text()]
    assert texts == ["另存为…", "关闭项目…"]
    tb._save_menu.close()


def test_toolbar_project_name_lives_inside_mirrored_left_host(qtbot, qapp):
    from PyQt5.QtGui import QFont
    from mf4_analyzer.ui_kit import load_stylesheet

    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    tb = Toolbar()
    qtbot.addWidget(tb)
    assert tb.lbl_project_session.parent() is tb._left_widget
    assert tb.lbl_project_session.isHidden()
    tb.set_project_session_chrome(
        display_name="1.tlproj",
        tooltip="/tmp/1.tlproj",
        dirty=False,
        can_save=True,
        can_close=True,
        bound=True,
    )
    tb.resize(1440, 44)
    tb.show()
    qapp.processEvents()
    assert tb.lbl_project_session.isVisible()
    assert "1.tlproj" in tb.lbl_project_session.text()
    assert tb.lbl_project_session.font().weight() >= QFont.DemiBold
    assert tb.lbl_project_session.height() >= tb.btn_save_project.height() - 4
    tb.set_project_session_chrome(
        display_name="未命名项目",
        tooltip="未命名项目",
        dirty=False,
        can_save=False,
        can_close=False,
        bound=False,
    )
    qapp.processEvents()
    assert tb.lbl_project_session.isHidden()


def test_toolbar_project_session_chrome_dirty_star_skips_unchanged(qtbot, qapp):
    from mf4_analyzer.ui_kit import load_stylesheet

    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    tb = Toolbar()
    qtbot.addWidget(tb)
    kwargs = dict(
        display_name="A.tlproj",
        tooltip="/tmp/A.tlproj",
        can_save=True,
        can_close=True,
        bound=True,
    )
    tb.set_project_session_chrome(dirty=False, **kwargs)
    assert "A.tlproj" in tb.lbl_project_session.text()
    assert "*" not in tb.lbl_project_session.text()

    syncs = []
    real_sync = tb._schedule_mirror_sync

    def _count_sync():
        syncs.append(1)
        return real_sync()

    tb._schedule_mirror_sync = _count_sync
    tb.set_project_session_chrome(dirty=False, **kwargs)
    tb.set_project_session_chrome(dirty=False, **kwargs)
    assert syncs == []
    tb.set_project_session_chrome(dirty=True, **kwargs)
    assert syncs == [1]
    assert "*" in tb.lbl_project_session.text()
    tb.set_project_session_chrome(dirty=True, **kwargs)
    assert syncs == [1]


def test_save_caret_menu_dismiss_clears_stale_hover_on_caret(qtbot, qapp):
    from PyQt5.QtCore import QPoint, Qt
    from PyQt5.QtGui import QCursor
    from mf4_analyzer.ui_kit import load_stylesheet

    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    tb = Toolbar()
    qtbot.addWidget(tb)
    tb.set_enabled_for_mode("time", has_file=True)
    tb.show()
    qtbot.waitExposed(tb)
    btn = tb.btn_save_caret
    btn.setAttribute(Qt.WA_UnderMouse, True)
    tb._open_save_menu()
    qapp.processEvents()
    assert tb._save_menu.isVisible()
    QCursor.setPos(btn.mapToGlobal(QPoint(-80, btn.height() // 2)))
    qapp.processEvents()
    tb._save_menu.close()
    qapp.processEvents()
    qapp.processEvents()
    assert not btn.rect().contains(btn.mapFromGlobal(QCursor.pos()))
    assert not btn.testAttribute(Qt.WA_UnderMouse)
    assert not btn.isDown()
    assert not btn.isChecked()


def _mode_buttons(tb):
    return [
        tb.btn_mode_time,
        tb.btn_mode_fft,
        tb.btn_mode_fft_time,
        tb.btn_mode_order,
        tb.btn_mode_frf,
    ]


def _mapped_mode_rect(tb, button):
    from PyQt5.QtCore import QPoint, QRect

    host = tb._mode_segment
    return QRect(button.mapTo(host, QPoint(0, 0)), button.size())


def _show_main_toolbar(qtbot, qapp, *, width=1440, load_qss=False):
    if load_qss:
        from mf4_analyzer.ui_kit import load_stylesheet

        qapp.setStyle("Fusion")
        load_stylesheet(qapp)
    tb = Toolbar()
    qtbot.addWidget(tb)
    tb.resize(width, 44)
    tb.show()
    qapp.processEvents()
    return tb


def test_toolbar_five_modes_go_icon_only_when_narrow_and_restore_labels_when_wide(qtbot, qapp):
    from mf4_analyzer.ui_kit import load_stylesheet

    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    tb = Toolbar()
    qtbot.addWidget(tb)
    buttons = _mode_buttons(tb)

    tb.resize(980, 44)
    tb.show()
    qtbot.wait(30)
    assert tb.is_mode_compact()
    assert all(button.text() == "" for button in buttons)
    geoms = [button.geometry() for button in buttons]
    for left, right in zip(geoms, geoms[1:]):
        assert left.right() <= right.left()
        assert not left.intersects(right)

    tb.resize(1600, 44)
    qtbot.wait(30)
    assert not tb.is_mode_compact()
    assert [button.text() for button in buttons] == [
        "时域", "频谱", "时频", "阶次", "频响",
    ]


def _recent_entry(path, kind, opened_at="2026-09-04T21:32:00"):
    from mf4_analyzer.ui.recent_files import RecentEntry
    return RecentEntry(path=str(path), kind=kind, opened_at=opened_at)


def _recent_popup(tb):
    from mf4_analyzer.ui.widgets.recent_open_popup import RecentOpenPopup

    popups = tb.findChildren(RecentOpenPopup)
    assert len(popups) == 1
    return popups[0]


def test_set_recent_entries_projects_global_mru_into_single_popup(qtbot, tmp_path):
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QTableView

    from mf4_analyzer.ui.toolbar import Toolbar

    proj = tmp_path / "p.tlproj"
    present = tmp_path / "run.wwt"
    missing = tmp_path / "gone.mf4"
    proj.write_text("{}", encoding="utf-8")
    present.write_text("x", encoding="utf-8")
    tb = Toolbar()
    qtbot.addWidget(tb)
    tb.set_recent_entries((
        _recent_entry(present, "file"),
        _recent_entry(proj, "project"),
        _recent_entry(missing, "file"),
    ))
    popup = _recent_popup(tb)
    names = [match.filename for match in popup._matches]
    assert names == [present.name, proj.name, missing.name]
    assert popup.testAttribute(Qt.WA_TranslucentBackground)
    table = popup.findChild(QTableView, "recentOpenTable")
    assert table is not None
    assert popup.findChild(QWidget, "recentOpenClear").isEnabled()


def test_set_recent_entries_empty_disables_footer(qtbot):
    tb = Toolbar()
    qtbot.addWidget(tb)
    tb.set_recent_entries(())
    popup = _recent_popup(tb)
    assert popup.findChild(QWidget, "recentOpenEmptyTitle").text() == "暂无最近记录"
    assert not popup.findChild(QWidget, "recentOpenClear").isEnabled()


def test_recent_row_click_emits_open_requested(qtbot, tmp_path):
    from PyQt5.QtWidgets import QTableView

    present = tmp_path / "run.wwt"
    present.write_text("x", encoding="utf-8")
    tb = Toolbar()
    qtbot.addWidget(tb)
    tb.show()
    qtbot.waitExposed(tb)
    tb.set_recent_entries((_recent_entry(present, "file"),))
    popup = _recent_popup(tb)
    popup.reset_for_show()
    table = popup.findChild(QTableView, "recentOpenTable")
    with qtbot.waitSignal(tb.recent_open_requested, timeout=400) as blocker:
        table.clicked.emit(table.model().index(0, 0))
    assert blocker.args == [str(present)]


def test_recent_footer_emits_clear_requested(qtbot, tmp_path):
    present = tmp_path / "run.wwt"
    present.write_text("x", encoding="utf-8")
    tb = Toolbar()
    qtbot.addWidget(tb)
    tb.set_recent_entries((_recent_entry(present, "file"),))
    with qtbot.waitSignal(tb.recent_clear_requested, timeout=200):
        _recent_popup(tb).findChild(QWidget, "recentOpenClear").click()


def test_missing_recent_row_does_not_emit_open(qtbot, tmp_path):
    from PyQt5.QtWidgets import QTableView

    missing = tmp_path / "gone.mf4"
    tb = Toolbar()
    qtbot.addWidget(tb)
    opened = []
    tb.recent_open_requested.connect(opened.append)
    tb.set_recent_entries((_recent_entry(missing, "file"),))
    popup = _recent_popup(tb)
    popup.reset_for_show()
    table = popup.findChild(QTableView, "recentOpenTable")
    table.clicked.emit(table.model().index(0, 0))
    assert opened == []


def test_open_caret_does_not_emit_open_requested(qtbot):
    tb = Toolbar()
    qtbot.addWidget(tb)
    tb.show()
    qtbot.waitExposed(tb)
    opened = []
    tb.open_requested.connect(lambda: opened.append("open"))
    tb.btn_open_caret.click()
    assert opened == []
    popup = _recent_popup(tb)
    if popup.isVisible():
        popup.close()


def test_show_recent_popup_is_single_instance_and_refocuses(qtbot, tmp_path):
    present = tmp_path / "run.wwt"
    present.write_text("x", encoding="utf-8")
    tb = Toolbar()
    qtbot.addWidget(tb)
    tb.show()
    qtbot.waitExposed(tb)
    shown = []
    tb.recent_menu_about_to_show.connect(lambda: shown.append("show"))
    tb.set_recent_entries((_recent_entry(present, "file"),))
    tb.show_recent_popup()
    popup = _recent_popup(tb)
    assert popup.isVisible()
    assert shown == ["show"]
    tb.show_recent_popup()
    assert popup.isVisible()
    assert shown == ["show"]
    assert popup._search.hasFocus()
    popup.close()


def test_toolbar_production_light_uses_navigation_slide_and_keeps_five_keys(
    qtbot, qapp,
):
    import pytest
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QSignalSpy, QTest
    from PyQt5.QtWidgets import QWidget

    from mf4_analyzer.ui_kit.motion import (
        DURATION_MS,
        POLICY_LIGHT,
        selection_easing,
    )

    tb = _show_main_toolbar(qtbot, qapp)
    buttons = _mode_buttons(tb)
    assert tb.motion_policy() == POLICY_LIGHT
    assert tb.height() == 44
    assert [button.text() for button in buttons] == [
        "时域", "频谱", "时频", "阶次", "频响",
    ]
    assert [button.property("segment") for button in buttons] == [
        "time", "fft", "fft_time", "order", "frf",
    ]
    assert "Time Domain" in tb.btn_mode_time.toolTip()
    assert "FFT" in tb.btn_mode_fft.toolTip()
    assert "FFT vs Time" in tb.btn_mode_fft_time.toolTip()
    assert "Order" in tb.btn_mode_order.toolTip()
    assert "FRF" in tb.btn_mode_frf.toolTip()
    assert tb._mode_active_dots["time"].isVisible()
    assert not hasattr(tb, "btn_mode_ultraview")

    driver = tb._motion_driver
    pill = tb._selection_pill
    assert driver is not None and pill is not None
    assert "_motion_driver" not in tb.__dict__
    assert not driver.is_active()
    assert pill.geometry() == _mapped_mode_rect(tb, tb.btn_mode_time)
    plates = [
        child
        for child in tb._mode_segment.findChildren(QWidget)
        if child.objectName() == "selectionIndicatorPlate"
    ]
    assert plates == [pill]
    qss = tb._mode_segment.styleSheet()
    assert "background-color: transparent" in qss
    assert "border:" not in qss

    spy = QSignalSpy(tb.mode_changed)
    QTest.mouseClick(tb.btn_mode_fft, Qt.LeftButton)

    assert tb.current_mode() == "fft"
    assert list(spy) == [["fft"]]
    assert tb.btn_mode_fft.isChecked()
    assert tb._mode_active_dots["fft"].isVisible()
    assert not tb._mode_active_dots["time"].isVisible()
    assert driver.is_active()
    assert driver.clock().duration() == DURATION_MS["selection_navigation"] == 100
    used = driver.clock().easingCurve()
    assert used.valueForProgress(0.25) == pytest.approx(0.735, abs=0.005)
    assert used.valueForProgress(0.50) == pytest.approx(0.937, abs=0.005)
    assert used.valueForProgress(0.25) == pytest.approx(
        selection_easing().valueForProgress(0.25), abs=0.001
    )

    clock = driver.clock()
    clock.setCurrentTime(0)
    assert pill.geometry() == _mapped_mode_rect(tb, tb.btn_mode_time)
    clock.setCurrentTime(DURATION_MS["selection_navigation"] // 3)
    mid = pill.geometry()
    assert _mapped_mode_rect(tb, tb.btn_mode_time).x() < mid.x() < _mapped_mode_rect(
        tb, tb.btn_mode_fft
    ).x()
    clock.setCurrentTime(DURATION_MS["selection_navigation"])
    assert not driver.is_active()
    assert pill.geometry() == _mapped_mode_rect(tb, tb.btn_mode_fft)
    assert list(spy) == [["fft"]]


def test_toolbar_starts_feedback_before_mode_changed_delivery(qtbot, qapp):
    """Synchronous section work must see the navigation feedback already live."""
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QTest

    tb = _show_main_toolbar(qtbot, qapp)
    seen = []

    def observe_delivery(mode):
        driver = tb._motion_driver
        seen.append((
            mode,
            tb.btn_mode_fft.isChecked(),
            tb._mode_active_dots["fft"].isVisible(),
            driver.target(),
            driver.is_active(),
        ))

    tb.mode_changed.connect(observe_delivery)
    QTest.mouseClick(tb.btn_mode_fft, Qt.LeftButton)

    assert seen == [(
        "fft",
        True,
        True,
        _mapped_mode_rect(tb, tb.btn_mode_fft),
        True,
    )]


def test_toolbar_reentrant_programmatic_mode_does_not_replay_outer_indicator(
    qtbot, qapp,
):
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QTest

    tb = _show_main_toolbar(qtbot, qapp)
    delivered = []

    def choose_frf_from_fft(mode):
        delivered.append(mode)
        if mode == "fft":
            tb._set_mode("frf")

    tb.mode_changed.connect(choose_frf_from_fft)
    QTest.mouseClick(tb.btn_mode_fft, Qt.LeftButton)

    assert delivered == ["fft", "frf"]
    assert tb.current_mode() == "frf"
    assert tb._motion_driver.target() == _mapped_mode_rect(tb, tb.btn_mode_frf)
    assert not tb._motion_driver.is_active()


def test_toolbar_destroyed_by_mode_receiver_has_no_post_delivery_access(qapp):
    from PyQt5 import sip
    from PyQt5.QtCore import QCoreApplication, QEvent

    tb = Toolbar()

    def destroy_toolbar(_mode):
        tb.deleteLater()
        QCoreApplication.sendPostedEvents(tb, QEvent.DeferredDelete)

    tb.mode_changed.connect(destroy_toolbar)
    tb._apply_mode("fft", animate=True)

    assert sip.isdeleted(tb)


def test_toolbar_mouse_animates_program_set_mode_snaps_repeat_is_noop(
    qtbot, qapp,
):
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QSignalSpy, QTest

    tb = _show_main_toolbar(qtbot, qapp)
    driver = tb._motion_driver
    pill = tb._selection_pill
    spy = QSignalSpy(tb.mode_changed)

    QTest.mouseClick(tb.btn_mode_order, Qt.LeftButton)
    assert tb.current_mode() == "order"
    assert list(spy) == [["order"]]
    assert driver.is_active()
    driver.clock().setCurrentTime(DURATION_MS["selection_navigation"] // 3)
    assert driver.is_active()

    tb._set_mode("frf")
    assert tb.current_mode() == "frf"
    assert list(spy) == [["order"], ["frf"]]
    assert not driver.is_active()
    assert pill.geometry() == _mapped_mode_rect(tb, tb.btn_mode_frf)
    assert tb.btn_mode_frf.isChecked()
    assert tb._mode_active_dots["frf"].isVisible()

    tb._set_mode("frf")
    tb.btn_mode_frf.click()
    assert list(spy) == [["order"], ["frf"]]
    assert tb.current_mode() == "frf"
    assert not driver.is_active()


def test_toolbar_compact_icon_hit_restores_labels_and_snaps_plate(qtbot, qapp):
    from PyQt5.QtCore import QPoint, Qt
    from PyQt5.QtTest import QTest

    tb = _show_main_toolbar(qtbot, qapp, width=980, load_qss=True)
    qtbot.wait(30)
    buttons = _mode_buttons(tb)
    assert tb.is_mode_compact()
    assert all(button.text() == "" for button in buttons)
    assert not tb.btn_mode_fft.icon().isNull()
    driver = tb._motion_driver
    pill = tb._selection_pill
    assert pill.geometry() == _mapped_mode_rect(tb, tb.btn_mode_time)

    icon_pos = QPoint(tb.btn_mode_fft.width() // 2, tb.btn_mode_fft.height() // 2)
    QTest.mouseClick(tb.btn_mode_fft, Qt.LeftButton, pos=icon_pos)
    assert tb.current_mode() == "fft"
    assert driver.is_active()
    driver.clock().setCurrentTime(DURATION_MS["selection_navigation"])
    assert not driver.is_active()
    assert pill.geometry() == _mapped_mode_rect(tb, tb.btn_mode_fft)
    assert "FFT" in tb.btn_mode_fft.toolTip()

    tb.resize(1600, 44)
    qapp.processEvents()
    qtbot.wait(30)
    assert not tb.is_mode_compact()
    assert [button.text() for button in buttons] == [
        "时域", "频谱", "时频", "阶次", "频响",
    ]
    assert not driver.is_active()
    assert pill.geometry() == _mapped_mode_rect(tb, tb.btn_mode_fft)
    assert tb._mode_active_dots["fft"].isVisible()


def test_toolbar_mode_buttons_keep_tab_focus_without_changing_mode(qtbot, qapp):
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QSignalSpy

    tb = _show_main_toolbar(qtbot, qapp)
    for button in _mode_buttons(tb):
        assert button.focusPolicy() != Qt.NoFocus
    tb.btn_mode_fft.setFocus(Qt.TabFocusReason)
    assert tb.btn_mode_fft.hasFocus()
    spy = QSignalSpy(tb.mode_changed)
    qtbot.keyClick(tb.btn_mode_fft, Qt.Key_Tab)
    assert list(spy) == []
    assert tb.current_mode() == "time"
    assert tb.btn_mode_time.isChecked()


def test_toolbar_off_and_reduced_restore_static_checked_chrome(qtbot, qapp):
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QTest

    from mf4_analyzer.ui_kit.motion import POLICY_OFF, POLICY_REDUCED

    tb = _show_main_toolbar(qtbot, qapp)
    QTest.mouseClick(tb.btn_mode_fft, Qt.LeftButton)
    tb._motion_driver.clock().setCurrentTime(DURATION_MS["selection_navigation"] // 3)
    assert tb._motion_driver.is_active()

    tb.set_motion_policy(POLICY_REDUCED)
    assert tb.motion_policy() == POLICY_REDUCED
    assert tb._mode_segment.styleSheet() == ""
    assert tb._motion_driver is None or not tb._motion_driver.is_active()
    assert tb._selection_pill is None or tb._selection_pill.isHidden()
    assert tb.btn_mode_fft.isChecked()
    assert tb._mode_active_dots["fft"].isVisible()

    tb.set_motion_policy(POLICY_OFF)
    assert tb._mode_segment.styleSheet() == ""
    QTest.mouseClick(tb.btn_mode_order, Qt.LeftButton)
    assert tb.current_mode() == "order"
    assert tb._motion_driver is None or not tb._motion_driver.is_active()


def _toolbar_fill_samples(tb, button):
    from PyQt5.QtCore import QPoint
    from PyQt5.QtGui import QColor

    host = tb._mode_segment
    image = host.grab().toImage()
    dpr = float(image.devicePixelRatio() or 1.0)
    origin = button.mapTo(host, QPoint(0, 0))
    x = int(round((origin.x() + 8) * dpr))
    top_y = int(round((origin.y() + 4) * dpr))
    bottom_y = int(round((origin.y() + button.height() - 5) * dpr))
    return (
        QColor(image.pixel(x, top_y)),
        QColor(image.pixel(x, bottom_y)),
    )


def _color_distance(left, right) -> int:
    return max(
        abs(left.red() - right.red()),
        abs(left.green() - right.green()),
        abs(left.blue() - right.blue()),
    )


def test_toolbar_off_and_light_rest_keep_the_original_checked_gradient(qtbot, qapp):
    from mf4_analyzer.ui_kit.control_style import CONTROL_COLORS
    from mf4_analyzer.ui_kit.motion import POLICY_OFF
    from PyQt5.QtGui import QColor

    # Porcelain time tab at the sample rows, just inside its rounded edge.
    raised_top = QColor("#f3f5f4")
    raised_bottom = QColor("#e5ecea")
    off = _show_main_toolbar(qtbot, qapp, load_qss=True)
    off.set_motion_policy(POLICY_OFF)
    qapp.processEvents()
    off_top, off_bottom = _toolbar_fill_samples(off, off.btn_mode_time)
    assert _color_distance(off_top, raised_top) <= 2
    assert _color_distance(off_bottom, raised_bottom) <= 2

    light = _show_main_toolbar(qtbot, qapp, load_qss=True)
    qapp.processEvents()
    light_top, light_bottom = _toolbar_fill_samples(light, light.btn_mode_time)
    assert _color_distance(light_top, raised_top) <= 2
    assert _color_distance(light_bottom, raised_bottom) <= 2
    assert _color_distance(light_top, off_top) <= 2
    assert _color_distance(light_bottom, off_bottom) <= 2

    disabled = QColor(CONTROL_COLORS["CONTROL_DISABLED_BG"])
    for toolbar in (off, light):
        toolbar.btn_mode_time.setEnabled(False)
        qapp.processEvents()
        if toolbar is light:
            light._selection_pill.update()
            light._selection_pill.repaint()
        disabled_top, disabled_bottom = _toolbar_fill_samples(toolbar, toolbar.btn_mode_time)
        assert _color_distance(disabled_top, disabled) <= 2
        assert _color_distance(disabled_bottom, disabled) <= 2


def test_mouse_open_recent_restores_idle_edge_and_keyboard_focus_stays_visible(qtbot, qapp, tmp_path):
    from PyQt5.QtCore import Qt, QPoint
    from PyQt5.QtGui import QCursor
    from PyQt5.QtTest import QTest
    from PyQt5.QtWidgets import QTableView
    from mf4_analyzer.ui_kit import load_stylesheet

    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    tb = Toolbar()
    qtbot.addWidget(tb)
    tb.show()
    qtbot.waitExposed(tb)
    tb.activateWindow()
    data = tmp_path / "run.wwt"
    data.touch()
    tb.set_recent_entries((_recent_entry(data, "file"),))
    btn = tb.btn_open_caret
    tb.btn_add.setFocus(Qt.TabFocusReason)
    QCursor.setPos(btn.mapToGlobal(QPoint(-60, 70)))
    qapp.processEvents()

    def edge():
        image = btn.grab().toImage()
        return image.pixelColor(image.width() // 2, 0)

    idle = edge()
    QTest.mouseClick(btn, Qt.LeftButton)
    popup = tb._recent_popup
    table = popup.findChild(QTableView, "recentOpenTable")
    row = table.visualRect(table.model().index(0, 0)).center()
    btn.setAttribute(Qt.WA_UnderMouse, True)  # popup grab missed Leave
    with qtbot.waitSignal(tb.recent_open_requested):
        QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=row)
    qtbot.waitUntil(lambda: not btn.underMouse(), timeout=500)
    assert btn.property("expanded") == "false"
    assert not btn.isDown() and edge() == idle
    btn.setFocus(Qt.TabFocusReason)
    qapp.processEvents()
    assert btn.hasFocus() and edge() != idle


def test_mode_selection_keeps_horizontal_geometry_and_emphasizes_only_active(qtbot, qapp):
    from PyQt5.QtGui import QFont, QFontMetrics

    tb = _show_main_toolbar(qtbot, qapp, width=1440, load_qss=True)
    buttons = _mode_buttons(tb)
    for width in (1440, 980, 1440):
        tb.resize(width, 44)
        qapp.processEvents()
        before = [(b.x(), b.width()) for b in buttons]
        for selected in buttons:
            selected.click()
            qapp.processEvents()
            assert [(b.x(), b.width()) for b in buttons] == before
            for b in buttons:
                assert b.font().weight() == (QFont.Bold if b is selected else QFont.Normal)
                font = b.font()
                font.setBold(True)
                assert QFontMetrics(font).horizontalAdvance(b.text()) + b.iconSize().width() <= b.width()
