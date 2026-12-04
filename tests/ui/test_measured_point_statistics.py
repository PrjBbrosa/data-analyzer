"""Statistics on v2 MF4 shared-axis curves use measured points only (Plan T4).

Spec: docs/analyzer/specs/2026-12-04-mf4-shared-axis-value-preserving-alignment-spec.md §6.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from mf4_analyzer.io.file_data import FileData
from mf4_analyzer.io.sample_origin import SampleOrigin, SampleOriginTable
from mf4_analyzer.ui.measured_points import (
    NO_MEASURED_POINTS,
    measured_row_mask,
    measured_statistics,
)


def _pg_canvas(qapp):
    from PyQt5.QtCore import QCoreApplication

    from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

    canvas = TimeDomainCanvasPG()
    canvas.resize(640, 360)
    canvas.show()
    QCoreApplication.processEvents()
    return canvas


# Shared axis 0..0.9 s; measured rows 0, 3, 6, 9. Rows between are
# interpolated and deliberately carry a value (100) no real sample has.
_T = np.arange(10) * 0.1
_Y = np.array([1.0, 100.0, 100.0, 4.0, 100.0, 100.0, -2.0, 100.0, 100.0, 3.0])
_MEASURED = np.zeros(10, dtype=bool)
_MEASURED[[0, 3, 6, 9]] = True


def test_measured_statistics_ignore_interpolated_rows():
    stats = measured_statistics(_T, _Y, _MEASURED)
    real = _Y[_MEASURED]
    assert stats["valid_count"] == 4
    assert stats["min"] == -2.0
    assert stats["max"] == 4.0
    assert stats["mean"] == pytest.approx(np.mean(real))
    assert stats["rms"] == pytest.approx(np.sqrt(np.mean(real ** 2)))
    assert stats["std"] == pytest.approx(np.std(real))
    assert stats["p2p"] == pytest.approx(6.0)
    assert stats["weighting"] == "测量点"
    windowed = measured_statistics(_T, _Y, _MEASURED, (0.05, 0.25))
    assert windowed["valid_count"] == 0


def _fd():
    frame = pd.DataFrame({"Time": _T, "a": _Y, "b": _Y})
    table = SampleOriginTable("shared-rate-snap-v2", 10, {
        "a": SampleOrigin(
            axis_length=10,
            slots=np.array([0, 3, 6, 9], dtype=np.int32),
            offset_s=np.zeros(4, dtype=np.float32),
        ),
        "b": SampleOrigin(axis_length=10),
    })
    return FileData(
        "c1.mf4", frame, ["Time", "a", "b"], {"a": "Nm", "b": "Nm"},
        source_metadata={"source_kind": "mdf", "time_column": "Time"},
        sample_origin=table,
    )


def test_row_mask_follows_range_and_finite_slicing():
    fd = _fd()
    assert measured_row_mask(fd, "b") is None  # identity keeps today's path
    assert measured_row_mask(fd, "Time") is None
    full = measured_row_mask(fd, "a")
    assert full.tolist() == _MEASURED.tolist()
    in_range = _T >= 0.25
    finite = np.ones(int(in_range.sum()), dtype=bool)
    finite[0] = False
    sliced = measured_row_mask(fd, "a", row_mask=in_range, finite_mask=finite)
    assert sliced.tolist() == _MEASURED[in_range][finite].tolist()


def test_canvas_statistics_use_measured_rows_only(qapp):
    canvas = _pg_canvas(qapp)
    canvas.plot_channels([
        ("a", True, _T, _Y, "#00b894", "Nm", "f1", {"measured_rows": _MEASURED}),
        ("plain", True, _T, _Y, "#e17055", "Nm", "f1"),
    ])
    stats = canvas.get_statistics()
    assert stats["a"]["max"] == 4.0
    assert stats["a"]["min"] == -2.0
    assert stats["a"]["valid_count"] == 4
    # No origin: unchanged legacy statistics over every row.
    assert stats["plain"]["max"] == 100.0
    assert "valid_count" not in stats["plain"]
    ranged = canvas.get_statistics(time_range=(0.25, 0.65))
    assert ranged["a"]["max"] == 4.0 and ranged["a"]["min"] == -2.0
    assert "a" not in canvas.get_statistics(time_range=(0.05, 0.25))


def test_dual_cursor_interval_uses_measured_points(qapp):
    canvas = _pg_canvas(qapp)
    canvas.plot_channels([
        ("a", True, _T, _Y, "#00b894", "Nm", "f1", {"measured_rows": _MEASURED}),
    ])
    (row,) = canvas.evaluate_dual_cursor(0.0, 0.65)
    assert row.max_value == 4.0
    assert row.min_value == -2.0
    assert row.avg_value == pytest.approx(np.mean([1.0, 4.0, -2.0]))

    (empty,) = canvas.evaluate_dual_cursor(0.1, 0.25)
    assert empty.min_value is None
    assert empty.max_value is None
    assert empty.avg_value is None
    assert NO_MEASURED_POINTS in empty.diagnostic


def test_window_stats_strip_uses_measured_points(qapp, qtbot, monkeypatch):
    from mf4_analyzer.io import signal_access
    from mf4_analyzer.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    fd = _fd()
    monkeypatch.setattr(window.channel_list, "get_file_data", lambda fid: fd)
    monkeypatch.setattr(
        signal_access, "channel_in_source",
        lambda _fd, channel: channel in fd.channels,
    )
    stats = window._build_time_statistics(
        [("f1", "a", "#000"), ("f1", "b", "#111")], False, 0.0, 0.0,
    )
    a = stats[fd.get_prefixed_channel("a")]
    b = stats[fd.get_prefixed_channel("b")]
    assert a["max"] == 4.0 and a["min"] == -2.0 and a["unit"] == "Nm"
    assert b["max"] == 100.0  # identity origin: every row is measured
    ranged = window._build_time_statistics(
        [("f1", "a", "#000")], True, 0.05, 0.25,
    )
    assert ranged == {}
