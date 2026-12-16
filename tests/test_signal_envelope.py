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
