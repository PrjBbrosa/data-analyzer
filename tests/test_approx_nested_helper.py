"""Guards the nested-approx helper that replaced pytest<9.2 nested approx."""
import pytest

from tests._helpers.approx_nested import approx_nested


def test_matches_within_tolerance_across_list_and_tuple():
    assert [(1.0, 2.0), (3.0, 4.0)] == approx_nested([[1.0, 2.0 + 1e-9], (3.0, 4.0)])
    assert (0.0, 9.6, [0.0, 4.8, 9.6]) == approx_nested((0.0, 9.6, (0.0, 4.8, 9.6 + 1e-10)))


def test_rejects_value_and_shape_mismatches():
    assert [(1.0, 2.0)] != approx_nested([(1.0, 2.1)])
    assert [(1.0, 2.0)] != approx_nested([(1.0, 2.0), (3.0, 4.0)])
    assert [(1.0, 2.0, 3.0)] != approx_nested([(1.0, 2.0), (3.0,)])
    assert [1.0, 2.0] != approx_nested([(1.0, 2.0)])


def test_forwards_tolerances():
    assert [(1.0, 1.05)] == approx_nested([(1.0, 1.0)], abs=0.1)
    assert [(1.0, 1.05)] != approx_nested([(1.0, 1.0)], rel=1e-12, abs=1e-12)


def test_plain_pytest_approx_still_rejects_nesting():
    """If this starts passing, pytest relaxed the rule and the helper can go."""
    with pytest.raises(TypeError, match="nested"):
        assert [(1.0, 2.0)] == pytest.approx([(1.0, 2.0)])
