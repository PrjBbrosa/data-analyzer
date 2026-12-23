"""Shared point-remark helpers for pyqtgraph canvases."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import cached_property, partial
from html import escape
from math import ceil, hypot, isfinite
import sys
from weakref import ref

from PyQt5 import sip
from PyQt5.QtCore import QPointF, QRect, QRectF, QSignalBlocker, Qt, pyqtSignal
from PyQt5.QtGui import (
    QColor, QCursor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap, QStaticText,
)
from PyQt5.QtWidgets import QApplication, QGraphicsObject

import pyqtgraph as pg

from mf4_analyzer.ui.data_color import display_data_color
from mf4_analyzer.ui._color_utils import (
    CURVE_FALLBACK_COLOR,
    REMARK_FALLBACK_COLOR,
)
from mf4_analyzer.ui_kit.qt_lifecycle import on_destroyed
from mf4_analyzer.ui_kit.theme_paint import theme_qcolor
from mf4_analyzer.ui_kit.themes.active import PLOT_COLORS


_ANNOTATION_CURSOR = None
# Click tolerance (scene px) around a label's anchor point, used when the
# cursor is near a label but not over any of its scene items.
_LABEL_HIT_RADIUS_PX = 12


@dataclass(slots=True)
class RemarkPoint:
    """Data-space point plus display metadata for a chart remark."""

    vb: object
    x: float
    y: float
    color: str = REMARK_FALLBACK_COLOR
    unit_x: str = ""
    unit_y: str = ""
    # A log-scaled plot stores ``x`` in its transformed ViewBox coordinate,
    # while its annotation must still show the physical value to the user.
    # Keep the optional presentation coordinate separate from the placement
    # coordinate so all canvases can share the same artist.
    display_x: float | None = None
    z: float | None = None
    unit_z: str = ""
    # Data-space label offset from the anchor. None → ViewBox 6%/8% heuristic.
    label_dx: float | None = None
    label_dy: float | None = None
    display_y: float | None = None
    name: str = ""


def _annotation_pen_cursor():
    global _ANNOTATION_CURSOR
    if _ANNOTATION_CURSOR is not None:
        return _ANNOTATION_CURSOR
    pix = QPixmap(24, 24)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    try:
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(
            QPen(QColor(PLOT_COLORS["PLOT_ANNOTATION_CURSOR_PEN"]), 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        )
        painter.drawLine(6, 18, 17, 7)
        painter.drawLine(14, 6, 18, 10)
        painter.drawLine(5, 19, 9, 19)
        painter.setPen(
            QPen(QColor(PLOT_COLORS["PLOT_ANNOTATION_CURSOR_TIP"]), 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        )
        painter.drawEllipse(3, 17, 4, 4)
    finally:
        painter.end()
    _ANNOTATION_CURSOR = QCursor(pix, 5, 19)
    return _ANNOTATION_CURSOR


def _value_with_unit(value: float, unit: str) -> str:
    suffix = f" {escape(str(unit))}" if unit else ""
    return f"{float(value):.4g}{suffix}"


def remark_qt_alive(item) -> bool:
    """Return False when ``item`` is None or a sip-deleted Qt wrapper."""
    if item is None:
        return False
    try:
        return not sip.isdeleted(item)
    except TypeError:
        return True
    except RuntimeError:
        return False


def resolved_label_offset(explicit, heuristic: float) -> float:
    """Use ``explicit`` when it is a finite number; otherwise ``heuristic``."""
    if explicit is None:
        return float(heuristic)
    try:
        value = float(explicit)
    except (TypeError, ValueError):
        return float(heuristic)
    if not isfinite(value):
        return float(heuristic)
    return value


def remark_label_offset(remark) -> tuple[float, float] | None:
    """Return data-space ``(label_dx, label_dy)``, or None if unreadable."""
    if isinstance(remark, dict) and remark.get("manual") is False:
        return None
    text = remark.get("text") if isinstance(remark, dict) else None
    if not remark_qt_alive(text):
        return None
    try:
        data_x = float(remark["data_x"])
        data_y = float(remark["data_y"])
        pos = text.pos()
        dx = float(pos.x()) - data_x
        dy = float(pos.y()) - data_y
    except (KeyError, TypeError, ValueError, RuntimeError, AttributeError):
        return None
    if not (isfinite(dx) and isfinite(dy)):
        return None
    return dx, dy


def format_remark_label(point: RemarkPoint, *, heatmap=None, compact=False) -> str:
    """Return the shared X=/Y=/Z= HTML label for point remarks."""

    display_x = point.x if point.display_x is None else point.display_x
    display_y = point.y if point.display_y is None else point.display_y
    if heatmap is None and point.z is not None:
        return "<br>".join(f"{key}={_value_with_unit(value, unit)}" for key, value, unit in (
            ("X", display_x, point.unit_x), ("Y", display_y, point.unit_y),
            ("Z", point.z, point.unit_z),
        ))
    if heatmap:
        values = [("X", display_x, point.unit_x), ("Y", point.y, point.unit_y)]
        if point.z is not None:
            values.append(("Z", point.z, point.unit_z))
        color = PLOT_COLORS["PLOT_READOUT_TEXT"]
        return "".join(
            f"<div style='color:{color}'>{key}=<b>{_value_with_unit(value, unit)}</b></div>"
            for key, value, unit in values
        )
    value, unit, axis = _readings(point)
    color = escape(display_data_color(point.color or CURVE_FALLBACK_COLOR))
    separator = "  " if compact else "<br>"
    return (
        f"<span style='font-size:13px;color:{color}'><b>{escape(value)}</b>"
        f"{escape(unit)}</span>{separator}"
        f"<span style='font-size:11px;color:{PLOT_COLORS['PLOT_READOUT_CAPTION']}'>"
        f"{escape(axis)}</span>"
    )


def _readings(point):
    x = point.x if point.display_x is None else point.display_x
    y = point.y if point.display_y is None else point.display_y
    axis = f"{float(x):.4g}".replace("-", "−") + (f" {point.unit_x}" if point.unit_x else "")
    if point.z is not None:
        axis += f"  {point.z:.4g}".replace("-", "−") + f" {point.unit_z}"
    return (f"{float(y):.4g}".replace("-", "−"),
            f" {point.unit_y}" if point.unit_y else "", axis)


_CAPTURE = ContextVar("quiet_remark_capture", default=False)


@contextmanager
def quiet_capture():
    token = _CAPTURE.set(True)
    try:
        yield
    finally:
        _CAPTURE.reset(token)


def _capturing():
    from .renderer import _TIME_CAPTURE
    return _CAPTURE.get() or _TIME_CAPTURE.get()


@dataclass
class RemarkLayout:
    width: int
    height: int
    name_height: int
    spans: list

    @cached_property
    def runs(self):
        # Keep only the current readout's shaped text. Qt can reuse its
        # raster glyphs as the numbers change, without stroking vector paths.
        runs = []
        for x, baseline, font, text, color in self.spans:
            run = QStaticText(text)
            run.setTextFormat(Qt.PlainText)
            runs.append((x, baseline - QFontMetricsF(font).ascent(), font, run, color))
        return runs

    def paint_preview(self, painter, x, y, *, crowded=False, hot=False, dimmed=False):
        self.paint(painter, x, y, crowded=crowded, hot=hot, preview=True, dimmed=dimmed)

    def paint(self, painter, x, y, *, crowded=False, hot=False, preview=False, dimmed=False):
        painter.save()
        painter.translate(x, y)
        painter.setRenderHint(QPainter.TextAntialiasing)
        # Keep the frame inside the placement and hit bounds. The first
        # span always carries the curve's theme-adjusted display color.
        painter.setRenderHint(QPainter.Antialiasing)
        edge = QColor(self.spans[0][-1])
        edge.setAlpha(210 if hot else 145)
        if preview and not hot:
            edge.setAlpha(34 if dimmed else 82)
        painter.setPen(QPen(edge, 1))
        painter.setBrush(theme_qcolor(PLOT_COLORS["PLOT_BG"], 245 if hot or crowded else 230))
        painter.drawRoundedRect(QRectF(.5, .5, self.width-1, self.height-1), 4, 4)
        for left, top, font, run, color in self.runs:
            painter.setFont(font)
            painter.setPen(color)
            painter.drawStaticText(QPointF(left, top), run)
        painter.restore()


def remark_font(text, px, bold=False):
    font = QFont(QApplication.font())
    font.setPixelSize(px)
    font.setBold(bold)
    # Resolve CJK before shaping text, including the first 峰 / 谷.
    if any(ord(c) > 0x3000 for c in text):
        if sys.platform == "darwin":
            font.setFamily("PingFang SC")
        elif sys.platform == "win32":
            font.setFamily("Microsoft YaHei UI")
    return font


def remark_layout(point, *, compact=False, name="", kind=""):
    """The preview and final marker use identical glyphs and baselines."""
    value, unit, axis = _readings(point)
    spans = []
    ink = QColor(display_data_color(point.color or CURVE_FALLBACK_COLOR))
    muted = QColor(PLOT_COLORS["PLOT_READOUT_CAPTION"])
    name_h = 15 if name else 0

    def add(text, x, baseline, px, color, bold=False):
        font = remark_font(text, px, bold)
        spans.append((x, baseline, font, text, color))
        return x + QFontMetricsF(font).horizontalAdvance(text)

    name_width = add(name, 5, 11, 11, ink) if name else 0
    end = add(value, 5, name_h + 14, 13, ink, True)
    if unit:
        end = add(unit, end, name_h + 14, 12, ink)
    baseline = name_h + (14 if compact else 29)
    axis_end = add(axis, end + 6 if compact else 5, baseline, 11, muted)
    if kind:
        axis_end = add(f" · {kind}", axis_end, baseline, 11, muted)
    return RemarkLayout(ceil(max(name_width, end, axis_end)) + 5,
                        name_h + (19 if compact else 34), name_h, spans)


def remark_leader_pen(ink):
    return pg.mkPen(theme_qcolor(ink, 140), width=1.0)


def leader_segment(point, rect):
    x, y = point
    l, t, r, b = rect
    dx = max(l+4, min(x, r-4)) - x
    dy = max(t+6, min(y, b-6)) - y
    length = hypot(dx, dy)
    if length < 20:
        return None
    return (x + 7*dx/length, y + 7*dy/length,
            x + dx*(1-6/length), y + dy*(1-6/length))


def close_rect(body, bounds, prefer_left):
    # The 18 px hit area touches the label, but its visible 8 px glyph
    # stays entirely outside, even if the button must slide down at the top.
    left, right = body.left() - 15, body.right() - 3
    y = max(bounds.top(), min(body.top() - 14, bounds.bottom() - 17))
    for x in ((left, right) if prefer_left else (right, left)):
        candidate = QRect(x, y, 18, 18)
        if bounds.contains(candidate):
            return candidate
    # A long label in a very narrow pane may leave only vertical space.
    x = max(bounds.left(), min(body.right() - 14, bounds.right() - 17))
    for y in (body.top() - 15, body.bottom() - 3):
        candidate = QRect(x, y, 18, 18)
        if bounds.contains(candidate):
            return candidate
    return QRect()


def paint_close(painter, rect):
    painter.save()
    rect = QRectF(rect)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.translate(rect.center())
    painter.setPen(QPen(QColor(PLOT_COLORS["PLOT_READOUT_CAPTION"]), 1.5))
    painter.drawLine(-3, -3, 3, 3)
    painter.drawLine(-3, 3, 3, -3)
    painter.restore()


class _DeleteMark(QGraphicsObject):
    """The small external target used by focus and by canvases without CurveHover."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAcceptedMouseButtons(Qt.LeftButton)
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("删除此标注")
        self.hide()

    def boundingRect(self):
        return QRectF(0, 0, 18, 18)

    def paint(self, painter, *_):
        if not _capturing():
            paint_close(painter, self.boundingRect())

    def mousePressEvent(self, event):
        event.accept()

    def mouseReleaseEvent(self, event):
        event.accept()
        if self.boundingRect().contains(event.pos()):
            self.parentItem().delete_requested.emit()


