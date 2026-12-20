"""Time-domain remark snapshot / restore (View overlay persistence Task 2)."""

from __future__ import annotations

import math

import numpy as np
import pytest
from PyQt5.QtCore import QCoreApplication, QPointF


def _pg_canvas(qapp):
    from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

    canvas = TimeDomainCanvasPG()
    canvas.resize(640, 360)
    canvas.show()
    QCoreApplication.processEvents()
    return canvas


def _speed_rows(t=None, sig=None, *, fid="fid-1"):
    if t is None:
        t = np.asarray([0.0, 0.5, 1.0], dtype=np.float64)
    if sig is None:
        sig = np.asarray([10.0, 20.0, 30.0], dtype=np.float64)
    return [("speed", True, t, sig, "#1769e0", "rpm", fid)]


def _viewport_point_for_data(canvas, handle, x, y=None):
    vb = handle.view_box
    assert vb is not None
    if y is None:
        _x_range, y_range = vb.viewRange()
        y = (float(y_range[0]) + float(y_range[1])) / 2.0
    scene_pos = vb.mapViewToScene(QPointF(float(x), float(y)))
    return canvas._glw.mapFromScene(scene_pos)


def _plot_speed(canvas, rows=None):
    rows = _speed_rows() if rows is None else rows
    canvas.plot_channels(rows, mode="subplot")
    QCoreApplication.processEvents()
    return rows


def _add_remark_on_speed(canvas, x=0.5, y=20.0):
    handle = canvas.axes_list[0]
    point = _viewport_point_for_data(canvas, handle, x, y)
    canvas._annotations._add_remark(point)
    assert canvas.remark_count() >= 1


def test_add_remark_snapshot_has_source_and_finite_xy(qapp):
    canvas = _pg_canvas(qapp)
    _plot_speed(canvas)
    _add_remark_on_speed(canvas)

    snap = canvas.snapshot_remarks()
    assert len(snap) == 1
    item = snap[0]
    assert item["source"] == ["fid-1", "speed"]
    assert isinstance(item["source"], list)
    assert math.isfinite(item["x"])
    assert math.isfinite(item["y"])
    assert math.isfinite(item["label_dx"])
    assert math.isfinite(item["label_dy"])


def test_clear_drops_projection_but_keeps_intent(qapp):
    canvas = _pg_canvas(qapp)
    _plot_speed(canvas)
    _add_remark_on_speed(canvas)
    assert canvas._annotations.remarks
    snap = canvas.snapshot_remarks()
    assert snap

    canvas.clear()

    assert canvas._annotations.remarks == []
    assert canvas.remark_count() == 0
    assert canvas.snapshot_remarks()
    assert canvas.snapshot_remarks()[0]["source"] == snap[0]["source"]


def test_restore_remarks_rebinds_after_plot_channels_rebuild(qapp):
    canvas = _pg_canvas(qapp)
    _plot_speed(canvas)
    payload = [
        {
            "source": ["fid-1", "speed"],
            "x": 0.51,
            "y": 999.0,
            "label_dx": 0.08,
            "label_dy": 0.4,
        }
    ]

    canvas.plot_channels(_speed_rows(), mode="subplot")
    QCoreApplication.processEvents()
    canvas.restore_remarks(payload)

    assert canvas.remark_count() == 1
    live = canvas._annotations.remarks[0]
    assert live["source"] == ("fid-1", "speed")
    assert live["data_x"] == pytest.approx(0.5)
    assert live["data_y"] == pytest.approx(20.0)
    assert live["data_y"] != pytest.approx(999.0)
    text = live["text"]
    assert text.flags() & text.ItemIsMovable
    pos = text.pos()
    assert float(pos.x()) == pytest.approx(0.5 + 0.08)
    assert float(pos.y()) == pytest.approx(20.0 + 0.4)

    snap = canvas.snapshot_remarks()
    assert len(snap) == 1
    assert snap[0]["source"] == ["fid-1", "speed"]
    assert snap[0]["x"] == pytest.approx(0.5)
    assert snap[0]["y"] == pytest.approx(20.0)


def test_restore_remarks_skips_missing_channel_without_throwing(qapp):
    canvas = _pg_canvas(qapp)
    _plot_speed(canvas)
    payload = [
        {
            "source": ["missing-fid", "nope"],
            "x": 0.5,
            "y": 20.0,
            "label_dx": 0.1,
            "label_dy": 0.1,
        },
        {
            "source": ["fid-1", "speed"],
            "x": 0.5,
            "y": 20.0,
            "label_dx": 0.1,
            "label_dy": 0.1,
        },
    ]

    canvas.restore_remarks(payload)

    assert canvas.remark_count() == 1
    sources = [item["source"] for item in canvas.snapshot_remarks()]
    assert ["fid-1", "speed"] in sources
    assert ["missing-fid", "nope"] in sources


