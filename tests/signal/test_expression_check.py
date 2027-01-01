"""Full-data checks share the production expression evaluator."""
import numpy as np
import pytest

from mf4_analyzer.signal.expression import (
    ExpressionError, check_channel_expression, evaluate,
)


def test_check_reports_partial_invalid_and_preserves_values():
    t = np.array([2., 3., 4.])
    a = np.array([1., 2., 3.])
    b = np.array([1., 0., np.nan])
    result = check_channel_expression("A / B", t, {"A": a, "B": b})
    assert not result.ok and result.can_create
    assert result.invalid_count == 2
    assert result.first_invalid_index == 1
    assert result.first_invalid_time == 3.
    assert result.input_invalid_counts == {"B": 1}
    np.testing.assert_allclose(result.values, evaluate("A / B", {"A": a, "B": b}, size=3))


@pytest.mark.parametrize("expr,expected", [
    ("mean(A)", [2., 2., 2.]), ("cumsum(A)", [1., 3., 6.]),
    ("（a × 2）", [2., 4., 6.]), ("time + A", [3., 5., 7.]),
    ("42", [42., 42., 42.]),
])
def test_check_uses_whole_signal_and_normalization(expr, expected):
    result = check_channel_expression(expr, [2, 3, 4], {"A": [1, 2, 3]})
    assert result.ok and result.can_create
    np.testing.assert_allclose(result.values, expected)


def test_unused_channel_is_not_validated():
    result = check_channel_expression("A", [0., 1.], {"A": [2, 3], "B": ["bad"]})
    assert result.ok


def test_all_invalid_cannot_create():
    result = check_channel_expression("sqrt(-abs(A))", [0., 1.], {"A": [1, 2]})
    assert not result.ok and not result.can_create
    assert result.invalid_count == 2


@pytest.mark.parametrize("expr,t,channels,match", [
    ("A", [], {"A": []}, "为空"),
    ("A", [[0, 1]], {"A": [1, 2]}, "一维"),
    ("A", [0, np.nan], {"A": [1, 2]}, "时间"),
    ("A", [0, 1], {}, "通道A"),
    ("A", [0, 1], {"A": [1]}, "长度"),
    ("A", [0, 1], {"A": [[1, 2]]}, "一维"),
    ("A", [0, 1], {"A": ["a", "b"]}, "数值"),
    ("A", [0, 1], {"A": [1+2j, 2]}, "实数"),
    ("A + C", [0, 1], {"A": [1, 2]}, "未知变量"),
    ("clip(A)", [0, 1], {"A": [1, 2]}, "参数"),
    ("A[0]", [0, 1], {"A": [1, 2]}, "语法"),
])
def test_invalid_inputs_are_actionable(expr, t, channels, match):
    with pytest.raises(ExpressionError, match=match):
        check_channel_expression(expr, t, channels)


def test_single_sample_and_masked_missing_input():
    result = check_channel_expression("where(A > 0, A, 0)", [3.], {"A": [np.nan]})
    assert result.ok and result.input_invalid_counts == {"A": 1}
    assert result.values.tolist() == [0.]


def test_numpy_out_argument_is_not_an_expression_feature():
    a = np.array([1., 4.])
    b = np.array([8., 9.])
    with pytest.raises(ExpressionError, match="参数"):
        evaluate("sqrt(A, B)", {"A": a, "B": b})
    np.testing.assert_array_equal(b, [8, 9])


def test_numeric_domain_value_error_is_actionable():
    with pytest.raises(ExpressionError):
        check_channel_expression("2^-1", [0.], {})


def test_multi_uses_only_referenced_inputs_and_masks_missing_values():
    a = np.array([False, True, False])
    c = np.array([np.inf, 2., 3.])
    d = np.array([1., np.nan, 4.])
    for v in (a, c, d):
        v.setflags(write=False)
    inputs = {"A": a, "B": ["unused"], "C": c, "D": d}
    result = check_channel_expression("where(a,c,D)", [0., 0.5, 1.], inputs, multi=True)
    np.testing.assert_array_equal(result.values, [np.nan, np.nan, 4.])
    assert result.values.dtype == np.float64
    assert result.input_invalid_counts == {"C": 1, "D": 1}
    assert result.first_invalid_time == 0. and result.invalid_count == 2
    assert result.can_create
    assert np.isposinf(c[0])
    assert not check_channel_expression("min(C)", [0., 0.5, 1.], inputs, multi=True).can_create


