"""Off-screen UltraView board compositor.

Template boards use a 1600×900 baseline at 1×.
Free-grid export uses the placed-content bounding box at the canonical
1600-wide cell pitch — the same crop on-screen fit-to-content uses — never
the empty 12-column floor, screen halo, or the live viewport zoom. Does not
import MainWindow, grab widgets, or call analysis compute.
"""
from __future__ import annotations

import hashlib
import math
import os
from pathlib import Path
from typing import Mapping

from PyQt5.QtCore import QRect, QRectF, Qt
from PyQt5.QtGui import (
    QColor,
    QFont,
    QImage,
    QBrush,
    QPainter,
    QPen,
)

from mf4_analyzer.ui_kit.icons import Icons
from mf4_analyzer.ui_kit.ultraview_style import titanium_color
from mf4_analyzer.ui.ultraview_state import (
    GRID_COLUMNS,
    LAYOUT_MODE_FREE_GRID,
    STATUS_MISSING,
    STATUS_ORPHANED,
    STATUS_STALE,
    UltraViewBoardState,
    UltraViewRef,
    GridRect,
    layout_slots,
    slot_occupant,
)

from ...export_render import MAX_EXPORT_EDGE, MAX_EXPORT_PIXELS
from .author_render import draw_author_objects
from .author_style import active_author_theme
from .canvas_dots import board_bg, build_dot_tile, dot_tile_key
from .elastic_workspace import author_content_bounds, content_bounds
from .feedback import format_export_too_large
from .floating_layout import (
    CARD_HEADER_INSETS,
    CARD_HEADER_INSETS_NARROW,
    CARD_NARROW_WIDTH,
    CARD_RADIUS,
)
from .free_grid import GridMetrics, export_grid_metrics, rect_to_pixels
from .layouts import (
    BASE_BOARD_SIZE,
    BOARD_PADDING,
    CARD_HEADER_HEIGHT,
    CARD_IMAGE_PADDING,
    card_summary,
    content_rect,
    logical_board_size,
    slot_rects,
)
from .preview_store import PreviewStore
from .widgets_common import MARKED_STATUSES, SYNC_FAILURES

TITLE_BAND = 36
ORIGINAL_SCALE = 0
EXPORT_SCALES = (ORIGINAL_SCALE, 1, 2, 4)


def export_label(scale: int) -> str:
    return "原始清晰度" if scale == ORIGINAL_SCALE else f"{scale}×"


def card_bg():
    return QColor(titanium_color("surface_solid"))


def card_border():
    return QColor(titanium_color("line"))


def title_color():
    return QColor(titanium_color("ink"))


def muted_color():
    return QColor(titanium_color("muted"))


STATUS_TEXT = {
    **SYNC_FAILURES,
    STATUS_STALE: "源已变化",
    STATUS_MISSING: "暂无结果",
    STATUS_ORPHANED: "源 View 已删除",
    "updating": "正在更新",
}


class ComposeError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)


def output_size(scale: int, layout_id: str | None = None) -> tuple[int, int]:
    """Return the canonical template export size.

    2/4/6 and hero templates keep the P0 1600×900 baseline.  9/12 templates
    use the same logical-board floor as the on-screen reading canvas so cards
    are not crushed below the readable content target.
    """
    factor = max(1, int(scale))
    width, height = BASE_BOARD_SIZE
    if layout_id:
        width, height = logical_board_size(layout_id, BASE_BOARD_SIZE)
    return width * factor, height * factor


def _extent_pixels(metrics: GridMetrics, n_cols: int, n_rows: int) -> tuple[int, int]:
    """Return 1× pixel size for a micro-grid extent at the export pitch."""
    columns = max(1, int(n_cols))
    rows = max(1, int(n_rows))
    _x, _y, width, height = rect_to_pixels(
        GridRect(0, 0, columns, rows), metrics
    )
    padding = metrics.exact_padding()
    return int(round(width + 2 * padding)), int(round(height + 2 * padding))


