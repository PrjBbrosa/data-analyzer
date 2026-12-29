"""Real QToolBar geometry and compositing contracts for the five chart pages."""
import pytest
from PyQt5.QtCore import QEvent, QPoint, QRect, QSize, Qt
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import QApplication, QToolButton

from mf4_analyzer.ui.chart_stack import ChartStack
from mf4_analyzer.ui_kit import load_stylesheet
from mf4_analyzer.ui_kit.page_accent import page_ink
from mf4_analyzer.ui_kit.themes.active import SURFACE_COLORS


def _settle():
    for _ in range(5):
        QApplication.processEvents()


@pytest.fixture
def stack(qtbot, qapp):
    load_stylesheet(qapp)
    charts = ChartStack()
    qtbot.addWidget(charts)
    charts.resize(1100, 620)
    charts.show()
    _settle()
    return charts


def _groups(card, mode):
    toolbar = card.toolbar

    def nav(key):
        return toolbar.widgetForAction(toolbar._actions_by_key[key])

    groups = [
        [nav("home"), nav("back"), nav("forward")],
        [nav("pan"), nav("zoom"), card._annotation_btn, card._clear_annotation_btn],
        [card._tick_density_btn, card._options_btn],
        [card._copy_btn],
    ]
    if mode == "time":
        groups.append([card.btn_subplot, card.btn_overlay, card._rows_btn])
    if mode in ("time", "fft", "frf"):
        groups.append([*card._cursor_buttons.values(), card.cursor_display_settings_button()])
    return groups


def _expected(group):
    start = group[0].geometry().left() - 2
    end = group[-1].geometry().right() + 2
    return QRect(start, 1, end - start + 1, 32)


def test_pages_keep_their_groups_and_canvas_height(stack):
    for width, gap, limit in ((1100, 7, 345), (1800, 13, 378), (1100, 7, 345)):
        stack.resize(width, 620)
        for mode in ("time", "fft", "fft_time", "order", "frf"):
            stack.set_mode(mode)
            _settle()
            card = stack._time_card if mode == "time" else getattr(stack, "page_" + mode)._cards[0]
            groups = _groups(card, mode)
            bar = card.toolbar
            assert bar.height() == card._toolbar_host.height() == 34
            rects = bar._tool_group_rects()
            assert rects == tuple(_expected(group) for group in groups)
            assert all(bar.rect().contains(rect) for rect in rects)
            for i in range(3):
                assert rects[i + 1].left() - rects[i].right() - 1 == gap
            if mode == "time":
                assert rects[5].left() - rects[4].right() - 1 == gap
            assert card._copy_btn.geometry().right() - groups[0][0].x() + 1 <= limit
            for group in groups[:4]:
                for button in group:
                    assert button.isVisible() and button.size() == QSize(28, 28)
                    assert button.iconSize() == QSize(18, 18)


def test_groups_follow_hidden_buttons_and_ignore_deleted_widgets(stack):
    card = stack._time_card
    bar = card.toolbar
    before = bar._tool_group_rects()
    card.set_time_axis_provenance("重建时间轴")
    _settle()
    first = bar._tool_group_rects()[0]
    assert first.left() > before[0].left()
    assert not first.intersects(card._time_axis_chip.geometry())
    for widget in card._time_control_widgets:
        card._toolbar_action_for_widget(widget).setVisible(False)
    _settle()
    assert bar._tool_group_rects() == tuple(_expected(g) for g in _groups(card, "time")[:4])

    extra = QToolButton(bar)
    extra.show()
    bar.set_tool_groups([[extra], [card._copy_btn]])
    assert len(bar._tool_group_rects()) == 2
    extra.deleteLater()
    QApplication.sendPostedEvents(extra, QEvent.DeferredDelete)
    assert bar._tool_group_rects() == (_expected([card._copy_btn]),)


def _pixel(image, point):
    return image.pixelColor(point * image.devicePixelRatio())


