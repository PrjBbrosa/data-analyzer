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