def _free_grid_export_layout(
    board: UltraViewBoardState,
) -> tuple[GridMetrics, tuple[int, int], int, int]:
    """Return 1× ``(metrics, origin_offset, width, height)`` without the title band.

    The canvas is the axis-aligned union of placed cards plus canonical
    padding, at the 1600-wide 12-column pitch. Empty columns/rows outside
    that union are not exported — matching on-screen fit-to-content. Gaps
    *between* cards stay. GridRect values are not rewritten; ``origin_offset``
    maps the leftmost/topmost occupied cell to padding. An empty board keeps
    a one-row 12-column placeholder.
    """
    placements = tuple(board.free_grid)
    metrics = export_grid_metrics(placements)
    author = author_content_bounds(board.author_objects)
    content = content_bounds(placements, author_objects=board.author_objects)
    if content.empty():
        col0, row0 = 0, 0
        column_end = GRID_COLUMNS
        row_end = 1
    else:
        col0 = content.column
        row0 = content.row
        column_end = max(content.column + 1, content.column_end)
        row_end = max(content.row + 1, content.row_end)
    width, height = _extent_pixels(
        metrics, column_end - col0, row_end - row0
    )
    if not author.empty():
        # Card rectangles intentionally omit their terminal inter-card gutter;
        # author geometry is continuous and may legitimately reach a cell edge.
        # Grow only when the author union needs that terminal pitch, preserving
        # the byte-for-byte card-only crop contract.
        padding = metrics.exact_padding()
        pitch_x, pitch_y = metrics.exact_pitch()
        author_right = padding + (author.column_end - col0) * pitch_x + padding
        author_bottom = padding + (author.row_end - row0) * pitch_y + padding
        width = max(width, int(math.ceil(author_right)))
        height = max(height, int(math.ceil(author_bottom)))
    return metrics, (col0, row0), width, height


def free_grid_output_size(
    board: UltraViewBoardState, scale: int, *, title: bool = True
) -> tuple[int, int]:
    """Return the free-grid export canvas: content bounding box, no halo."""
    _metrics, _origin, width, height = _free_grid_export_layout(board)
    factor = max(1, int(scale))
    extra = TITLE_BAND if title else 0
    return width * factor, (height + extra) * factor


def composed_slot_rects(
    board: UltraViewBoardState, *, scale: float = 1, title: bool = True
) -> dict[str, tuple[int, int, int, int]]:
    """Pixel rectangles in the composed image, including the optional title band."""
    factor = float(scale)
    title_h = TITLE_BAND if title else 0
    if board.layout_mode == LAYOUT_MODE_FREE_GRID:
        metrics, origin, _width, _height = _free_grid_export_layout(board)
        return {
            f"grid:{item.ref.section}:{item.ref.view_id}": (
                round(x * factor),
                round((y + title_h) * factor),
                round(width * factor),
                round(height * factor),
            )
            for item in board.free_grid
            for x, y, width, height in (
                rect_to_pixels(item.rect, metrics, origin_offset=origin),
            )
        }
    width, height = output_size(1, board.layout_id)
    inner_h = height - title_h if title else height
    content = content_rect((width, inner_h), padding=BOARD_PADDING)
    rects = slot_rects(board.layout_id, content, board.primary_ratio)
    return {
        slot_id: (
            round(x * factor),
            round((y + title_h) * factor),
            round(w * factor),
            round(h * factor),
        )
        for slot_id, (x, y, w, h) in rects.items()
    }


def _slots(board):
    if board.layout_mode == LAYOUT_MODE_FREE_GRID:
        for item in board.free_grid:
            yield f"grid:{item.ref.section}:{item.ref.view_id}", item.ref
    else:
        for key in layout_slots(board.layout_id):
            yield key, slot_occupant(board, key)


