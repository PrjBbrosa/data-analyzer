"""Regressions for the two visual defects reported on the 2026-08-04 build.

Both were introduced (or exposed) by the Y-tick-label fix in ``c26406fc`` and
both are geometry, not ink, so everything here is asserted against the specs
pyqtgraph actually hands to ``drawPicture``.

1. "上下两个图的数字有重叠" — restoring the dropped end-of-range Y tick labels
   (``GridLabelSlackAxisItem.boundingRect``) was only half the job. pyqtgraph
   centres a tick label ON its tick, and the first/last tick sits exactly on
   the end of the axis whenever the view range ends on a tick. Stacked subplot
   rows are ~5 px apart, so the upper row's ``-1.0`` and the lower row's
   ``1.0`` were drawn on top of each other. Before the slack was restored both
   were simply missing, which is why nothing caught it.

2. "每个图左边框多了一条竖线" — the time-domain canvas used to draw a
   ``vb.setBorder`` frame AND let its axes stroke their own lines. pyqtgraph 0.14 pushes the
   axis line one pixel outwards (``left_offset = -1.0`` etc. in
   ``generateDrawSpecs``), so the pair separates into two strokes; on a Retina
   display that is two device-pixel columns with a white one between them.

Note on the recorder: it hooks ``drawPicture``, NOT ``generateDrawSpecs``. Our
AxisItem subclasses post-process what ``super().generateDrawSpecs`` returns, so
a ``generateDrawSpecs`` hook would capture the un-post-processed specs and
happily pass on the broken output. ``drawPicture`` receives the final ones.
"""
from __future__ import annotations

import pyqtgraph as pg
import pytest
from PyQt5.QtCore import Qt


# Explicit ticks whose first and last values sit exactly on the view range
# ends — that is the configuration that puts half a label outside the axis.
# A generously pinned width keeps the horizontal (D1) defect out of play.
_TICKS = [[(-1.0, "-1.0"), (-0.5, "-0.5"), (0.0, "0"),
           (0.5, "0.5"), (1.0, "1.0")]]
_TICK_STRINGS = [text for _value, text in _TICKS[0]]
_AXIS_WIDTH = 200.0

# Realized geometry is float; sub-pixel slop is not the defect under test.
_EPS = 0.5


@pytest.fixture
def painted(monkeypatch):
    """Return a reader for the specs an axis last handed to ``drawPicture``."""
    original = pg.AxisItem.drawPicture

    def _recording(self, painter, axis_spec, tick_specs, text_specs):
        self._painted_specs = (axis_spec, list(tick_specs), list(text_specs))
        return original(self, painter, axis_spec, tick_specs, text_specs)

    monkeypatch.setattr(pg.AxisItem, "drawPicture", _recording)
    return lambda axis: getattr(axis, "_painted_specs", None)


def _pin_edge_ticks(plot):
    axis = plot.getAxis("left")
    axis.setTicks(_TICKS)
    axis.setWidth(_AXIS_WIDTH)
    view = plot.getViewBox()
    view.setYRange(-1.0, 1.0, padding=0.0)
    view.setXRange(0.0, 1.0, padding=0.0)
    return axis


def _settle(qapp, widget):
    widget.show()
    qapp.processEvents()
    # grab() drives paint() -> generateDrawSpecs() -> drawPicture().
    widget.grab()
    qapp.processEvents()


def _label_rects(axis, painted):
    specs = painted(axis)
    assert specs is not None, "axis never painted; nothing to assert on"
    return {text: rect for rect, _flags, text in specs[2]}


