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
    assert "label_dx" not in item and "label_dy" not in item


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


def test_restore_remarks_without_label_offset_uses_auto_placement(qapp):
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
    assert not live["manual"]
    assert live["pixel_offset"] is not None
    assert vb.sceneBoundingRect().contains(live["text"].sceneBoundingRect())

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


def test_auto_remark_stays_clean_until_manual_move_and_survives_reopen(qapp, qtbot, tmp_path):
    from mf4_analyzer.ui.project_io import (
        ProjectDocument, load_project_from_json, save_project_to_json,
    )

    def roundtrip():
        path = tmp_path / "remarks.tlproj"
        doc = ProjectDocument(
            active_file=None, current_mode="time",
            views=[{"name": "Time", "remarks": canvas.snapshot_remarks()}],
        )
        save_project_to_json(doc, path)
        return load_project_from_json(path).views[0]["remarks"]

    canvas = _pg_canvas(qapp)
    qtbot.addWidget(canvas)
    _plot_speed(canvas)
    _add_remark_on_speed(canvas)
    live = canvas._annotations.remarks[0]
    revision = canvas.capture_markup_revision()
    assert not live["manual"]
    assert roundtrip() == [{"source": ["fid-1", "speed"], "x": .5, "y": 20.}]
    vb = live["vb"]
    vb.setXRange(.2, .8, padding=0)
    canvas._settle_visible_data(canvas._interaction_generation)
    assert canvas.capture_markup_revision() == revision
    assert "label_dx" not in canvas.snapshot_remarks()[0]
    live["text"].setPos(.53, 22.)
    assert canvas.capture_markup_revision() > revision
    canvas.refresh_theme()
    snap = roundtrip()
    assert snap[0]["label_dx"] == pytest.approx(.03)
    assert snap[0]["label_dy"] == pytest.approx(2.)
    other = _pg_canvas(qapp)
    qtbot.addWidget(other)
    _plot_speed(other)
    other.restore_remarks(snap)
    other.resize(750, 430)
    other._on_resize_settled()
    restored = other._annotations.remarks[0]
    assert restored["manual"]
    assert restored["text"].pos() == QPointF(.53, 22.)


def test_scene_columns_follow_rendered_axes_and_skip_hidden_curves(qapp, qtbot, monkeypatch):
    from mf4_analyzer.ui.pg_canvas.remark_scene import scene_geometry

    canvas = _pg_canvas(qapp)
    qtbot.addWidget(canvas)
    t = np.linspace(0., 1., 501)
    series = _speed_rows(t, np.sin(8*t))
    series += [("torque", True, t, 1000*np.cos(9*t), "#237abc", "Nm", "fid-1")]
    canvas.plot_channels(series, mode="overlay")
    qapp.processEvents()
    axes = canvas.axes_list
    point = axes[0].view_box.sceneBoundingRect().center()
    lines = [pair[1].plot_data_item for _, _, pair in canvas._channel_lines.composite_items()]
    for item in lines:
        monkeypatch.setattr(item, "getData", lambda: pytest.fail("recomputed display"))
    _, cols, _ = scene_geometry(canvas, axes[0].view_box, (point.x(), point.y()))
    assert len(cols) == 2
    for (left, low, high), ax, row in zip(cols, axes, series):
        p = ax.view_box.mapViewToScene(QPointF(.5, row[3][250]))
        i = int(p.x()) - left
        assert low[i] - 1e-6 <= p.y() <= high[i] + 1e-6
    lines[1].hide()
    assert len(scene_geometry(canvas, axes[0].view_box, (point.x(), point.y()))[1]) == 1


def test_label_solver_not_called_during_pan_or_scroll(qapp, qtbot, monkeypatch):
    from mf4_analyzer.ui.pg_canvas import remark_scene

    canvas = _pg_canvas(qapp)
    qtbot.addWidget(canvas)
    _plot_speed(canvas, [*_speed_rows(), *[
        (f"c{i}", *(_speed_rows()[0][1:])) for i in range(10)
    ]])
    _add_remark_on_speed(canvas)
    live = canvas._annotations.remarks[0]
    calls = []
    solve = remark_scene.place_label

    def counted(*args, **kwargs):
        calls.append(1)
        return solve(*args, **kwargs)

    monkeypatch.setattr(remark_scene, "place_label", counted)
    canvas._begin_view_interaction()
    try:
        before = live["pixel_offset"]
        live["vb"].setXRange(.1, .8, padding=0)
        qapp.processEvents()
        canvas._annotations.settle_labels()
        assert live["pixel_offset"] == before
        assert not calls
    finally:
        canvas._end_view_interaction()
    viewport = canvas._subplot_viewport
    viewport.bar.setValue(20)
    assert viewport._idle.isActive()
    canvas._annotations.settle_labels()
    assert not calls
    viewport._idle.stop()
    canvas._annotations.settle_labels()
    assert calls == [1]


