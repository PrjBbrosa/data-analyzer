"""Point-index stepping on a sorted time-domain sample axis."""

import numpy as np


def next_sample_index(axis, x, direction, step, *, current_index=None):
    if not len(axis) or not np.isfinite(x):
        return None
    index = int(np.searchsorted(axis, x))
    if current_index is not None and 0 <= current_index < len(axis) and axis[current_index] == x:
        target = current_index + direction * step
    elif index < len(axis) and axis[index] == x:
        target = index + direction * step
    else:
        # On an interval, the first point in the direction already costs one step.
        target = index + (step - 1 if direction > 0 else -step)
    return max(0, min(target, len(axis) - 1))
