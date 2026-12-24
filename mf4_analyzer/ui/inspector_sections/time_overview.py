"""Whole-recording strip shown between 全时段/指定范围 and 开始/结束.

The strip only draws and turns gestures into signals. It does not know which
page it is on, what a range means there, or where the curve came from:
``main_window/time_overview_coordinator.py`` decides that. The window drawn on
it is whatever the two fields display (``PersistentTop.range_displayed``), so
the box and the numbers cannot disagree.
"""
from __future__ import annotations

import math

import numpy as np
from PyQt5.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen, QPixmap, QPolygonF
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QMenu, QSizePolicy, QVBoxLayout, QWidget

from ...ui_kit.menu_button import attach_menu, make_menu_button
from ...ui_kit.themes.active import SURFACE_COLORS, page_accent_colors
from ..data_color import display_data_color

STRIP_HEIGHT = 44
NAME_HEIGHT = 20
#: Name that has to stay readable before both ends are spelled out beside it.
READABLE_NAME = "国国国国…"
#: How close to an edge of the box a press has to be to take hold of it.
EDGE_PX = 5
#: The box never gets thinner than this, however short its window is.
MIN_WINDOW_PX = 8
#: A sweep shorter than this is a click. It must not select anything.
SWEEP_PX = 4
#: Shortest selectable part of the recording.
MIN_FRACTION = 1e-5
#: Wheel notches and key presses are one adjustment until this pause.
NUDGE_SETTLE_MS = 180

_TIP = (
    "拖框移动，拖两边改长度，点空白处跳过去，双击看全部。\n"
    "Ctrl + 滚轮缩放；点一下后可用 ←/→ 移动，PgUp/PgDn 翻一屏。\n"
    "拖动途中按 Esc 撤销这次拖动。"
)


def _length(lo, hi):
    """``hi - lo`` without digits the two timestamps cannot hold.

    Seconds since 1970 resolve about 0.2 µs, so 0.8 ms reads 0.0008001.
    """
    step = 2 * math.ulp(max(abs(lo), abs(hi)))
    return max(round(hi - lo, math.floor(-math.log10(step))), 0.0)


def _covers(window, extent):
    slack = (extent[1] - extent[0]) * 1e-3
    return window[0] <= extent[0] + slack and window[1] >= extent[1] - slack


