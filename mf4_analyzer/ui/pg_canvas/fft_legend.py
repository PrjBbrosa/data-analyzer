"""FFT legend positioned in ViewBox pixels, independent of axis ranges."""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from html import escape
import re

from PyQt5.QtCore import QEvent, QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import QGraphicsObject

from ...ui_kit.theme_paint import theme_qcolor
from ...ui_kit.themes.active import PLOT_COLORS
from .fonts import _pg_chart_font


# Only shorten the qualified Rte_<component>_m<signal>_<storage> convention.
_RTE = re.compile(r"Rte_(.+?)_m[A-Z0-9]\w*_[a-z]{1,4}\d+(\s*\[\d+\])?")


def _captions(items):
    entries = [getattr(curve, "_spectrum_entry", {}) for curve, _ in items]
    sources = {e.get("fid") for e in entries}
    same_source = len(sources) == 1 and None not in sources
    names, short = [], []
    for (_, full), entry in zip(items, entries):
        channel, base = entry.get("channel"), entry.get("label")
        if (same_source and isinstance(channel, str) and channel and base and full.startswith(base)
                and (base == channel or base.endswith(" · " + channel))):
            # Keep the per-curve dB reference appended to the base label.
            suffix = full[len(base):]
            match = _RTE.fullmatch(channel)
            names.append(channel + suffix)
            short.append((match[1] + (match[2] or "") if match else channel) + suffix)
        else:
            names.append(full)
            short.append(full)
    counts = Counter(short)
    return [s if counts[s] == 1 else name for s, name in zip(short, names)]


