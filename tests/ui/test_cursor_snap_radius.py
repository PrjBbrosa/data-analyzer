"""Snap radius + Option/Alt free placement for the time-domain cursor.

Plan: docs/analyzer/plans/2026-12-05-cursor-sample-snap-radius-plan.md
(D1 radius, D4 Option/Alt, D5 free latch, D6 P landing, D8 keyboard).
"""
from __future__ import annotations

import numpy as np
import pytest
from PyQt5.QtCore import QCoreApplication, QPoint, QPointF, Qt

from mf4_analyzer.ui.pg_canvas.cursor import _SAMPLE_SNAP_RADIUS_PX


class _Event:
    """Minimal mouse event: position, buttons and keyboard modifiers."""

    def __init__(self, pos, modifiers=Qt.NoModifier):
        self._pos = QPoint(pos)
        self._modifiers = modifiers

    def pos(self):
        return self._pos

    def button(self):
        return Qt.LeftButton

    def buttons(self):
        return Qt.NoButton

    def modifiers(self):
        return self._modifiers


@pytest.fixture
def canvas(qapp, qtbot):
    from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

    widget = TimeDomainCanvasPG()
    qtbot.addWidget(widget)
    widget.resize(800, 420)
    widget.show()
    t = np.arange(5, dtype=float)
    widget.plot_channels([("CSV", True, t, t, "#008855", "V", "csv")], mode="subplot")
    widget.set_cursor_visible(True)
    widget.restore_visible_xlim((0., 4.))
    QCoreApplication.processEvents()
    return widget


def _vb(canvas):
    return canvas.axes_list[0].view_box


def _at(canvas, x, dx_px=0):
    """Viewport position on the curve at data x, shifted dx_px horizontally."""
    scene = _vb(canvas).mapViewToScene(QPointF(x, x))
    return canvas._glw.mapFromScene(scene) + QPoint(dx_px, 0)


def _hover(canvas, pos, modifiers=Qt.NoModifier):
    canvas._cursor._last_t = 0
    return canvas._cursor._handle_cursor_mouse_move(_Event(pos, modifiers))


def _line_x(canvas):
    return canvas._cursor._cursor_line_items[0].value()


def _raw_x(canvas, pos):
    return canvas._cursor_data_x_from_viewport_pos(pos)


def test_samples_are_far_apart_in_this_fixture(canvas):
    spacing = abs(_vb(canvas).mapViewToScene(QPointF(3., 0.)).x()
                  - _vb(canvas).mapViewToScene(QPointF(2., 0.)).x())
    assert spacing > 10 * _SAMPLE_SNAP_RADIUS_PX


def test_gap_between_samples_is_reachable_and_reads_the_line(canvas):
    pos = _at(canvas, 2.5)
    assert _hover(canvas, pos)
    free_x = _raw_x(canvas, pos)
    assert _line_x(canvas) == pytest.approx(free_x)
    assert _line_x(canvas) == pytest.approx(2.5, abs=0.01)
    assert canvas.data_x_from_viewport_pos(pos) == pytest.approx(free_x)
    row = canvas.evaluate_single_cursor(free_x)[0]
    # Between two connected samples the readout is the drawn line's value
    # (y = x here), marked as an interpolation and without a ring.
    assert row.current_value == pytest.approx(free_x)
    assert row.read_mode == "interpolated"
    assert not canvas._cursor._native_sample_markers[0].isVisible()


def test_pointer_inside_radius_snaps_to_the_sample(canvas):
    pos = _at(canvas, 2.0, dx_px=5)
    assert _hover(canvas, pos)
    assert _line_x(canvas) == 2.0
    assert canvas.data_x_from_viewport_pos(pos) == 2.0


def test_pointer_just_outside_radius_follows(canvas):
    pos = _at(canvas, 2.0, dx_px=int(_SAMPLE_SNAP_RADIUS_PX) + 3)
    assert _hover(canvas, pos)
    assert _line_x(canvas) != 2.0
    assert _line_x(canvas) == pytest.approx(_raw_x(canvas, pos))


def test_dual_a_in_the_gap_lands_at_pointer_and_delta_is_interpolated(canvas):
    canvas.set_dual_cursor_mode(True)
    a_pos = _at(canvas, 1.5)
    assert canvas._cursor._handle_cursor_mouse_press(_Event(a_pos))
    assert canvas._cursor._handle_cursor_mouse_press(_Event(_at(canvas, 3.0, dx_px=3)))
    placement = canvas.snapshot_cursor_placement()
    assert placement["ax"] == pytest.approx(_raw_x(canvas, a_pos))
    assert placement["bx"] == 3.0
    row = canvas.evaluate_dual_cursor(placement["ax"], placement["bx"])[0]
    assert row.read_mode == "interpolated"


def test_option_hover_never_snaps(canvas):
    pos = _at(canvas, 2.0, dx_px=2)
    assert _hover(canvas, pos, Qt.AltModifier)
    assert _line_x(canvas) == pytest.approx(_raw_x(canvas, pos))
    assert _line_x(canvas) != 2.0


def test_option_release_latches_until_the_pointer_really_moves(canvas):
    anchor = _at(canvas, 2.0, dx_px=6)
    assert _hover(canvas, anchor, Qt.AltModifier)
    free_x = _raw_x(canvas, anchor)
    # Released, 3 px of jitter back toward the sample: still free.
    assert _hover(canvas, anchor - QPoint(3, 0))
    assert _line_x(canvas) == pytest.approx(free_x)
    # A live P inside the jitter window pins the free line (D6).
    assert canvas.data_x_from_viewport_pos(anchor - QPoint(2, 0)) == pytest.approx(free_x)
    # 5 px away from the anchor: the latch ends and the radius snaps again.
    assert _hover(canvas, anchor - QPoint(5, 0))
    assert _line_x(canvas) == 2.0
    assert canvas._cursor._free_hover is None


def test_option_press_with_a_still_pointer_moves_the_line(canvas):
    pos = _at(canvas, 2.0, dx_px=4)
    assert _hover(canvas, pos)
    assert _line_x(canvas) == 2.0
    assert canvas.suspend_cursor_snap(pos)
    assert _line_x(canvas) == pytest.approx(_raw_x(canvas, pos))


def test_dual_option_click_places_a_at_pointer(canvas):
    canvas.set_dual_cursor_mode(True)
    pos = _at(canvas, 2.0, dx_px=3)
    assert canvas._cursor._handle_cursor_mouse_press(_Event(pos, Qt.AltModifier))
    assert canvas.snapshot_cursor_placement()["ax"] == pytest.approx(_raw_x(canvas, pos))


def test_keyboard_from_a_free_position_steps_to_the_next_sample(canvas):
    # 2.7 is closer to 3: a snapped start would step on to 4.
    pos = _at(canvas, 2.7)
    assert _hover(canvas, pos)
    assert canvas.step_single_cursor(1, viewport_pos=pos)
    assert canvas.keyboard_cursor_x() == 3.0


@pytest.mark.parametrize("reset", ["keyboard", "hide", "dual", "data"])
def test_free_latch_is_cleared_by_every_invalidation(canvas, reset):
    pos = _at(canvas, 2.0, dx_px=6)
    assert _hover(canvas, pos, Qt.AltModifier)
    assert canvas._cursor._free_hover is not None
    if reset == "keyboard":
        canvas.step_single_cursor(1, viewport_pos=pos)
    elif reset == "hide":
        canvas.set_cursor_visible(False)
    elif reset == "dual":
        canvas.set_dual_cursor_mode(True)
    else:
        canvas.invalidate_custom_x_path_cache()
    assert canvas._cursor._free_hover is None