def test_restore_remarks_survives_two_full_plot_channels_rebuilds(qapp):
    canvas = _pg_canvas(qapp)
    rows = _speed_rows()
    _plot_speed(canvas, rows)
    _add_remark_on_speed(canvas)
    snap = canvas.snapshot_remarks()
    assert snap
    source = snap[0]["source"]

    canvas.plot_channels(rows, mode="subplot")
    QCoreApplication.processEvents()
    assert canvas.remark_count() == 1

    canvas.plot_channels(rows, mode="subplot")
    QCoreApplication.processEvents()
    assert canvas.remark_count() == 1

    rebound = canvas.snapshot_remarks()
    assert len(rebound) == 1
    assert rebound[0]["source"] == source
    text = canvas._annotations.remarks[0]["text"]
    assert text.flags() & text.ItemIsMovable


def test_cursor_placement_wrappers_do_not_raise_without_cursor_api(qapp):
    canvas = _pg_canvas(qapp)
    assert canvas.snapshot_cursor_placement() is None or isinstance(
        canvas.snapshot_cursor_placement(), dict
    )
    canvas.restore_cursor_placement(None)
    canvas.restore_cursor_placement({"ax": 1.0, "bx": 2.5})


def test_prefixed_plot_name_snapshots_raw_channel_and_restores(qapp):
    canvas = _pg_canvas(qapp)
    t = np.asarray([0.0, 0.5, 1.0], dtype=np.float64)
    sig = np.asarray([10.0, 20.0, 30.0], dtype=np.float64)
    rows = [("[a.csv] speed", True, t, sig, "#1769e0", "rpm", "fid-1")]
    canvas.plot_channels(rows, mode="subplot")
    QCoreApplication.processEvents()
    _add_remark_on_speed(canvas)

    snap = canvas.snapshot_remarks()
    assert snap[0]["source"] == ["fid-1", "speed"]

    canvas.plot_channels(rows, mode="subplot")
    QCoreApplication.processEvents()
    canvas.restore_remarks(snap)
    rebound = canvas.snapshot_remarks()
    assert len(rebound) == 1
    assert rebound[0]["source"] == ["fid-1", "speed"]
    assert rebound[0]["x"] == pytest.approx(0.5)
    assert rebound[0]["y"] == pytest.approx(20.0)


def _speed_and_torque_rows():
    t = np.asarray([0.0, 0.5, 1.0], dtype=np.float64)
    return [
        ("speed", True, t, np.asarray([10.0, 20.0, 30.0], dtype=np.float64),
         "#1769e0", "rpm", "fid-1"),
        ("torque", True, t, np.asarray([1.0, 2.0, 3.0], dtype=np.float64),
         "#ef4444", "Nm", "fid-1"),
    ]


@pytest.mark.parametrize("mode", ["overlay", "subplot"])
def test_replot_keeps_remark_when_another_channel_is_unchecked(qapp, mode):
    canvas = _pg_canvas(qapp)
    both = _speed_and_torque_rows()
    canvas.plot_channels(both, mode=mode)
    QCoreApplication.processEvents()
    _add_remark_on_speed(canvas)
    snap = canvas.snapshot_remarks()
    assert len(snap) == 1
    assert snap[0]["source"] == ["fid-1", "speed"]

    canvas.plot_channels([both[0]], mode=mode)
    QCoreApplication.processEvents()
    assert canvas.remark_count() == 1
    kept = canvas.snapshot_remarks()
    assert len(kept) == 1
    assert kept[0]["source"] == ["fid-1", "speed"]


@pytest.mark.parametrize("mode", ["overlay", "subplot"])
def test_hidden_channel_keeps_intent_and_reprojects_when_shown(qapp, mode):
    canvas = _pg_canvas(qapp)
    both = _speed_and_torque_rows()
    canvas.plot_channels(both, mode=mode)
    QCoreApplication.processEvents()
    _add_remark_on_speed(canvas)

    canvas.plot_channels([both[1]], mode=mode)
    QCoreApplication.processEvents()
    assert canvas.remark_count() == 0
    hidden_snap = canvas.snapshot_remarks()
    assert len(hidden_snap) == 1
    assert hidden_snap[0]["source"] == ["fid-1", "speed"]

    canvas.plot_channels(both, mode=mode)
    QCoreApplication.processEvents()
    assert canvas.remark_count() == 1
    assert canvas.snapshot_remarks()[0]["source"] == ["fid-1", "speed"]