class OverviewStrip(QWidget):
    """One curve over the whole recording with a movable box on it."""

    #: (lo, hi, sweeping). A sweep draws a new box; the others move this one.
    dragged = pyqtSignal(float, float, bool)
    committed = pyqtSignal(float, float)
    #: Nothing was selected. True when the user asked for the state before it.
    drag_cancelled = pyqtSignal(bool)
    full_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("timeOverviewStrip")
        self.setAccessibleName("全程缩略条")
        self.setFixedHeight(STRIP_HEIGHT)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setToolTip(_TIP)
        self._mode = "time"
        self._t = self._y = None
        self._color = None
        self._extent = None
        self._window = None
        self._active = True
        self._plotted = None
        self._lines = None
        self._lines_key = None
        self._backdrop_pixmap = None
        self._backdrop_key = None
        self._drag = None  # (kind, press time, press x, window at press)
        self._moved = False
        self._nudging = False
        self._nudge_timer = QTimer(self)
        self._nudge_timer.setSingleShot(True)
        self._nudge_timer.setInterval(NUDGE_SETTLE_MS)
        self._nudge_timer.timeout.connect(self._finish_nudge)

    # ---- state ----
    def set_curve(self, t, y, color, extent):
        """``t``/``y`` are already reduced to about one point per pixel."""
        if extent != self._extent:
            self.cancel()
        if t is not self._t or y is not self._y or extent != self._extent:
            self._lines = self._backdrop_key = None
        self._t, self._y, self._color, self._extent = t, y, color, extent
        self.update()

    def set_mode(self, mode):
        if mode != self._mode:
            self.cancel()
            self._mode = mode
            self.update()

    def set_window(self, lo, hi, *, active=True):
        """Project the displayed range. The user's own drag outranks it."""
        if self.is_adjusting():
            return
        window = (float(lo), float(hi))
        if (window, bool(active)) == (self._window, self._active):
            return
        self._window, self._active = window, bool(active)
        self.update()

    def set_plotted(self, span):
        """Range the chart holds data for; the rest is veiled. None = all."""
        if span != self._plotted:
            self._plotted = span
            self.update()

    def window_range(self):
        return self._window

    def is_active(self):
        return self._active

    def plotted_range(self):
        return self._plotted

    def extent(self):
        return self._extent

    def is_adjusting(self):
        return self._drag is not None or self._nudging

    def cancel(self, *, undo=False):
        """Give up an adjustment that was not finished. Nothing is committed.

        ``undo`` is the user's Esc. Every other caller only ends the gesture:
        by then the strip may already stand for another View.
        """
        if not self.is_adjusting():
            return
        self._drag = None
        self._nudging = False
        self._nudge_timer.stop()
        self.unsetCursor()
        self.drag_cancelled.emit(undo)

    # ---- geometry ----
    def _x(self, t):
        lo, hi = self._extent
        return (t - lo) / (hi - lo) * self.width()

    def _t_at(self, x):
        lo, hi = self._extent
        return lo + x / max(1, self.width()) * (hi - lo)

    def _window_rect(self):
        width = float(self.width())
        a, b = (min(max(self._x(value), 0.0), width) for value in self._window)
        if b - a < MIN_WINDOW_PX:
            half = MIN_WINDOW_PX / 2
            mid = min(max((a + b) / 2, half), width - half)
            a, b = mid - half, mid + half
        return QRectF(a, 1, b - a, self.height() - 2)

    def _polylines(self):
        key = self.width()
        if self._lines is not None and self._lines_key == key:
            return self._lines
        self._lines, self._lines_key = [], key
        if self._t is None:
            return self._lines
        t, y = self._t, self._y
        ok = np.isfinite(t) & np.isfinite(y)
        if not ok.any():
            return self._lines
        lo, hi = float(y[ok].min()), float(y[ok].max())
        scale = (self.height() - 12) / (hi - lo) if hi > lo else 0.0
        base = self.height() - 6 if scale else self.height() / 2
        # A recorded gap stays a gap instead of becoming a straight line.
        edges = np.flatnonzero(np.diff(np.concatenate(([0], ok.astype(np.int8), [0]))))
        for start, stop in zip(edges[::2], edges[1::2]):
            points = [
                QPointF(self._x(a), base - (b - lo) * scale)
                for a, b in zip(t[start:stop], y[start:stop])
            ]
            if len(points) == 1:
                points.append(points[0] + QPointF(1, 0))
            self._lines.append(QPolygonF(points))
        return self._lines

    # ---- paint ----
    def refresh_theme(self):
        self.update()

    def _backdrop(self):
        """Everything behind the box, painted once and reused.

        Stroking the curve is most of a repaint (about 6 ms on a 2x display)
        and nothing in it changes while the box moves.
        """
        fill = QColor(SURFACE_COLORS["SURFACE_MUTED_FILL"])
        edge = QColor(SURFACE_COLORS["SURFACE_PANEL_EDGE"])
        curve = QColor(display_data_color(self._color)) if self._extent is not None else None
        ratio = self.devicePixelRatioF()
        key = (self.width(), self.height(), ratio, fill.rgba(), edge.rgba(),
               curve and curve.rgba(), self._extent, self._plotted)
        if self._backdrop_key == key:
            return self._backdrop_pixmap
        pixmap = QPixmap(math.ceil(self.width() * ratio), math.ceil(self.height() * ratio))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(edge))
        painter.setBrush(fill)
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 5, 5)
        if curve is not None:
            painter.setPen(QPen(curve, 1))
            painter.setBrush(Qt.NoBrush)
            for line in self._polylines():
                painter.drawPolyline(line)
            if self._plotted is not None:
                fill.setAlpha(205)
                left = min(max(self._x(self._plotted[0]), 1.0), self.width() - 1.0)
                right = min(max(self._x(self._plotted[1]), 1.0), self.width() - 1.0)
                painter.fillRect(QRectF(1, 1, left - 1, self.height() - 2), fill)
                painter.fillRect(
                    QRectF(right, 1, self.width() - 1 - right, self.height() - 2), fill)
        painter.end()
        self._backdrop_key, self._backdrop_pixmap = key, pixmap
        return pixmap

    def paintEvent(self, _event):  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._backdrop())
        if self._extent is None or self._window is None:
            return
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self._window_rect().adjusted(.5, .5, -.5, -.5)
        ink = QColor(
            page_accent_colors(self._mode).ink if self._active
            else SURFACE_COLORS["SURFACE_CAPTION_TEXT"]
        )
        wash = QColor(ink)
        wash.setAlpha(38 if self._active else 22)
        painter.setPen(QPen(ink, 1.4 if self.hasFocus() else 1))
        painter.setBrush(wash)
        painter.drawRoundedRect(rect, 3, 3)
        if self._active and rect.width() > 26:
            painter.setPen(QPen(ink, 2))
            for x in (rect.left() + 4, rect.right() - 4):
                painter.drawLine(QPointF(x, rect.center().y() - 5), QPointF(x, rect.center().y() + 5))

    # ---- values ----
    def _quantum(self, width):
        """Round to what a hand can aim at, so the fields stay readable."""
        lo, hi = self._extent
        step = min((hi - lo) / max(1, self.width()) / 10, width / 1000)
        return 10.0 ** math.floor(math.log10(step)) if step > 0 else 0.0

    def _place(self, lo, hi):
        """Snap to readable values, but keep the exact ends of the recording."""
        a, b = self._extent
        step = self._quantum(hi - lo)

        def snap(value):
            if value <= a:
                return a
            if value >= b:
                return b
            if not step:
                return value
            digits = max(0, -int(round(math.log10(step))))
            return min(max(round(round(value / step) * step, digits), a), b)

        placed = snap(lo), snap(hi)
        if placed[1] <= placed[0]:
            placed = (max(lo, a), min(hi, b))
        self._window = placed
        self._moved = True
        self.update()
        return placed

    def _shifted(self, lo, hi):
        """Keep the length; stop at the ends of the recording."""
        a, b = self._extent
        width = min(hi - lo, b - a)
        lo = min(max(lo, a), b - width)
        return lo, lo + width

    # ---- interaction ----
    def _ready(self):
        return self._extent is not None and self._window is not None and self.isEnabled()

    def _hit(self, x):
        if not self._active:
            return "sweep"
        rect = self._window_rect()
        whole = _covers(self._window, self._extent)
        # Inside a narrow box everything moves it; its edges are taken from outside.
        inner = EDGE_PX if rect.width() > 4 * EDGE_PX else 0
        if rect.left() - EDGE_PX <= x < rect.left() + inner:
            return "lo"
        if rect.right() - inner < x <= rect.right() + EDGE_PX:
            return "hi"
        if whole:
            return "sweep"
        return "move" if rect.left() <= x <= rect.right() else "jump"

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() != Qt.LeftButton or not self._ready():
            event.ignore()
            return
        self._finish_nudge()
        x = event.localPos().x()
        kind = self._hit(x)
        window = self._window
        self._drag = (kind, self._t_at(x), x, window)
        self._moved = False
        if kind == "sweep":
            self.setCursor(Qt.CrossCursor)
            return
        if kind == "jump":
            half = (window[1] - window[0]) / 2
            centre = self._t_at(x)
            placed = self._place(*self._shifted(centre - half, centre + half))
            self._drag = ("move", centre, x, placed)
            self.setCursor(Qt.ClosedHandCursor)
            self.dragged.emit(*placed, False)
            return
        self.setCursor(Qt.ClosedHandCursor if kind == "move" else Qt.SizeHorCursor)

    def mouseMoveEvent(self, event):  # noqa: N802
        x = event.localPos().x()
        if self._drag is None:
            if self._ready():
                self.setCursor({
                    "lo": Qt.SizeHorCursor, "hi": Qt.SizeHorCursor,
                    "move": Qt.OpenHandCursor, "sweep": Qt.CrossCursor,
                }.get(self._hit(x), Qt.PointingHandCursor))
            return
        kind, start, press_x, (lo, hi) = self._drag
        a, b = self._extent
        least = (b - a) * MIN_FRACTION
        delta = self._t_at(x) - start
        if kind == "sweep":
            if abs(x - press_x) < SWEEP_PX:
                return
            kind = "sweeping"
            self._drag = (kind, start, press_x, (lo, hi))
        if kind == "sweeping":
            here = min(max(self._t_at(x), a), b)
            span = min(start, here), max(start, here)
            if span[1] - span[0] < least:
                return
        elif kind == "move":
            if not delta:
                return
            span = self._shifted(lo + delta, hi + delta)
        elif kind == "lo":
            span = min(max(lo + delta, a), hi - least), hi
        else:
            span = lo, max(min(hi + delta, b), lo + least)
        self.dragged.emit(*self._place(*span), kind == "sweeping")

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() != Qt.LeftButton or self._drag is None:
            event.ignore()
            return
        self._drag = None
        self.unsetCursor()
        # A click that moved nothing is not a selection.
        if self._moved:
            self.committed.emit(*self._window)
        else:
            self.drag_cancelled.emit(False)

    def mouseDoubleClickEvent(self, event):  # noqa: N802
        # The first click was already closed by its own release.
        if event.button() == Qt.LeftButton and self._ready():
            self.full_requested.emit()

    def _nudge(self, lo, hi):
        if self._drag is not None:
            return
        self._nudging = True
        self.dragged.emit(*self._place(lo, hi), False)
        self._nudge_timer.start()

    def _finish_nudge(self):
        if not self._nudging:
            return
        self._nudging = False
        self._nudge_timer.stop()
        self.committed.emit(*self._window)

    def wheelEvent(self, event):  # noqa: N802
        steps = event.angleDelta().y() / 120
        # A plain wheel scrolls the panel this strip sits in.
        if not steps or not event.modifiers() & Qt.ControlModifier or not self._ready():
            event.ignore()
            return
        event.accept()
        a, b = self._extent
        lo, hi = max(self._window[0], a), min(self._window[1], b)
        if hi <= lo:
            return
        centre = min(max(self._t_at(event.position().x()), lo), hi)
        factor = 0.8 ** steps
        width = min(max((hi - lo) * factor, (b - a) * MIN_FRACTION), b - a)
        if width == hi - lo:
            return
        start = centre - (centre - lo) / (hi - lo) * width
        self._nudge(*self._shifted(start, start + width))

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() == Qt.Key_Escape and self._drag is not None:
            self.cancel(undo=True)
            return
        step = {
            Qt.Key_Left: -.1, Qt.Key_Right: .1, Qt.Key_PageUp: -1, Qt.Key_PageDown: 1,
        }.get(event.key())
        # Without a selection there is no box to move.
        if step is None or not self._ready() or _covers(self._window, self._extent) or not self._active:
            super().keyPressEvent(event)
            return
        lo, hi = self._window
        self._nudge(*self._shifted(lo + step * (hi - lo), hi + step * (hi - lo)))

    def focusInEvent(self, event):  # noqa: N802
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):  # noqa: N802
        self._finish_nudge()
        if self._drag is not None:
            self.cancel()
        super().focusOutEvent(event)
        self.update()

    def hideEvent(self, event):  # noqa: N802
        self.cancel()
        super().hideEvent(event)


