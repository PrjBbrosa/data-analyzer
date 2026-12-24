"""The primary button is pinned under the Inspector's scroll area."""
from functools import partial

import pytest
from PyQt5.QtCore import QEvent, QObject, QPoint, QRect, Qt
from PyQt5.QtGui import QColor, QPixmap, QRegion
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QFrame, QLabel, QMainWindow, QWidget

from mf4_analyzer.ui.inspector import Inspector
from mf4_analyzer.ui.inspector_sections import (
    FFTContextual,
    FFTTimeContextual,
    FrfContextual,
    OrderContextual,
    TimeContextual,
)

MODES = ("time", "fft", "fft_time", "order", "frf")
ANALYSIS = MODES[1:]
SECTIONS = {"fft": "_fft_section", "fft_time": "_tf_section",
            "order": "_order_section", "frf": "_params_section"}


@pytest.fixture
def pane(qtbot, qapp):
    from mf4_analyzer.ui_kit import load_stylesheet

    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    win = QMainWindow()
    qtbot.addWidget(win)
    inspector = Inspector(win)
    win.setCentralWidget(inspector)
    win.resize(320, 510)
    win.show()
    qtbot.waitExposed(win)
    return win, inspector


def _page(inspector, mode):
    return inspector.time_ctx if mode == "time" else inspector._analysis_context(mode)


def _primary(ctx):
    for name in ("btn_plot", "btn_fft", "btn_ot", "btn_compute"):
        if hasattr(ctx, name):
            return getattr(ctx, name)


def _rect(inspector, widget):
    return QRect(widget.mapTo(inspector, QPoint()), widget.size())


def _last_card(inspector, mode):
    host = inspector.top if mode == "time" else _page(inspector, mode)
    cards = [card for card in host.findChildren(QFrame)
             if card.objectName().endswith("Card") and card.isVisible()]
    return max(cards, key=lambda card: _rect(inspector, card).bottom())


@pytest.mark.parametrize("mode", MODES)
def test_primary_button_never_moves(pane, qapp, mode):
    win, inspector = pane
    inspector.set_mode(mode)
    qapp.processEvents()
    ctx = _page(inspector, mode)
    button, bar = _primary(ctx), inspector._scroll.verticalScrollBar()
    home = _rect(inspector, button)
    assert button.isVisible() and inspector.rect().contains(home)
    assert not inspector._scroll.isAncestorOf(button)

    def check():
        for value in (0, bar.maximum()):
            bar.setValue(value)
            qapp.processEvents()
            assert _rect(inspector, button) == home

    check()
    fold = (inspector.filter_panel._enable_switch if mode == "time"
            else getattr(ctx, SECTIONS[mode]).btn_collapser)
    if mode == "fft_time":
        # The folded page fits this window; open one card so that it scrolls.
        ctx._axis_section.set_expanded(True)
        qapp.processEvents()
    for _ in range(2):
        fold.click()
        check()
    if mode != "time":
        ctx.btn_facts.click()
        check()
        assert bar.maximum() > 0


class _PaintedRects(QObject):
    """Where a widget was each time its card was painted."""

    def __init__(self, inspector, card, widget):
        super().__init__(inspector)
        self.rects = set()
        self._args = inspector, widget
        card.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Paint:
            self.rects.add(_rect(*self._args).getRect())
        return False