class RemarkLabel(pg.TextItem):
    """A fixed-pixel label retaining TextItem's position and plain-text APIs."""

    sigPositionChanged = pyqtSignal(object)
    delete_requested = pyqtSignal()

    def __init__(self, point):
        self.point = point
        self.compact = point.vb.sceneBoundingRect().height() < 100
        self.layout = remark_layout(point, compact=self.compact)
        self.crowded = self._hot = self._native_hover = False
        self._keyboard_focus = False
        self._remark = None
        self._close = None
        super().__init__(html=format_remark_label(point, compact=self.compact))
        # Keep the rich text available for accessibility and existing readers.
        # Painting both passes here prevents the child's transform from
        # diverging from the background stroke during a viewport scroll.
        self.textItem.hide()
        self.setFlag(self.ItemIsFocusable)
        self.setToolTip(point.name)
        self.setZValue(5)

    def bind(self, remark):
        self._remark = remark
        self._lastScene = self.scene()
        if self._lastScene is not None:
            self._lastScene.sigPrepareForPaint.connect(self.updateTransform)
        self.updateTransform()
        remark["vb"].sigTransformChanged.connect(self._view_changed)

    def unbind(self):
        if self._remark is None:
            return
        vb = self._remark["vb"]
        self._remark = None
        if remark_qt_alive(vb):
            vb.sigTransformChanged.disconnect(self._view_changed)
        if remark_qt_alive(self._lastScene):
            self._lastScene.sigPrepareForPaint.disconnect(self.updateTransform)
        self._lastScene = None
        for signal in (self.sigPositionChanged, self.delete_requested):
            if self.receivers(signal):
                signal.disconnect()

    def _view_changed(self):
        if self._remark is not None:
            RemarkArtist.follow_anchor(self._remark)
            if self._keyboard_focus and not self.visible_in_plot():
                self.clearFocus()

    def set_compact(self, compact):
        if self.compact != compact:
            self.prepareGeometryChange()
            self.compact = compact
            self.layout = remark_layout(self.point, compact=compact)
            self.setHtml(format_remark_label(self.point, compact=compact))
            # Preview and manual labels skip auto placement. Their leader
            # and close target still depend on the new text bounds.
            if self._remark is not None:
                RemarkArtist.update_leader(self._remark)
            self._update_close()
            self.update()

    def boundingRect(self):
        return QRectF(0, 0, self.layout.width, self.layout.height)

    def itemChange(self, change, value):
        result = super().itemChange(change, value)
        if change == self.ItemPositionHasChanged:
            if self._keyboard_focus:
                self._update_close()
            self.sigPositionChanged.emit(self)
        return result

    def set_hot(self, hot):
        self._hot = bool(hot)
        self._update_close()
        self.update()

    def enable_delete(self):
        self._native_hover = True
        self.setAcceptHoverEvents(True)

    def _update_close(self):
        shown = (self._native_hover and self._hot) or (
            self._keyboard_focus and (self._native_hover or not self._hot)
        )
        if shown:
            if self._close is None:
                self._close = _DeleteMark(self)
            body = self.sceneBoundingRect().toRect()
            bounds = self.point.vb.sceneBoundingRect().toRect()
            rect = close_rect(body, bounds, prefer_left=False)
            shown = body.intersects(bounds) and not rect.isEmpty()
            if shown:
                self._close.setPos(QPointF(rect.topLeft() - body.topLeft()))
        if self._close is not None:
            self._close.setVisible(shown)

    def hoverEnterEvent(self, event):
        self.set_hot(True)
        event.accept()

    def hoverLeaveEvent(self, event):
        self.set_hot(False)
        event.accept()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self._keyboard_focus = event.reason() != Qt.MouseFocusReason
        self._update_close()
        self.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self._keyboard_focus = False
        self._update_close()
        self.update()

    def visible_in_plot(self, bounds=None):
        vb = self.point.vb
        view = vb.getViewWidget()
        if view is None or not view.isVisible() or not self.isVisible():
            return False
        if bounds is None:
            bounds = view.viewport().rect()
        body = self.sceneBoundingRect().intersected(vb.sceneBoundingRect())
        return body.intersects(view.mapToScene(bounds).boundingRect())

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            # Qt gives a movable label focus on mouse press, even if the user
            # just dragged it. Only an explicit, visible selection owns Delete.
            if not self._keyboard_focus or not self.visible_in_plot():
                self.clearFocus()
                event.ignore()
                return
            event.accept()
            self.delete_requested.emit()
        else:
            super().keyPressEvent(event)

    def paint(self, painter, *_):
        hot = (self._hot or self._keyboard_focus) and not _capturing()
        self.layout.paint(painter, 0, 0, crowded=self.crowded, hot=hot)


