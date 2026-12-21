"""D1 regression: the time-domain subplot left-axis pin must fit its ticks.

``_unify_subplot_left_axis_widths`` pins every subplot row's left ``AxisItem``
to one width so the shared time grid is not skewed. It used to compute that
width by releasing the pin (``setWidth(None)``) and immediately reading
``AxisItem.width()`` back — but ``setWidth`` moves only size hints while
``width()`` reports realized geometry, and nothing activated a layout in
between, so the read returned the width that was already pinned. The pin was
a fixed point of itself, frozen at whatever a pre-first-paint
``AxisItem.textWidth`` of 30 produced (~53 px). Any tick label too wide for
that box is not clipped, it is DROPPED entirely by
``AxisItem.generateDrawSpecs`` (``if br & rect != rect: continue``), so a rack
force row spanning +/-5000 N drew the single label ``'0'``.

Everything here is asserted against ``generateDrawSpecs``' textSpecs and
``QFontMetrics`` numbers. Never assert rendered ink: the Qt install on the
development box that produced these cases has no font directory, so offscreen
renders carry no text at all.

Covers items 1 and 5 of section 6.1 in
``docs/analyzer/plans/2026-08-04-y-axis-tick-label-clipping-design.md``.
"""
import numpy as np
import pyqtgraph as pg
import pytest
from PyQt5.QtCore import QCoreApplication, Qt
from PyQt5.QtGui import QFontMetricsF

from mf4_analyzer.ui_kit.axis_metrics import (
    TICK_TEXT_PROBE,
    axis_tick_font,
    axis_tick_texts,
    left_axis_width_for_ticks,
)


# Realized geometry and font metrics are both floats; a sub-pixel shortfall is
# not the bug under test (a dropped label needs whole pixels of shortfall).
_EPS = 0.5

_T = np.linspace(0.0, 30.0, 2000, dtype=np.float64)

# EPS signals: steering-wheel torsion / motor torque are 1-2 character labels,
# rack force is the 5-character one that used to fall off the axis.
_NARROW_ROWS = [
    ("torsion", True, _T, 1.5 * np.sin(_T), "#e04040", "Nm", "f1"),
    ("motor_torque", True, _T, 2.2 * np.sin(_T), "#e08040", "Nm", "f1"),
]
_WIDE_ROW = ("rack_force", True, _T, 5000.0 * np.sin(_T), "#7070e0", "N", "f1")


@pytest.fixture
def drawn_left_labels(monkeypatch):
    """Report the tick strings pyqtgraph actually emitted for a left axis.

    ``generateDrawSpecs`` is where the drop happens, and its third return
    element is the list of ``(rect, flags, text)`` specs that survived the
    fit check — the only trustworthy "what got drawn" signal available
    without inspecting pixels.
    """
    original = pg.AxisItem.generateDrawSpecs

    def _recording(self, p):
        out = original(self, p)
        if out is not None and self.orientation == "left":
            self._recorded_tick_texts = [spec[2] for spec in out[2]]
        return out

    monkeypatch.setattr(pg.AxisItem, "generateDrawSpecs", _recording)
    return lambda axis: getattr(axis, "_recorded_tick_texts", None)


def _canvas():
    from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

    canvas = TimeDomainCanvasPG()
    canvas.resize(1000, 600)
    canvas.show()
    QCoreApplication.processEvents()
    return canvas


def _settle(canvas):
    """Drain queued layout work and force one paint.

    ``AxisItem.textWidth`` and the recorded textSpecs both only exist after a
    paint, and ``grab()`` is the cheapest way to demand one offscreen.
    """
    QCoreApplication.processEvents()
    canvas.grab()
    QCoreApplication.processEvents()


def _left_axes(canvas):
    return [handle._ax("left") for handle in canvas.axes_list]