@pytest.mark.parametrize("mode", ANALYSIS)
def test_messages_grow_the_card_upward(pane, qapp, mode):
    win, inspector = pane
    inspector.set_mode(mode)
    ctx = _page(inspector, mode)
    if mode == "frf":
        ctx.set_channel_candidates([("in", ("f", "in")), ("out", ("f", "out"))])
        ctx.set_input_source(("f", "in"))
        ctx.set_output_source(("f", "out"))
    ctx.set_effective_facts({"fs": 100.0}) # no alert yet
    qapp.processEvents()
    button = _primary(ctx)
    home, card = _rect(inspector, button), _rect(inspector, ctx.action_card)
    viewport = inspector._scroll.viewport().height()
    painted = _PaintedRects(inspector, ctx.action_card, button)

    def check():
        qapp.processEvents()
        now = _rect(inspector, ctx.action_card)
        assert _rect(inspector, button) == home
        assert now.bottom() == card.bottom() and now.top() < card.top()
        assert viewport - inspector._scroll.viewport().height() == now.height() - card.height()
        for label in ctx.action_card.findChildren(QLabel):
            if label.isVisible():
                assert ctx.action_card.rect().contains(
                    QRect(label.mapTo(ctx.action_card, QPoint()), label.size()))
                assert label.height() >= label.heightForWidth(label.width())

    ctx.set_effective_facts({"fs": 100.0}, ["提醒"])
    check()
    ctx.clear_effective_facts()
    if mode == "frf":
        ctx.set_validation_message("分段长度超过了所选时间范围，请缩短段长或者扩大时间范围后重试")
        check()
    elif mode != "fft":
        for message in ("新建 2 个 View",
                        "仅剩 2 个位置，请减少 1 个通道或先关闭 View，然后重新勾选要计算的通道"):
            ctx.set_heatmap_selection("已选", (), message, 1, True)
            check()
        ctx.set_heatmap_selection("已选", (), "", 1, True)
        ctx.btn_run_details.show()
        check()
        if mode == "order":
            ctx.btn_run_details.hide()
            ctx.set_progress("计算中...")
            check()
            ctx.set_progress("")
            qapp.processEvents()
            assert _rect(inspector, ctx.action_card) == card
    assert painted.rects == {home.getRect()}


@pytest.mark.parametrize("height", [510, 1400])
def test_card_lines_up_with_the_scrolled_cards(pane, qapp, height):
    win, inspector = pane
    win.resize(320, height)
    bar = inspector._scroll.verticalScrollBar()
    for mode in MODES:
        inspector.set_mode(mode)
        if mode != "time":
            _page(inspector, mode).btn_facts.setChecked(True)
        qapp.processEvents()
        action = _rect(inspector, _page(inspector, mode).action_card)
        last = _rect(inspector, _last_card(inspector, mode))
        assert (action.x(), action.width()) == (last.x(), last.width()) == (3, 272)
        assert _rect(inspector, _primary(_page(inspector, mode))).x() == 3
        # Only the hairline's own pixel lies between the two.
        assert action.top() - _rect(inspector, inspector._scroll).bottom() - 1 == 1
        bar.setValue(bar.maximum())
        qapp.processEvents()
        last = _rect(inspector, _last_card(inspector, mode))
        gap = action.top() - last.bottom() - 1
        assert gap == 9 if bar.maximum() else gap > 9
        above = inspector.childAt(action.x() + 40, action.top() + 2)
        assert above is _page(inspector, mode).action_card


def _pixels(widget):
    shot = QPixmap(widget.size())
    shot.fill(QColor(255, 0, 255))
    widget.render(shot, QPoint(), QRegion(), QWidget.DrawChildren)
    return shot.toImage()


def test_nothing_is_painted_behind_the_button_or_the_cards(pane, qapp):
    win, inspector = pane
    win.resize(320, 1400)
    qapp.processEvents()
    under = QColor(255, 0, 255)
    image = _pixels(inspector._action_stack)
    assert {image.pixelColor(x, 3).name() for x in range(image.width())} == {under.name()}
    for mode in MODES:
        inspector.set_mode(mode)
        qapp.processEvents()
        # The gap below the last card used to be a gray strip.
        image = _pixels(inspector._scroll_body)
        assert image.pixelColor(100, image.height() - 3) == under


def test_line_shows_only_while_content_continues_below(pane, qapp):
    win, inspector = pane
    inspector.set_mode("frf")
    inspector.frf_ctx._params_section.set_expanded(True)
    qapp.processEvents()
    bar, edge = inspector._scroll.verticalScrollBar(), inspector._action_edge
    home = _rect(inspector, inspector.frf_ctx.btn_compute)
    assert bar.maximum() > 8
    for value, shown in ((0, True), (bar.maximum(), False), (0, True)):
        bar.setValue(value)
        qapp.processEvents()
        assert edge.isVisible() == shown
        assert _rect(inspector, inspector.frf_ctx.btn_compute) == home
    win.resize(320, 1400)
    qapp.processEvents()
    assert not edge.isVisible()


