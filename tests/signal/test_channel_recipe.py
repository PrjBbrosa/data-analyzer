"""Owner tests for the shared channel-edit recipe evaluator."""
import math

import numpy as np
import pytest

from mf4_analyzer.signal.channel_recipe import (
    RecipeError,
    derive_from_dict,
    evaluate_derive,
    make_dual,
    make_expression,
    make_single,
    remove_from_dict,
)


def _table():
    time = np.array([0.0, 0.1, 0.2, 0.3])
    columns = {
        "speed": np.array([0.0, 1.0, 3.0, 6.0]),
        "torque": np.array([2.0, 2.0, 0.0, 4.0]),
    }

    def lookup(name):
        return columns[name]

    return time, lookup, columns


def test_single_recipes_match_independent_numpy():
    time, lookup, columns = _table()
    speed = columns["speed"]
    columns["signed"] = np.array([-2.0, 0.0, 1.5, -4.0])
    cases = {
        ("derivative", "speed"): (None, np.gradient(speed, time)),
        ("integral", "speed"): (
            None,
            np.concatenate((
                [0.0],
                np.cumsum(0.5 * (speed[1:] + speed[:-1]) * np.diff(time)),
            )),
        ),
        ("scale", "speed"): (2.5, speed * 2.5),
        ("offset", "speed"): (-1.0, speed - 1.0),
        ("moving_avg", "speed"): (3, np.convolve(speed, np.ones(3) / 3, mode="same")),
        ("abs", "signed"): (None, np.abs(columns["signed"])),
    }
    for (fn, src), (param, expected) in cases.items():
        entry = make_single(f"out_{fn}", "rpm", fn, src, param)
        got = evaluate_derive(entry, time, lookup)
        np.testing.assert_array_equal(got, expected)
        assert got.dtype == np.float64
        assert entry.to_dict()["fn"] == fn
        assert derive_from_dict(entry.to_dict()) == entry


def test_moving_avg_full_window_is_the_mean_and_nan_scale_is_preserved():
    time = np.array([0.0, 0.1, 0.2])
    columns = {"speed": np.array([1.0, 3.0, 5.0])}
    mean = evaluate_derive(
        make_single("wide", "", "moving_avg", "speed", 9), time, columns.__getitem__,
    )
    np.testing.assert_array_equal(mean, np.full(3, 3.0))
    columns["speed"] = np.array([1.0, np.nan, 5.0])
    scaled = evaluate_derive(
        make_single("scaled", "", "scale", "speed", 2.0), time, columns.__getitem__,
    )
    assert np.array_equal(scaled, columns["speed"] * 2.0, equal_nan=True)


def test_dual_recipes_match_independent_numpy_including_divide_by_zero():
    time, lookup, columns = _table()
    left, right = columns["speed"], columns["torque"]
    with np.errstate(divide="ignore", invalid="ignore"):
        divided = np.where(right != 0, left / right, 0.0)
    expected = {
        "add": left + right,
        "sub": left - right,
        "mul": left * right,
        "div": divided,
        "max": np.maximum(left, right),
        "min": np.minimum(left, right),
    }
    for fn, values in expected.items():
        entry = make_dual("out", "Nm", fn, "speed", "torque")
        np.testing.assert_array_equal(evaluate_derive(entry, time, lookup), values)


def test_expression_broadcast_and_all_invalid():
    time, lookup, _columns = _table()
    entry = make_expression("mag", "", "sqrt(A^2 + B^2) * 0.5", "speed", "torque")
    speed, torque = _table()[2]["speed"], _table()[2]["torque"]
    np.testing.assert_allclose(
        evaluate_derive(entry, time, lookup),
        np.sqrt(speed ** 2 + torque ** 2) * 0.5,
    )
    broken = make_expression("bad", "", "log(A)", "torque_zero", None)
    zero = {"torque_zero": np.zeros(4)}
    with pytest.raises(RecipeError) as exc:
        evaluate_derive(broken, time, zero.__getitem__)
    assert exc.value.code == "expression_all_invalid"