def test_fft_empty_preview_coarsens_the_whole_y_grid(qapp, painted, qtbot):
    """The 0..1.2 preview used to skip 0.15 and 1.05 but keep both lines."""
    from mf4_analyzer.ui.pg_canvas.line_canvas import PgLineCanvas

    canvas = PgLineCanvas()
    qtbot.addWidget(canvas)
    canvas.resize(868, 660)
    _settle(qapp, canvas)
    vb = canvas._plot_time.vb
    left = canvas._plot_time.getAxis('left')
    # Match the reported ~161 px at 12 px PingFang, scaling the test
    # geometry to the platform font. Seven divisions fit, eight collide.
    rect = painted(left)[2][0][0]
    height = round(7.25 * (1.5 * rect.height() + 2))
    canvas._on_split_drag_started()
    canvas._on_split_drag_delta(round(height - vb.height()))
    canvas._on_split_drag_finished()
    _settle(qapp, canvas)
    vb.setYRange(0, 1.2, padding=0)
    canvas.set_tick_density(20, 8)
    _settle(qapp, canvas)
    assert vb.viewRange()[1] == pytest.approx((0, 1.2))
    assert sorted(float(s) for _, _, s in painted(left)[2]) == pytest.approx(
        [0, 0.2, 0.4, 0.6, 0.8, 1, 1.2])
    assert [line.value() for line in canvas._time_grid_lines] == pytest.approx(
        [i / 6 for i in range(1, 6)])


def test_fft_preview_resizes_without_stacked_y_labels(qapp, painted, qtbot):
    """A divider drag must update the already pinned left and right axes."""
    import numpy as np
    from mf4_analyzer.ui.pg_canvas.line_canvas import PgLineCanvas

    canvas = PgLineCanvas()
    qtbot.addWidget(canvas)
    canvas.resize(760, 480)
    _settle(qapp, canvas)
    canvas.set_tick_density(10, 6)
    t = np.linspace(0, 1, 1000)
    canvas.plot_time_preview([
        dict(label="a", color="#009060", time=t, signal=np.sin(20 * t)),
        dict(label="b", color="#2563eb", time=t, signal=50 * np.cos(20 * t)),
    ])
    _settle(qapp, canvas)
    pairs = canvas._time_axis_pairs()
    assert len(pairs) == 2
    ranges = [tuple(vb.viewRange()[1]) for vb, _axis in pairs]
    counts = []
    for height in (95, 70, 170):
        canvas._on_split_drag_started()
        canvas._on_split_drag_delta(height - canvas._bottom_split_h)
        canvas._on_split_drag_finished()
        _settle(qapp, canvas)
        n = canvas._effective_time_divisions()
        axis_counts = []
        for (vb, axis), window in zip(pairs, ranges):
            labels = sorted(painted(axis)[2], key=lambda spec: spec[0].top())
            axis_counts.append(len(labels))
            assert labels
            for (prev, _, a), (curr, _, b) in zip(labels, labels[1:]):
                assert curr.top() >= prev.bottom() + 1, (height, a, b, prev, curr)
            if height != 70:
                assert len(labels) >= 2
            assert tuple(vb.viewRange()[1]) == window
            ticks = axis._tickLevels[0]
            if height != 70:
                assert [s for _, _, s in labels] == [s for _, s in reversed(ticks)]
            else:
                assert n == 1  # only the endpoints, no orphaned interior grid
            assert [v for v, _ in ticks] == pytest.approx(np.linspace(*window, n + 1))
            step = (window[1] - window[0]) / n
            for value, label in ticks:
                assert float(label) == pytest.approx(value, abs=0.01 * step)
        assert len(canvas._time_grid_lines) == n - 1
        counts.append(axis_counts)
    assert all(short < tall for short, tall in zip(counts[0], counts[-1]))

    preview = canvas._plot_time.vb
    preview.setYRange(-0.47, 0.81, padding=0)
    canvas.set_tick_density(10, 5)
    _settle(qapp, canvas)
    assert preview.viewRange()[1] == pytest.approx((-0.47, 0.81))