def test_help_link_is_outside_the_card_and_shared(pane, qapp):
    win, inspector = pane
    places = set()
    for mode in MODES:
        inspector.set_mode(mode)
        qapp.processEvents()
        card = _page(inspector, mode).action_card
        assert not card.isAncestorOf(inspector._help_link)
        link = _rect(inspector, inspector._help_link)
        assert link.top() > _rect(inspector, card).bottom()
        places.add((link.x(), link.y()))
    assert len(places) == 1


def test_only_the_current_card_sets_the_height(pane, qapp):
    win, inspector = pane
    inspector.set_mode("fft")
    qapp.processEvents()
    height = inspector._action_stack.height()
    inspector.frf_ctx.set_validation_message("很长的原因" * 30)
    inspector.order_ctx.set_heatmap_selection("", (), "很长的原因" * 30, 1, True)
    qapp.processEvents()
    assert inspector._action_stack.height() == height
    inspector.set_mode("order")
    assert inspector._action_stack.height() > height
    inspector.set_mode("fft")
    assert inspector._action_stack.height() == height
    assert [card.isVisible() for card in inspector._action_cards.values()].count(True) == 1


@pytest.mark.parametrize("cls", [
    TimeContextual, FFTContextual, FFTTimeContextual, OrderContextual, FrfContextual])
def test_standalone_page_keeps_its_button_at_the_end(qtbot, cls):
    ctx = cls()
    qtbot.addWidget(ctx)
    ctx.resize(288, 1100)
    ctx.show()
    assert ctx.isAncestorOf(_primary(ctx)) and _primary(ctx).isVisible()
    cards = [card for card in ctx.findChildren(QFrame)
             if card.objectName().endswith("Card") and card.isVisible()]
    assert max(cards, key=lambda card: card.mapTo(ctx, QPoint()).y()) is ctx.action_card


@pytest.mark.parametrize("mode", ANALYSIS)
def test_alert_count_matches_the_facts_card(pane, qapp, mode):
    win, inspector = pane
    inspector.set_mode(mode)
    ctx = _page(inspector, mode)
    qapp.processEvents()
    assert ctx.lbl_alert_count.isHidden() and ctx.btn_view_alerts.isHidden()

    facts = {"fs": 100.0, "nan_count": 3}
    ctx.set_effective_facts(facts, ["甲", "乙", "甲"])
    qapp.processEvents()
    assert ctx.lbl_alert_count.text() == "有 3 条提醒"
    assert ctx.effective_warnings_text().count("•") == 3
    # Opening moves the data problem into the facts; it is still one alert.
    ctx.btn_facts.click()
    assert "NaN 3" in ctx.effective_facts_text()
    assert ctx.lbl_alert_count.text() == "有 3 条提醒"
    ctx.btn_facts.click()

    fresh = ctx.lbl_alert_count.palette().windowText().color()
    ctx.mark_effective_facts_stale()
    win.resize(320, 430)
    inspector._scroll.verticalScrollBar().setValue(0)
    qapp.processEvents()
    assert ctx.lbl_alert_count.isVisible()
    assert ctx.lbl_alert_count.property("factsState") == "stale"
    assert ctx.lbl_alert_count.palette().windowText().color() != fresh
    ctx.clear_effective_facts()
    assert ctx.lbl_alert_count.isHidden() and ctx.btn_view_alerts.isHidden()


def test_page_specific_problems_are_counted(pane):
    _win, inspector = pane
    frf = inspector.frf_ctx
    frf.set_effective_facts({"fs": 100.0}, ["甲"])
    frf.set_pair_statuses(["a 完成", "b 失败"], ["b 失败"])
    assert frf.lbl_alert_count.text() == "有 2 条提醒"
    tf = inspector.fft_time_ctx
    tf.record_budget_detail(("f", "a"), "a", "超出额度")
    tf.record_budget_detail(("f", "b"), "b", "超出额度")
    assert tf.lbl_alert_count.text() == "有 2 条提醒"
    tf.clear_budget_details()
    assert tf.lbl_alert_count.isHidden()


def _alerts_seen(inspector, ctx):
    """Whether the whole warning box is on screen."""
    box, page = _rect(inspector, ctx.lbl_effective_warnings), _rect(inspector, inspector._scroll)
    return page.top() <= box.top() and box.bottom() <= page.bottom()


