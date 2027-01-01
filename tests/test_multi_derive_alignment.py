"""Hand-computed contracts for multi-expression rasters (spec A6/A7)."""
import numpy as np
import pytest

from mf4_analyzer.io import native_derive_alignment as alignment
from mf4_analyzer.io.native_signal_store import SamplingFacts, build_segments
from mf4_analyzer.io.signal_access import SignalSeries
from mf4_analyzer.signal.channel_recipe import RecipeError


def _signal(axis, times, values=None, *, invalid=None, unit="s"):
    times = np.asarray(times)
    return SignalSeries(
        time=times, values=times if values is None else np.asarray(values),
        validity=None if invalid is None else np.asarray(invalid, dtype=bool),
        segments=build_segments(times), unit="Nm",
        sampling=SamplingFacts("unknown", None, "time", unit, axis),
        revision="r", physical_key=axis, public_name=axis, representation="physical",
        source_id="source", index_start=0, index_stop=len(times), sample_index=None, axis_id=axis,
    )


def _inputs():
    # Deliberately scramble the A/C cadence tie to prove deterministic selection.
    return {
        "C": _signal("c", [.25, .75], [10, 20], unit=""),
        "A": _signal("a", [0, .5, 1], [0., 5., 10.]),
        "B": _signal("b", [0., 1.], [2, 6]),
    }


def _align(inputs, grid=None, *, limit=1024 * 1024, **kwargs):
    intent = {
        "mode": "cross_clock", "grid": grid or {"kind": "fastest"},
        "methods": {k: "zoh" if k == "B" else "linear" for k in inputs},
    }
    return alignment.align_multi_clock(inputs, intent, limit, **kwargs)


@pytest.mark.parametrize("grid,chosen,times,values", [
    ({"kind": "fastest"}, "A", [.5], [22.]),
    ({"kind": "input", "var": "C"}, "C", [.25, .75], [14.5, 29.5]),
    ({"kind": "fixed", "step_s": .25}, None, [.25, .5, .75], [14.5, 22., 29.5]),
])
def test_three_clock_sample_points_and_values(grid, chosen, times, values):
    inputs = _inputs()
    out = _align(inputs, grid)
    assert out.grid_var == chosen
    np.testing.assert_array_equal(out.time, times)
    np.testing.assert_array_equal(sum(out.channels.values()), values)
    assert [(s.start, s.stop) for s in out.segments] == [(0, len(times))]
    expected = (inputs[chosen].sampling if chosen else
                SamplingFacts("known", 4., "time", "s", "explicit_fixed_step"))
    assert out.sampling == expected
    for buf in (out.time, *out.channels.values()):
        assert buf.dtype == np.float64 and not buf.flags.writeable
        assert all(not np.shares_memory(buf, s.values) for s in inputs.values())
    assert all(s.values.flags.writeable for s in inputs.values())


def test_clock_without_a_common_sample_does_not_extrapolate():
    with pytest.raises(RecipeError, match="cross_clock_empty"):
        _align(_inputs(), {"kind": "input", "var": "B"})
    with pytest.raises(RecipeError, match="cross_clock_empty"):
        _align(dict(_inputs(), D=_signal("later", [1, 2])))


def test_same_axis_and_repeated_binding_still_respect_each_method():
    signal = _signal("ab", [0, 1], [0., 8.])
    out = _align({"A": signal, "B": signal, "C": _signal("c", [0, .25, 1])})
    np.testing.assert_array_equal(out.time, [0., .25, 1.])
    np.testing.assert_array_equal(out.channels["A"], [0., 2., 8.])
    np.testing.assert_array_equal(out.channels["B"], [0., 0., 8.])
    with pytest.raises(RecipeError, match="identity_unresolved"):
        _align({"A": signal, "B": _signal("ab", [0, 2]), "C": _signal("c", [0, .25, 1])})


def test_mixed_validity_duplicates_and_gaps_keep_segments_even_with_sparse_grid():
    inp = {
        "A": _signal("ab", np.arange(26.)),
        "B": _signal("ab", np.arange(26.), invalid=np.arange(26) == 2),
        "C": _signal("c", [0, 1, 2, 3, 4, 4, 5, 6, 22, 23, 24, 25]),
        "D": _signal("d", [0, 12, 23, 24, 25], [1., 1., 2., np.nan, 4.]),
    }
    out = _align(inp, {"kind": "input", "var": "C"})
    np.testing.assert_array_equal(out.time, [0, 1, 3, 5, 6, 22, 23, 25])
    assert [(s.start, s.stop) for s in out.segments] == [(0, 2), (2, 3), (3, 5), (5, 7), (7, 8)]


def test_fixed_grid_retains_one_phase_after_breaks_with_simultaneous_run_ends():
    inputs = {
        "A": _signal("a", [0., 4.]),
        "B": _signal("b", [.25, 1., 1.25, 1.6, 3.9], [1., 1., np.nan, 2., 2.]),
        "C": _signal("c", [0., 1., np.nan, 1.5, 3.7]),
    }
    out = _align(inputs, {"kind": "fixed", "step_s": .5})
    np.testing.assert_array_equal(out.time, [.25, .75, 1.75, 2.25, 2.75, 3.25])
    assert [(s.start, s.stop) for s in out.segments] == [(0, 2), (2, 6)]