class RemarkArtist:
    """Create and remove the shared remark dot, leader, and draggable label."""

    @staticmethod
    def _release_label(label_ref):
        # A window retained past exec_() can keep the Python wrapper alive
        # after the scene deletes its native item. Drop QStaticText and fonts
        # now, without calling into Qt or changing saved annotation intent.
        label = label_ref()
        if label is not None:
            label.layout = None
            label._remark = label._lastScene = label._close = None

    def __init__(self, on_moved=None, *, heatmap=False):
        self._on_moved = on_moved
        self._heatmap = heatmap
        self._suppress_moved = False

    def add(self, point: RemarkPoint):
        self._suppress_moved = True
        try:
            return self._add(point)
        finally:
            self._suppress_moved = False

    def _add(self, point: RemarkPoint):
        vb = point.vb
        if self._heatmap:
            # One line can cross both ends of the LUT. Keep contrasting strokes
            # on the same path even when the label moves or the plot zooms.
            ink = PLOT_COLORS["PLOT_READOUT_TEXT"]
            dark, light = sorted(
                (QColor(ink), QColor(PLOT_COLORS["PLOT_BG"])), key=QColor.lightness,
            )
            dark, light = dark.darker(200), light.lighter(120)
            # Cosmetic pens use device pixels, scatter size uses logical pixels.
            dpr = vb.getViewWidget().devicePixelRatioF()
            symbol = QPainterPath()
            symbol.addEllipse(QPointF(), 0.5, 0.5)
            symbol.addEllipse(QPointF(), 0.1, 0.1)
            dot = pg.ScatterPlotItem(
                x=[point.x], y=[point.y], size=8, pxMode=True, symbol=symbol,
                pen=pg.mkPen(dark, width=1.5 * dpr), brush=pg.mkBrush(light),
            )
            pen = pg.mkPen(light, width=1.5 * dpr)
            shadow = pg.mkPen(dark, width=4.0 * dpr)
            pen.setCapStyle(Qt.RoundCap)
            shadow.setCapStyle(Qt.RoundCap)
            edge = PLOT_COLORS["PLOT_AXIS_LINE"]
        else:
            ink = display_data_color(point.color or REMARK_FALLBACK_COLOR)
            dot = pg.ScatterPlotItem(
                x=[point.x], y=[point.y], size=9, pxMode=True,
                pen=pg.mkPen(PLOT_COLORS["PLOT_BG"], width=1.5),
                brush=pg.mkBrush(ink),
            )
            pen = remark_leader_pen(ink)
            shadow = None
        vb.addItem(dot, ignoreBounds=True)
        try:
            vrange = vb.viewRange()
            heuristic_ox = (vrange[0][1] - vrange[0][0]) * 0.06
            heuristic_oy = (vrange[1][1] - vrange[1][0]) * 0.08
        except Exception:
            heuristic_ox, heuristic_oy = 0.0, 0.0
        ox = resolved_label_offset(point.label_dx, heuristic_ox)
        oy = resolved_label_offset(point.label_dy, heuristic_oy)
        lx, ly = point.x + ox, point.y + oy
        leader = pg.PlotDataItem(
            x=[point.x, lx],
            y=[point.y, ly],
            pen=pen, shadowPen=shadow,
        )
        vb.addItem(leader, ignoreBounds=True)
        text = RemarkLabel(point) if not self._heatmap else pg.TextItem(
            html=format_remark_label(point, heatmap=self._heatmap),
            color=ink,
            fill=pg.mkBrush(theme_qcolor(PLOT_COLORS["PLOT_LABEL_FILL"], 250 if self._heatmap else 210)),
            border=pg.mkPen(edge, width=0.8),
        )
        if self._heatmap:
            leader.setZValue(1)
            dot.setZValue(2)
            text.setZValue(3)
        text.setPos(lx, ly)
        text.setFlag(text.ItemIsMovable, True)
        vb.addItem(text, ignoreBounds=True)
        remark = {
            "vb": vb,
            "dot": dot,
            "text": text,
            "label": text,
            "leader": leader,
            "data_x": float(point.x),
            "data_y": float(point.y),
            "display_y": point.display_y,
            "data_z": None if point.z is None else float(point.z),
            "display_x": (
                None if point.display_x is None else float(point.display_x)
            ),
        }
        remark["heatmap"] = self._heatmap
        remark["manual"] = self._heatmap or point.label_dx is not None or point.label_dy is not None
        remark["pixel_offset"] = None
        if not self._heatmap:
            on_destroyed(text, partial(self._release_label, ref(text)))
            text.bind(remark)
            dot.setZValue(4)
            leader.setZValue(3)
            self.update_leader(remark)
        self._connect_leader(remark)
        return remark

    def _notify_moved(self):
        if self._suppress_moved:
            return
        callback = self._on_moved
        if callback is not None:
            callback()

    def _on_leader_moved(self, remark):
        if self._suppress_moved:
            return
        remark["manual"] = True
        remark["pixel_offset"] = None
        self.update_leader(remark)
        intent = remark.get("_intent")
        if intent is not None and not remark["heatmap"]:
            offset = remark_label_offset(remark)
            if offset is not None:
                intent["label_dx"], intent["label_dy"] = offset
        self._notify_moved()

    def _connect_leader(self, remark):
        text = remark["text"]
        try:
            text.sigPositionChanged.connect(
                lambda _item, r=remark: self._on_leader_moved(r)
            )
        except Exception:
            orig_item_change = text.itemChange

            def patched_item_change(change, value, _r=remark, _orig=orig_item_change):
                result = _orig(change, value)
                if change == text.ItemPositionHasChanged:
                    self._on_leader_moved(_r)
                return result

            text.itemChange = patched_item_change

    @staticmethod
    def anchor(remark):
        p = remark["vb"].mapViewToScene(QPointF(remark["data_x"], remark["data_y"]))
        return p.x(), p.y()

    @staticmethod
    def prepare_label(remark):
        text = remark["text"]
        if not remark["heatmap"]:
            text.set_compact(remark["vb"].sceneBoundingRect().height() < 100)
        rect = text.boundingRect()
        return rect.width(), rect.height()

    @staticmethod
    def move_label(remark, x, y, crowded=False):
        """Place an automatic label using the same scene pixels as its preview."""
        if remark["manual"]:
            return
        ax, ay = RemarkArtist.anchor(remark)
        remark["pixel_offset"] = (x - ax, y - ay)
        text = remark["text"]
        if text.crowded != crowded:
            text.crowded = crowded
            text.update()
        with QSignalBlocker(text):
            text.setPos(remark["vb"].mapSceneToView(QPointF(x, y)))
        RemarkArtist.update_leader(remark)

    @staticmethod
    def follow_anchor(remark):
        if remark["heatmap"]:
            return
        offset = remark["pixel_offset"]
        if offset is not None and not remark["manual"]:
            ax, ay = RemarkArtist.anchor(remark)
            with QSignalBlocker(remark["text"]):
                remark["text"].setPos(remark["vb"].mapSceneToView(
                    QPointF(ax + offset[0], ay + offset[1])))
        RemarkArtist.update_leader(remark)

    @staticmethod
    def update_leader(remark):
        if not remark["heatmap"]:
            vb, text, leader = remark["vb"], remark["text"], remark["leader"]
            pos = vb.mapViewToScene(text.pos())
            rect = text.boundingRect().translated(pos)
            segment = leader_segment(
                RemarkArtist.anchor(remark),
                (rect.left(), rect.top(), rect.right(), rect.bottom()),
            )
            if segment is None:
                leader.hide()
                return
            a = vb.mapSceneToView(QPointF(*segment[:2]))
            b = vb.mapSceneToView(QPointF(*segment[2:]))
            leader.setData(x=[a.x(), b.x()], y=[a.y(), b.y()])
            leader.show()
            return
        try:
            text = remark["text"]
            dx, dy = remark["data_x"], remark["data_y"]
            lpos = text.pos()
            lx, ly = float(lpos.x()), float(lpos.y())
            remark["leader"].setData(x=[dx, lx], y=[dy, ly])
        except Exception:
            pass

    @staticmethod
    def remove(remark):
        vb = remark.get("vb")
        if vb is None:
            return
        text = remark.get("text")
        if isinstance(text, RemarkLabel) and remark_qt_alive(text):
            text.unbind()
        for item_key in ("dot", "text", "leader"):
            item = remark.get(item_key)
            if item is not None:
                try:
                    vb.removeItem(item)
                except Exception:
                    pass

    def clear(self, remarks):
        for remark in list(remarks):
            self.remove(remark)
        remarks.clear()