@pytest.mark.parametrize("mode", ANALYSIS)
def test_alert_line_is_left_out_while_the_alerts_are_on_screen(pane, qapp, mode):
    win, inspector = pane
    win.resize(320, 1100)
    inspector.set_mode(mode)
    ctx = _page(inspector, mode)
    ctx.set_effective_facts({"fs": 100.0}, ["提醒"])
    # Settled at once: the line is never painted and then taken away.
    assert _alerts_seen(inspector, ctx) and not ctx.lbl_alert_count.isVisible()
    qapp.processEvents()
    assert _alerts_seen(inspector, ctx) and not ctx.btn_view_alerts.isVisible()
    # Another page and back.
    inspector.set_mode("time")
    inspector.set_mode(mode)
    qapp.processEvents()
    assert not ctx.btn_view_alerts.isVisible()
    # A lower window pushes them out, a taller one brings them back.
    win.resize(320, 430)
    qapp.processEvents()
    assert not _alerts_seen(inspector, ctx) and ctx.btn_view_alerts.isVisible()
    win.resize(320, 1100)
    qapp.processEvents()
    assert not ctx.btn_view_alerts.isVisible()


@pytest.mark.parametrize("mode", ANALYSIS)
def test_alert_line_follows_scrolling_without_flicker(pane, qapp, mode):
    win, inspector = pane
    win.resize(320, 430)
    inspector.set_mode(mode)
    ctx = _page(inspector, mode)
    getattr(ctx, SECTIONS[mode]).set_expanded(True)
    ctx.set_effective_facts({"fs": 100.0}, ["提醒"])
    qapp.processEvents()
    bar, primary = inspector._scroll.verticalScrollBar(), _primary(ctx)
    bar.setValue(0)
    qapp.processEvents()
    button = _rect(inspector, primary)
    assert ctx.btn_view_alerts.isVisible()
    changes = {}
    for direction in (1, -1):
        shown, switched = ctx.btn_view_alerts.isVisible(), []
        end = bar.maximum()
        for value in range(end + 1)[::direction]:
            bar.setValue(value)
            for _ in range(3):
                qapp.processEvents()
                if ctx.btn_view_alerts.isVisible() != shown:
                    shown = not shown
                    switched.append(value)
            assert _rect(inspector, primary) == button
            if not shown:
                assert _alerts_seen(inspector, ctx)
        changes[direction] = switched
    assert len(changes[1]) == len(changes[-1]) == 1


@pytest.mark.parametrize("mode", ANALYSIS)
def test_view_alerts_leaves_nothing_to_view_even_in_a_tall_open_card(pane, qapp, mode):
    win, inspector = pane
    win.resize(320, 430)
    inspector.set_mode(mode)
    ctx = _page(inspector, mode)
    ctx.set_effective_facts({"fs": 100.0, "nan_count": 3}, ["很长的提醒" * 12] * 1 + ["乙" * 90])
    ctx.btn_facts.click()
    qapp.processEvents()
    inspector._scroll.verticalScrollBar().setValue(0)
    qapp.processEvents()
    assert ctx.btn_view_alerts.isVisible()
    ctx.btn_view_alerts.setFocus()
    QTest.keyClick(ctx.btn_view_alerts, Qt.Key_Space)
    qapp.processEvents()
    assert not ctx.btn_view_alerts.isVisible()
    # A second Space must not start a computation.
    assert win.focusWidget() is ctx.btn_facts


@pytest.mark.parametrize("mode", ANALYSIS)
def test_view_alerts_scrolls_to_the_facts_card(pane, qapp, mode):
    win, inspector = pane
    inspector.set_mode(mode)
    ctx = _page(inspector, mode)
    getattr(ctx, SECTIONS[mode]).set_expanded(True)
    ctx.set_effective_facts({"fs": 100.0}, ["提醒"])
    qapp.processEvents()
    bar = inspector._scroll.verticalScrollBar()
    bar.setValue(0)
    ctx.btn_view_alerts.click()
    qapp.processEvents()
    card = _rect(inspector, ctx._facts_card)
    assert card.top() >= 0
    # The line it was clicked in has gone, which leaves its room free.
    assert _rect(inspector, ctx.action_card).top() - card.bottom() - 1 >= 9
    assert _alerts_seen(inspector, ctx) and not ctx.btn_view_alerts.isVisible()
    assert not ctx.btn_facts.isChecked()