def _original_factor(board, records, statuses, width, height, title):
    """Fit every available source pixel, preserving one scale across the board."""
    rects = composed_slot_rects(board, title=title)
    wanted = 1.0
    for key, ref in _slots(board):
        image = getattr(records.get(ref), "image", None)
        if not PreviewStore.image_valid(image) or statuses.get(ref) == STATUS_MISSING:
            continue
        _, _, w, h = rects[key]
        w -= 2 * CARD_IMAGE_PADDING
        h -= CARD_HEADER_HEIGHT + 2 * CARD_IMAGE_PADDING
        if w > 0 and h > 0:
            wanted = max(wanted, image.width() / w, image.height() / h)
    limit = min(MAX_EXPORT_EDGE / max(width, height),
                math.sqrt(MAX_EXPORT_PIXELS / (width * height)))
    # A nearly exact fit can still exceed the pixel budget after rounding.
    limited = (wanted > limit or
               math.ceil(width * wanted) * math.ceil(height * wanted) > MAX_EXPORT_PIXELS)
    return min(wanted, limit), limited


def _guard_export_size(width: int, height: int) -> None:
    if width <= 0 or height <= 0:
        raise ComposeError("allocation_failed", f"无法分配 {width}×{height} 合成图")
    if (
        width > MAX_EXPORT_EDGE
        or height > MAX_EXPORT_EDGE
        or width * height > MAX_EXPORT_PIXELS
    ):
        raise ComposeError(
            "export_too_large",
            format_export_too_large(width, height),
        )


def image_sha256(image: QImage) -> str:
    if image is None or image.isNull():
        raise ComposeError("empty_image", "image is null")
    converted = image.convertToFormat(QImage.Format_ARGB32)
    bits = converted.bits()
    try:
        bits.setsize(converted.byteCount())
        payload = bytes(bits)
    except (TypeError, ValueError, AttributeError):
        from PyQt5.QtCore import QBuffer, QByteArray, QIODevice
        blob = QByteArray()
        buffer = QBuffer(blob)
        buffer.open(QIODevice.WriteOnly)
        converted.save(buffer, "PNG")
        payload = bytes(blob)
    return hashlib.sha256(payload).hexdigest()


def compose_board(
    board: UltraViewBoardState,
    records: Mapping[UltraViewRef, object],
    statuses: Mapping[UltraViewRef, str],
    *,
    scale: int = 1,
    title: bool = True,
) -> QImage:
    width, height = (
        free_grid_output_size(board, 1, title=title)
        if board.layout_mode == LAYOUT_MODE_FREE_GRID
        else output_size(1, board.layout_id)
    )
    limited = False
    if scale == ORIGINAL_SCALE:
        factor, limited = _original_factor(board, records, statuses, width, height, title)
    else:
        factor = max(1, int(scale))
    dimension = math.floor if limited else math.ceil
    width, height = dimension(width * factor), dimension(height * factor)
    _guard_export_size(width, height)
    image = QImage(width, height, QImage.Format_ARGB32)
    if image.isNull():
        raise ComposeError("allocation_failed", f"无法分配 {width}×{height} 合成图")
    image.setDevicePixelRatio(1.0)
    if limited:
        image.setText("UltraViewLimited", "1")
    painter = QPainter(image)
    try:
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        draw_export_canvas(painter, width, height)
        _draw_board(
            painter, board, records, statuses, factor, title=title,
        )
    finally:
        painter.end()
    return image


def save_composed_png(image: QImage, path) -> None:
    target = Path(path)
    if image is None or image.isNull():
        raise ComposeError("empty_image", "合成图为空，未写入文件")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        if not image.save(str(tmp), "PNG"):
            raise ComposeError("save_failed", f"无法保存 PNG：{target}")
        if not tmp.exists() or tmp.stat().st_size <= 0:
            raise ComposeError("save_failed", f"PNG 写入为空：{target}")
        os.replace(tmp, target)
    except ComposeError:
        if tmp.exists():
            tmp.unlink()
        raise
    except OSError as exc:
        if tmp.exists():
            tmp.unlink()
        raise ComposeError("save_failed", str(exc)) from exc


