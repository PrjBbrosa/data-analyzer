"""Plan 2026-12-18 multichannel T1: pre-allocation bounds for Order and FRF.

The estimators share their planning formulas with the real computation
(``cot_output_orders`` / ``cot_angle_step`` are what ``compute`` calls;
FRF reuses ``plan_frf_request``).  These tests pin that sharing and measure
the real peak with ``tracemalloc`` (NumPy reports its buffers there), so the
bound must hold against what the analyzer actually allocates.
"""
from __future__ import annotations

import tracemalloc

import numpy as np
import pytest

from mf4_analyzer.signal.frf import (
    FrfParams, compute_frf, estimate_frf_working_set, frf_pair_input_bytes,
    plan_frf_request,
)
from mf4_analyzer.signal.order_cot import (
    COTOrderAnalyzer, COTParams, cot_output_order_count, cot_output_orders,
    estimate_cot_working_set,
)
from tests._helpers import multichannel_fixtures as fx


def _traced_peak(func):
    tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        base, _ = tracemalloc.get_traced_memory()
        result = func()
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return result, peak - base


@pytest.mark.parametrize("max_order,order_res", [
    (10.0, 0.05), (20.0, 0.1), (7.3, 0.07), (1.0, 0.3), (0.01, 0.05), (64.0, 1 / 3),
])
def test_order_count_matches_the_compute_grid(max_order, order_res):
    params = COTParams(max_order=max_order, order_res=order_res)
    assert cot_output_order_count(params) == len(
        cot_output_orders(params.order_res, params.max_order))


def _cot_case(name, *, variable=False):
    case = fx.variable_speed_order_case() if variable else fx.constant_speed_order_case()
    series = case.signals[name]
    rpm = np.interp(series.time, case.rpm.time, case.rpm.values)
    params = COTParams(samples_per_rev=64, nfft=512, max_order=10.0,
                       order_res=0.05, time_res=0.5, fs=series.fs)
    return series, rpm, params


@pytest.mark.parametrize("name,variable", [
    ("vib_60hz", False), ("vib_order3", True), ("vib_order5", True),
])
def test_cot_bound_covers_real_peak_and_matches_shapes(name, variable):
    series, rpm, params = _cot_case(name, variable=variable)
    duration = float(series.time[-1] - series.time[0])
    revolutions = max(float(np.max(rpm)), -float(np.min(rpm))) / 60.0 * duration
    bound = estimate_cot_working_set(series.time.size, revolutions=revolutions,
                                     duration_s=duration, params=params)
    result, peak = _traced_peak(
        lambda: COTOrderAnalyzer.compute(series.values, rpm, series.time, params))

    assert bound.orders == result.orders.size
    assert bound.frames >= result.amplitude.shape[0]
    assert bound.angle_samples >= result.metadata["angle_samples"]
    assert bound.peak_bytes >= peak
    # Conservative, not absurd: within 4x of what compute really allocated.
    assert bound.peak_bytes <= 4 * peak


def test_cot_exact_revolutions_reproduce_angle_sample_count():
    series, rpm, params = _cot_case("vib_60hz")
    result = COTOrderAnalyzer.compute(series.values, rpm, series.time, params)
    exact = estimate_cot_working_set(
        series.time.size, revolutions=result.metadata["theta_max_rev"],
        duration_s=float(series.time[-1] - series.time[0]), params=params,
    )
    assert exact.angle_samples == result.metadata["angle_samples"]


def test_cot_extreme_order_resolution_is_sized_without_allocating():
    params = COTParams(max_order=100.0, order_res=1e-9)
    bound = estimate_cot_working_set(10_000_000, revolutions=1e6, duration_s=3600.0,
                                     params=params)
    assert bound.orders == pytest.approx(1e11, rel=1e-6)
    assert bound.peak_bytes > 1 << 40


@pytest.mark.parametrize("kwargs", [
    {"n_samples": -1, "revolutions": 1.0, "duration_s": 1.0},
    {"n_samples": 10, "revolutions": float("nan"), "duration_s": 1.0},
    {"n_samples": 10, "revolutions": 1.0, "duration_s": -1.0},
])
def test_cot_estimate_refuses_invalid_sizes(kwargs):
    n = kwargs.pop("n_samples")
    with pytest.raises(ValueError):
        estimate_cot_working_set(n, params=COTParams(), **kwargs)


def test_cot_empty_input_is_a_small_finite_bound():
    bound = estimate_cot_working_set(0, revolutions=0.0, duration_s=0.0, params=COTParams())
    assert bound.angle_samples == 0
    assert bound.frames == 1
    assert 0 < bound.peak_bytes < 1 << 20


@pytest.mark.parametrize("factory,output", [
    (fx.frf_broadband_case, "resp_2f"),
    (fx.frf_broadband_case, "resp_delay"),
    (fx.frf_other_grid_case, "resp_2f"),
])
def test_frf_bound_covers_real_peak_and_uses_the_shared_plan(factory, output):
    case = factory()
    out = case.outputs[output]
    params = FrfParams(t_win_s=fx.FRF_T_WIN_S)
    plan = plan_frf_request(n_samples=case.input.values.size, fs=case.fs, params=params)
    bound = estimate_frf_working_set(plan, n_samples=case.input.values.size)
    result, peak = _traced_peak(lambda: compute_frf(
        case.input.values, out.values, fs=case.fs, params=params,
        input_time=case.input.time, output_time=out.time,
    ))
    assert plan.segments == result.effective.segments
    assert plan.frequency_bins == result.frequencies.size
    assert bound >= peak
    assert bound <= 4 * peak
    assert frf_pair_input_bytes(case.input.values.size) == 4 * case.input.values.nbytes


def test_frf_estimate_requires_a_validated_plan():
    with pytest.raises(TypeError):
        estimate_frf_working_set({"segments": 2}, n_samples=10)
    plan = plan_frf_request(n_samples=4096, fs=1024.0, params=FrfParams(t_win_s=1.0))
    with pytest.raises(ValueError):
        estimate_frf_working_set(plan, n_samples=-1)
