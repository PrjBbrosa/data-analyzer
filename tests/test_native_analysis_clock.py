"""Per-selection analysis clocks never rewrite the acquisition records."""
from dataclasses import replace

import numpy as np
import pytest

from mf4_analyzer import analysis_signal_prepare as prep
from mf4_analyzer.io.file_data import FileData
from mf4_analyzer.io.native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore, SamplingFacts
from mf4_analyzer.io.signal_access import TimeSpan, read_signal


def _source(t, values=None, *, validity=None, kind="time", **kwargs):
    t = np.asarray(t)
    if values is None:
        values = np.sin(2 * np.pi * 40 * np.arange(t.size) / 500)
    store = NativeSignalStore.build(
        "clock", [AxisSpec("t", "master", kind, "s", t, **kwargs)],
        [ChannelSpec(0, 1, "tone", "t", values, validity=validity)],
    )
    return FileData.from_native_store("clock.mf4", store)


def _stamps():
    t = 3.25 + np.arange(16001) / 500
    t[1::2] += .0003
    return t


def test_analysis_rebuild_keeps_records_and_original_clock():
    fd = _source(_stamps())
    series = read_signal(fd, "tone")
    assert series.sampling.status == "unknown"
    actual = prep.load_native_channel(fd, "tone")
    assert actual.status == "ready", actual.reason
    assert actual.target_fs == 500 and actual.source_fs is None
    assert actual.method == "record_mean_rebuild"
    assert np.shares_memory(actual.original_time, series.time)
    assert not actual.original_time.flags.writeable
    np.testing.assert_array_equal(actual.time, 3.25 + np.arange(16001) / 500)
    np.testing.assert_array_equal(actual.values, series.values)
    np.testing.assert_array_equal(read_signal(fd, "tone").time, _stamps())
    assert read_signal(fd, "tone").sampling == series.sampling
    assert prep.prepare_read_series(series, borrow_native=True).status == "ready"


def test_clock_selected_mean_and_reuse():
    fd = _source(np.cumsum([0] + [1, 1, 4] * 1000 + [3] * 100) / 1000)
    first = prep.native_channel_clock(fd, "tone", (0, 6))
    assert first.fs == 500 and first.count == 3001
    assert (first.first, first.last) == (0, 6)
    assert (first.index_start, first.index_stop) == (0, 3001)
    assert prep.native_channel_clock(fd, "tone").fs != first.fs
    assert prep.native_analysis_clock(read_signal(fd, "tone", TimeSpan(0, 6))) is first
    prepared = prep.load_native_channel(fd, "tone", (0, 6))
    freq = np.fft.rfftfreq(3000, d=1 / prepared.target_fs)
    assert freq[np.argmax(abs(np.fft.rfft(prepared.values[:3000])))] == pytest.approx(40)
    series = read_signal(fd, "tone")
    shifted = replace(series, sampling=SamplingFacts("known", 500, "time", "s", "legacy_column"))
    assert prep.prepare_read_series(shifted).target_fs == pytest.approx(3100 / 6.3)


def test_uniform_borrow_and_sample_grid_match_estimated():
    strict = read_signal(_source(3.25 + np.arange(16001) / 500), "tone")
    direct = prep.prepare_read_series(strict, borrow_native=True)
    rebuilt = prep.load_native_channel(_source(_stamps()), "tone")
    assert direct.method == "same_axis_passthrough"
    assert direct.values is strict.values and direct.time is strict.time
    assert direct.provenance["cache_policy"] != rebuilt.provenance["cache_policy"]
    np.testing.assert_array_equal(direct.time, rebuilt.time)
    np.testing.assert_array_equal(direct.values, rebuilt.values)


@pytest.mark.parametrize("kwargs", [
    {"kind": "angle"}, {"kind": "index"}, {"kind": "distance"},
    {"fs_status": "unknown"}, {"fs_status": "known", "fs_hz": 1000},
])
def test_explicit_non_measurement_or_conflict_cannot_rebuild(kwargs):
    fd = _source(_stamps(), **kwargs)
    assert prep.native_channel_clock(fd, "tone").fs is None
    assert prep.load_native_channel(fd, "tone").status == "rejected"


@pytest.mark.parametrize("stamps", [
    [], [1.], [1., 1., 2.], [1., np.nan, 2.], [1., np.inf, 2.],
    [0., 1., 2., 0., 1., 2.],
])
def test_invalid_clocks_reject(stamps):
    fd = _source(stamps)
    assert prep.native_channel_clock(fd, "tone").fs is None
    assert prep.load_native_channel(fd, "tone").status == "rejected"


def test_gap_boundary_selection_and_ambiguous_reset():
    t = np.array([0, 1, 2, 3, 11, 12, 13, 14, 23, 24, 25])
    fd = _source(t)
    assert "断档" in prep.load_native_channel(fd, "tone").reason
    assert prep.load_native_channel(fd, "tone", (0, 14)).target_fs == .5
    assert prep.load_native_channel(fd, "tone", (23, 25)).target_fs == 1.
    reset = _source(np.r_[t, t])
    assert "复位" in prep.load_native_channel(reset, "tone", (0, 14)).reason
    assert prep.native_channel_clock(reset, "tone", (0, 14)).fs is None


