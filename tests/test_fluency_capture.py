from contextlib import contextmanager

import numpy as np
import pytest

from tools import fluency_capture as probe


def _measure(values):
    base = np.zeros((4, 4, 3), dtype=np.uint8)
    frames = [np.full_like(base, value) for value in values]
    return probe._measure(base, frames, list(range(10, 10 * len(values) + 1, 10)))


def test_first_feedback_and_last_stable_sequence_are_distinct():
    r = _measure([255, 0, 14, 15, 150, 255, 255, 245, 10, 255, 245, 255])
    assert r["first_ms"] == 40
    assert r["ms"] == 100
    assert r["stable_frames"] == 3
    assert r["changed"] == 16


@pytest.mark.parametrize("values", [[], [0], [0, 255, 255], [0, 0, 0], [255, 0, 0, 0]])
def test_unconfirmed_target_is_not_a_completion(values):
    assert _measure(values)["ms"] is None


def test_capture_releases_resources_if_trigger_raises(monkeypatch):
    calls = []

    @contextmanager
    def fake_grid(box):
        try:
            yield lambda: np.zeros((2, 2, 3), dtype=np.uint8), lambda hwnd: True
        finally:
            calls.append("released")

    def trigger():
        raise ValueError("interrupted")

    monkeypatch.setattr(probe, "_grid", fake_grid)
    with pytest.raises(ValueError, match="interrupted"):
        probe.capture(1, (0, 0, 100, 100), trigger, 0.5)
    assert calls == ["released"]
