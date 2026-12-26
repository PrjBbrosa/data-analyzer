"""Time captures follow the scrolled scene, without painting its navigation rail."""

import numpy as np
import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QPixmap
from PyQt5.QtWidgets import QWidget

from tests.ui.test_pinned_cursor_capture import _make_stack
from tests.ui.test_ultraview_capture import _make_coord, _ref


@pytest.fixture
def chart(qapp, qtbot):
    stack = _make_stack(qtbot, qapp, width=810, height=490)
    canvas = stack.canvas_time
    canvas._subplot_viewport.enabled = True
    x = np.linspace(0, 1, 121)
    canvas.plot_channels([
        (f"signal-{i}", True, x, np.sin(x * 6 + i), "#215acf", "Nm", "run")
        for i in range(12)
    ], mode="subplot")
    qapp.processEvents()
    assert canvas._subplot_viewport.bar.isVisible()
    return stack, canvas


def _pixels(image):
    image = image.convertToFormat(image.Format_RGBA8888)
    raw = image.constBits().asstring(image.sizeInBytes())
    return np.frombuffer(raw, np.uint8).reshape(image.height(), image.width(), 4)


@pytest.mark.parametrize("scale", [1, 2])
def test_capture_matches_scrolled_plot_and_axis_without_rail(chart, scale):
    stack, canvas = chart
    bar = canvas._subplot_viewport.bar
    plot = canvas._glw
    # Compare with the actual graphic scene (including the foreground X axis),
    # not a second path through the application capture code.
    refs = []
    for pos in (0, bar.maximum() // 2, bar.maximum()):
        bar.setValue(pos)
        anchor = canvas._subplot_viewport.anchor()
        density = plot.devicePixelRatioF() * scale
        reference = QPixmap(round(plot.width() * density), round(plot.height() * density))
        reference.setDevicePixelRatio(density)
        reference.fill(Qt.transparent)
        QWidget.render(plot, reference)
        reference.setDevicePixelRatio(1)
        capture = stack.grab_presentation_pixmap(canvas, scale=scale, auto_preview=True)
        assert capture.size() == reference.size()
        assert canvas._subplot_viewport.anchor() == anchor
        assert bar.value() == pos and bar.isVisible()
        expected = _pixels(reference.toImage())
        actual = _pixels(capture.toImage())
        assert np.array_equal(actual, expected)
        band = round(bar.pageStep() * capture.height() / canvas.height())
        assert actual[band + 5:, :, :3].min() < 210
        refs.append(actual)
    assert not np.array_equal(refs[0], refs[1])
    assert not np.array_equal(refs[1], refs[2])


@pytest.mark.parametrize("position", ["top", "middle", "bottom"])
def test_capture_flushes_pending_live_readout_and_keeps_remark(chart, qapp, position):
    stack, canvas = chart
    bar = canvas._subplot_viewport.bar
    stack.set_cursor_mode_for_canvas(canvas, "dual")
    canvas._cursor.ax, canvas._cursor.bx = .1, .8
    canvas._emit_dual_cursor_html()
    qapp.processEvents()
    bar.setValue({"top": 0, "middle": bar.maximum() // 2, "bottom": bar.maximum()}[position])
    # An explicit copy may arrive before the throttled live projection.
    stack.grab_presentation_pixmap(canvas)
    blocks = stack._pill._display_projection.blocks
    assert tuple(block.identity for block in blocks) == canvas.subplot_cursor_keys()
    anchor = canvas._subplot_viewport.anchor()
    for scale in (1, 2):
        base = _pixels(stack.grab_presentation_pixmap(canvas, scale=scale).toImage())
        assert not np.array_equal(base, _pixels(canvas.grab_pixmap(scale=scale).toImage()))
        active = canvas._subplot_viewport._active
        row = active[len(active) // 2]
        box = canvas.axes_list[row].view_box
        # The test compares consecutive paints, so keep the data limits
        # unchanged when adding the remark dot and its label.
        box.disableAutoRange()
        pos = canvas._glw.mapFromScene(box.sceneBoundingRect().center())
        canvas._annotations._add_remark(pos)
        assert canvas.remark_count() == 1
        marked = _pixels(stack.grab_presentation_pixmap(canvas, scale=scale).toImage())
        assert not np.array_equal(base, marked)
        again = _pixels(stack.grab_presentation_pixmap(canvas, scale=scale).toImage())
        assert np.array_equal(marked, again)
        canvas.clear_remarks()
        assert canvas._subplot_viewport.anchor() == anchor


def test_scroll_changes_only_bound_preview_and_reuses_identical_position(
    chart, qtbot, monkeypatch,
):
    stack, canvas = chart
    window, coord = _make_coord()
    window.chart_stack = stack

    def stale_transition(*args, **kwargs):
        pytest.fail("the transition endpoint includes the navigation rail")

    monkeypatch.setattr(stack, "transition_source_pixmap_for", stale_transition)
    ref = _ref(window.view_manager.get(0).view_id)
    coord.bind_canvas(canvas, ref)
    bar = canvas._subplot_viewport.bar
    capture = coord._capture
    try:
        qtbot.waitUntil(lambda: capture._is_stable(canvas, "time"))
        assert capture._try_publish_now(ref, canvas, "explicit")
        first = coord.store.get(ref)
        initial_digest = coord.current_digest_for(ref)
        revision = coord.presentation_revision_for(ref)
        keys = canvas.subplot_cursor_keys()
        bar.setValue(5)
        # Even a five-pixel movement changes the image, not the cursor members.
        assert keys == canvas.subplot_cursor_keys()
        digest = coord.current_digest_for(ref)
        assert digest != initial_digest
        qtbot.waitUntil(lambda: coord.presentation_revision_for(ref) > revision)
        assert capture._try_publish_now(ref, canvas, "explicit")
        second = coord.store.get(ref)
        assert second.image != first.image
        assert bar.value() == 5
        assert capture._try_publish_now(ref, canvas, "explicit")
        assert coord.store.get(ref) is second
        canvas.hide()
        assert coord.current_digest_for(ref) == digest
        coord.bind_canvas(canvas, _ref("other"))
        assert coord.current_digest_for(ref) == digest
    finally:
        coord.clear()
        coord.deleteLater()


def test_leaving_during_scroll_caches_current_dual_readout(chart, qtbot, qapp, monkeypatch):
    stack, canvas = chart
    window, coord = _make_coord()
    window.chart_stack = stack
    state = window.view_manager.get(0)
    ref = _ref(state.view_id)
    state.cursor_mode = "dual"
    stack.set_cursor_mode_for_canvas(canvas, "dual")
    canvas._cursor.ax, canvas._cursor.bx = .1, .8
    canvas._emit_dual_cursor_html()
    qapp.processEvents()
    coord.bind_canvas(canvas, ref)
    bar = canvas._subplot_viewport.bar
    projections = []
    refresh = stack._refresh_cursor_projection

    def count_refresh(source, **kwargs):
        projections.append(source)
        return refresh(source, **kwargs)

    try:
        qtbot.waitUntil(lambda: coord._capture._is_stable(canvas, "time"))
        monkeypatch.setattr(stack, "_refresh_cursor_projection", count_refresh)
        bar.setValue(bar.maximum())
        assert coord._capture._try_publish_now(ref, canvas, "leaving-bound-canvas")
        assert coord.store.get(ref).captured_digest == coord.current_digest_for(ref)
        assert bar.value() == bar.maximum()
        assert projections == [canvas]
    finally:
        coord.clear()
        coord.deleteLater()
