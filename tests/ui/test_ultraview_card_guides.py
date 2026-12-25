"""Rendered card alignment guides are independent of drop planning."""
from __future__ import annotations

from statistics import median
from time import perf_counter_ns

import pytest

from mf4_analyzer.ui.chart_stack.ultraview.author_geometry import board_point_to_pixels
from mf4_analyzer.ui.chart_stack.ultraview.card_guides import card_alignment_guides
from mf4_analyzer.ui.chart_stack.ultraview.free_grid import rect_to_pixels, screen_grid_metrics
from mf4_analyzer.ui.chart_stack.ultraview.viewport import scale_grid_metrics
from mf4_analyzer.ui.ultraview_state import GridRect


def _projected_lines(moving, others, metrics, origin):
    guides = card_alignment_guides(moving, others, metrics, origin_offset=origin)
    return tuple(
        tuple(board_point_to_pixels(p, metrics, origin_offset=origin) for p in line)
        for line in guides
    )


@pytest.mark.parametrize("zoom", [0.25, 0.73, 1.0, 1.625, 3.0])
@pytest.mark.parametrize("offset,span,anchor", [(0, 6, "first"), (2, 6, "last"), (1, 6, "center")])
def test_both_axes_track_visible_edges_and_centers_at_signed_origins(zoom, offset, span, anchor):
    metrics = scale_grid_metrics(screen_grid_metrics(()), zoom)
    origin = (-35, -29)
    moving = GridRect(-6, -8, 8, 8)
    below = GridRect(-6 + offset, 5, span, 4)
    right = GridRect(8, -8 + offset, 4, span)
    x, y, w, h = rect_to_pixels(moving, metrics, origin)
    ends = {"first": (x, y), "last": (x + w - 1, y + h - 1), "center": (x + w // 2, y + h // 2)}
    guide_x, guide_y = ends[anchor]
    bx, by, bw, bh = rect_to_pixels(below, metrics, origin)
    rx, ry, rw, rh = rect_to_pixels(right, metrics, origin)
    vertical, horizontal = _projected_lines(moving, (below, right), metrics, origin)
    assert vertical[0] == pytest.approx((guide_x, y))
    assert vertical[1] == pytest.approx((guide_x, by + bh - 1))
    assert horizontal[0] == pytest.approx((x, guide_y))
    assert horizontal[1] == pytest.approx((rx + rw - 1, guide_y))
    if anchor == "center":
        assert abs(bx + bw // 2 - guide_x) <= 1
        assert abs(ry + rh // 2 - guide_y) <= 1


def test_nearest_peer_wins_per_axis_even_if_another_shares_all_edges():
    metrics = screen_grid_metrics(())
    moving = GridRect(12, 10, 8, 8)
    near = [GridRect(13, 0, 6, 6), GridRect(0, 12, 8, 6)]
    far = [GridRect(12, 26, 8, 8), GridRect(28, 10, 8, 8)]
    expected = card_alignment_guides(moving, near, metrics)
    assert len(expected) == 2
    assert card_alignment_guides(moving, iter(far + near), metrics) == expected
    assert card_alignment_guides(moving, reversed(far + near), metrics) == expected
    assert not card_alignment_guides(moving, [GridRect(0, 0, 6, 6), moving], metrics)
    assert not card_alignment_guides(moving, [], metrics)


def test_forty_card_guides_take_less_than_one_millisecond():
    metrics = scale_grid_metrics(screen_grid_metrics(()), 1.37)
    moving = GridRect(0, 0, 6, 4)
    others = tuple(GridRect(0, row * 4, 6, 4) for row in range(1, 40))
    samples = []
    for _ in range(200):
        start = perf_counter_ns()
        lines = card_alignment_guides(moving, others, metrics)
        samples.append(perf_counter_ns() - start)
        assert len(lines) == 1
    assert median(samples) < 1_000_000