@pytest.mark.parametrize("mode", ANALYSIS)
def test_opened_section_is_scrolled_into_view(pane, qapp, mode):
    win, inspector = pane
    win.resize(320, 430)
    inspector.set_mode(mode)
    qapp.processEvents()
    ctx = _page(inspector, mode)
    section = getattr(ctx, SECTIONS[mode])
    bar = inspector._scroll.verticalScrollBar()
    bar.setValue(0)
    section.btn_collapser.click()
    seen, action = _rect(inspector, section), _rect(inspector, ctx.action_card)
    assert seen.top() >= _rect(inspector, inspector._scroll).top()
    if section.height() + 8 <= inspector._scroll.viewport().height():
        assert action.top() - seen.bottom() - 1 >= 8
    else:
        assert seen.top() == _rect(inspector, inspector._scroll).top()
    before = bar.value()
    section.btn_collapser.click()
    assert bar.value() == min(before, bar.maximum())


def test_frf_order_of_rows(pane, qapp):
    win, inspector = pane
    inspector.set_mode("frf")
    ctx = inspector.frf_ctx
    ctx.btn_facts.setChecked(True)
    qapp.processEvents()

    def top(name):
        return _rect(inspector, inspector.findChild(QFrame, name)).top()

    assert (top("frfSignalCard") < top("frfParamsCard") < top("frfDisplayCard")
            < top("frfFactsCard"))
    signal = inspector.findChild(QFrame, "frfSignalCard")
    view = _rect(inspector, ctx.btn_view_time)
    assert signal.isAncestorOf(ctx.btn_view_time)
    assert view.top() >= _rect(inspector, inspector.top.range_group()).bottom()
    assert ctx.action_card.isAncestorOf(ctx.chk_confirm_units)


@pytest.mark.parametrize("mode", ANALYSIS)
def test_tab_reaches_the_card_in_reading_order(pane, qapp, mode):
    win, inspector = pane
    inspector.set_mode(mode)
    ctx = _page(inspector, mode)
    ctx.set_effective_facts({"fs": 100.0}, ["提醒"])
    primary = _primary(ctx)
    primary.setEnabled(True)
    ctx.btn_view_alerts.setFocus()
    order = []
    for _ in range(3):
        order.append(win.focusWidget())
        QTest.qWait(0)
        win.focusNextPrevChild(True)
    assert order == [ctx.btn_view_alerts, primary, ctx.btn_facts]


@pytest.mark.parametrize("folded", [False, True])
def test_rejected_overlap_is_explained_next_to_the_button(pane, qapp, qtbot, folded):
    win, inspector = pane
    inspector.set_mode("fft")
    ctx, spin = inspector.fft_ctx, inspector.fft_ctx.spin_avg_overlap
    ctx.combo_avg_mode.setCurrentText("线性平均")
    for section in (ctx._fft_section, ctx._axis_section):
        section.set_expanded(True)
    qapp.processEvents()
    spin.setFocus()
    spin.lineEdit().selectAll()
    QTest.keyClicks(spin.lineEdit(), "99")
    ctx._fft_section.set_expanded(not folded)
    qapp.processEvents()
    bar, viewport = inspector._scroll.verticalScrollBar(), inspector._scroll.viewport()
    bar.setValue(bar.maximum())
    qapp.processEvents()
    requests = []
    ctx.fft_requested.connect(partial(requests.append, True))

    QTest.mouseClick(ctx.btn_fft, Qt.LeftButton)

    def shown():
        area = QRect(spin.mapTo(viewport, QPoint()), spin.size())
        return spin.isVisible() and viewport.rect().contains(area)

    qtbot.waitUntil(shown)
    qtbot.wait(300)  # past the unfolding animation, which scrolls once more
    assert shown() and not requests
    message = ctx._overlap_error
    assert message.isVisible() and ctx.action_card.isAncestorOf(message)
    assert _rect(inspector, message).bottom() < _rect(inspector, ctx.btn_fft).top()
