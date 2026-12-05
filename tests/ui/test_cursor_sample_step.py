"""Keyboard steps on the measured sample sequence."""
import numpy as np
import pytest


@pytest.mark.parametrize(("times", "measured", "x", "direction", "step", "expected"), [
    ([], None, 1, 1, 1, None),
    ([1, 3, 5], None, 3, 1, 1, 5),
    ([1, 3, 5], None, 5, 1, 1, 5),
    ([1, 3, 5], None, 1, -1, 100, 1),
    ([1, 3, 5], None, 2, 1, 1, 3),
    ([1, 3, 5], None, 2, -1, 1, 1),
    ([1, 3, 5], None, 2, 1, 2, 5),
    ([1, 3, 5], None, 9, 1, 2, 5),
    ([1, 2, 3, 4, 5], [0, 4], 1, 1, 1, 5),
])
def test_next_sample_x(times, measured, x, direction, step, expected):
    from mf4_analyzer.ui.pg_canvas.cursor_keyboard import next_sample_x

    times = np.asarray(times, dtype=float)
    index = None if measured is None else np.asarray(measured, dtype=np.intp)
    assert next_sample_x(times, index, x, direction, step) == expected
