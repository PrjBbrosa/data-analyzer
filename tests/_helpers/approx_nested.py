"""Nested ``pytest.approx`` for lists/tuples of numbers.

pytest 9.2 rejects nested data in ``approx`` (``TypeError: pytest.approx() does
not support nested data structures``). ``approx_nested`` keeps the old
``actual == approx(expected)`` assertion shape: the two structures must have
the same nesting and lengths, and the flattened leaves are compared by one
plain ``pytest.approx`` with the caller's tolerances.
"""
from __future__ import annotations

import pytest


def _flatten(value, leaves):
    """Append numeric leaves to ``leaves``; return the nesting shape.

    Lists and tuples are interchangeable (``get_ylim()`` may return either),
    but nesting and every length must match.
    """
    if isinstance(value, (list, tuple)):
        return tuple(_flatten(item, leaves) for item in value)
    leaves.append(value)
    return None


class _NestedApprox:
    def __init__(self, expected, tolerances):
        self.expected = expected
        self._leaves = []
        self._shape = _flatten(expected, self._leaves)
        self._approx = pytest.approx(self._leaves, **tolerances)

    def __eq__(self, actual):
        leaves = []
        shape = _flatten(actual, leaves)
        return shape == self._shape and leaves == self._approx

    def __ne__(self, actual):
        return not self == actual

    __hash__ = None

    def __repr__(self):
        return f"approx_nested({self.expected!r})"


def approx_nested(expected, **tolerances):
    """``pytest.approx`` that accepts lists/tuples nested to any depth."""
    return _NestedApprox(expected, tolerances)