@pytest.mark.parametrize("times", [[10., 10.1], [.2, .3], [.7, .8], [.7, .8, .9]])
def test_fixed_grid_at_nonzero_origin_keeps_closed_end_and_zoh_transitions(times):
    states = np.arange(len(times)) + 1
    inputs = {"A": _signal("a", [times[0], times[-1]]),
              "B": _signal("b", times, states)}
    out = _align(inputs, {"kind": "fixed", "step_s": .1})
    np.testing.assert_array_equal(out.time, times)
    np.testing.assert_array_equal(out.channels["B"], states)


def test_fixed_grid_keeps_later_singleton_on_phase_without_rounding_in_a_neighbor():
    inputs = {"A": _signal("a", [10., 10.3]),
              "B": _signal("b", [10., 10.05, 10.1, 10.15, 10.200001],
                           [1., np.nan, 2., np.nan, 3.])}
    out = _align(inputs, {"kind": "fixed", "step_s": .1})
    np.testing.assert_array_equal(out.time, [10., 10.1])
    np.testing.assert_array_equal(out.channels["B"], [1., 2.])
    assert [(s.start, s.stop) for s in out.segments] == [(0, 1), (1, 2)]


def test_fixed_grid_does_not_move_a_future_zoh_change_earlier():
    inputs = {"A": _signal("a", [.7, 1.]),
              "B": _signal("b", [.7, np.nextafter(.8, np.inf), 1.], [1., 2., 3.])}
    out = _align(inputs, {"kind": "fixed", "step_s": .1})
    np.testing.assert_array_equal(out.channels["B"], [1., 1., 2., 3.])


def test_fastest_uses_only_adjacent_records_in_the_same_valid_run():
    inputs = {
        "A": _signal("a", [0., .125, .25, .375, .5, .625, 1.125, 1.625],
                     [np.nan] * 5 + [5., 6., 7.]),
        "C": _signal("c", [.625, .875, 1.125, 1.375, 1.625]),
    }
    out = _align(inputs)
    assert out.grid_var == "C"
    np.testing.assert_array_equal(out.time, inputs["C"].time)
    np.testing.assert_array_equal(out.channels["A"], [5., 5.5, 6., 6.5, 7.])


def test_fastest_rejects_only_isolated_points_after_mask_and_duplicate_exclusion():
    inputs = {"A": _signal("a", [0., .5, 1.], invalid=[False, True, False]),
              "C": _signal("c", [0., .25, .25, 1.])}
    with pytest.raises(RecipeError, match="cross_clock_cadence"):
        _align(inputs)
    out = _align(inputs, {"kind": "input", "var": "C"})
    np.testing.assert_array_equal(out.time, [0., 1.])


def test_unknown_fastest_needs_an_explicit_clock_but_singletons_are_valid():
    inputs = {name: _signal(name, [1.]) for name in "ABC"}
    with pytest.raises(RecipeError, match="cross_clock_cadence"):
        _align(inputs)
    for grid in ({"kind": "input", "var": "B"}, {"kind": "fixed", "step_s": .1}):
        np.testing.assert_array_equal(_align(inputs, grid).time, [1.])


@pytest.mark.parametrize("series,reason", [
    (_signal("d", [0., 2., 1., 3.]), "cross_clock_reset"),
    (_signal("d", [0., 1.], unit="ms"), "time_unavailable"),
    (_signal("d", [0., 1.], [1 + 2j, 0]), "non_numeric"),
    (_signal("d", [0., 1.], [2**53 + 1, 1]), "integer_precision"),
    (_signal("d", [0., 1.], [1]), "length_mismatch"),
    (_signal("d", [0., 1.], [[1], [2]]), "length_mismatch"),
    (_signal("d", [0., 1.], invalid=[1]), "length_mismatch"),
    (_signal("d", []), "cross_clock_empty"),
    (_signal("d", [0., 1.], [np.nan, np.inf]), "cross_clock_empty"),
])
def test_rejects_ambiguous_or_unusable_records(series, reason):
    with pytest.raises(RecipeError, match=reason):
        _align(dict(_inputs(), D=series))


@pytest.mark.parametrize("step", [0, -1, np.inf, np.nan, 1.e-320, 1.e-19])
def test_rejects_invalid_or_unresolvable_step(step):
    with pytest.raises(RecipeError, match="cross_clock_step"):
        _align(_inputs(), {"kind": "fixed", "step_s": step})


def test_full_variable_set_count_and_workspace_are_charged_before_allocation(monkeypatch):
    inputs = {name: _signal(name, [0., 1.]) for name in "ABCDFGHIJKLMNOPQRSUVWXYZ"}
    grid = {"kind": "fixed", "step_s": .001}
    out = _align(inputs, grid)
    assert len(out.channels) == 24 and len(out.time) == 1001
    for var, values in out.channels.items():
        np.testing.assert_allclose(values, np.floor(out.time) if var == "B" else out.time)

    def deny_grid(*args, **kwargs):
        pytest.fail("allocated target array before budget admission")

    monkeypatch.setattr(alignment.np, "empty", deny_grid)
    with pytest.raises(RecipeError, match="byte_limit"):
        _align(inputs, grid, limit=150_000)
    with pytest.raises(RecipeError, match="byte_limit"):
        _align(_inputs(), grid, limit=150_000, workspace_copies=64)
    with pytest.raises(RecipeError, match="byte_limit"):
        _align(inputs, {"kind": "fixed", "step_s": 1.e-16})


def test_input_preflight_rejects_before_large_temporary_arrays(monkeypatch):
    inp = dict(_inputs(), D=_signal("d", np.arange(1000.)))
    monkeypatch.setattr(alignment, "_valid_runs", lambda *a, **k: pytest.fail("copied input"))
    with pytest.raises(RecipeError, match="byte_limit"):
        _align(inp, limit=1024)
