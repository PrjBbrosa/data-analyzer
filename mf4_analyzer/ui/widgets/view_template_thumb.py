"""Time View template thumbnails. Both delegates and widgets use the same painter."""
from functools import lru_cache
from itertools import cycle
from struct import iter_unpack

from PyQt5.QtCore import QPointF, QRect, QRectF, QSize, Qt
from PyQt5.QtGui import QColor, QPainter, QPen, QPixmap, QPolygonF
from PyQt5.QtWidgets import QSizePolicy, QWidget

from ..._palette import FILE_PALETTES
from ...ui_kit.themes.active import PLOT_COLORS, SURFACE_COLORS, theme_epoch
from ..data_color import FilePaletteColor, display_data_color, file_palette_colors
from ..view_template_preview import usable_curves


def preview_colors(names, colors=None, preview=None):
    """Reserve live colors, then stored ones, before filling from the palette."""
    colors = colors or {}
    result = {name: colors.get(name) for name in names}
    used = [QColor(display_data_color(c)).getRgb() for c in result.values() if c]

    def reserve(color):
        # Different file palettes can have visually indistinguishable blues.
        ink = QColor(display_data_color(color)).getRgb()
        if any(max(abs(a - b) for a, b in zip(ink, other)) <= 28 for other in used):
            return False
        used.append(ink)
        return True

    if preview:
        for curve in preview.curves:
            stored, dark, light = curve.color
            if not stored or curve.name not in result or result[curve.name]:
                continue
            color = FilePaletteColor(stored, dark or None, light_color=light or None) if dark or light else stored
            if reserve(color):
                result[curve.name] = color
    needed = sum(not color for color in result.values())
    if needed:
        palette = file_palette_colors(FILE_PALETTES[0])
        available = []
        for color in palette:
            if reserve(color):
                available.append(color)
                if len(available) == needed:
                    break
        slots = cycle(available or palette)
        for name, color in result.items():
            if not color:
                result[name] = next(slots)
    return result


def comparison_colors(template, current, colors, preview):
    """Use canonical names in the legend and both spellings in the plots."""
    colors = colors or {}
    primary = {alias: row.name for row in template.channels for alias in row.also}
    names = dict.fromkeys(row.name for row in template.channels)
    actual = {}
    current_names = (row.name for row in current.channels) if current else colors
    live = dict(colors)
    for name in current_names:
        key = primary.get(name, name)
        if current:
            names.setdefault(key)
        if key != name:
            actual.setdefault(key, name)
            if name in colors:
                live.setdefault(key, colors[name])
    shared = preview_colors(names, live, preview)
    for alias, key in primary.items():
        shared[alias] = shared[key]
    return tuple(names), shared, actual


def _rows(template, compact):
    layout = template.layout if template.keep.layout else None
    if layout and layout.plot_mode == "overlay":
        return [tuple(c.name for c in template.channels)]
    # A shared subplot axis occupies the row of its first channel.
    groups = {name: i for i, group in enumerate(layout.axis_groups) for name in group} if layout else {}
    rows = {}
    for channel in template.channels:
        rows.setdefault(groups.get(channel.name, channel.name), []).append(channel.name)
    return list(rows.values())[:4] if compact else list(rows.values())


def _caption(template, preview, usable, current):
    if not template.keep.x:
        return "横坐标随当前 View"
    if not usable:
        return "当前图还没画完" if current else "套用一次后显示真实曲线"
    if preview.stale:
        return "曲线在下次套用后更新"
    name = template.x.name or "时间"
    count = len(template.channels) - len(usable)
    return f"{name} · 另有 {count} 个通道没有曲线" if count else name


def paint_preview(painter, rect, template, preview=None, colors=None, *, missing=(), current=False):
    """Paint a thumbnail from a template and persisted, normalized point bytes."""
    if rect.isEmpty() or not template or not template.channels:
        return
    usable = usable_curves(template, preview)
    data = {c.name: c.points for c in preview.curves if c.name in usable} if usable else {}
    colors = preview_colors((c.name for c in template.channels), colors, preview)
    missing = frozenset(missing)
    large = rect.width() >= 190
    if usable:
        rows = tuple(
            tuple((data[name], display_data_color(colors[name]), name in missing)
                  for name in row if name in data)
            for row in _rows(template, rect.width() <= 100)
        )
    else:
        rows = tuple(((None, display_data_color(colors[c.name]), False),)
                     for c in template.channels[:12 if large else 6])
    caption = _caption(template, preview, usable, current) if large else ""
    pixmap = _bitmap(template.id, int(rect.width()), int(rect.height()),
                     painter.device().devicePixelRatioF(), theme_epoch(), rows, caption)
    painter.drawPixmap(QPointF(rect.topLeft()), pixmap)


def _pen(color, width, dashed):
    ink = QColor(color)
    if dashed:
        ink.setAlphaF(0.6)
        pen = QPen(ink, width, Qt.DashLine, Qt.FlatCap)
        pen.setDashPattern([2.5, 2])
        return pen
    return QPen(ink, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)