def test_choice_width_is_stable_and_cursor_plate_above_group(stack):
    from mf4_analyzer.ui_kit.page_accent import page_plate_colors

    for mode in ("time", "fft", "frf"):
        stack.set_mode(mode)
        _settle()
        card = stack._time_card if mode == "time" else getattr(stack, "page_" + mode)._cards[0]
        buttons = [b for group in _groups(card, mode)[4:] for b in group]
        before = [b.geometry() for b in buttons]
        if mode == "time":
            for plot in ("overlay", "subplot"):
                card.set_plot_mode(plot)
                _settle()
                assert [b.geometry() for b in buttons] == before
        for cursor in ("single", "off", "dual"):
            card.set_cursor_mode(cursor)
            _settle()
            assert [b.geometry() for b in buttons] == before
        dual = card._cursor_buttons["dual"]
        assert dual.isChecked()
        upper, _, lower = page_plate_colors(dual, dual.underMouse())
        expected = [QColor(color).getRgb() for color in (upper, lower or upper)]
        point = dual.pos() + QPoint(6, dual.height() // 2)
        actual = _pixel(card.toolbar.grab().toImage(), point).getRgb()
        assert all(abs(pixel - (a + b) / 2) <= 2 for pixel, a, b in zip(actual, *expected)), (
            mode, actual, expected,
        )


def test_copy_keyboard_focus_and_disabled_navigation_pixels(stack):
    card = stack._time_card
    button = card._copy_btn
    assert button.focusPolicy() & Qt.TabFocus
    assert card._tick_density_btn.focusPolicy() == Qt.NoFocus
    card._options_btn.setFocus(Qt.TabFocusReason)
    _settle()
    point = button.pos() + QPoint(0, button.height() // 2)
    normal = _pixel(card.toolbar.grab().toImage(), point)
    button.setFocus(Qt.TabFocusReason)
    _settle()
    assert button.hasFocus()
    focused = _pixel(card.toolbar.grab().toImage(), point)
    assert focused != normal and focused == QColor(page_ink("time"))

    home, back, _ = _groups(card, "time")[0]
    assert home.isEnabled() and not back.isEnabled()
    image = card.toolbar.grab().toImage()
    # A disabled icon shares the uninterrupted group fill at its edge.
    edge = back.pos() + QPoint(0, back.height() // 2)
    assert _pixel(image, edge) == _pixel(image, edge + QPoint(-1, 0))


def test_scroll_arrows_at_natural_width_and_one_pixel_below(stack, qtbot):
    card = stack._time_card
    host = card._toolbar_host
    bar = card.toolbar
    width = bar.sizeHint().width()
    stack.resize(width, stack.height())
    _settle()
    assert not host._hint_left.isVisible() and not host._hint_right.isVisible()
    stack.resize(width - 1, stack.height())
    _settle()
    scroll = host.horizontalScrollBar()
    assert 0 < scroll.maximum() <= host.EDGE_SCROLL_STEP_PX
    for arrow in (host._hint_left, host._hint_right):
        assert arrow.isVisible() and arrow.size() == QSize(28, 34)
    qtbot.mouseClick(host._hint_right, Qt.LeftButton)
    assert scroll.value() == scroll.maximum()
    assert not host._hint_right.isEnabled()
    qtbot.mouseClick(host._hint_left, Qt.LeftButton)
    assert scroll.value() == 0
    assert not host._hint_left.isEnabled()
    stack.resize(width, stack.height())
    _settle()
    assert not host._hint_left.isVisible() and not host._hint_right.isVisible()


def test_group_fill_follows_theme_without_moving_buttons(stack, qapp):
    from mf4_analyzer.ui_kit import theme_runtime
    from mf4_analyzer.ui_kit.themes.active import theme_id

    card = stack._time_card
    bar = card.toolbar
    before = bar._tool_group_rects()
    original = theme_id()
    try:
        for theme in ("precision_light", "graphite", "precision_light"):
            theme_runtime._activate(theme)
            load_stylesheet(qapp)
            _settle()
            assert bar._tool_group_rects() == before
            image = bar.grab().toImage()
            rect = before[0]
            x = rect.center().x()
            assert _pixel(image, QPoint(x, rect.top())) == QColor(SURFACE_COLORS["CHART_GROUP_EDGE"])
            top = _pixel(image, QPoint(x, rect.top() + 2))
            bottom = _pixel(image, QPoint(x, rect.bottom() - 2))
            if theme == "graphite":
                assert top == bottom == QColor(SURFACE_COLORS["CHART_GROUP_BG_TOP"])
            else:
                assert top.lightness() > bottom.lightness()
    finally:
        theme_runtime._activate(original)
        load_stylesheet(qapp)