class TimeOverview(QWidget):
    """Curve name, selected length and the strip. Hidden without a curve."""

    curve_chosen = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("timeOverview")
        self.strip = OverviewStrip(self)
        self._menu = QMenu(self)
        self._menu.aboutToShow.connect(self._fill_menu)
        self._menu.triggered.connect(self._on_triggered)
        self.name = make_menu_button(self, "全程", self._menu, object_name="timeOverviewName")
        self.name.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        # Pages differ in how far they squeeze a form row; this one stays put.
        self.name.setFixedHeight(NAME_HEIGHT)
        self._has_caret = True
        self.span = QLabel(self)
        self.span.setObjectName("timeOverviewSpan")
        self._choices = ()
        self._chosen = None
        self._endpoints_shown = False
        self._ends_dropped = False  # until the running adjustment ends
        self._span_room = 0
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(6)
        head.addWidget(self.name)
        head.addStretch(1)
        head.addWidget(self.span)
        self._head = head
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 0)
        lay.setSpacing(3)
        lay.addLayout(head)
        lay.addWidget(self.strip)
        self.strip.dragged.connect(self._sync_span)
        self.strip.committed.connect(self._sync_span)

    def set_choices(self, choices, chosen):
        """``choices``: (key, label, tooltip) of every curve the strip can show."""
        self._choices, self._chosen = tuple(choices), chosen
        self._sync_span()

    def set_curve(self, t, y, color, extent):
        self.strip.set_curve(t, y, color, extent)
        self._sync_span()

    def set_window(self, lo, hi, *, active=True):
        self.strip.set_window(lo, hi, active=active)
        self._sync_span()

    def set_endpoints_shown(self, shown):
        """Spell out both ends here while the 开始/结束 fields are hidden."""
        if shown != self._endpoints_shown:
            self._endpoints_shown = shown
            self._sync_span()

    def set_plotted(self, span):
        self.strip.set_plotted(span)
        self._sync_span()

    def _fill_menu(self):
        self._menu.clear()
        for key, label, tip in self._choices:
            action = self._menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(key == self._chosen)
            action.setData(key)
            action.setToolTip(tip)

    def _on_triggered(self, action):
        self.curve_chosen.emit(action.data())

    def _sync_name(self):
        label = tip = ""
        for key, text, full in self._choices:
            if key == self._chosen:
                label, tip = text, full
        several = len(self._choices) > 1
        if several != self._has_caret:
            self._has_caret = several
            attach_menu(self.name, self._menu, caret=several)
        self.name.setEnabled(several)
        self.name.setToolTip(f"{tip}\n点击换一条曲线显示整段，不影响勾选和计算。" if several else tip)
        # The button is as wide as its text, so the name starts at the edge.
        text = self.name.fontMetrics().elidedText(
            label, Qt.ElideMiddle, max(self._name_room(self._span_room), 20))
        self.name.setText(text)

    def _name_room(self, span_width):
        return self.width() - span_width - 2 * self._head.spacing() - 26

    def _ends_width(self, digits):
        """Width of the widest pair of ends this recording can show.

        Not the width of the current pair: moving the box from 9 s to 100 s
        must neither change what is shown nor re-elide the name.
        """
        metrics = self.span.fontMetrics()
        widest = max(
            ("".join("8" if c.isdigit() else c for c in f"{end:.{digits}f}")
             for end in self.strip.extent()), key=metrics.horizontalAdvance)
        return metrics.horizontalAdvance(f"{widest} – {widest} s") + 2

    def _ends_fit(self, width):
        label = next((text for key, text, _full in self._choices if key == self._chosen), "")
        metrics = self.name.fontMetrics()
        need = min(map(metrics.horizontalAdvance, (label, READABLE_NAME)))
        return self._name_room(width) >= need

    def _sync_span(self, *_args):
        self._show_span()
        self._sync_name()

    def _show_span(self):
        extent, window = self.strip.extent(), self.strip.window_range()
        adjusting = self.strip.is_adjusting()
        if not adjusting:
            self._ends_dropped = False
        if extent is None or window is None:
            self.span.clear()
            self._span_room = 0
            return
        lo, hi = float(max(window[0], extent[0])), float(min(window[1], extent[1]))
        plotted = self.strip.plotted_range()
        if plotted is not None and (hi <= plotted[0] or lo >= plotted[1]):
            self.span.setText("未绘图，点「绘图」")
            self.span.setToolTip("图里没有这一段的数据。点「绘图」后按当前范围显示。")
            self._span_room = self.span.sizeHint().width()
            return
        ends = f"\n起点 {lo!r} s\n终点 {hi!r} s" if hi > lo else ""
        # A drag may pass through the whole recording without changing forms.
        if self._endpoints_shown and hi > lo and (
                adjusting or self.strip.is_active() and not _covers(window, extent)):
            # The slack keeps a box moved at one length on one precision.
            digits = min(max(2 - math.floor(math.log10(hi - lo) + 1e-3), 0), 9)
            width = self._ends_width(digits)
            if not self._ends_dropped and self._ends_fit(width):
                self.span.setText(f"{lo:.{digits}f} – {hi:.{digits}f} s")
                self.span.setToolTip(f"框住的起止时间{ends}")
                self._span_room = width
                return
            # Shown as a length once, a drag stays that way until it ends.
            self._ends_dropped = adjusting
        self.span.setText(f"{_length(lo, hi):.4g} / {_length(*extent):.4g} s")
        self.span.setToolTip(f"框住的长度 / 整段长度{ends}")
        self._span_room = self.span.sizeHint().width()

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._sync_span()