def _draw_board(painter, board, records, statuses, factor: float, *, title: bool) -> None:
    if title:
        title_h = round(TITLE_BAND * factor)
        font = QFont()
        font.setPixelSize(max(1, round(16 * factor)))
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(title_color())
        painter.drawText(
            QRect(
                round(BOARD_PADDING * factor),
                0,
                painter.device().width() - 2 * round(BOARD_PADDING * factor),
                title_h,
            ),
            Qt.AlignVCenter | Qt.AlignLeft,
            str(board.name or ""),
        )
    rects = composed_slot_rects(board, scale=factor, title=title)
    free = board.layout_mode == LAYOUT_MODE_FREE_GRID
    for key, ref in _slots(board):
        draw_card(
            painter, rects[key], ref, records.get(ref), statuses.get(ref) or STATUS_MISSING,
            factor=factor, show_title=board.show_titles, show_source=board.show_sources,
            locked=free and ref in board.locked_refs,
        )
    if free:
        _draw_free_grid_author_objects(painter, board, factor, title=title)


def _draw_free_grid_author_objects(
    painter: QPainter,
    board: UltraViewBoardState,
    factor: float,
    *,
    title: bool,
) -> None:
    """Paint persisted author ink above cards in the shared export path.

    Template mode intentionally has no call site: authoring is a Free Grid
    capability and template boards retain their saved author payload without
    showing it.  The title band is a compositor-only offset, never part of a
    persisted Board coordinate.
    """
    if not board.author_objects:
        return
    metrics, origin, _width, _height = _free_grid_export_layout(board)
    painter.save()
    try:
        if title:
            painter.translate(0.0, float(TITLE_BAND * factor))
        draw_author_objects(
            painter,
            board.author_objects,
            metrics,
            origin_offset=origin,
            theme=active_author_theme(),
            scale=float(factor),
        )
    finally:
        painter.restore()


def draw_export_canvas(painter: QPainter, width: int, height: int) -> None:
    """PNG scale changes the export extent but leaves the pixel lattice fixed."""
    painter.fillRect(0, 0, width, height, QBrush(build_dot_tile(dot_tile_key())))


def draw_card(
    painter: QPainter,
    slot: tuple[int, int, int, int],
    ref: UltraViewRef | None,
    record: object | None,
    status: str,
    *,
    factor: float = 1,
    show_title: bool = True,
    show_source: bool = True,
    locked: bool = False,
) -> None:
    """Paint one static card for both PNG and overview, without interactive controls."""
    x, y, w, h = slot
    painter.save()
    try:
        painter.translate(x, y)
        painter.setClipRect(0, 0, w, h)
        painter.scale(factor, factor)
        width, height = round(w / factor), round(h / factor)
        edge = QColor(titanium_color("warning")) if status == STATUS_ORPHANED else card_border()
        painter.setPen(QPen(edge, 1.0))
        painter.setBrush(card_bg())
        painter.drawRoundedRect(
            QRectF(0.5, 0.5, width - 1, height - 1), CARD_RADIUS - 0.5, CARD_RADIUS - 0.5
        )
        if ref is None:
            painter.setPen(muted_color())
            painter.setFont(_card_font(12))
            painter.drawText(QRect(0, 0, width, height), Qt.AlignCenter, "空槽")
            return
        title = str(getattr(record, "title", "") or ref.view_id) if show_title else ""
        summary = card_summary(
            getattr(record, "signal_summary", ""),
            getattr(record, "source_summary", ""),
            show_source=show_source,
        )
        _draw_header(painter, ref.section, width, title, summary, status, locked)
    finally:
        painter.restore()

    # Map the inner reading box directly so fractional scales keep every pixel.
    pad = round(CARD_IMAGE_PADDING * factor)
    header = round(CARD_HEADER_HEIGHT * factor)
    _draw_preview(
        painter, record, status, x + pad, y + header + pad,
        round((width - 2 * CARD_IMAGE_PADDING) * factor),
        round((height - CARD_HEADER_HEIGHT - 2 * CARD_IMAGE_PADDING) * factor),
        factor,
    )


