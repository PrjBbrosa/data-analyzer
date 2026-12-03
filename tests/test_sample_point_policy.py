"""Spec 2026-12-04 §3: one gate decides which sources draw sample points."""
from __future__ import annotations

import subprocess
import sys
from types import SimpleNamespace

import pytest

from mf4_analyzer.ui.sample_point_policy import (
    SAMPLE_POINT_SOURCES,
    sample_points_supported,
)


def _fd(meta):
    return SimpleNamespace(source_metadata=meta)


def test_native_mdf_is_the_only_supported_source():
    assert SAMPLE_POINT_SOURCES == frozenset({("mdf", "native")})
    assert sample_points_supported(_fd({"source_kind": "mdf", "layout": "native"}))
    assert sample_points_supported(_fd({
        "source_kind": "mdf", "layout": "native", "unsupported_channels": [],
    }))


@pytest.mark.parametrize("meta", [
    {"source_kind": "mdf"},                       # legacy MF4, common axis
    {"source_kind": "mdf", "layout": "legacy"},
    {"source_kind": "blf"},
    {"source_kind": "csv"},
    {"source_kind": "wwt", "layout": "native"},
    {},
    None,
    "mdf/native",
], ids=["legacy-mf4", "legacy-layout", "blf", "csv", "wwt", "empty", "none", "not-a-dict"])
def test_everything_else_is_unsupported(meta):
    assert sample_points_supported(_fd(meta)) is False


def test_missing_metadata_attribute_is_unsupported():
    assert sample_points_supported(object()) is False
    assert sample_points_supported(None) is False


def test_policy_does_not_import_qt():
    code = (
        "import sys; import mf4_analyzer.ui.sample_point_policy; "
        "bad = [m for m in sys.modules if m.startswith('PyQt5')]; "
        "print(bad); sys.exit(1 if bad else 0)"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
