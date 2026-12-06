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
def test_next_sample_index(times, measured, x, direction, step, expected):
    from mf4_analyzer.ui.pg_canvas.cursor_keyboard import next_sample_index

    times = np.asarray(times, dtype=float)
    axis = times if measured is None else times[np.asarray(measured, dtype=np.intp)]
    index = next_sample_index(axis, x, direction, step)
    assert (None if index is None else axis[index]) == expected