def _curve(painter, points, area, dashed):
    def stroke(segment):
        if len(segment) == 1:
            painter.drawPoint(segment[0])
        elif segment:
            painter.drawPolyline(QPolygonF(segment))

    x0, y0 = area.left(), area.bottom()
    dx, dy = area.width() / 254, area.height() / 254
    segment = []
    for x, y in iter_unpack("BB", points):
        if x == 255:
            stroke(segment)
            segment.clear()
            continue
        segment.append(QPointF(x0 + x * dx, y0 - y * dy))
        # Keep long antialiased paths cheap without resetting the dash phase.
        if not dashed and len(segment) == 65:
            stroke(segment)
            segment = segment[-1:]
    stroke(segment)


@lru_cache(maxsize=256)
def _bitmap(template_id, width, height, dpr, epoch, rows, caption):
    """Only immutable plotted bytes and current display colors enter this cache."""
    pixmap = QPixmap(round(width * dpr), round(height * dpr))
    pixmap.setDevicePixelRatio(dpr)
    pixmap.fill(Qt.transparent)
    with QPainter(pixmap) as painter:
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor(PLOT_COLORS["PLOT_BG"]))
        painter.setPen(QPen(QColor(SURFACE_COLORS["SURFACE_MUTED_BORDER"]), 1))
        painter.drawRoundedRect(QRectF(.5, .5, width - 1, height - 1), 6, 6)
        margin, bottom = 4, 4
        if caption:
            margin = 9
            font = painter.font()
            font.setPixelSize(11)
            painter.setFont(font)
            fm = painter.fontMetrics()
            bottom = max(20, fm.height() + 4)
            text = fm.elidedText(caption, Qt.ElideMiddle, width - margin * 2)
            painter.setPen(QColor(PLOT_COLORS["PLOT_READOUT_CAPTION"]))
            painter.drawText(QRect(0, height - bottom, width, bottom), Qt.AlignCenter, text)

        step = (height - bottom - 4) / len(rows)
        for i, row in enumerate(rows):
            area = QRectF(margin, 4 + i * step, width - 2 * margin, max(0, step - 2))
            if any(points for points, _, _ in row) and step >= 10:
                grid = QColor(PLOT_COLORS["PLOT_SHARED_GRID_PEN"])
                grid.setAlphaF(.26)
                painter.setPen(QPen(grid, 1))
                for j in range(3):
                    y = area.top() + j * area.height() / 2
                    painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
                    x = area.left() + (j + 1) * area.width() / 4
                    painter.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
            for points, color, dashed in row:
                if points:
                    painter.setPen(_pen(color, 1.7 if caption else 1.35, dashed))
                    _curve(painter, points, area, dashed)
                else:
                    y = area.center().y()
                    painter.setPen(_pen(color, min(2.5, step * .5), False))
                    painter.drawLine(QPointF(width * .2, y), QPointF(width * .8, y))
    return pixmap


class TemplateThumb(QWidget):
    def __init__(self, parent=None, *, current=False):
        super().__init__(parent)
        self._current = current
        self._template = self._preview = self._colors = None
        self._missing = ()

    def set_preview(self, template, preview=None, colors=None, *, missing=()):
        self._template, self._preview = template, preview
        self._colors, self._missing = colors, tuple(missing)
        caption = _caption(template, preview, usable_curves(template, preview), self._current) if template else ""
        self.setToolTip(caption)
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            paint_preview(painter, self.rect(), self._template, self._preview,
                          self._colors, missing=self._missing, current=self._current)


class TemplateLegend(QWidget):
    """Flow labels onto the next line before eliding a single long name."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._colors = {}
        self._missing = frozenset()
        policy = QSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def set_channels(self, names, colors=None, *, missing=(), actual_names=None):
        self._colors = preview_colors(names, colors)
        self._missing = frozenset(missing)
        actual_names = actual_names or {}
        self.setToolTip("、".join(
            f"{name}（图上是 {actual_names[name]}）" if name in actual_names else name
            for name in self._colors
        ))
        self.setAccessibleName(self.toolTip())
        self.updateGeometry()
        self.update()

    def sizeHint(self):
        return QSize(0, self.heightForWidth(self.width()))

    def heightForWidth(self, width):
        return self._layout(width)

    def paintEvent(self, event):
        with QPainter(self) as painter:
            self._layout(self.width(), painter)

    def _layout(self, width, painter=None):
        fm = self.fontMetrics()
        h = max(18, fm.height() + 3)
        x = y = 0
        cells = []
        suffix = ""
        for name, color in self._colors.items():
            # Cocoa's fractional glyph advances can exceed the rounded width.
            required = 20 + fm.horizontalAdvance(name) + 2
            span = min(width, required)
            if x and x + span > width:
                if y == 2 * h:
                    suffix = f"等 {len(self._colors)} 个"
                    space = width - fm.horizontalAdvance(suffix) - 2
                    while cells and cells[-1][1] == y and x > space:
                        x = cells.pop()[0]
                    break
                x, y = 0, y + h
            cells.append((x, y, span, name, color))
            x += span + 12
        if painter:
            for left, top, span, name, color in cells:
                painter.setPen(_pen(display_data_color(color), 2, name in self._missing))
                painter.drawLine(left, top + h // 2, left + 14, top + h // 2)
                painter.setPen(QColor(SURFACE_COLORS["SURFACE_SECONDARY_TEXT"]))
                label = fm.elidedText(name, Qt.ElideMiddle, max(0, span - 20))
                painter.drawText(QRect(left + 20, top, span - 20, h), Qt.AlignVCenter, label)
            if suffix:
                painter.drawText(QRect(x, y, width - x, h), Qt.AlignVCenter, suffix)
        return y + h if self._colors else 0