@pytest.mark.parametrize("values,match", [
    ([2**53 + 1], "精确"), (["1.2"], "数值"), ([[1]], "一维"),
    ([2j], "实数"), ([1, 2], "长度"),
])
def test_multi_checks_before_coercion(values, match):
    with pytest.raises(ExpressionError, match="C.*" + match):
        check_channel_expression("C", [0.], {"C": values}, multi=True)


def test_multi_single_sample_and_invalid_time():
    result = check_channel_expression("mean(d)", [1.], {"D": [2**54]}, multi=True)
    np.testing.assert_array_equal(result.values, [float(2**54)])
    for time in ([np.inf], [2**53 + 1], [], [True]):
        with pytest.raises(ExpressionError, match="时间"):
            check_channel_expression("D", time, {"D": [1.]}, multi=True)
    with pytest.raises(ExpressionError, match="参数"):
        check_channel_expression("mean(A,B,C)", [1.], dict.fromkeys("ABC", [1.]), multi=True)


def test_existing_three_argument_checker_accepts_bound_additional_aliases():
    checked = check_channel_expression("A+c+Z", [1.], {"A": [1], "C": [2], "Z": [3]})
    np.testing.assert_array_equal(checked.values, [6.])
    with pytest.raises(ExpressionError, match="C"):
        check_channel_expression("C+D", [1.], {"D": [1]})


@pytest.mark.parametrize("expr,expected", [
    ("C*2^64", [float(2**64), -float(2**64)]),
    ("C*2^63", [float(2**63), -float(2**63)]),
    ("C*(10000000000*10000000000)", [1.e20, -1.e20]),
    ("C*2^-1", [.5, -.5]),
])
def test_multi_constant_arithmetic_uses_float64_before_combining_with_channels(expr, expected):
    result = check_channel_expression(expr, [0., 1.], {"C": [1, -1]}, multi=True)
    assert result.ok
    np.testing.assert_array_equal(result.values, expected)


@pytest.mark.parametrize("expr", ["C+1//0", "C+1%0"])
def test_multi_constant_zero_divisor_does_not_create_a_valid_channel(expr):
    result = check_channel_expression(expr, [0., 1.], {"C": [1, -1]}, multi=True)
    assert not result.can_create and result.invalid_count == 2
    assert np.isnan(result.values).all()


def test_multi_round_preserves_integer_precision_argument():
    source = {"C": [12.346, -17.654]}
    for digits, expected in (("2", [12.35, -17.65]), ("-1", [10., -20.]),
                             ("1+1", [12.35, -17.65])):
        result = check_channel_expression(f"round(C,{digits})", [0., 1.], source, multi=True)
        np.testing.assert_array_equal(result.values, expected)
    with pytest.raises(ExpressionError, match="参数"):
        check_channel_expression("round(C,1.5)", [0., 1.], source, multi=True)


def test_legacy_preserve_gaps_does_not_change_arithmetic_or_default_masking():
    t = [0., 1.]
    inputs = {"A": [np.nan, 2.], "B": [np.nan, 4.]}
    expr = "where(A>0,B,0)"
    normal = check_channel_expression(expr, t, inputs)
    preserved = check_channel_expression(expr, t, inputs, preserve_gaps=True)
    np.testing.assert_array_equal(normal.values, [0., 4.])
    np.testing.assert_array_equal(preserved.values, [np.nan, 4.])
    assert preserved.invalid_count == 1 and preserved.first_invalid_time == 0.
    with pytest.raises(ExpressionError):
        check_channel_expression("A*2^-1", t, inputs, preserve_gaps=True)


def test_multi_rejects_integer_literal_that_would_round_before_evaluation():
    with pytest.raises(ExpressionError, match="精确"):
        check_channel_expression("C - 9007199254740993", [0.], {"C": [2**53]})
