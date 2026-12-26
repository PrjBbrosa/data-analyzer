import pytest
from PyQt5.QtCore import Qt

from mf4_analyzer.ui.view_template import (
    CHANNELS_ONLY, ViewTemplate, TemplateChannel, TemplateStatus, MissingChannel, TemplateDifference,
)
from mf4_analyzer.ui.widgets.view_template_bar import ViewTemplateBar


def test_state_priority_elision_and_missing_link(qtbot):
    bar = ViewTemplateBar()
    qtbot.addWidget(bar)
    bar.resize(242, 28)
    bar.show()
    template = ViewTemplate("one", "很长的模板名" * 12, (TemplateChannel("A"),), CHANNELS_ONLY)
    diff = TemplateDifference("通道", "A", "B")
    missing = MissingChannel("g", "A")
    bar.set_context(None, None, can_save=False, missing_name=template.name)
    assert bar.status_button.text() == "存为模板"
    assert not bar.status_button.isEnabled()
    assert template.name in bar.menu_button.toolTip()
    for status, label, enabled in (
        (TemplateStatus(), "✓ 一致", False),
        (TemplateStatus((), (diff,)), "1 处不同", True),
        (TemplateStatus((missing,), (diff,)), "缺 1 个", True),
    ):
        bar.set_context(template, status, can_save=True)
        assert bar.status_button.text() == label
        assert bar.status_button.isEnabled() == enabled
        assert bar.menu_button.text().endswith("…")
        assert bar.menu_button.toolTip() == template.name
    with qtbot.waitSignal(bar.menu_requested):
        bar.menu_button.click()
    with qtbot.waitSignal(bar.status_requested):
        bar.status_button.click()


def test_config_bar_shares_the_time_domain_view_rail_height(qtbot):
    from PyQt5.QtWidgets import QApplication

    from mf4_analyzer.ui.file_navigator import FileNavigator
    from mf4_analyzer.ui.view_state import ViewManager
    from mf4_analyzer.ui.view_tabbar import RAIL_HEIGHT, ViewTabBar
    from mf4_analyzer.ui.widgets.ultraview_entry import ENTRY_HEIGHT
    from mf4_analyzer.ui_kit import load_stylesheet

    load_stylesheet(QApplication.instance())

    nav = FileNavigator()
    qtbot.addWidget(nav)
    bar = nav.channel_list.config_bar
    tabbar = ViewTabBar(ViewManager(), section="time")
    qtbot.addWidget(tabbar)
    nav.show()
    tabbar.show()
    QApplication.processEvents()

    assert ViewTemplateBar.CONTROL_HEIGHT == 28
    assert ENTRY_HEIGHT == RAIL_HEIGHT == 30
    assert tabbar.height() == ENTRY_HEIGHT
    assert bar.height() == bar.status_button.height() == bar.menu_button.height() == 28
    assert nav.layout().contentsMargins().bottom() == 3
    assert nav.channel_list.layout().contentsMargins().bottom() == 2
    assert nav.channel_list.layout().contentsMargins().top() == 8
    assert bar.height() + nav.channel_list.layout().contentsMargins().bottom() == ENTRY_HEIGHT


def test_config_bar_top_aligns_with_view_rail_in_navigator_width_host(qtbot):
    from PyQt5.QtWidgets import QApplication, QHBoxLayout, QVBoxLayout, QWidget

    from mf4_analyzer.ui.file_navigator import FileNavigator
    from mf4_analyzer.ui.view_state import ViewManager
    from mf4_analyzer.ui.view_tabbar import RAIL_HEIGHT, ViewTabBar
    from mf4_analyzer.ui_kit import load_stylesheet

    load_stylesheet(QApplication.instance())

    host = QWidget()
    host.setFixedSize(850, 520)
    row = QHBoxLayout(host)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(8)

    nav = FileNavigator(host)
    nav.setFixedWidth(288)
    right = QWidget(host)
    right_lay = QVBoxLayout(right)
    right_lay.setContentsMargins(0, 0, 0, 0)
    right_lay.setSpacing(0)
    filler = QWidget(right)
    filler.setStyleSheet("background: #ffffff;")
    tabbar = ViewTabBar(ViewManager(), right, section="time")
    right_lay.addWidget(filler, 1)
    right_lay.addWidget(tabbar, 0)
    row.addWidget(nav, 0)
    row.addWidget(right, 1)

    qtbot.addWidget(host)
    host.show()
    QApplication.processEvents()
    QApplication.processEvents()

    bar = nav.channel_list.config_bar
    btn_top = bar.status_button.mapTo(host, bar.status_button.rect().topLeft()).y()
    rail_top = tabbar.mapTo(host, tabbar.rect().topLeft()).y()
    btn_mid = bar.status_button.mapTo(host, bar.status_button.rect().center()).y()
    rail_mid = tabbar.mapTo(host, tabbar.rect().center()).y()
    # FileNavigator keeps a 3px shell inset so the outer rounded corner
    # stays visible (test_surface_panel_children_leave_outer_shell_visible).
    # The 28px controls + 2px host inset share the 30px rail; leftover is
    # that shell, not a second misaligned band.
    leftover = rail_top - btn_top
    assert bar.status_button.height() == 28
    assert tabbar.height() == RAIL_HEIGHT
    assert 2 <= leftover <= 5
    assert abs(btn_mid - rail_mid) <= 4