class FftLegend(QGraphicsObject):
    """PlotItem legend protocol, with one painted surface and no clickable swatches."""

    _pad = 4
    _label_x = 29
    _pin_size = 22
    _radius = 4

    def __init__(self, plot):
        # Axes paint the grid above ViewBox children. Use their parent so
        # the translucent fill attenuates both the grid and the curves.
        super().__init__(plot)
        self._vb = plot.vb
        self.items = []
        self.labels = []
        self._rows = []
        self._rect = QRectF()
        self._font = QFont(_pg_chart_font())
        self._font.setPixelSize(12)
        self._step = max(18, QFontMetrics(self._font).height() + 1)
        self._hover = False
        self._capture = False
        self.setZValue(100)
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setAcceptHoverEvents(True)
        self.reset()
        self._vb.geometryChanged.connect(self._layout)

    def reset(self):
        self.fixed = True
        self._anchor = QPointF(1, 0)
        self.clear()

    def clear(self):
        self.items.clear()
        self.labels.clear()
        self._rows.clear()
        self._press = None
        self._hover = False
        self.setToolTip("")
        self.unsetCursor()
        self.hide()

    def addItem(self, item, name):
        self.items.append((item, name))
        self.labels = _captions(self.items)
        self._layout()

    def removeItem(self, item):
        for i, (curve, name) in enumerate(self.items):
            if item is curve or (isinstance(item, str) and item == name):
                self.items.pop(i)
                if self.items:
                    self.labels = _captions(self.items)
                    self._layout()
                else:
                    self.clear()
                break

    def boundingRect(self):
        return QRectF(self._rect)

    def shape(self):
        path = QPainterPath()
        path.addRoundedRect(self._rect, self._radius, self._radius)
        return path

    def pin_rect(self):
        size = self._pin_size
        return QRectF(self._rect.width() - size - 2, self._pad + (self._step - size) / 2,
                      size, size)

    def _layout(self):
        if not self.items:
            return
        vb = self._vb
        fm = QFontMetrics(self._font)
        capacity = int((vb.height() - 24 - 2 * self._pad) / self._step)
        if capacity < 1 or vb.width() < 148:
            self._press = None
            self._leave()
            self.hide()
            return
        self._rows = self.labels[:capacity]
        if capacity < len(self.labels):
            self._rows[-1] = f"另有 {len(self.labels) - capacity + 1} 条曲线"
        # Reserve the pin strip even while idle to avoid shifting labels on entry.
        margins = self._label_x + self._pin_size + 6
        # horizontalAdvance rounds to integer pixels, elidedText uses subpixels.
        width = min(int(vb.width()) - 24, margins + 1 + max(map(fm.horizontalAdvance, self._rows)))
        self._rows = [fm.elidedText(row, Qt.ElideMiddle, width - margins) for row in self._rows]
        if len(set(self._rows)) < len(self._rows):
            self._rows = [fm.elidedText(f"{i + 1} · {row}", Qt.ElideMiddle, width - margins)
                          for i, row in enumerate(self._rows)]
        self.prepareGeometryChange()
        self._rect = QRectF(0, 0, width, len(self._rows) * self._step + self._pad * 2)
        self._place()
        self.show()
        self.update()

    def _travel(self):
        vb = self._vb
        return vb.width() - self._rect.width() - 24, vb.height() - self._rect.height() - 24

    def _place(self):
        dx, dy = self._travel()
        offset = QPointF(12 + self._anchor.x() * dx, 12 + self._anchor.y() * dy)
        self.setPos(self._vb.pos() + offset)

    def _move(self, point):
        point -= self._vb.pos()
        dx, dy = self._travel()
        if dx > 0:
            self._anchor.setX(min(1., max(0., (point.x() - 12) / dx)))
        if dy > 0:
            self._anchor.setY(min(1., max(0., (point.y() - 12) / dy)))
        self._place()

    def hoverMoveEvent(self, event):
        if not self._rows:
            return
        if not self._hover:
            self._hover = True
            self.update()
        if self.pin_rect().contains(event.pos()):
            self.setCursor(Qt.PointingHandCursor)
            self.setToolTip("已固定，点击后可拖动图例" if self.fixed else "点击固定图例")
        else:
            if self.fixed:
                self.unsetCursor()
            else:
                self.setCursor(Qt.OpenHandCursor)
            i = int((event.pos().y() - self._pad) // self._step)
            i = min(len(self._rows) - 1, max(0, i))
            end = len(self.items) if i == len(self._rows) - 1 else i + 1
            self.setToolTip("<br>".join(escape(name) for _, name in self.items[i:end]))

    def hoverLeaveEvent(self, event):
        self._leave()

    def _leave(self):
        if self._hover:
            self._hover = False
            self.unsetCursor()
            self.setToolTip("")
            self.update()

    def handle_event(self, view, event):
        """Claim the whole gesture before cursor, remark and pg scene dispatch."""
        kind = event.type()
        if kind in (QEvent.Hide, QEvent.WindowDeactivate, QEvent.FocusOut):
            self._press = None
            self._leave()
        elif kind == QEvent.Leave:
            self._leave()
        elif kind == QEvent.MouseMove and self._hover and self._press is None:
            # pyqtgraph can throttle the final scene hover event on a fast exit.
            if not self._rect.contains(self.mapFromScene(view.mapToScene(event.pos()))):
                self._leave()
        if kind in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick):
            if event.button() != Qt.LeftButton or not self.isVisible():
                return False
            local = self.mapFromScene(view.mapToScene(event.pos()))
            pin = self._hover and self.pin_rect().contains(local)
            if not pin and (self.fixed or not self._rect.contains(local)):
                return False
            self._press = (pin, event.pos(), self.pos())
            return True
        if self._press is None:
            return False
        release = kind == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton
        if not release and kind != QEvent.MouseMove:
            return False
        pin, start, origin = self._press
        delta = event.pos() - start
        if not pin and delta.manhattanLength() >= 4:
            self._move(origin + QPointF(delta))
        # Captured events bypass scene hover dispatch. Re-check after moving,
        # especially when clamped at the plot edge or released outside.
        local = self.mapFromScene(view.mapToScene(event.pos()))
        if not self._rect.contains(local):
            self._leave()
        else:
            self._hover = True
        if pin:
            if release and self._hover and self.pin_rect().contains(local):
                self.fixed = not self.fixed
                self.setToolTip("已固定，点击后可拖动图例" if self.fixed else "点击固定图例")
        elif self._hover:
            self.setCursor(Qt.OpenHandCursor if release else Qt.ClosedHandCursor)
        if release:
            self._press = None
        self.update()
        return True

    @contextmanager
    def capture(self):
        self._capture = True
        try:
            yield
        finally:
            self._capture = False

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self._rect.adjusted(.5, .5, -.5, -.5)
        hovered = self._hover and not self._capture
        free = hovered and not self.fixed
        painter.setPen(QPen(QColor(PLOT_COLORS["PLOT_PIN_LABEL_OPEN_EDGE"]), 1, Qt.DashLine)
                       if free else Qt.NoPen)
        painter.setBrush(theme_qcolor(PLOT_COLORS["PLOT_LABEL_FILL"], 240 if hovered else 138))
        painter.drawRoundedRect(rect, self._radius, self._radius)
        painter.setFont(self._font)
        for i, label in enumerate(self._rows):
            top = self._pad + i * self._step
            if i < len(self._rows) - 1 or len(self.items) == len(self._rows):
                curve = self.items[i][0]
                painter.setPen(QPen(curve.opts["pen"].color(), 2, Qt.SolidLine, Qt.RoundCap))
                painter.drawLine(QPointF(8, top + self._step / 2), QPointF(22, top + self._step / 2))
            painter.setPen(QColor(PLOT_COLORS["PLOT_READOUT_TEXT"]))
            painter.drawText(QRectF(self._label_x, top, self.pin_rect().left() - self._label_x, self._step),
                             Qt.AlignVCenter | Qt.AlignLeft, label)
        if not hovered:
            return
        pin = self.pin_rect()
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(PLOT_COLORS["PLOT_PIN_LABEL_OPEN_FILL"]))
        painter.drawRoundedRect(pin, self._radius, self._radius)
        ink = QColor(PLOT_COLORS["PLOT_PIN_LABEL_OPEN_INK"])
        painter.translate(pin.center())
        if free:
            painter.rotate(38)
        painter.setPen(QPen(ink, 1.3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush if free else ink)
        path = QPainterPath(QPointF(-3.4, -6))
        for x, y in ((3.4, -6), (2.3, -4.3), (2.3, -1), (4.7, 1.8),
                     (-4.7, 1.8), (-2.3, -1), (-2.3, -4.3)):
            path.lineTo(x, y)
        path.closeSubpath()
        painter.drawPath(path)
        painter.drawLine(QPointF(0, 2), QPointF(0, 6))
