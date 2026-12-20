import numpy as np
import pytest

from scripts.probe_time_plot import differences, normalize


@pytest.mark.parametrize("change", ["source", "sample", "gap", "dtype"])
def test_comparator_detects_changed_origin_or_samples(change):
    rows = [("Speed", fid, np.array([1., np.nan, 3.])) for fid in ("a", "b")]
    before = normalize(rows)
    assert not list(differences(before, normalize(rows)))
    if change == "source":
        rows.reverse()
    elif change == "sample":
        rows[0][2][0] = np.nextafter(1., 2.)
    elif change == "gap":
        rows[0][2][:] = [np.nan, 1., 3.]
    else:
        rows[0] = (*rows[0][:2], rows[0][2].astype(np.float32))
    assert list(differences(before, normalize(rows)))


@pytest.mark.parametrize("clipped", [False, True])
def test_comparator_tracks_companion_input_indices(clipped):
    from types import SimpleNamespace

    from mf4_analyzer.ui.time_curve_bindings import NativeDisplayBinding

    clock = np.arange(4 if clipped else 2, dtype=float)
    indices = np.array([1, 2] if clipped else [0, 1])
    records = np.array([1, -1, 2]) if clipped else indices.copy()
    display = np.where(records < 0, np.nan, clock[records])
    query = SimpleNamespace(
        series=SimpleNamespace(time=clock, validity=None), revision=1,
        display_time=display, display_values=display, closed=False,
    )

    def binding(selected):
        return NativeDisplayBinding(
            query=query, display_x=display, display_y=display,
            record_indices=records, input_indices=selected,
            point_marker=False, has_break=True, source_fid="f", channel="speed",
        )

    original = binding(indices)
    swapped = binding(indices[::-1])
    np.testing.assert_equal(original.align_companion_y([10, 20]),
                            [10, np.nan, 20] if clipped else [10, 20])
    np.testing.assert_equal(swapped.align_companion_y([10, 20]),
                            [20, np.nan, 10] if clipped else [20, 10])
    before = normalize(original)
    assert not list(differences(before, normalize(binding(indices.copy()))))
    assert list(differences(before, normalize(swapped))) == ["/_input_indices/sha256"]
