"""Read-only header and visible output key for multi-output FRF images."""
from __future__ import annotations

from PyQt5.QtCore import QRect, Qt
from PyQt5.QtGui import QColor, QPainter, QPixmap

from mf4_analyzer.ui.data_color import display_data_color
from mf4_analyzer.ui_kit.themes.active import PLOT_COLORS
from .frf_legend_labels import input_caption, output_names


_MARGIN = 12
_SWATCH = 18
_GAP = 6
_TEXT = Qt.AlignLeft | Qt.AlignVCenter | Qt.TextSingleLine


def _footer_layout(rows, metrics, width, hidden, focus):
    """Disambiguate over the full set before filtering and wrapping."""
    current = "  当前"
    budget = width - 2 * _MARGIN - _SWATCH - _GAP - metrics.horizontalAdvance(current)
    labels = output_names(rows, metrics, max(1, budget))
    line_height = metrics.height() + 8
    x, y = _MARGIN, 6
    items = []
    for row, label in zip(rows, labels):
        if row.key in hidden or row.failed:
            continue
        if row.key == focus:
            label += current
        item_width = _SWATCH + _GAP + metrics.horizontalAdvance(label) + 2
        if x > _MARGIN and x + item_width > width - _MARGIN:
            x = _MARGIN
            y += line_height
        items.append((QRect(x, y, item_width, line_height), label, row.color))
        x += item_width + 2 * _MARGIN
    return items, y + line_height + 6


def _draw_header(painter, rect, rows, input_text, status):
    """Replace the entire controls strip without changing widget geometry."""
    painter.fillRect(rect, QColor(PLOT_COLORS["PLOT_BG"]))
    metrics = painter.fontMetrics()
    content = rect.adjusted(_MARGIN, 0, -_MARGIN, 0)
    available = max(1, content.width())
    label = input_caption(rows, input_text, metrics, available)
    status_width = metrics.horizontalAdvance(status) + 2
    left, right = QRect(content), QRect(content)
    if status and metrics.horizontalAdvance(label) + _MARGIN + status_width > available:
        # Narrow paired panes often need both lines for input, units and
        # stale/partial status. Do not grow the header over the plot.
        if content.height() >= 2 * metrics.height():
            left.setHeight(content.height() // 2)
            right.setTop(left.bottom() + 1)
        else:
            right.setWidth(min(status_width, available * 2 // 3))
            right.moveRight(content.right())
            left.setWidth(max(1, available - right.width() - _MARGIN))
            label = input_caption(rows, input_text, metrics, left.width())
        status = metrics.elidedText(status, Qt.ElideRight, right.width())
    painter.setPen(QColor(PLOT_COLORS["PLOT_READOUT_TEXT"]))
    painter.drawText(left, _TEXT, label)
    painter.setPen(QColor(PLOT_COLORS["PLOT_READOUT_CAPTION"]))
    painter.drawText(right, Qt.AlignRight | Qt.AlignVCenter | Qt.TextSingleLine, status)
    painter.fillRect(rect.x(), rect.bottom(), rect.width(), 1,
                     QColor(PLOT_COLORS["PLOT_READOUT_SEPARATOR"]))


def capture_overlay(canvas, base: QPixmap, scale: float) -> QPixmap:
    """Preserve the original canvas rectangle, adding the key below it."""
    legend = canvas._legend
    rows = legend.rows()
    width, height = canvas.width(), canvas.height()
    items, extra = _footer_layout(
        rows, legend.fontMetrics(), width, canvas.hidden_outputs(), canvas.focus_output(),
    )
    scale = max(1.0, scale)
    dpr = base.devicePixelRatioF()
    image = QPixmap(round(base.width() * scale),
                    round((base.height() + extra * dpr) * scale))
    image.setDevicePixelRatio(dpr)
    image.fill(QColor(PLOT_COLORS["PLOT_BG"]))
    painter = QPainter(image)
    try:
        painter.scale(scale, scale)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawPixmap(0, 0, base)
        painter.setFont(legend.font())
        _draw_header(painter, legend.geometry(), rows, canvas._overlay_input_text,
                     canvas.overlay_status()[0])
        painter.translate(0, height)
        painter.fillRect(0, 0, width, 1, QColor(PLOT_COLORS["PLOT_READOUT_SEPARATOR"]))
        painter.setPen(QColor(PLOT_COLORS["PLOT_READOUT_TEXT"]))
        for rect, label, color in items:
            painter.fillRect(rect.x(), rect.center().y() - 1, _SWATCH, 3,
                             QColor(display_data_color(color)))
            painter.drawText(rect.adjusted(_SWATCH + _GAP, 0, 0, 0), _TEXT, label)
    finally:
        painter.end()
    return image
