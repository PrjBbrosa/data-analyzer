"""Import notice card (plan 2026-12-12-import-feedback-notice, Task 3)."""
import pytest
from PyQt5 import sip
from PyQt5.QtCore import QCoreApplication, QEvent, QPoint, QRect, Qt
from PyQt5.QtGui import QKeyEvent
from PyQt5.QtWidgets import QApplication, QFrame, QToolButton, QWidget

from mf4_analyzer.io.import_diagnostics import ImportNotice, NoticeGroup
from mf4_analyzer.qt_chart_fonts import ensure_drawable_cjk_fonts
from mf4_analyzer.ui.widgets.import_notice import (
    ImportNoticeCard, NoticeGeometry, plan_notice_position,
)

HOST = QRect(0, 0, 1000, 700)
RAIL = QRect(0, 40, 288, 620)
VIEWPORT = QRect(0, 80, 288, 300)


def _notice(tone="warn", summary="单点通道 · 1,243 个；与时间轴无重叠的通道 · 2 个"):
    group = NoticeGroup("single_sample", "单点通道 · 1,243 个", "", (), 1243, tone)
    return ImportNotice(tone, "部分导入", summary, (group,), False)


# --- pure placement -----------------------------------------------------------

def test_beside_the_rail_aligned_with_a_visible_badge():
    geometry = NoticeGeometry(host=HOST, rail=RAIL, viewport=VIEWPORT, bottom_clearance=60)
    pos = plan_notice_position(360, 120, geometry, QRect(250, 150, 24, 24))
    assert pos.x() == RAIL.right() + 1 + 16
    assert pos.y() == 150 - 6
    assert not QRect(pos, QRect(0, 0, 360, 120).size()).intersects(RAIL)


@pytest.mark.parametrize("badge_y, expect", [(10, VIEWPORT.top()), (600, VIEWPORT.bottom() + 1 - 120)])
def test_badge_scrolled_out_anchors_to_the_nearest_list_edge(badge_y, expect):
    geometry = NoticeGeometry(host=HOST, rail=RAIL, viewport=VIEWPORT, bottom_clearance=60)
    pos = plan_notice_position(360, 120, geometry, QRect(250, badge_y, 24, 24))
    assert (pos.x(), pos.y()) == (RAIL.right() + 17, expect)


def test_collapsed_rail_anchors_to_the_strip():
    strip = QRect(0, 40, 14, 620)
    pos = plan_notice_position(360, 120, NoticeGeometry(host=HOST, strip=strip), None)
    assert (pos.x(), pos.y()) == (strip.right() + 17, strip.top() + 8)


def test_narrow_window_centres_in_the_chart_above_bottom_chrome():
    host = QRect(0, 0, 560, 500)
    rail = QRect(0, 40, 288, 400)
    chart = QRect(288, 40, 272, 400)
    geometry = NoticeGeometry(host=host, rail=rail, chart=chart, bottom_clearance=70)
    pos = plan_notice_position(360, 120, geometry, QRect(250, 150, 24, 24))
    frame = QRect(pos, QRect(0, 0, 360, 120).size())
    assert host.contains(frame)
    assert frame.bottom() + 1 == host.bottom() + 1 - 70


def test_position_is_clamped_inside_the_host():
    geometry = NoticeGeometry(host=HOST, rail=RAIL, viewport=None, bottom_clearance=60)
    pos = plan_notice_position(360, 120, geometry, QRect(250, 690, 24, 24))
    assert pos.y() == HOST.bottom() + 1 - 60 - 120


# --- widget -------------------------------------------------------------------

@pytest.fixture
def scene(qtbot):
    host = QWidget()
    host.resize(HOST.size())
    qtbot.addWidget(host)
    rail = QFrame(host)
    rail.setGeometry(RAIL)
    badge = QToolButton(rail)
    badge.setFocusPolicy(Qt.StrongFocus)
    badge.setGeometry(250, 110, 24, 24)

    def geometry():
        return NoticeGeometry(host=host.rect(), rail=rail.geometry(),
                              viewport=rail.geometry(), bottom_clearance=60)

    card = ImportNoticeCard(host, geometry_provider=geometry)
    card.set_reduced_motion(False)
    host.show()
    qtbot.waitExposed(host)
    folded = []
    details = []
    return host, rail, badge, card, folded, details


def _show(card, badge, folded, details, notice=None):
    card.show_notice(notice or _notice(), badge,
                     on_details=lambda: details.append(1), on_folded=lambda: folded.append(1))


def test_card_shows_beside_rail_without_covering_it(scene):
    host, rail, badge, card, folded, details = scene
    _show(card, badge, folded, details)
    assert card.isVisible()
    assert host.rect().contains(card.geometry())
    assert not card.geometry().intersects(rail.geometry())
    assert card.width() <= 360
    assert card.property("tone") == "warn"
    assert card.accessibleName().startswith("部分导入")


