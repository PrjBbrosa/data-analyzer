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