def _assert_auto_width_before_paint(canvas):
    before = []
    for handle in canvas.axes_list:
        axis = handle.y_axis_item()
        metrics = QFontMetricsF(axis_tick_font(axis, 9.0))
        width = max(metrics.boundingRect(TICK_TEXT_PROBE, Qt.AlignCenter, text).width()
                    for text in axis_tick_texts(axis))
        assert axis.fixedWidth is None
        assert axis.textWidth == pytest.approx(width, abs=_EPS)
        assert axis.width() == pytest.approx(left_axis_width_for_ticks(axis), abs=_EPS)
        before.append((axis.textWidth, handle.view_box.sceneBoundingRect().getCoords()))

    canvas.grab()
    QCoreApplication.processEvents()  # include layout requests posted by the paint
    for handle, (width, coords) in zip(canvas.axes_list, before, strict=True):
        assert handle.y_axis_item().textWidth == pytest.approx(width, abs=_EPS)
        assert handle.view_box.sceneBoundingRect().getCoords() == pytest.approx(
            coords, abs=_EPS,
        )


@pytest.mark.parametrize("path,limit,density", [
    ("subplot", 1, 6),
    ("subplot", 5000, 4),
    ("overlay-single", 5000, 6),
    ("shared-row", 5000, 8),
    ("retained", 1, 6),
    ("retained", 5000, 6),
    ("overlay-multiple", 5000, 6),
])
def test_restore_sizes_auto_axes_before_first_paint(qtbot, path, limit, density):
    canvas = _canvas()
    qtbot.addWidget(canvas)
    mode = "overlay" if path.startswith("overlay") else "subplot"
    rows = _NARROW_ROWS[:1]
    if path == "shared-row":
        rows = [(*row, {"axis_group": 1}) for row in _NARROW_ROWS]
    elif path == "overlay-multiple":
        rows = _NARROW_ROWS + [_WIDE_ROW]
    if path == "retained":
        canvas.plot_channels(_NARROW_ROWS, mode=mode)
        _settle(canvas)
        old = canvas.axes_list[0]
        result = canvas.try_apply_selection_delta(rows, mode=mode)
        assert result["applied"] and canvas.axes_list == [old]
    else:
        canvas.plot_channels(rows, mode=mode, defer_first_frame=True,
                             defer_axis_finalize=True)
    assert len(canvas.axes_list) == (3 if path == "overlay-multiple" else 1)
    canvas.restore_visible_xlim((3, 21), flush=False)
    bounds = (-limit, limit)
    canvas.restore_visible_ylims({k: bounds for k in canvas.get_visible_ylims()})
    canvas.set_tick_density(10, density)
    canvas.settle_view_restore()
    _assert_auto_width_before_paint(canvas)
    for handle in canvas.axes_list:
        assert handle.get_ylim() == pytest.approx(bounds)


def test_single_constant_first_visit_and_zoom_keep_auto_width(qtbot, drawn_left_labels):
    canvas = _canvas()
    qtbot.addWidget(canvas)
    row = ("force", True, _T, np.full_like(_T, -7.0), "#7070e0", "N", "f1")
    canvas.plot_channels([row], mode="subplot")
    _assert_auto_width_before_paint(canvas)
    handle, = canvas.axes_list
    axis = handle.y_axis_item()
    for limit in (500000, 1):
        handle.set_ylim(-limit, limit)
        _settle(canvas)
        canvas.grab()
        assert axis.fixedWidth is None
        assert set(axis_tick_texts(axis)) <= set(drawn_left_labels(axis))