def viewport_pos_to_scene(view, viewport_pos):
    """Map a viewport-space position to scene coordinates, or None."""
    try:
        return view.mapToScene(viewport_pos)
    except Exception:
        return None


def remark_at_viewport_pos(remarks, view, viewport_pos):
    """Return the remark under a viewport click, or None.

    Two stages, in this order:

    1. whatever scene item is actually under the cursor -- walked outermost so
       overlapping remarks resolve by the scene's own stacking order rather
       than by insertion order in ``remarks``;
    2. a ``_LABEL_HIT_RADIUS_PX`` tolerance around each label's anchor, which
       catches a cursor near a label that is not over any of its items.

    Malformed entries (no vb, no text) are skipped rather than raised on --
    the caller is a mouse-event path and must not take the app down.
    """
    if not remarks:
        return None
    scene_pos = viewport_pos_to_scene(view, viewport_pos)
    if scene_pos is None:
        return None
    try:
        scene_items = view.scene().items(scene_pos)
    except Exception:
        scene_items = []
    for item in scene_items:
        for remark in remarks:
            text = remark.get('text')
            candidates = (
                text,
                getattr(text, 'textItem', None),
                remark.get('dot'),
                remark.get('leader'),
            )
            if any(
                item is candidate
                for candidate in candidates
                if candidate is not None
            ):
                return remark
    try:
        sp = scene_pos.toPoint() if hasattr(scene_pos, 'toPoint') else scene_pos
        for remark in remarks:
            vb = remark.get('vb')
            text = remark.get('text')
            if vb is None or text is None:
                continue
            lpos = text.pos()
            label_scene_pos = vb.mapViewToScene(QPointF(lpos.x(), lpos.y()))
            dist_sq = (
                (label_scene_pos.x() - sp.x()) ** 2
                + (label_scene_pos.y() - sp.y()) ** 2
            )
            if dist_sq <= _LABEL_HIT_RADIUS_PX ** 2:
                # A manually positioned anchor can project into a neighbouring
                # row. Never let the tolerance bypass the plot's clip there.
                if (text.isVisible() and vb.sceneBoundingRect().contains(scene_pos)
                        and vb.sceneBoundingRect().intersects(text.sceneBoundingRect())):
                    return remark
    except Exception:
        return None
    return None