def test_display_columns_follow_new_samples_and_geometry_without_rebinding(qapp, qtbot):
    from mf4_analyzer.ui.pg_canvas.remark_scene import scene_geometry

    canvas = _pg_canvas(qapp)
    qtbot.addWidget(canvas)
    _plot_speed(canvas)
    vb = canvas.axes_list[0].view_box
    _, _, (_, line) = next(iter(canvas._channel_lines.composite_items()))
    stroke = line.plot_data_item.curve
    center = vb.sceneBoundingRect().center()

    def check(value):
        _, columns, _ = scene_geometry(canvas, vb, (center.x(), center.y()))
        left, low, high = columns[0]
        p = stroke.sceneTransform().map(QPointF(.5, value))
        i = int(p.x()) - left
        assert low[i] - 1e-6 <= p.y() <= high[i] + 1e-6

    check(20.)
    stroke.setData(np.arange(3)*.5, np.full(3, 22.))
    check(22.)
    stroke.setPos(0, 1.)
    check(22.)
    stroke.setData(np.arange(3)*.5, np.full(3, 18.))
    check(18.)


def test_manual_layout_change_updates_leader_and_close_without_moving(qapp, qtbot):
    from mf4_analyzer.ui.pg_canvas.remark_scene import position_remark
    from mf4_analyzer.ui.pg_canvas.remarks import close_rect, leader_segment

    canvas = _pg_canvas(qapp)
    qtbot.addWidget(canvas)
    _plot_speed(canvas)
    _add_remark_on_speed(canvas)
    mark = canvas._annotations.remarks[0]
    vb, text = mark["vb"], mark["text"]
    assert not text.compact
    text.setPos(.2, 22.)
    text.enable_delete()
    text.set_hot(True)
    revision = canvas.capture_markup_revision()
    before = canvas.snapshot_remarks()
    rect = vb.geometry()
    rect.setHeight(85)
    vb.setGeometry(rect)
    vb.updateMatrix()
    position_remark(canvas, mark)
    assert text.compact
    assert text.pos() == QPointF(.2, 22.)
    assert canvas.capture_markup_revision() == revision
    assert canvas.snapshot_remarks() == before
    body = text.sceneBoundingRect()
    close = close_rect(body.toRect(), vb.sceneBoundingRect().toRect(), prefer_left=False)
    assert text._close.isVisible()
    assert text._close.pos().toPoint() == close.topLeft() - body.toRect().topLeft()
    anchor = vb.mapViewToScene(QPointF(mark["data_x"], mark["data_y"]))
    segment = leader_segment((anchor.x(), anchor.y()), body.getCoords())
    xs, ys = mark["leader"].getData()
    end = vb.mapViewToScene(QPointF(xs[-1], ys[-1]))
    assert (end.x(), end.y()) == pytest.approx(segment[2:])


def test_wide_viewport_column_cache_is_local_and_tracks_the_requested_region(qapp, qtbot):
    from mf4_analyzer.ui.pg_canvas.remark_scene import scene_geometry

    canvas = _pg_canvas(qapp)
    qtbot.addWidget(canvas)
    _plot_speed(canvas)
    vb = canvas.axes_list[0].view_box
    rect = vb.geometry()
    rect.setWidth(6000)
    vb.setGeometry(rect)
    vb.updateMatrix()
    for x in (.05, .5, .95, .05):
        p = vb.mapViewToScene(QPointF(x, 10 + 20*x))
        _, columns, _ = scene_geometry(canvas, vb, (p.x(), p.y()))
        left, low, high = columns[0]
        i = int(p.x()) - left
        assert 0 <= i < len(low) < rect.width()
        assert low[i] - 1e-6 <= p.y() <= high[i] + 1e-6


def test_clipped_label_anchor_does_not_block_clicks_in_another_row(qapp, qtbot):
    canvas = _pg_canvas(qapp)
    qtbot.addWidget(canvas)
    _plot_speed(canvas, _speed_and_torque_rows())
    _add_remark_on_speed(canvas)
    first, second = (axis.view_box for axis in canvas.axes_list)
    target = second.sceneBoundingRect().center()
    label = canvas._annotations.remarks[0]["text"]
    label.setPos(first.mapSceneToView(target))
    pos = canvas._glw.mapFromScene(target)
    assert label not in canvas._glw.scene().items(target)
    assert canvas._annotations._remark_item_at_viewport_pos(pos) is None
