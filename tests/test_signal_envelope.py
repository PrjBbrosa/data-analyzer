"""Exact bucket membership and bounded work for the NumPy time envelope."""
import numpy as np
import pytest

from mf4_analyzer.signal.envelope import build_envelope


@pytest.mark.parametrize("dtype", [np.float32, np.float64, np.int16, np.uint64])
def test_order_ties_clipping_and_last_bucket(dtype):
    # Visible rows 1..13 form buckets of length 4, 4 and 5. The constant
    # bucket has one representative and the last sample is the final max.
    values = [99, 8, 2, 2, 8, 5, 5, 5, 5, 2, 1, 4, 1, 9, 98]
    sig = np.repeat(np.array(values, dtype=dtype), 2)[::2]
    t = np.arange(len(sig), dtype=np.int32)
    x, y = build_envelope(t, sig, xlim=(13, 1), pixel_width=3)
    np.testing.assert_array_equal(x, [1, 2, 5, 10, 13])
    np.testing.assert_array_equal(y, [8, 2, 5, 1, 9])
    assert x.dtype == t.dtype
    assert y.dtype == np.result_type(dtype, np.float64)


def test_nan_breaks_and_infinities_after_block_boundary():
    sig = np.zeros(70_000)
    sig[66_000:66_100] = np.nan
    sig[66_200:66_205] = [0, np.inf, np.nan, -np.inf, 1]
    sig[-1] = 3
    t = np.arange(sig.size)
    x, y = build_envelope(t, sig, xlim=None, pixel_width=700)
    expected = np.arange(0, sig.size, 100)
    expected[660] += 50
    expected[662] += 1
    expected = np.append(np.insert(expected, 663, 66203), 69999)
    np.testing.assert_array_equal(x, expected)
    np.testing.assert_array_equal(y, sig[expected])


@pytest.mark.parametrize("n", [0, 1, 8])
def test_empty_or_small_visible_windows(n):
    t = np.arange(n)
    sig = np.arange(n, dtype=np.int16)
    x, y = build_envelope(t, sig, xlim=(0, 10), pixel_width=4)
    np.testing.assert_array_equal(x, t)
    np.testing.assert_array_equal(y, sig)
    assert y.dtype == sig.dtype


def test_strided_input_reduces_bounded_blocks_not_individual_pixels(monkeypatch):
    sizes = []
    argmin = np.argmin

    def counted(values, *args, **kwargs):
        sizes.append(values.size)
        return argmin(values, *args, **kwargs)

    monkeypatch.setattr(np, "argmin", counted)
    sig = np.arange(2_000_002, dtype=np.float64)[::-2]
    t = np.arange(len(sig))
    x, y = build_envelope(t, sig, xlim=None, pixel_width=1000)
    np.testing.assert_array_equal(x[:4], [0, 999, 1000, 1999])
    assert x[-1] == len(sig) - 1
    np.testing.assert_array_equal(y, sig[x])
    assert len(sizes) < 32
    assert max(sizes) <= 65_536