def test_user_remove_drops_intent_from_snapshot(qapp):
    canvas = _pg_canvas(qapp)
    _plot_speed(canvas)
    _add_remark_on_speed(canvas)
    assert canvas.snapshot_remarks()
    canvas._annotations._remove_remark_by_index(0)
    assert canvas.remark_count() == 0
    assert canvas.snapshot_remarks() == []


def test_snapshot_falls_back_to_live_remarks_when_intent_empty(qapp):
    canvas = _pg_canvas(qapp)
    _plot_speed(canvas)
    _add_remark_on_speed(canvas)
    assert canvas._annotations.remarks
    canvas._annotations._intent = []

    snap = canvas.snapshot_remarks()
    assert len(snap) == 1
    assert snap[0]["source"] == ["fid-1", "speed"]
    assert math.isfinite(snap[0]["x"])
    assert math.isfinite(snap[0]["y"])

    from mf4_analyzer.ui.view_overlay_state import normalize_remarks

    captured = normalize_remarks(snap)
    assert captured
    assert captured[0]["source"] == ["fid-1", "speed"]
    assert math.isfinite(captured[0]["x"])
    assert math.isfinite(captured[0]["y"])


def test_restore_remarks_without_label_offset_uses_viewbox_heuristic(qapp):
    canvas = _pg_canvas(qapp)
    _plot_speed(canvas)
    payload = [{"source": ["fid-1", "speed"], "x": 0.51, "y": 999.0}]

    canvas.restore_remarks(payload)

    assert canvas.remark_count() == 1
    live = canvas._annotations.remarks[0]
    assert live["source"] == ("fid-1", "speed")
    assert live["data_x"] == pytest.approx(0.5)
    assert live["data_y"] == pytest.approx(20.0)
    vb = live["vb"]
    x_range, y_range = vb.viewRange()
    heuristic_ox = (float(x_range[1]) - float(x_range[0])) * 0.06
    heuristic_oy = (float(y_range[1]) - float(y_range[0])) * 0.08
    pos = live["text"].pos()
    assert float(pos.x()) == pytest.approx(0.5 + heuristic_ox)
    assert float(pos.y()) == pytest.approx(20.0 + heuristic_oy)

    snap = canvas.snapshot_remarks()
    assert len(snap) == 1
    assert snap[0]["source"] == ["fid-1", "speed"]
    assert "label_dx" not in canvas._annotations._intent[0]
    assert "label_dy" not in canvas._annotations._intent[0]


def test_duplicate_x_remarks_keep_the_clicked_y_and_delete_only_that_intent(qapp, qtbot):
    canvas = _pg_canvas(qapp)
    qtbot.addWidget(canvas)
    _plot_speed(canvas, _speed_rows(np.array([0., .5, .5, 1.]), np.array([10., 20., 80., 30.])))
    _add_remark_on_speed(canvas, y=20.)
    _add_remark_on_speed(canvas, y=80.)
    snapshot = canvas.snapshot_remarks()
    assert [item["y"] for item in snapshot] == [20., 80.]
    canvas.restore_remarks(snapshot)
    assert [item["data_y"] for item in canvas._annotations.remarks] == [20., 80.]
    canvas._annotations._remove_remark_by_index(1)
    assert [item["y"] for item in canvas._annotations._intent] == [20.]
    canvas.restore_remarks([{**snapshot[0], "y": 123.}])
    assert canvas.remark_count() == 0
    assert canvas.snapshot_remarks()[0]["y"] == 123.


@pytest.mark.parametrize("mode", ["channel", "physical", "mixed"])
def test_physical_x_remark_unit_survives_restore(qapp, qtbot, mode):
    from mf4_analyzer.ui.time_xaxis import CursorXAxisContext

    canvas = _pg_canvas(qapp)
    qtbot.addWidget(canvas)
    channel = "[a.csv] speed"
    _plot_speed(canvas, [(channel, *_speed_rows()[0][1:])])
    canvas.set_cursor_x_axis_context(CursorXAxisContext(
        mode=mode, unit="deg", physical_rows=(("fid-1", channel),),
    ))
    _add_remark_on_speed(canvas)
    for _ in range(2):
        text = canvas._annotations.remarks[0]["text"].textItem.toPlainText()
        assert "deg" in text and "rpm" in text
        canvas.restore_remarks(canvas.snapshot_remarks())