def test_rejects_length_mismatch_non_numeric_and_unknown_fields():
    time, lookup, columns = _table()
    columns["short"] = np.array([1.0, 2.0])
    entry = make_dual("out", "", "add", "speed", "short")
    with pytest.raises(RecipeError) as exc:
        evaluate_derive(entry, time, lookup)
    assert exc.value.code == "length_mismatch"

    columns["text"] = np.array(["a", "b", "c", "d"])
    with pytest.raises(RecipeError) as exc:
        evaluate_derive(make_single("out", "", "abs", "text", None), time, lookup)
    assert exc.value.code == "non_numeric"

    with pytest.raises(RecipeError) as exc:
        evaluate_derive(make_single("out", "", "derivative", "speed", None), None, lookup)
    assert exc.value.code == "time_unavailable"

    with pytest.raises(RecipeError):
        derive_from_dict({"op": "derive", "kind": "single", "name": "x", "unit": "", "fn": "scale", "src": "a"})
    with pytest.raises(RecipeError):
        derive_from_dict({
            "op": "derive", "kind": "dual", "name": "x", "unit": "",
            "fn": "add", "a": "a", "b": "b", "extra": 1,
        })
    with pytest.raises(RecipeError):
        remove_from_dict({"op": "remove", "names": "speed"})
    with pytest.raises(RecipeError):
        make_single("out", "", "moving_avg", "speed", 2)
    assert not math.isfinite(float("nan"))


def test_legacy_division_and_expression_round_trip_have_distinct_zero_semantics():
    lookup = {"x": [1., 4.], "y": [0., 2.]}.__getitem__
    dual = make_dual("ratio", "", "div", "x", "y")
    expr = make_expression("ratio", "", "A/B", "x", "y")
    for entry, expected in ((dual, [0., 2.]), (expr, [np.nan, 2.])):
        saved = entry.to_dict()
        assert derive_from_dict(saved) == entry
        assert "version" not in saved and "bindings" not in saved
        np.testing.assert_array_equal(evaluate_derive(saved, [0., 1.], lookup), expected)


@pytest.mark.parametrize("entry,inputs,expected", [
    (make_single("out", "", "abs", "x ", None), ("x ",), [90., 90.]),
    (make_dual("out", "", "add", "x ", " x"), ("x ", " x"), [110., 110.]),
    (make_expression("out", "", "(A+B)/2", "x ", " x"), ("x ", " x"), [55., 55.]),
])
def test_legacy_recipe_roundtrip_keeps_exact_column_keys(entry, inputs, expected):
    import json

    columns = {"x": [1., 2.], "x ": [90., 90.], " x": [20., 20.]}
    saved = json.loads(json.dumps(entry.to_dict()))
    restored = derive_from_dict(saved)
    assert restored.inputs() == inputs
    assert restored == entry
    np.testing.assert_array_equal(
        evaluate_derive(restored, [0., 1.], columns.__getitem__), expected,
    )


def test_remove_roundtrip_keeps_exact_column_keys():
    import json

    raw = {"op": "remove", "names": ["x ", " x", "x"]}
    restored = remove_from_dict(json.loads(json.dumps(raw)))
    assert restored.names == ("x ", " x", "x")
    assert restored.to_dict() == raw
    with pytest.raises(RecipeError):
        remove_from_dict({"op": "remove", "names": ["  "]})


@pytest.mark.parametrize("fn,expected", [
    ("add", [16., 24.]), ("avg", [4., 6.]), ("range", [6., 6.]),
    ("max", [7., 9.]), ("min", [1., 3.]), ("norm", np.sqrt([84., 164.])),
])
def test_shortcuts_use_variables_not_last_letter(fn, expected):
    from mf4_analyzer.signal.channel_recipe import expand_multi_expression
    from mf4_analyzer.signal.expression import CHANNEL_VARIABLES, check_channel_expression

    signals = dict(zip("ABDF", ([1, 3], [3, 5], [5, 7], [7, 9])))
    expr = expand_multi_expression(fn, signals)
    checked = check_channel_expression(expr, [0., 1.], signals, multi=True)
    np.testing.assert_allclose(checked.values, expected)
    full = expand_multi_expression(fn, CHANNEL_VARIABLES)
    assert check_channel_expression(full, [1.], dict.fromkeys(CHANNEL_VARIABLES, [1.]), multi=True).ok


def _multi_payload(native=False):
    row = {
        "op": "derive", "kind": "multi_expression", "version": 1,
        "name": "合加速度", "unit": "m/s²", "expr": "sqrt(A^2+B^2+c^2)",
        "bindings": [
            {"var": "A", "channel": "X", "origin": "column"},
            {"var": "B", "channel": "Y", "origin": "column"},
            {"var": "C", "channel": "Z", "origin": "derived"},
        ],
        "alignment": {"mode": "direct"},
    }
    if native:
        row["source_revision"] = "source-ver"
        for b in row["bindings"]:
            if b["origin"] == "column":
                b.update(origin="native", token="token-" + b["channel"])
            b.update(representation="physical", axis="slow" if b["var"] == "C" else "fast")
        row["alignment"] = {
            "mode": "cross_clock", "grid": {"kind": "input", "var": "C"},
            "methods": {"A": "linear", "B": "linear", "C": "zoh"},
        }
    return row


