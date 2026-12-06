import subprocess
import sys

import numpy as np
import pytest

from mf4_analyzer.ui.pg_canvas.cursor_sampling import CursorSampleRead, read_at_x


@pytest.mark.parametrize("times,values,mask,x,nearest,exact,interpolated", [
    ([0, 4, 8], [0, 40, 80], None, 5,
     (4, 40, 1, True, "sample"), None, (5, 50, None, False, "interpolated")),
    ([0, 4, 8], [0, 40, 80], None, 4,
     (4, 40, 1, True, "sample"), (4, 40, 1, True, "sample"), (4, 40, 1, True, "sample")),
    ([0, 4, 8], [0, 40, 80], [True, False, True], 4,
     (0, 0, 0, True, "sample"), None, (4, 40, 1, False, "interpolated")),
    ([0, 4, 8], [0, 40, 80], [False, False, False], 4,
     None, None, (4, 40, 1, False, "interpolated")),
    ([8, 0, 4], [80, 0, 40], None, 4,
     (4, 40, 2, True, "sample"), (4, 40, 2, True, "sample"), (4, 40, 2, True, "sample")),
    ([4, 0, 8, 12], [40, 0, 80, 120], [False, True, True, True], 2,
     (0, 0, 1, True, "sample"), None, (2, 20, None, False, "interpolated")),
    ([], [], None, 0, None, None, None),
    ([0, 4], [np.nan, np.nan], None, 0, None, None, None),
    ([0, 4], [0, 40], None, -1,
     (0, 0, 0, False, "endpoint_hold"), None, (0, 0, 0, False, "endpoint_hold")),
    ([0, 4], [0, 40], None, 5,
     (4, 40, 1, False, "endpoint_hold"), None, (4, 40, 1, False, "endpoint_hold")),
    ([0, 4], [0, 40], None, 2,
     (0, 0, 0, True, "sample"), None, (2, 20, None, False, "interpolated")),
    ([0, 4, 8], [40, 40, 80], [False, True, True], 0,
     (4, 40, 1, False, "endpoint_hold"), None, (0, 40, 0, False, "endpoint_hold")),
    ([0, 4, 8], [0, np.nan, 80], None, 4,
     (0, 0, 0, True, "sample"), None, (4, 40, None, False, "interpolated")),
    ([0, 4], [0], None, 0, None, None, None),
    ([0], [1], None, np.nan, None, None, None),
])
@pytest.mark.parametrize("policy,column", [
    ("nearest_measured", 0), ("exact_measured", 1), ("interpolated", 2),
])
def test_read_at_x(times, values, mask, x, nearest, exact, interpolated, policy, column):
    expected = (nearest, exact, interpolated)[column] or (None, None, None, False, "none")
    assert read_at_x(times, values, mask, x, policy=policy) == CursorSampleRead(*expected)


def test_sampling_import_does_not_load_qt():
    subprocess.run([sys.executable, "-c", """
import sys
import mf4_analyzer.ui.pg_canvas.cursor_sampling
assert not any(name == 'PyQt5' or name.startswith('PyQt5.') for name in sys.modules)
"""], check=True)


@pytest.mark.parametrize("times,values,mask,x,expected", [
    # Connected neighbours: the line's value, same as the default.
    ([0, 4, 8], [0, 40, 80], None, 5, (5, 50, None, False, "interpolated")),
    # A NaN row breaks the drawn line: nearest measured, earlier on a tie.
    ([0, 4, 8], [0, np.nan, 80], None, 4, (0, 0, 0, True, "sample")),
    ([0, 4, 8], [0, np.nan, 80], None, 5, (8, 80, 2, True, "sample")),
    # Shared-grid interpolated rows are part of the drawn line.
    ([0, 4, 8], [0, 40, 80], [True, False, True], 2, (2, 20, None, False, "interpolated")),
])
def test_read_at_x_without_bridging_gaps(times, values, mask, x, expected):
    read = read_at_x(times, values, mask, x, policy="interpolated", bridge_gaps=False)
    assert read == CursorSampleRead(*expected)


def test_computed_curves_read_the_line_between_points():
    read = read_at_x([0, 4, 8], [0, 40, 80], None, 5, policy="interpolated",
                     computed=True, bridge_gaps=False)
    assert read == CursorSampleRead(5, 50, None, False, "computed")
    # Across a NaN break a computed curve keeps its nearest computed point.
    read = read_at_x([0, 4, 8], [0, np.nan, 80], None, 5, policy="interpolated",
                     computed=True, bridge_gaps=False)
    assert read == CursorSampleRead(8, 80, 2, False, "computed")