def _widget_rect_in(host, widget):
    from PyQt5.QtCore import QPoint, QRect

    return QRect(widget.mapTo(host, QPoint(0, 0)), widget.size())


def _assert_navigator_rows_unclipped(nav):
    from PyQt5.QtWidgets import QApplication

    bar = nav.channel_list.config_bar
    edit = nav.channel_list.btn_edit
    menu = _widget_rect_in(nav, bar.menu_button)
    status = _widget_rect_in(nav, bar.status_button)
    caret = _widget_rect_in(nav, bar._caret)
    edit_rect = _widget_rect_in(nav, edit)
    assert not menu.intersects(status)
    assert nav.rect().contains(menu) and nav.rect().contains(status)
    assert menu.contains(caret)
    assert bar.status_button.width() >= bar.status_button.fontMetrics().horizontalAdvance(
        bar.status_button.text()
    )

    hint = edit.minimumSizeHint()
    assert edit.width() >= hint.width()
    assert edit.height() >= hint.height()
    fm = edit.fontMetrics()
    text_w = fm.horizontalAdvance(edit.text())
    icon_w = edit.iconSize().width() if not edit.icon().isNull() else 0
    assert edit.contentsRect().width() >= text_w
    assert edit.contentsRect().width() >= icon_w
    assert edit_rect.right() <= nav.rect().right()
    QApplication.processEvents()


def _show_navigator_splitter(qtbot, qapp, requested_width, host_width=980):
    from PyQt5.QtWidgets import QApplication, QSplitter, QWidget

    from mf4_analyzer.ui.file_navigator import FileNavigator
    from mf4_analyzer.ui_kit import load_stylesheet

    load_stylesheet(qapp)
    host = QWidget()
    host.resize(host_width, 640)
    splitter = QSplitter(Qt.Horizontal, host)
    nav = FileNavigator(splitter)
    rest = QWidget(splitter)
    rest.setMinimumWidth(400)
    splitter.addWidget(nav)
    splitter.addWidget(rest)
    splitter.setCollapsible(0, True)
    splitter.setSizes([requested_width, max(400, host_width - requested_width)])
    layout_host = host
    from PyQt5.QtWidgets import QHBoxLayout
    row = QHBoxLayout(host)
    row.setContentsMargins(0, 0, 0, 0)
    row.addWidget(splitter)
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)
    QApplication.processEvents()
    QApplication.processEvents()
    return layout_host, splitter, nav


@pytest.mark.parametrize("requested, expected_min", [(220, 288), (250, 288), (288, 288)])
def test_navigator_splitter_widths_keep_config_and_edit_unclipped(
    qapp, qtbot, requested, expected_min,
):
    from PyQt5.QtWidgets import QApplication

    from mf4_analyzer.ui.file_navigator import (
        NAVIGATOR_DEFAULT_EXPANDED_WIDTH,
        NAVIGATOR_MIN_EXPANDED_WIDTH,
    )

    qapp.setStyle("Fusion")
    host, splitter, nav = _show_navigator_splitter(qtbot, qapp, requested)
    nav_min = nav.expanded_minimum_width()
    assert nav_min >= NAVIGATOR_MIN_EXPANDED_WIDTH
    assert nav.default_expanded_width() == NAVIGATOR_DEFAULT_EXPANDED_WIDTH == 288
    QApplication.processEvents()
    actual = splitter.sizes()[0]
    assert actual >= nav_min
    if requested >= NAVIGATOR_DEFAULT_EXPANDED_WIDTH:
        assert actual >= NAVIGATOR_DEFAULT_EXPANDED_WIDTH - 2
    else:
        assert actual >= expected_min
    assert nav.width() >= nav_min
    _assert_navigator_rows_unclipped(nav)
    edit = nav.channel_list.btn_edit
    dpr = float(nav.devicePixelRatioF() or 1.0)
    grab = edit.grab()
    assert grab.width() in {
        edit.width(),
        int(round(edit.width() * dpr)),
        int(edit.width() * dpr),
    }


def test_navigator_wide_narrow_restore_keeps_controls_unclipped(qapp, qtbot):
    from PyQt5.QtWidgets import QApplication

    qapp.setStyle("Fusion")
    host, splitter, nav = _show_navigator_splitter(qtbot, qapp, 420)
    _assert_navigator_rows_unclipped(nav)
    splitter.setSizes([288, 692])
    QApplication.processEvents()
    QApplication.processEvents()
    assert splitter.sizes()[0] >= nav.expanded_minimum_width()
    _assert_navigator_rows_unclipped(nav)
    splitter.setSizes([420, 560])
    QApplication.processEvents()
    QApplication.processEvents()
    _assert_navigator_rows_unclipped(nav)


@pytest.mark.parametrize("assumed_dpr", [1.0, 1.5, 2.0])
def test_navigator_content_budget_is_logical_pixels(qapp, qtbot, assumed_dpr):
    qapp.setStyle("Fusion")
    host, splitter, nav = _show_navigator_splitter(qtbot, qapp, 288)
    edit = nav.channel_list.btn_edit
    logical = edit.width()
    device_budget = int(round(logical * assumed_dpr))
    assert device_budget >= int(round(edit.minimumSizeHint().width() * assumed_dpr))
    assert nav.width() == pytest.approx(splitter.sizes()[0], abs=1)