@pytest.mark.parametrize("height", [200, 900])
def test_log_restore_uses_the_tick_levels_that_fit(qtbot, height, drawn_left_labels):
    canvas = _canvas()
    qtbot.addWidget(canvas)
    canvas.resize(810, height)
    QCoreApplication.processEvents()
    row = ("force", True, _T, 10 ** np.sin(_T), "#7070e0", "N", "f1")
    canvas.plot_channels([row], mode="subplot", defer_first_frame=True,
                         defer_axis_finalize=True)
    handle, = canvas.axes_list
    handle.set_yscale("log")
    canvas.restore_visible_xlim((3, 21), flush=False)
    canvas.restore_visible_ylims({k: (-1, 2) for k in canvas.get_visible_ylims()})
    canvas.set_tick_density(10, 6)
    canvas.settle_view_restore()
    axis = handle.y_axis_item()
    before = handle.view_box.sceneBoundingRect().getCoords()
    width = axis.textWidth
    canvas.grab()
    QCoreApplication.processEvents()
    assert axis.textWidth == pytest.approx(width, abs=_EPS)
    assert handle.view_box.sceneBoundingRect().getCoords() == pytest.approx(
        before, abs=_EPS,
    )
    assert axis.fixedWidth is None
    spacing, values = axis.tickValues(*axis.range, axis.height())[0]
    assert values and set(axis.tickStrings(values, 1, spacing)) <= set(drawn_left_labels(axis))


def test_added_wide_label_row_widens_every_subplot_left_axis(
    qapp, drawn_left_labels,
):
    """Section 6.1 item 1: adding a +/-5000 N row must re-pin the axes wider.

    Two narrow rows settle first so a too-narrow pin is already in place, which
    is exactly the "add a View / merge Views" sequence users reported.
    """
    canvas = _canvas()
    canvas.plot_channels(list(_NARROW_ROWS), mode="subplot")
    _settle(canvas)

    canvas.plot_channels(list(_NARROW_ROWS) + [_WIDE_ROW], mode="subplot")
    _settle(canvas)

    axes = _left_axes(canvas)
    assert len(axes) == 3, "expected one subplot row per channel"

    for index, axis in enumerate(axes):
        assert axis is not None
        needed = left_axis_width_for_ticks(axis)
        realized = float(axis.width())
        assert realized + _EPS >= needed, (
            f"row {index}: left axis pinned to {realized:.1f}px but its tick "
            f"strings {axis_tick_texts(axis)!r} need {needed:.1f}px"
        )

        drawn = drawn_left_labels(axis)
        assert drawn is not None, f"row {index}: axis never painted"
        missing = [text for text in axis_tick_texts(axis) if text not in drawn]
        assert not missing, (
            f"row {index}: pyqtgraph dropped tick labels {missing!r}; "
            f"drawn={drawn!r} width={realized:.1f}px need={needed:.1f}px"
        )


def test_repeated_unify_never_narrows_the_left_axes(qapp):
    """Section 6.1 item 5: the unifier's fixed point must be the right one.

    Two clauses, and only the second one had teeth against the old code:

    * monotonicity across back-to-back calls — the old implementation was
      trivially monotone because it was *frozen*, so this alone cannot catch
      the defect;
    * the width it settles on must cover what the ticks actually need. The
      old fixed point sat at a stale pre-paint ~53px regardless of how many
      times it ran.
    """
    canvas = _canvas()
    canvas.plot_channels(list(_NARROW_ROWS) + [_WIDE_ROW], mode="subplot")
    _settle(canvas)

    axes = _left_axes(canvas)
    assert len(axes) == 3

    canvas._unify_subplot_left_axis_widths()
    _settle(canvas)
    first = [float(axis.width()) for axis in axes]

    canvas._unify_subplot_left_axis_widths()
    _settle(canvas)
    second = [float(axis.width()) for axis in axes]

    for index, (before, after) in enumerate(zip(first, second)):
        assert after + _EPS >= before, (
            f"row {index}: second unify narrowed the left axis "
            f"{before:.1f}px -> {after:.1f}px"
        )

    for index, (axis, width) in enumerate(zip(axes, first)):
        needed = left_axis_width_for_ticks(axis)
        assert width + _EPS >= needed, (
            f"row {index}: unify settled on {width:.1f}px, below the "
            f"{needed:.1f}px its tick strings {axis_tick_texts(axis)!r} need"
        )
