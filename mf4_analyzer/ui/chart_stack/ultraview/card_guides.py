"""Transient card alignment hints, independent of placement and snapping."""
from __future__ import annotations

from collections.abc import Iterable

from mf4_analyzer.ui.ultraview_state import GridRect

from .author_geometry import BoardPoint, pixels_to_board_point
from .free_grid import GridMetrics, rect_to_pixels

GuideLine = tuple[BoardPoint, BoardPoint]


def _anchors(start: int, span: int) -> tuple[int, int, int]:
    # Doubled grid units preserve half-cell centres. Comparing before pixel
    # rounding avoids flickering matches during fractional zoom.
    return 2 * start, 2 * (start + span), 2 * start + span


def card_alignment_guides(
    moving: GridRect,
    others: Iterable[GridRect],
    metrics: GridMetrics,
    *,
    origin_offset: tuple[int, int] = (0, 0),
) -> tuple[GuideLine, ...]:
    """Return at most one vertical and one horizontal line in Board coordinates.

    The caller excludes moving refs from the peer set. Prefer the nearest
    aligned peer along each line, then leading edge, trailing edge and centre.
    Use the actual painted card edges (excluding gutters) for both endpoints.
    """
    x, y, w, h = rect_to_pixels(moving, metrics, origin_offset)
    columns = _anchors(moving.column, moving.column_span)
    rows = _anchors(moving.row, moving.row_span)
    vertical = horizontal = None
    for peer in others:
        if peer == moving:
            continue
        other_columns = _anchors(peer.column, peer.column_span)
        other_rows = _anchors(peer.row, peer.row_span)
        px, py, pw, ph = rect_to_pixels(peer, metrics, origin_offset)
        for index in range(3):
            if columns[index] == other_columns[index]:
                gap = max(0, py - y - h, y - py - ph)
                candidate = (gap, index, min(y, py), max(y + h, py + ph) - 1)
                if vertical is None or candidate < vertical:
                    vertical = candidate
                break
        for index in range(3):
            if rows[index] == other_rows[index]:
                gap = max(0, px - x - w, x - px - pw)
                candidate = (gap, index, min(x, px), max(x + w, px + pw) - 1)
                if horizontal is None or candidate < horizontal:
                    horizontal = candidate
                break

    lines: list[GuideLine] = []

    def append(start: BoardPoint, end: BoardPoint) -> None:
        first = pixels_to_board_point(start, metrics, origin_offset=origin_offset)
        last = pixels_to_board_point(end, metrics, origin_offset=origin_offset)
        if first is not None and last is not None:
            lines.append((first, last))

    if vertical is not None:
        _, index, top, bottom = vertical
        column = (x, x + w - 1, x + w // 2)[index]
        append((column, top), (column, bottom))
    if horizontal is not None:
        _, index, left, right = horizontal
        row = (y, y + h - 1, y + h // 2)[index]
        append((left, row), (right, row))
    return tuple(lines)
