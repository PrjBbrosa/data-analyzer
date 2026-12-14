"""File-linked import notice card (2026-12-12 import-feedback-notice plan).

One card per import: icon, title, one summary line, 「收起」 and 「查看详情」.
It sits beside the file rail next to the card's import badge, holds for
``HOLD_MS`` (paused while hovered, focused or the window is inactive), then
folds into the badge: a small mark flies from the card icon to the badge and
the badge flashes, so the user learns where the details live.

Deliberately separate from :class:`~.toast.Toast`: that one is a single-line,
bottom-centred acknowledgement shared by MainWindow, BatchSheet and
MarkupEditor, and its geometry contract must not change.
"""
from __future__ import annotations

from dataclasses import dataclass
import logging

import qtawesome as qta
from PyQt5 import sip
from PyQt5.QtCore import (
    QEasingCurve, QElapsedTimer, QEvent, QPoint, QPropertyAnimation, QRect, Qt, QTimer,
)
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
)

from ...ui_kit.qt_lifecycle import as_weak_callable
from ...ui_kit.themes.active import IMPORT_FEEDBACK_COLORS
from ...ui_kit.themes.active import decorative_effects, WORKSPACE_COLORS
from ...ui_kit.theme_paint import theme_qcolor

_LOG = logging.getLogger(__name__)

#: tone -> (icon, color) for the floating notice and its fold animation.
def _tone_icons():
    return {
        "warn": ("mdi6.alert-circle", IMPORT_FEEDBACK_COLORS["IMPORT_NOTICE_WARN_INK"]),
        "info": ("mdi6.information", IMPORT_FEEDBACK_COLORS["IMPORT_INFO_INK"]),
    }


_MAX_WIDTH = 360
_MARGIN = 8
_GAP = 16
_SUMMARY_LINES = 3
_ICON_PX = 22


@dataclass(frozen=True)
class NoticeGeometry:
    """Host-coordinate rectangles the card is placed against.

    ``rail`` is the visible file rail (docked or peeking), ``strip`` the
    collapsed rail's strip, ``viewport`` the file list's visible area,
    ``chart`` the chart pane. ``None`` means not shown / not measurable.
    """

    host: QRect
    rail: QRect | None = None
    strip: QRect | None = None
    viewport: QRect | None = None
    chart: QRect | None = None
    bottom_clearance: int = 0


def plan_notice_position(width, height, geometry, badge=None):
    """Top-left for a ``width`` x ``height`` card (pure geometry).

    1. Rail visible and room to its right: beside the rail, top aligned with
       the badge; a badge scrolled out of the list anchors to the nearest
       list edge (no auto-scroll).
    2. Rail collapsed: beside the strip, near its top (no auto-expand).
    3. Otherwise (narrow window): centred in the chart pane, above the
       bottom chrome.
    Always clamped inside the host.
    """
    host = geometry.host
    left_limit = host.left() + _MARGIN
    right_limit = host.right() + 1 - _MARGIN - width
    top_limit = host.top() + _MARGIN
    bottom_limit = max(top_limit, host.bottom() + 1 - int(geometry.bottom_clearance) - height)

    def clamp(x, y):
        return QPoint(max(left_limit, min(x, right_limit)), max(top_limit, min(y, bottom_limit)))

    rail = geometry.rail
    if rail is not None and not rail.isEmpty():
        x = rail.right() + 1 + _GAP
        if x <= right_limit:
            viewport = geometry.viewport
            if badge is None:
                y = rail.top() + _MARGIN
            elif viewport is None or viewport.contains(badge.center()):
                y = badge.top() - 6
            elif badge.center().y() < viewport.top():
                y = viewport.top()
            else:
                y = viewport.bottom() + 1 - height
            return clamp(x, y)
    elif geometry.strip is not None and not geometry.strip.isEmpty():
        x = geometry.strip.right() + 1 + _GAP
        if x <= right_limit:
            return clamp(x, geometry.strip.top() + _MARGIN)
    area = geometry.chart if geometry.chart is not None and not geometry.chart.isEmpty() else host
    x = area.left() + (area.width() - width) // 2
    return clamp(x, bottom_limit)