@pytest.mark.parametrize("native", [False, True])
def test_multi_roundtrip_is_immutable_and_evaluated_by_alias(native):
    import json

    payload = _multi_payload(native)
    saved = json.loads(json.dumps(payload))
    entry = derive_from_dict(payload)
    assert entry.inputs() == ("X", "Y", "Z")
    assert entry.summary() == saved["expr"]
    payload["bindings"][0]["channel"] = "wrong"
    entry.to_dict()["bindings"].clear()
    if native:
        payload["alignment"]["methods"]["A"] = "zoh"
        entry.to_dict()["alignment"]["grid"].clear()
    assert entry.to_dict() == saved
    assert derive_from_dict(saved) == entry
    lookup = {"A": [3., 0.], "B": [4., 0.], "C": [12., 5.]}.__getitem__
    np.testing.assert_array_equal(evaluate_derive(entry, [0., 1.], lookup), [13., 5.])


def test_multi_derived_alias_and_independent_axis():
    from dataclasses import replace
    from mf4_analyzer.signal.channel_recipe import make_multi_expression

    entry = make_multi_expression(
        "twice", "", "D*2",
        [{"var": "D", "origin": "derived", "channel": "shifted", "axis": "X+0.1",
          "representation": "physical"}], {"mode": "direct"},
    )
    assert entry.inputs() == ("shifted",)
    np.testing.assert_array_equal(evaluate_derive(entry, [1.], {"D": [3.]}.get), [6.])
    for state in (entry, replace(entry, apply_status="unapplied")):
        assert derive_from_dict(state.to_dict()) == state
    with pytest.raises(RecipeError) as exc:
        evaluate_derive(entry, [1.], {"D": [np.nan]}.get)
    assert exc.value.code == "expression_all_invalid"


@pytest.mark.parametrize("grid", [
    {"kind": "input", "var": "A"}, {"kind": "fixed", "step_s": 0.1}, {"kind": "fastest"},
])
def test_multi_accepts_distinct_methods_for_one_physical_input(grid):
    row = _multi_payload(True)
    row["bindings"][1] = dict(row["bindings"][0], var="B")
    row["alignment"]["grid"] = grid
    row["alignment"]["methods"]["B"] = "zoh"
    entry = derive_from_dict(row)
    assert entry.inputs() == ("X", "X", "Z")
    assert entry.to_dict() == row


@pytest.mark.parametrize("path,value", [
    (("version",), True), (("version",), 2), (("a",), "X"), (("cross_clock",), {}),
    (("source_revision",), None), (("expr",), "A+B"), (("expr",), "bad+C"),
    (("bindings",), []), (("bindings", 0, "var"), "B"), (("bindings", 0, "var"), "E"),
    (("bindings", 1, "representation"), "bad"), (("bindings", 2, "axis"), "fast"),
    (("bindings", 0, "token"), None), (("bindings", 1, "extra"), 0),
    (("bindings", 2, "token"), "not-native"), (("bindings", 0, "origin"), "column"),
    (("alignment",), {"mode": "direct"}), (("alignment", "mode"), "bad"),
    (("alignment", "grid", "var"), "D"), (("alignment", "grid", "step_s"), 1),
    (("alignment", "grid"), {"kind": "fixed", "step_s": 0}),
    (("alignment", "grid"), {"kind": "fixed", "step_s": np.nan}),
    (("alignment", "methods"), {"A": "linear"}), (("alignment", "methods", "C"), "bad"),
])
def test_multi_rejects_invalid_bindings_or_alignment(path, value):
    payload = _multi_payload(True)
    cursor = payload
    for key in path[:-1]:
        cursor = cursor[key]
    cursor[path[-1]] = value
    with pytest.raises(RecipeError):
        derive_from_dict(payload)


@pytest.mark.parametrize("field", ["channel", "token", "axis", "representation", "origin"])
def test_multi_missing_binding_fields_identify_variable_and_field(field):
    row = _multi_payload(native=True)
    del row["bindings"][1][field]
    with pytest.raises(RecipeError, match=f"B.*缺少.*{field}"):
        derive_from_dict(row)


def test_multi_binding_diagnostics_distinguish_missing_and_duplicate_alias():
    row = _multi_payload()
    row["bindings"].pop()
    with pytest.raises(RecipeError, match="缺少.*C"):
        derive_from_dict(row)
    row["bindings"].append(dict(row["bindings"][0]))
    with pytest.raises(RecipeError, match="重复.*A"):
        derive_from_dict(row)