def test_fft_short_preview_can_frame_both_sides_of_zero(qapp, painted, qtbot):
    from mf4_analyzer.ui.pg_canvas.line_canvas import PgLineCanvas

    canvas = PgLineCanvas()
    qtbot.addWidget(canvas)
    canvas.resize(760, 480)
    _settle(qapp, canvas)
    canvas._on_split_drag_started()
    canvas._on_split_drag_delta(70 - canvas._bottom_split_h)
    canvas._on_split_drag_finished()
    _settle(qapp, canvas)
    canvas.plot_time_preview([dict(label="a", time=[0., 1.], signal=[-1., 1.])])
    _settle(qapp, canvas)
    vb, axis = canvas._time_axis_pairs()[0]
    lo, hi = vb.viewRange()[1]
    assert -2 <= lo <= -1 and 1 <= hi <= 2
    assert not canvas._time_grid_lines
    assert painted(axis)[2]
    vb.setYRange(-1, 1, padding=0)
    canvas._snap_time_axes_to_grid()
    assert vb.viewRange()[1] == pytest.approx((-1, 1))
    assert canvas._handle_wheel_dispatch(
        delta=120, modifiers=Qt.ShiftModifier, x_pos=0.5, y_pos=0., view_box=vb)
    lo, hi = vb.viewRange()[1]
    assert -1 < lo < 0 < hi < 1
    assert lo == pytest.approx(-hi)
    assert [v for v, _ in axis._tickLevels[0]] == pytest.approx([lo, hi])
    canvas._on_split_reset()
    _settle(qapp, canvas)
    assert vb.viewRange()[1] == pytest.approx((lo, hi))
    assert len(canvas._time_grid_lines) == len(painted(axis)[2]) - 2 > 0


def _stacked_time_domain_canvas(qapp):
    from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

    canvas = TimeDomainCanvasPG()
    canvas.resize(720, 600)
    plots = [canvas._add_plot_item(row=row, col=0) for row in (0, 1)]
    for plot in plots:
        _pin_edge_ticks(plot)
    _settle(qapp, canvas)
    return canvas, plots


# ------------------------------------------------- 1. end labels stay in-row
def test_edge_tick_labels_stay_inside_their_own_axis(qapp, painted):
    """Every label an axis draws must fit within that axis's own span.

    This is the containment contract; the cross-row assertion below is its
    user-visible consequence. Asserted per row so a failure names the row.
    """
    canvas, plots = _stacked_time_domain_canvas(qapp)
    try:
        for index, plot in enumerate(plots):
            axis = plot.getAxis("left")
            rects = _label_rects(axis, painted)
            # Guard against passing vacuously: the labels this is about are
            # exactly the ones the grid branch used to drop.
            assert sorted(rects) == sorted(_TICK_STRINGS), (
                f"row {index}: expected every tick label to be drawn, got "
                f"{sorted(rects)}"
            )
            bounds = axis.mapRectFromParent(axis.geometry())
            for text, rect in rects.items():
                assert rect.top() >= bounds.top() - _EPS, (
                    f"row {index}: label {text!r} overhangs the top of its "
                    f"axis by {bounds.top() - rect.top():.1f}px"
                )
                assert rect.bottom() <= bounds.bottom() + _EPS, (
                    f"row {index}: label {text!r} overhangs the bottom of its "
                    f"axis by {rect.bottom() - bounds.bottom():.1f}px"
                )
    finally:
        canvas.deleteLater()
        qapp.processEvents()


def test_stacked_subplot_rows_never_overlap_each_others_labels(qapp, painted):
    """The reported symptom: ``-1.0`` and ``1.0`` drawn on top of each other.

    Compared in SCENE coordinates — the two axes have their own local frames,
    and the overlap only exists once both are placed in the shared layout.
    """
    canvas, plots = _stacked_time_domain_canvas(qapp)
    try:
        upper, lower = (plot.getAxis("left") for plot in plots)
        upper_rects = _label_rects(upper, painted)
        lower_rects = _label_rects(lower, painted)

        upper_scene = {t: upper.mapRectToScene(r) for t, r in upper_rects.items()}
        lower_scene = {t: lower.mapRectToScene(r) for t, r in lower_rects.items()}

        # Precondition: the rows really are stacked with a gap too small to
        # hold two half-labels, otherwise this test proves nothing.
        upper_bottom = max(r.bottom() for r in upper_scene.values())
        lower_top = min(r.top() for r in lower_scene.values())
        assert upper_bottom < lower_top, (
            f"upper row's lowest label reaches y={upper_bottom:.1f}, lower "
            f"row's highest starts at y={lower_top:.1f} — they overlap"
        )

        for upper_text, upper_rect in upper_scene.items():
            for lower_text, lower_rect in lower_scene.items():
                assert not upper_rect.intersects(lower_rect), (
                    f"upper row's {upper_text!r} overlaps lower row's "
                    f"{lower_text!r}: {upper_rect} vs {lower_rect}"
                )
    finally:
        canvas.deleteLater()
        qapp.processEvents()


