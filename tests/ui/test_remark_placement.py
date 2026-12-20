"""Local placement uses screen geometry only."""
import numpy as np
import pytest

from mf4_analyzer.ui.pg_canvas.remark_placement import place_label


@pytest.mark.parametrize("point", [(0, 0), (0, 100), (150, 0), (150, 100), (75, 50)])
def test_placement_clamps_to_plot_and_keeps_clear(point):
    bounds = (0, 0, 150, 100)
    p = place_label(point, (52, 22), bounds, [])
    assert 0 <= p.x <= 98 and 0 <= p.y <= 78
    assert not p.crowded
    kept = place_label(point, (52, 22), bounds, [], previous=(p.x, p.y), keep=True)
    assert kept == p


def test_placement_respects_screen_columns_and_obstacles():
    y = np.full(300, 130.)
    p = place_label((190, 130), (57, 24), (40, 60, 340, 200),
                    [(40, y, y)], [(40, 60, 340, 121)])
    assert p.y > 130 and not p.crowded


def test_placement_falls_back_if_unavoidable_or_unavailable():
    args = ((50, 60), (51, 25), (0, 0, 130, 100))
    assert place_label(*args, None).crowded
    assert place_label((120, 50), (60, 20), (0, 0, 130, 100), None).x + 60 < 120
    assert place_label(*args, [(0, np.zeros(130), np.full(130, 100.))]).crowded
    assert place_label(args[0], (140, 110), args[2], []).crowded


def test_screen_geometry_gaps_and_overlaid_axes_use_the_same_pixel_grid():
    # Different physical scales have already been mapped to scene pixels.
    # A log axis and a linear axis landing on the same rows must agree.
    left = 222
    x = np.arange(300)
    first = 125.0 - np.sin(x / 50.0) * 12.0
    second = 125.0 - np.log10(10.0 ** (np.sin(x / 50.0) * 12.0))
    first[30:80] = second[30:80] = np.nan
    args = ((350, 125), (55, 22), (left, 20, left+300, 220))
    block = [(296, 90, 400, 119)]
    single = place_label(*args, [(left, first, first)], block)
    stacked = np.stack([first, second])
    assert place_label(*args, (left, stacked, stacked), block) == single
    assert place_label(*args, [(left, first, first), (left, second, second)], block) == single
    assert not single.crowded
    previous = (single.x, single.y)
    block.append((*previous, single.x + 55, single.y + 22))
    moved = place_label(*args, [(left, first, first)], block, previous=previous, keep=True)
    assert moved != single and not moved.crowded


@pytest.mark.parametrize("wall", [0, 22, 48, 63])
def test_clear_lattice_matches_small_pixel_search(wall):
    # Every legal integer-pixel rectangle is compared with its true nearest
    # distance. The 4-pixel lattice can cost at most one cell per direction.
    width, height = 92, 84
    px, py = 41, 43
    w, h = 24, 16
    occupied = np.zeros((height, width), dtype=bool)
    occupied[wall:wall+4, :] = True
    p = place_label((px, py), (w, h), (0, 0, width, height),
                    [(0, np.full(width, wall), np.full(width, wall + 3))])
    assert not p.crowded
    assert not occupied[int(p.y):int(p.y)+h, int(p.x):int(p.x)+w].any()

    def distance(x, y):
        return np.hypot(max(0, x-px, px-x-w), max(0, y-py, py-y-h))

    best = min(d for x in range(2, width-w-1) for y in range(2, height-h-1)
               if (d := distance(x, y)) >= 9 and not occupied[y:y+h, x:x+w].any())
    assert distance(p.x, p.y) <= best + np.hypot(4, 4)


def test_dense_plot_avoids_existing_label_even_when_all_cells_have_ink():
    args = ((95, 75), (55, 26), (0, 0, 190, 150),
            [(0, np.zeros(190), np.full(190, 150.))])
    first = place_label(*args)
    second = place_label(*args, [(first.x, first.y, first.x + 55, first.y + 26)])
    assert first.crowded and second.crowded
    assert abs(first.x - second.x) >= 55 or abs(first.y - second.y) >= 26


def test_long_folded_display_axis_keeps_both_branches():
    from types import SimpleNamespace
    from PyQt5.QtGui import QTransform
    from mf4_analyzer.ui.pg_canvas.remark_scene import _columns

    x = np.arange(10001, dtype=float)
    y = np.zeros_like(x)
    x[2500:2700] = np.arange(4950, 5150)
    y[2500:2700] = 90
    stroke = SimpleNamespace(xData=x, yData=y, sceneTransform=QTransform)
    left, low, high = _columns(SimpleNamespace(curve=stroke), 5000, 5100)
    assert low[5050-left] == 0
    assert high[5050-left] == 90


@pytest.mark.parametrize("scale", [1., -1.])
def test_long_descending_display_axis_keeps_local_peak_and_gap(scale):
    from types import SimpleNamespace
    from PyQt5.QtGui import QTransform
    from mf4_analyzer.ui.pg_canvas.remark_scene import _columns

    x = np.arange(10001, dtype=float)[::-1]
    y = np.where(x == 3015, 37., 0.)
    y[(x > 3020) & (x < 3030)] = np.nan
    transform = QTransform(scale, 0, 0, 1, 3000*(1-scale), 0)
    stroke = SimpleNamespace(xData=x, yData=y, sceneTransform=lambda: transform)
    left, _, high = _columns(SimpleNamespace(curve=stroke), 2900, 3100)
    assert high[int(3000 + 15*scale) - left] == 37
    assert np.isnan(high[int(3000 + 25*scale) - left])


def test_untrusted_oversized_geometry_falls_back_without_scanning():
    from types import SimpleNamespace
    from PyQt5.QtGui import QTransform
    from mf4_analyzer.ui.pg_canvas.remark_scene import _columns

    x = np.arange(100000, dtype=float)
    stroke = SimpleNamespace(xData=x, yData=x, sceneTransform=QTransform)
    assert _columns(SimpleNamespace(curve=stroke), 3000, 3100) is None


def test_cached_columns_do_not_keep_replaced_display_arrays_alive():
    from types import SimpleNamespace
    from weakref import ref
    from PyQt5.QtGui import QTransform
    from mf4_analyzer.ui.pg_canvas.remark_scene import _columns

    stroke = SimpleNamespace(
        xData=np.arange(128.), yData=np.arange(128.), sceneTransform=QTransform,
    )
    item = SimpleNamespace(curve=stroke)
    refs = ref(stroke.xData), ref(stroke.yData)
    assert _columns(item, 0, 128) is not None
    stroke.xData = stroke.yData = None
    assert _columns(item, 0, 128) == ()
    assert all(r() is None for r in refs)