def test_only_selected_records_affect_clock_and_validity():
    t = np.array([np.nan, 1., 3., 4., 5., 6.])
    mask = np.array([False, False, False, False, False, True])
    fd = _source(t, validity=mask)
    assert prep.load_native_channel(fd, "tone", (1, 5)).target_fs == .75
    assert "失效" in prep.load_native_channel(fd, "tone", (1, 6)).reason
    assert prep.load_native_channel(fd, "tone").status == "rejected"
    np.testing.assert_array_equal(read_signal(fd, "tone").validity, mask)


@pytest.mark.parametrize("values", [
    np.array([0., np.inf, 2.]), np.array([0., np.nan, 2.]),
    np.array([1, 2**53 + 1, 2], dtype=np.uint64),
])
def test_sample_quality_gates_also_apply_on_rebuild(values):
    fd = _source([0., .0025, .004], values)
    assert prep.native_sample_error(read_signal(fd, "tone"))
    assert prep.load_native_channel(fd, "tone").status == "rejected"


def test_actual_legacy_shift_uses_cropped_mean():
    import pandas as pd
    from mf4_analyzer.io.channel_edit_log import replay
    from mf4_analyzer.signal.channel_recipe import make_single

    t = _stamps()
    frame = pd.DataFrame({"time": t, "tone": np.arange(len(t))})
    fd = FileData("demo.csv", frame, list(frame.columns), {})
    result, = replay(fd, [make_single("shift", "", "time_shift", "tone", .02)])
    assert result.applied, result.reason
    series = read_signal(fd, "shift")
    span = (series.time[0], series.time[101])
    preview = prep.native_channel_clock(fd, "shift", span)
    actual = prep.load_native_channel(fd, "shift", span)
    assert series.sampling.status == "known"
    assert preview.fs == actual.target_fs == 101 / (span[1] - span[0])
    assert preview.cache_policy == actual.provenance["cache_policy"]
    np.testing.assert_array_equal(actual.original_time, t[:102] + .02)


def test_rebuild_budget_and_cancellation(monkeypatch):
    from mf4_analyzer.io.import_limits import ImportBudget, ImportLimits

    fd = _source(_stamps())
    series = read_signal(fd, "tone")
    peak = prep.plan_prepare_cost(series.values, series.time, intent="record_mean_rebuild").peak_bytes
    budget = ImportBudget(ImportLimits(max_memory_bytes=peak, max_output_bytes=1))
    params = dict(intent="record_mean_rebuild", resource_budget=budget)

    def fail_grid(*args):
        pytest.fail("no allocation before admission")

    monkeypatch.setattr(prep, "rebuild_native_time_axis", fail_grid)
    blocked = prep.prepare_signal(series.values, series.time, byte_limit=peak - 1, **params)
    assert blocked.quality == "byte_limit"
    assert prep.load_native_channel(fd, "tone", byte_limit=peak - 1).quality == "byte_limit"
    cancelled = prep.prepare_signal(series.values, series.time, cancel_check=lambda: True, **params)
    assert cancelled.status == "cancelled"
    assert budget.analysis_request_outstanding() == 0


def test_prepare_read_series_crops_before_mean_and_validity():
    t = np.array([0., .0025, .004, .020, .022, .025])
    series = read_signal(_source(t, values=np.array([1., 2., 3., np.nan, 5., 6.])), "tone")
    actual = prep.prepare_read_series(series, requested_range=(0., .004))
    assert actual.status == "ready", actual.reason
    assert actual.target_fs == 500
    np.testing.assert_array_equal(actual.values, [1., 2., 3.])
    np.testing.assert_array_equal(actual.original_time, t[:3])


def test_direct_rebuild_checks_grid_precision_and_shape():
    t = 1e16 + np.array([0., 2., 4., 8., 10.])
    prepared = prep.load_native_channel(_source(t), "tone")
    assert prepared.status == "rejected"
    assert "精度" in prepared.reason
    for values in (np.zeros((5, 1)), np.zeros(4)):
        assert prep.prepare_signal(values, t, intent="record_mean_rebuild").quality == "shape"


def test_bounded_gap_detection_agrees_with_small_axis():
    # Exercise the bounded scan above its normal crossover with integer ticks.
    t = np.arange(524300, dtype=float)
    t[-2:] += 7
    kept = prep.native_channel_clock(_source(t), "tone")
    assert kept.fs == (len(t) - 1) / t[-1]
    t[-1] += 8
    assert prep.native_channel_clock(_source(t), "tone").quality == "gap"


def test_preparation_uses_current_budget_and_releases_on_grid_error(monkeypatch):
    from mf4_analyzer.io.import_limits import budget_context, ImportLimits

    fd = _source(_stamps())
    nbytes = 16 * len(_stamps())
    with budget_context(ImportLimits(max_memory_bytes=nbytes, max_output_bytes=1)) as budget:
        assert prep.load_native_channel(fd, "tone").status == "ready"
        assert budget.analysis_request_outstanding() == 0

        def fail(*args):
            assert budget.analysis_request_outstanding() == nbytes
            raise ValueError("grid refused")

        monkeypatch.setattr(prep, "rebuild_native_time_axis", fail)
        assert prep.load_native_channel(fd, "tone").reason == "grid refused"
        assert budget.analysis_request_outstanding() == 0
