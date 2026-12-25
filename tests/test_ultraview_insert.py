"""Parity with the original exhaustive nearest-position search."""
import random
from time import perf_counter

from mf4_analyzer.ultraview_core import board_ops as ops
from mf4_analyzer.ultraview_core.model import FreeGridPlacement, GridAnchor, GridRect, UltraViewRef


def _placement(i, rect):
    return FreeGridPlacement(UltraViewRef("time", str(i)), rect)


def _reference(placements, span, anchor):
    prototype = ops._legal_grid_rect(
        {
            "column": 0,
            "row": 0,
            "column_span": span[0],
            "row_span": span[1],
        }
    )
    if prototype is None:
        return None
    requested = ops._legal_grid_rect(
        {
            "column": ops._nearest_grid_index(anchor.column - prototype.column_span / 2.0),
            "row": ops._nearest_grid_index(anchor.row - prototype.row_span / 2.0),
            "column_span": prototype.column_span,
            "row_span": prototype.row_span,
        }
    )
    if requested is not None and not any(
        ops._grid_overlaps(requested, item.rect) for item in placements
    ):
        return requested

    candidates: list[tuple[float, int, int, GridRect]] = []
    for column, row in ops._iter_safety_origins(prototype.column_span, prototype.row_span):
        candidate = GridRect(
            column, row, prototype.column_span, prototype.row_span
        )
        if any(ops._grid_overlaps(candidate, item.rect) for item in placements):
            continue
        centre_column = candidate.column + candidate.column_span / 2.0
        centre_row = candidate.row + candidate.row_span / 2.0
        distance_sq = (
            (centre_column - anchor.column) ** 2
            + (centre_row - anchor.row) ** 2
        )
        candidates.append((distance_sq, row, column, candidate))
    if not candidates:
        return None
    return min(candidates)[3]


def test_insert_parity():
    rng = random.Random(9183)
    for i in range(200):
        placements = [
            _placement(j, GridRect(rng.randint(-90, 96), rng.randint(-92, 170),
                                   rng.randint(4, 24), rng.randint(4, 16)))
            for j in range(i % 13)
        ]
        span = (rng.randint(4, 24), rng.randint(4, 16))
        anchor = GridAnchor(rng.uniform(-120, 150), rng.uniform(-120, 200))
        if placements and i % 5 == 0:
            rect = placements[0].rect
            anchor = GridAnchor(rect.column + 0.5, rect.row + (i % 3) * 0.25)
        if i == 199:
            placements = [_placement(0, GridRect(-96, -96, 216, 288))]
        assert ops.resolve_free_grid_insert_rect(
            placements, span=span, anchor=anchor,
        ) == _reference(placements, span, anchor), i


def test_insert_overlapping_anchor_on_forty_card_board():
    placed = [_placement(i, GridRect(i % 8 * 8, i // 8 * 6, 8, 6)) for i in range(40)]
    anchor = GridAnchor(9.1, 7.7)
    start = perf_counter()
    result = ops.resolve_free_grid_insert_rect(placed, span=(8, 6), anchor=anchor)
    elapsed = perf_counter() - start
    assert result == GridRect(5, -6, 8, 6)
    assert elapsed < 0.010


def test_blocked_origin_breaks_equal_distances_by_row_then_column():
    anchor = GridAnchor(2, 2)
    square = [_placement(0, GridRect(0, 0, 4, 4))]
    assert ops.resolve_free_grid_insert_rect(
        square, span=(4, 4), anchor=anchor,
    ) == GridRect(0, -4, 4, 4)
    tall = [_placement(0, GridRect(0, -4, 4, 12))]
    assert ops.resolve_free_grid_insert_rect(
        tall, span=(4, 4), anchor=anchor,
    ) == GridRect(-4, 0, 4, 4)