def test_bucket_offsets_use_index_width(monkeypatch):
    # Model a default integer narrower than np.intp (64-bit Windows,
    # NumPy 1.x), with a small enough range to exercise overflow cheaply.
    t = np.arange(50_000)
    arange = np.arange

    def narrow_default(*args, **kwargs):
        kwargs.setdefault("dtype", np.int16)
        return arange(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(np, "arange", narrow_default)
        x, _ = build_envelope(t, t, xlim=None, pixel_width=50)
    np.testing.assert_array_equal(x[-4:], [48_000, 48_999, 49_000, 49_999])


# ---- recorded gaps -----------------------------------------------------------


def _bucket_reference(t, sig, *, xlim, pixel_width):
    """The one-bucket-at-a-time reduction, for data without a wide gap."""
    lo, hi = np.searchsorted(t, xlim[0], "left"), np.searchsorted(t, xlim[1], "right")
    t, sig = t[lo:hi], sig[lo:hi]
    if len(sig) <= 2 * pixel_width:
        return t, sig
    size = len(sig) // pixel_width
    count = len(sig) // size
    picked, blank = [], []
    for b in range(count):
        start = b * size
        part = sig[start:len(sig) if b == count - 1 else start + size]
        if np.isnan(part).all():
            blank.append(len(picked))
            picked.append(start + part.size // 2)
            continue
        picked.extend(sorted({start + int(np.nanargmin(part)), start + int(np.nanargmax(part))}))
    y = sig[picked].astype(float)
    y[blank] = np.nan
    return t[picked], y


def _wide_gaps(t, sig, column):
    """(last valid, first valid after) for every gap wider than one column."""
    valid = np.flatnonzero(~np.isnan(sig))
    return [(t[a], t[b]) for a, b in zip(valid[:-1], valid[1:])
            if b > a + 1 and t[b] - t[a] > column]


def _check_gaps(t, sig, *, xlim=None, pixel_width):
    x0, x1 = xlim or (float(t[0]), float(t[-1]))
    x, y = build_envelope(t, sig, xlim=(x0, x1), pixel_width=pixel_width)
    shown = (t >= x0) & (t <= x1)
    gaps = _wide_gaps(t[shown], sig[shown], (x1 - x0) / pixel_width)
    ok = ~np.isnan(y)
    # Every finite vertex is a recorded sample, in time order.
    assert (np.diff(x) >= 0).all()
    assert set(zip(x[ok].tolist(), y[ok].tolist())) <= set(zip(t.tolist(), sig.tolist()))
    for left, right in gaps:
        inside = (x > left) & (x < right)
        assert inside.any() and np.isnan(y[inside]).all(), (left, right)
    assert len(gaps) < pixel_width
    assert len(x) <= 10 * pixel_width
    return x, y


@pytest.mark.parametrize("pixel_width", [3, 512, 1000, 2000])
def test_one_blank_row_before_a_long_pause_breaks_the_curve(pixel_width):
    t = np.r_[np.arange(5000) / 1000, 5.0, 100 + np.arange(5000) / 1000]
    sig = np.r_[np.zeros(5000), np.nan, np.ones(5000)]
    x, y = _check_gaps(t, sig, pixel_width=pixel_width)
    assert np.isnan(y).sum() == 1
    assert (y[x < 5] == 0).all() and (y[x >= 100] == 1).all()
    # Zoomed to both sides of the pause.
    _check_gaps(t, sig, xlim=(4.0, 101.0), pixel_width=min(pixel_width, 900))


@pytest.mark.parametrize("dtype", [np.float32, np.float64])
def test_short_bursts_between_gaps_keep_their_shape(dtype):
    dense = np.arange(200_000) / 1000
    burst = 300 + np.arange(40) / 2          # 40 samples spread over 20 s
    single = np.array([400.0])
    t = np.r_[dense, 200.5, burst, 330.0, single, 401.0, 500 + dense]
    sig = np.r_[np.sin(dense), np.nan, np.arange(40) % 2, np.nan, 7.0, np.nan,
                np.cos(dense)].astype(dtype)
    x, y = _check_gaps(t, sig, pixel_width=700)
    shown = (x >= 300) & (x < 320)
    np.testing.assert_array_equal(x[shown], burst)      # nothing to reduce at this scale
    assert y[x == 400.0].tolist() == [7.0]
    assert y.dtype == np.float64


def test_constant_burst_keeps_a_stroke():
    dense = np.arange(200_000) / 1000
    burst = 300 + np.arange(150) / 1000
    t = np.r_[dense, 200.5, burst, 330.0, 500 + dense]
    sig = np.r_[np.sin(dense), np.nan, np.full(150, 4.0), np.nan, np.cos(dense)]
    x, y = _check_gaps(t, sig, pixel_width=700)
    shown = (x >= 300) & (x < 320)
    np.testing.assert_array_equal(x[shown], burst[[0, -1]])
    np.testing.assert_array_equal(y[shown], [4.0, 4.0])


def test_gap_at_a_bucket_edge_and_gaps_touching_the_window_ends():
    size, pixel_width = 10, 100
    for edge in (499, 500, 501):
        t = np.arange(1000.0)
        t[edge:] += 5000
        sig = np.ones(1000)
        sig[edge] = np.nan
        _check_gaps(t, sig, pixel_width=pixel_width)
        assert size == len(t) // pixel_width
    t = np.arange(5000.0)
    sig = np.arange(5000.0)
    sig[:700] = sig[-900:] = np.nan
    x, y = _check_gaps(t, sig, pixel_width=pixel_width)
    assert np.nanmin(y) == 700 and np.nanmax(y) == 4099


def test_window_starting_inside_a_gap_shows_only_the_far_side():
    t = np.r_[np.arange(5000) / 1000, np.arange(5, 100, .5), 100 + np.arange(5000) / 1000]
    sig = np.r_[np.zeros(5000), np.full(190, np.nan), np.ones(5000)]
    x, y = _check_gaps(t, sig, xlim=(50.0, 110.0), pixel_width=600)
    assert set(y[~np.isnan(y)]) == {1.0} and x[~np.isnan(y)].min() == 100


@pytest.mark.parametrize("valid", [0, 1])
def test_all_blank_or_one_valid_sample(valid):
    t = np.arange(5000.0)
    sig = np.full(5000, np.nan)
    sig[2500:2500 + valid] = 3.0
    x, y = build_envelope(t, sig, xlim=None, pixel_width=50)
    assert y[~np.isnan(y)].tolist() == [3.0] * valid
    assert len(x) <= 100


def test_wide_gaps_stay_bounded_by_the_columns():
    rng = np.random.default_rng(4)
    dt = np.where(rng.random(300_000) < .02, 50.0, .001)
    t = np.cumsum(dt)
    sig = rng.standard_normal(t.size)
    sig[dt > 1] = np.nan
    _check_gaps(t, sig, pixel_width=300)
    _check_gaps(t, sig, xlim=(t[1000], t[9000]), pixel_width=300)


def test_scattered_blanks_narrower_than_a_column_are_unchanged():
    rng = np.random.default_rng(5)
    t = np.arange(200_000) / 1000
    sig = rng.standard_normal(t.size)
    sig[rng.random(t.size) < .1] = np.nan
    x, y = build_envelope(t, sig, xlim=None, pixel_width=700)
    want = _bucket_reference(t, sig, xlim=(t[0], t[-1]), pixel_width=700)
    np.testing.assert_array_equal(x, want[0])
    np.testing.assert_array_equal(y, want[1])


def test_clean_data_and_time_jumps_without_blanks_are_unchanged():
    rng = np.random.default_rng(6)
    for _ in range(40):
        n = int(rng.integers(1, 9000))
        # Repeated time stamps and long pauses, but no invalid sample.
        t = np.cumsum(rng.choice([0.0, .001, .01, 30.0], n, p=[.05, .5, .44, .01]))
        sig = rng.choice([rng.standard_normal(n), rng.integers(0, 4, n).astype(float)])
        xlim = tuple(np.sort(rng.uniform(t[0], t[-1], 2)))
        pixel_width = int(rng.integers(1, 900))
        x, y = build_envelope(t, sig, xlim=xlim, pixel_width=pixel_width)
        want = _bucket_reference(t, sig, xlim=xlim, pixel_width=pixel_width)
        assert x.tobytes() == want[0].tobytes() and y.tobytes() == want[1].tobytes()


def test_clean_data_never_runs_the_gap_search(monkeypatch):
    from mf4_analyzer.signal import envelope

    monkeypatch.setattr(envelope, "_wide_gap_runs", lambda *a: pytest.fail("clean data"))
    t = np.arange(100_000.0)
    envelope.build_envelope(t, np.sin(t), xlim=None, pixel_width=700)