def _fit_lines(text, metrics, width, lines):
    """Trim ``text`` with an ellipsis so it wraps into at most ``lines``."""
    limit = metrics.lineSpacing() * lines

    def height(candidate):
        return metrics.boundingRect(QRect(0, 0, width, 10_000), Qt.TextWordWrap, candidate).height()

    if height(text) <= limit:
        return text
    low, high = 0, len(text)
    while low < high:
        mid = (low + high + 1) // 2
        if height(text[:mid].rstrip() + "…") <= limit:
            low = mid
        else:
            high = mid - 1
    return text[:low].rstrip() + "…"


class ImportNoticeCard(QFrame):
    """Floating import notice that folds into a file card's badge."""

    HOLD_MS = 8000
    FLIGHT_MS = 300

    def __init__(self, host, *, geometry_provider=None):
        super().__init__(host)
        self.setObjectName("importNotice")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFocusPolicy(Qt.NoFocus)
        self._geometry_provider = as_weak_callable(geometry_provider)
        self._reduced_motion = None
        self._badge = None
        self._on_details = None
        self._on_folded = None
        self._notice = None
        self._full_summary = ""
        self._flight = None
        self._flight_anim = None
        self._remaining = self.HOLD_MS
        self._hovered = False
        self._focus_inside = False
        self._host_active = True

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 12, 8)
        outer.setSpacing(4)
        head = QHBoxLayout()
        head.setSpacing(10)
        self._icon = QLabel(self)
        self._icon.setObjectName("importNoticeIcon")
        self._icon.setFixedSize(_ICON_PX, _ICON_PX)
        head.addWidget(self._icon, 0, Qt.AlignTop)
        self._title = QLabel("", self)
        self._title.setObjectName("importNoticeTitle")
        self._title.setTextFormat(Qt.PlainText)
        head.addWidget(self._title, 1)
        outer.addLayout(head)
        self._summary = QLabel("", self)
        self._summary.setObjectName("importNoticeSummary")
        self._summary.setTextFormat(Qt.PlainText)
        self._summary.setWordWrap(True)
        self._summary.setContentsMargins(_ICON_PX + 10, 0, 0, 4)
        outer.addWidget(self._summary)
        actions = QHBoxLayout()
        actions.setSpacing(6)
        actions.addStretch(1)
        self._btn_fold = QPushButton("收起", self)
        self._btn_fold.setObjectName("importNoticeFold")
        self._btn_fold.setCursor(Qt.PointingHandCursor)
        self._btn_fold.setToolTip("收起到文件卡片的图标（Esc）")
        self._btn_fold.clicked.connect(self._on_fold_clicked)
        actions.addWidget(self._btn_fold)
        self._btn_details = QPushButton("查看详情", self)
        self._btn_details.setObjectName("importNoticeDetails")
        self._btn_details.setCursor(Qt.PointingHandCursor)
        self._btn_details.clicked.connect(self._on_details_clicked)
        actions.addWidget(self._btn_details)
        outer.addLayout(actions)
        for button in (self._btn_fold, self._btn_details):
            button.setFocusPolicy(Qt.TabFocus)
            button.installEventFilter(self)

        self._apply_shadow()

        self._hold = QTimer(self)
        self._hold.setSingleShot(True)
        # Pause/resume arithmetic needs the exact remaining time; the default
        # coarse timer may run 5 % long on multi-second intervals.
        self._hold.setTimerType(Qt.PreciseTimer)
        self._hold.timeout.connect(self._on_hold_elapsed)
        self._clock = QElapsedTimer()
        host.installEventFilter(self)
        self.hide()

    # -- public -------------------------------------------------------------
    def set_reduced_motion(self, enabled):
        """Override the OS preference (``None`` re-reads it on next fold)."""
        self._reduced_motion = None if enabled is None else bool(enabled)

    def motion_reduced(self):
        """OS reduce-motion preference (read once, then cached)."""
        return self._motion_reduced()

    def notice(self):
        return self._notice

    def badge(self):
        return self._badge

    def is_animating(self):
        return self._flight is not None

    def _paint_tone_icon(self, tone):
        # A pixmap, because the fold animation lifts it off as a flying mark.
        self._icon_tone = tone
        name, color = _tone_icons()[tone]
        self._icon.setPixmap(qta.icon(name, color=color).pixmap(_ICON_PX, _ICON_PX))

    def _apply_shadow(self):
        # Graphite separates the card by its border alone: no soft shadow
        # (spec §3.3). Re-run on a theme change, which can add or drop it.
        if not decorative_effects():
            self.setGraphicsEffect(None)
            return
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(22)
        shadow.setOffset(0, 6)
        shadow.setColor(theme_qcolor(WORKSPACE_COLORS["WORKSPACE_IMPORT_NOTICE_SHADOW"], 46))
        self.setGraphicsEffect(shadow)

    def refresh_theme(self):
        self._apply_shadow()
        tone = getattr(self, "_icon_tone", None)
        if tone is not None:
            self._paint_tone_icon(tone)

    def show_notice(self, notice, badge, *, on_details=None, on_folded=None):
        """Show ``notice`` anchored to ``badge`` (a file card's import badge)."""
        self._cancel_flight()
        self._hold.stop()
        self._disconnect_badge()
        self._notice = notice
        self._badge = badge
        if badge is not None:
            badge.destroyed.connect(self._on_badge_destroyed)
        # Weak: a closed file card must not stay alive through the notice.
        self._on_details = as_weak_callable(on_details)
        self._on_folded = as_weak_callable(on_folded)
        tone = notice.tone if notice.tone in _tone_icons() else "warn"
        self._paint_tone_icon(tone)
        self.setProperty("tone", tone)
        for widget in (self, self._btn_details):
            widget.style().unpolish(widget)
            widget.style().polish(widget)
        self._title.setText(notice.title)
        self._full_summary = notice.summary
        self.setAccessibleName(f"{notice.title}：{notice.summary}")
        self._place()
        self.show()
        self.raise_()
        self._remaining = self.HOLD_MS
        self._hovered = self.underMouse()
        self._focus_inside = False
        window = self.window()
        self._host_active = window is None or window.isActiveWindow() or not window.isVisible()
        self._resume()

    def fold(self, *, by_user=False):
        """Hide and fold into the badge (flight + flash when allowed)."""
        if not self.isVisible():
            return
        had_focus = self._focus_inside
        start = self._icon.mapTo(self.parentWidget(), QPoint(0, 0))
        self._hold.stop()
        self.hide()
        badge = self._live_badge()
        if badge is None:
            return
        if by_user and had_focus:
            badge.setFocus(Qt.OtherFocusReason)
        end = self._badge_center_in_host(badge)
        if end is None:
            return
        if self._motion_reduced():
            self._finish_fold()
            return
        self._start_flight(start, end)

    def dismiss(self):
        """Hide without folding (details opened, source closed, new import)."""
        self._hold.stop()
        self._cancel_flight()
        self.hide()

    # -- hold timer ---------------------------------------------------------
    def _paused(self):
        return self._hovered or self._focus_inside or not self._host_active

    def _resume(self):
        if not self.isVisible() or self._hold.isActive() or self._paused():
            return
        self._clock.start()
        self._hold.start(max(0, int(self._remaining)))

    def _pause(self):
        if self._hold.isActive():
            self._remaining = max(0, self._remaining - self._clock.elapsed())
            self._hold.stop()

    def _on_hold_elapsed(self):
        self._remaining = 0
        self.fold(by_user=False)

    def enterEvent(self, event):  # noqa: N802
        self._hovered = True
        self._pause()
        super().enterEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        self._hovered = False
        self._resume()
        super().leaveEvent(event)

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() == Qt.Key_Escape:
            self.fold(by_user=True)
            event.accept()
            return
        super().keyPressEvent(event)

    def eventFilter(self, watched, event):  # noqa: N802
        kind = event.type()
        if watched in (self._btn_fold, self._btn_details):
            if kind == QEvent.FocusIn:
                self._focus_inside = True
                self._pause()
            elif kind == QEvent.FocusOut:
                self._focus_inside = self._btn_fold.hasFocus() or self._btn_details.hasFocus()
                self._resume()
        elif watched is self.parentWidget():
            if kind in (QEvent.Resize, QEvent.Move, QEvent.LayoutRequest) and self.isVisible():
                self._place()
            elif kind == QEvent.WindowDeactivate:
                self._host_active = False
                self._pause()
            elif kind == QEvent.WindowActivate:
                self._host_active = True
                self._resume()
        return super().eventFilter(watched, event)

    # -- actions ------------------------------------------------------------
    def _on_fold_clicked(self, _checked=False):
        self.fold(by_user=True)

    def _on_details_clicked(self, _checked=False):
        callback = self._on_details
        badge = self._live_badge()
        self.dismiss()
        if callback is not None and badge is not None:
            callback()

    # -- geometry -----------------------------------------------------------
    def _geometry(self):
        host = self.parentWidget()
        provider = self._geometry_provider
        if callable(provider):
            try:
                geometry = provider()
            except RuntimeError:
                # A provider touching a widget mid-teardown; fall back below.
                _LOG.warning("import notice geometry provider failed", exc_info=True)
                geometry = None
            if geometry is not None:
                return geometry
        return NoticeGeometry(host=host.rect())

    def _badge_rect_in_host(self, badge):
        top_left = badge.mapTo(self.parentWidget(), QPoint(0, 0))
        return QRect(top_left, badge.size())

    def _place(self):
        host = self.parentWidget()
        if host is None:
            return
        geometry = self._geometry()
        width = max(160, min(_MAX_WIDTH, geometry.host.width() - 2 * _MARGIN))
        self.setFixedWidth(width)
        layout = self.layout()
        left, _, right, _ = layout.getContentsMargins()
        summary_margins = self._summary.contentsMargins()
        text_width = width - left - right - summary_margins.left() - summary_margins.right()
        text = self._full_summary
        fitted = _fit_lines(text, self._summary.fontMetrics(), max(40, text_width), _SUMMARY_LINES)
        self._summary.setText(fitted)
        self._summary.setToolTip(text if fitted != text else "")
        layout.activate()
        height = layout.totalHeightForWidth(width) if layout.hasHeightForWidth() else self.sizeHint().height()
        self.resize(width, max(height, self.sizeHint().height()))
        badge = self._live_badge()
        badge_rect = None if badge is None or not badge.isVisible() else self._badge_rect_in_host(badge)
        self.move(plan_notice_position(self.width(), self.height(), geometry, badge_rect))

    # -- fold animation -----------------------------------------------------
    def _motion_reduced(self):
        if self._reduced_motion is None:
            from ..startup_splash import detect_system_reduced_motion

            self._reduced_motion = bool(detect_system_reduced_motion())
        return self._reduced_motion

    def _live_badge(self):
        badge = self._badge
        if badge is None or sip.isdeleted(badge):
            return None
        return badge

    def _badge_center_in_host(self, badge):
        """Badge centre in host coordinates, or ``None`` when not on screen."""
        if not badge.isVisible():
            return None
        rect = self._badge_rect_in_host(badge)
        geometry = self._geometry()
        if not geometry.host.contains(rect.center()):
            return None
        if geometry.viewport is not None and not geometry.viewport.contains(rect.center()):
            return None
        return rect.center()

    def _start_flight(self, start, end):
        host = self.parentWidget()
        mark = QLabel(host)
        mark.setObjectName("importNoticeFlight")
        mark.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        mark.setPixmap(self._icon.pixmap())
        mark.setFixedSize(_ICON_PX, _ICON_PX)
        mark.move(start)
        mark.show()
        mark.raise_()
        anim = QPropertyAnimation(mark, b"pos", mark)
        anim.setDuration(self.FLIGHT_MS)
        anim.setEasingCurve(QEasingCurve.InOutCubic)
        anim.setStartValue(start)
        anim.setEndValue(end - QPoint(_ICON_PX // 2, _ICON_PX // 2))
        anim.finished.connect(self._on_flight_finished)
        self._flight = mark
        self._flight_anim = anim
        anim.start()

    def _on_flight_finished(self):
        self._cancel_flight()
        self._finish_fold()

    def _finish_fold(self):
        callback = self._on_folded
        if callback is not None and self._live_badge() is not None:
            callback()

    def _cancel_flight(self):
        anim, mark = self._flight_anim, self._flight
        self._flight_anim = None
        self._flight = None
        if anim is not None and not sip.isdeleted(anim):
            anim.stop()
        if mark is not None and not sip.isdeleted(mark):
            mark.hide()
            mark.deleteLater()

    def _disconnect_badge(self):
        badge = self._live_badge()
        if badge is not None:
            try:
                badge.destroyed.disconnect(self._on_badge_destroyed)
            except TypeError:
                # Not connected (first notice, or already disconnected).
                pass
        self._badge = None

    def _on_badge_destroyed(self, _obj=None):
        # The file card closed under the notice: nothing left to fold into.
        self._badge = None
        if not sip.isdeleted(self):
            self.dismiss()