def test_long_summary_is_trimmed_to_three_lines_with_full_tooltip(scene):
    host, rail, badge, card, folded, details = scene
    font_state = ensure_drawable_cjk_fonts()
    if not font_state.family:
        pytest.skip("Qt cannot load a drawable Chinese font for the import notice summary")
    font = card._summary.font()
    font.setFamily(font_state.family)
    card._summary.setFont(font)
    metrics = card._summary.fontMetrics()
    assert metrics.horizontalAdvance("第类提示个") > 0, font_state

    text = "；".join(f"第 {i} 类提示 · {i * 37:,} 个" for i in range(40))
    _show(card, badge, folded, details, _notice(summary=text))
    shown = card._summary.text()
    assert shown.endswith("…") and card._summary.toolTip() == text
    assert card._summary.heightForWidth(card._summary.width()) <= metrics.lineSpacing() * 3 + 8


def test_hover_and_focus_pause_the_hold_and_resume_from_remaining(scene):
    host, rail, badge, card, folded, details = scene
    _show(card, badge, folded, details)
    QApplication.sendEvent(card, QEvent(QEvent.Leave))
    assert card._hold.isActive()
    assert card._hold.interval() == 1500
    QApplication.sendEvent(card, QEvent(QEvent.Enter))
    assert not card._hold.isActive()
    remaining = card._remaining
    assert 0 < remaining <= card.HOLD_MS
    QApplication.sendEvent(card, QEvent(QEvent.Leave))
    assert card._hold.isActive() and card._hold.remainingTime() <= remaining
    QApplication.sendEvent(card._btn_details, QEvent(QEvent.FocusIn))
    assert not card._hold.isActive()
    QApplication.sendEvent(card._btn_details, QEvent(QEvent.FocusOut))
    assert card._hold.isActive()


def test_hold_elapses_into_a_fold_flight_then_badge_callback(scene, qtbot):
    host, rail, badge, card, folded, details = scene
    card.HOLD_MS = 50
    _show(card, badge, folded, details)
    QApplication.sendEvent(card, QEvent(QEvent.Leave))
    qtbot.waitUntil(lambda: not card.isVisible(), timeout=2000)
    assert card.is_animating()
    qtbot.waitUntil(lambda: folded == [1], timeout=2000)
    assert not card.is_animating()


def test_notice_auto_folds_after_the_window_deactivates(scene, qtbot):
    host, rail, badge, card, folded, details = scene
    card.HOLD_MS = 50
    card.set_reduced_motion(True)
    _show(card, badge, folded, details)
    QApplication.sendEvent(card, QEvent(QEvent.Leave))
    QApplication.sendEvent(host, QEvent(QEvent.WindowDeactivate))
    qtbot.waitUntil(lambda: folded == [1], timeout=1000)
    assert not card.isVisible()


def test_reduced_motion_folds_without_a_flight(scene):
    host, rail, badge, card, folded, details = scene
    card.set_reduced_motion(True)
    _show(card, badge, folded, details)
    card.fold(by_user=True)
    assert not card.isVisible() and not card.is_animating()
    assert not host.findChildren(QWidget, "importNoticeFlight")
    assert folded == [1]


def test_user_fold_with_focus_hands_focus_to_the_badge(scene, qtbot):
    host, rail, badge, card, folded, details = scene
    card.set_reduced_motion(True)
    host.activateWindow()
    _show(card, badge, folded, details)
    card._btn_fold.setFocus()
    QApplication.sendEvent(card._btn_fold, QEvent(QEvent.FocusIn))
    qtbot.mouseClick(card._btn_fold, Qt.LeftButton)
    assert not card.isVisible()
    assert host.focusWidget() is badge


def test_escape_folds_the_card(scene):
    host, rail, badge, card, folded, details = scene
    card.set_reduced_motion(True)
    _show(card, badge, folded, details)
    QApplication.sendEvent(card, QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
    assert not card.isVisible() and folded == [1]


def test_details_button_hides_without_folding(scene, qtbot):
    host, rail, badge, card, folded, details = scene
    _show(card, badge, folded, details)
    qtbot.mouseClick(card._btn_details, Qt.LeftButton)
    assert not card.isVisible() and details == [1] and folded == []
    assert not card.is_animating()


def test_new_notice_cancels_a_running_flight(scene):
    host, rail, badge, card, folded, details = scene
    _show(card, badge, folded, details)
    card.fold()
    assert card.is_animating()
    flight = card._flight
    _show(card, badge, folded, details)
    assert not card.is_animating() and card.isVisible()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    assert sip.isdeleted(flight)
    assert folded == []


def test_hidden_badge_folds_without_flight_or_callback(scene):
    host, rail, badge, card, folded, details = scene
    _show(card, badge, folded, details)
    badge.hide()
    card.fold()
    assert not card.isVisible() and not card.is_animating() and folded == []


def test_closing_the_file_card_dismisses_the_notice(scene):
    host, rail, badge, card, folded, details = scene
    _show(card, badge, folded, details)
    badge.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    assert not card.isVisible() and card.badge() is None


def test_card_follows_host_resize(scene, qtbot):
    host, rail, badge, card, folded, details = scene
    _show(card, badge, folded, details)
    host.resize(600, 500)
    qtbot.waitUntil(lambda: host.rect().contains(card.geometry()), timeout=1000)