# ---------------------------------------------- 2. axis line sits ON the border
def _axis_line_scene(axis, painted):
    specs = painted(axis)
    assert specs is not None, "axis never painted; nothing to assert on"
    _pen, p1, p2 = specs[0]
    return axis.mapToScene(p1), axis.mapToScene(p2)


def test_bordered_plot_draws_one_stroke_per_shared_edge(qapp, painted):
    """Keep ticks and labels, leaving the shared stroke to the ViewBox."""
    canvas, plots = _stacked_time_domain_canvas(qapp)
    try:
        plot = plots[0]
        view = plot.getViewBox()
        assert view.border.style() != Qt.NoPen
        frame = view.mapRectToScene(view.rect())
        for side in ("left", "bottom"):
            axis_spec, ticks, labels = painted(plot.getAxis(side))
            assert axis_spec[0].style() == Qt.NoPen
            assert ticks and any(pen.style() != Qt.NoPen for pen, *_ in ticks)
            assert labels

        left_p1, left_p2 = _axis_line_scene(plot.getAxis("left"), painted)
        for point in (left_p1, left_p2):
            assert point.x() == pytest.approx(frame.left(), abs=_EPS), (
                f"left axis line at x={point.x():.2f} but the ViewBox border "
                f"is at x={frame.left():.2f} — two strokes, one edge"
            )

        bottom = plot.getAxis("bottom")
        if bottom.isVisible():
            bottom_p1, bottom_p2 = _axis_line_scene(bottom, painted)
            for point in (bottom_p1, bottom_p2):
                assert point.y() == pytest.approx(frame.bottom(), abs=_EPS), (
                    f"bottom axis line at y={point.y():.2f} but the ViewBox "
                    f"border is at y={frame.bottom():.2f}"
                )
    finally:
        canvas.deleteLater()
        qapp.processEvents()


def test_borderless_analysis_plot_keeps_pyqtgraph_axis_line_placement(
    qapp, painted
):
    """Negative control: the analysis canvases must not move.

    They compose their frame out of four axis lines and clear the ViewBox
    border instead (``_apply_neutral_axis_frame``), so there is nothing to
    double up with — and nudging only left+bottom would skew the frame by a
    pixel on two sides. The alignment is gated on a painted border precisely
    so this path is untouched.
    """
    from mf4_analyzer.ui.pg_canvas.heatmap_canvas import (
        _apply_neutral_axis_frame,
        _make_analysis_plot,
    )
    from mf4_analyzer.qt_plot_helpers import (
        _linked_view_paints_border,
        show_major_grid_left_bottom_only,
    )

    widget = pg.GraphicsLayoutWidget()
    widget.resize(720, 460)
    try:
        plot = _make_analysis_plot(widget, 0, 0, pg.ViewBox())
        _apply_neutral_axis_frame(plot)
        show_major_grid_left_bottom_only(plot, alpha=0.25)
        _pin_edge_ticks(plot)
        _settle(qapp, widget)

        axis = plot.getAxis("left")
        assert not _linked_view_paints_border(axis), (
            "precondition: analysis plots must not paint a ViewBox border"
        )
        view = plot.getViewBox()
        frame = view.mapRectToScene(view.rect())
        p1, _p2 = _axis_line_scene(axis, painted)
        # pyqtgraph's own placement: one pixel outside the view rect.
        assert p1.x() == pytest.approx(frame.left() - 1.0, abs=_EPS), (
            "borderless analysis plot's left axis line moved; the frame it "
            "composes from four axes is no longer the one pyqtgraph built"
        )
    finally:
        widget.deleteLater()
        qapp.processEvents()