def finish_scene_click(view, release):
    """Show pyqtgraph the release of a click that placed a remark.

    The scene has already recorded the press. Without the release, the next
    drag starts from this old press and jumps across the plot. What a release
    would trigger is dropped first: the click, and a rubber band opened by a
    small wiggle that still counts as a click for remarks.
    """
    scene = view.scene()
    if Qt.LeftButton in scene.dragButtons:
        cancel_box_zoom = getattr(scene.dragItem, "cancel_box_zoom", None)
        if cancel_box_zoom is not None and cancel_box_zoom():
            # The scene ends the drag without telling anyone.
            scene.dragItem = None
    else:
        scene.clickEvents = [
            press for press in scene.clickEvents if press.button() != Qt.LeftButton
        ]
    view.mouseReleaseEvent(release)


class RemarkInteraction:
    """Shared annotation-mode mouse routing for pyqtgraph chart viewports."""

    def __init__(
        self,
        *,
        add_at_viewport_pos,
        remove_at_viewport_pos,
        remark_at_viewport_pos=None,
        view,
    ):
        self._view = view
        self.enabled = False
        self.press_pos = None
        self.press_dragged = False
        self._add_at_viewport_pos = add_at_viewport_pos
        self._remove_at_viewport_pos = remove_at_viewport_pos
        self._remark_at_viewport_pos = remark_at_viewport_pos

    def set_enabled(self, enabled, *, viewport=None, menu_viewboxes=()):
        self.enabled = bool(enabled)
        self.clear_press_state()
        if viewport is not None:
            try:
                if self.enabled:
                    viewport.setCursor(_annotation_pen_cursor())
                else:
                    viewport.setCursor(Qt.ArrowCursor)
            except Exception:
                pass
        for vb in menu_viewboxes or ():
            try:
                vb.setMenuEnabled(not self.enabled)
            except Exception:
                pass

    def clear_press_state(self):
        self.press_pos = None
        self.press_dragged = False

    @staticmethod
    def drag_threshold():
        try:
            return max(1, int(QApplication.startDragDistance()))
        except Exception:
            return 10

    def handle_mouse_press(self, event):
        if not self.enabled:
            return None
        if event.button() == Qt.RightButton:
            self._remove_at_viewport_pos(event.pos())
            self.clear_press_state()
            return True
        if event.button() != Qt.LeftButton:
            return None
        if self._remark_at_viewport_pos is not None:
            try:
                if self._remark_at_viewport_pos(event.pos()) is not None:
                    self.clear_press_state()
                    return False
            except Exception:
                pass
        self.press_pos = event.pos()
        self.press_dragged = False
        return False

    def handle_mouse_move(self, event):
        if not self.enabled or self.press_pos is None:
            return None
        try:
            if event.buttons() & Qt.LeftButton:
                delta = event.pos() - self.press_pos
                if delta.manhattanLength() >= self.drag_threshold():
                    self.press_dragged = True
        except Exception:
            pass
        return False

    def handle_mouse_release(self, event):
        if not self.enabled or self.press_pos is None:
            return None
        if event.button() != Qt.LeftButton:
            self.clear_press_state()
            return None
        start_pos = self.press_pos
        try:
            delta = event.pos() - start_pos
            moved = delta.manhattanLength() >= self.drag_threshold()
        except Exception:
            moved = self.press_dragged
        dragged = self.press_dragged or moved
        self.clear_press_state()
        if dragged:
            return False
        self._add_at_viewport_pos(event.pos())
        finish_scene_click(self._view, event)
        return True


__all__ = [
    "finish_scene_click",
    "RemarkArtist",
    "RemarkLabel",
    "RemarkLayout",
    "remark_font",
    "remark_layout",
    "quiet_capture",
    "leader_segment",
    "paint_close",
    "RemarkInteraction",
    "RemarkPoint",
    "_annotation_pen_cursor",
    "format_remark_label",
    "remark_at_viewport_pos",
    "remark_label_offset",
    "remark_qt_alive",
    "resolved_label_offset",
    "viewport_pos_to_scene",
]