def _card_font(size: int, weight: int = QFont.Normal) -> QFont:
    font = QFont()
    font.setPixelSize(size)
    font.setWeight(weight)
    return font


def _draw_header(painter, section, width, title, summary, status, locked) -> None:
    h = CARD_HEADER_HEIGHT
    left, inset, gap = CARD_HEADER_INSETS_NARROW if width < CARD_NARROW_WIDTH else CARD_HEADER_INSETS
    right = width - inset
    icon = 16
    icon_y = (h - icon) // 2
    factory = getattr(Icons, f"ultraview_{section}")
    factory().paint(painter, QRect(left, icon_y, icon, icon))
    left += icon + gap
    if status == "updating":
        pad = CARD_IMAGE_PADDING
        painter.fillRect(pad, h - 2, width - 2 * pad, 2, QColor(titanium_color("selected")))

    label = STATUS_TEXT.get(status, "")
    available = right - left - (icon + gap if locked else 0)
    title_font = _card_font(13, QFont.DemiBold)
    if label and available > 0:
        painter.setFont(title_font)
        title_width = painter.fontMetrics().horizontalAdvance(title) + 1 if title else 0
        painter.setFont(_card_font(12))
        painter.setPen(QColor(titanium_color("warning")) if status == STATUS_STALE else muted_color())
        metrics = painter.fontMetrics()
        status_width = metrics.horizontalAdvance(label) + gap
        if available >= title_width + status_width:
            painter.drawText(QRect(right - available, 0, available, h), Qt.AlignRight | Qt.AlignVCenter, label)
            right -= status_width
        elif status in MARKED_STATUSES and available >= icon + gap:
            # The image has no tooltip or Update button to fall back on.
            right -= icon
            mark = Icons.ultraview_alert()
            mark.paint(painter, QRect(right, icon_y, icon, icon))
            right -= gap
    if locked:
        right -= icon
        lock_icon = Icons.ultraview_lock()
        lock_icon.paint(painter, QRect(right, icon_y, icon, icon))
        right -= gap
    for text, font, color in (
        (title, title_font, title_color()),
        (summary, _card_font(12), muted_color()),
    ):
        if not text or right <= left:
            continue
        painter.setFont(font)
        painter.setPen(color)
        metrics = painter.fontMetrics()
        painter.drawText(
            QRect(left, 0, right - left, h), Qt.AlignLeft | Qt.AlignVCenter,
            metrics.elidedText(text, Qt.ElideRight, right - left),
        )
        left += metrics.horizontalAdvance(text) + gap


def _draw_preview(painter, record, status, x, y, w, h, factor) -> None:
    if w <= 0 or h <= 0:
        return
    image = getattr(record, "image", None) if record is not None else None
    usable = PreviewStore.image_valid(image) and status != STATUS_MISSING
    if not usable:
        painter.setFont(_card_font(max(1, round(12 * factor))))
        painter.setPen(muted_color())
        message = STATUS_TEXT.get(status, "暂无结果")
        if status in (STATUS_MISSING, "no_result"):
            message += "\nUltraView 不会自动计算"
        painter.drawText(QRect(x, y, w, h), Qt.AlignCenter | Qt.TextWordWrap, message)
        return
    # Every card keeps its 1× proportions. A cached image beside a live redraw
    # is enlarged with the board instead of shrinking inside its frame.
    dw, dh = _contain_size(image.width(), image.height(), w, h, factor)
    scaled = image.scaled(dw, dh, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    ox = x + max(0, (w - scaled.width()) // 2)
    oy = y + max(0, (h - scaled.height()) // 2)
    painter.drawImage(ox, oy, scaled)


def _contain_size(
    raw_w: int, raw_h: int, box_w: int, box_h: int, factor: float = 1.0,
) -> tuple[int, int]:
    if raw_w <= 0 or raw_h <= 0 or box_w <= 0 or box_h <= 0:
        return 0, 0
    scale = min(box_w / raw_w, box_h / raw_h, factor)
    return max(1, round(raw_w * scale)), max(1, round(raw_h * scale))
