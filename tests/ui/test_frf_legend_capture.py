"""Static FRF legend and the drawing rectangle used by cursor compositing."""
from __future__ import annotations

from dataclasses import replace

import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor, QPixmap
from PyQt5.QtWidgets import QWidget

from mf4_analyzer.ui.data_color import display_data_color
from mf4_analyzer.ui.pg_canvas.frf_canvas import PgFrfCanvas
from mf4_analyzer.ui.pinned_cursor_state import empty_collection, next_record
from tests.ui.test_frf_overlay import (
    OUT_X, OUT_Y, _control, _entry, _flat, _open_panel, _pin, _three_pairs,
)
from tests.ui.test_frf_overlay_ultraview import (
    _deliver, _flush, _queue_group, shown,
)
from tests.ui.test_pinned_cursor_capture import (
    _count_color, _install_chrome_colors, _make_stack, _place_on_canvas,
)


def _overlay(canvas):
    canvas.set_results(
        _three_pairs(), {"frequency_scale": "linear"},
        input_text="输入 X  Hammer_Force [N]", status_text="已完成 3/3",
    )


@pytest.fixture
def canvas(qtbot):
    widget = PgFrfCanvas()
    qtbot.addWidget(widget)
    widget.resize(650, 470)
    widget.show()
    _overlay(widget)
    qtbot.waitExposed(widget)
    return widget


def _footer(pix, canvas):
    y = round(pix.width() / canvas.width() * canvas.height())
    assert pix.height() > y
    return pix.copy(0, y, pix.width(), pix.height() - y).toImage()


@pytest.mark.parametrize("scale", [1, 2])
def test_footer_tracks_visible_colors_focus_status_and_excludes_controls(canvas, scale):
    first = canvas.grab_pixmap(scale)
    assert first.width() == canvas.grab().width() * scale
    footer = _footer(first, canvas)
    colors = [display_data_color(row.color) for row in canvas._legend.rows()]
    for color in colors:
        assert _count_color(footer, color, step=1, tol=0) > 5
    canvas._legend.btn_all.setText("MUST NOT APPEAR")
    canvas.setFocus()
    top = round(first.width() / canvas.width() * canvas._legend.height())

    def header():
        return canvas.grab_pixmap(scale).copy(0, 0, first.width(), top).toImage()

    assert header() == first.copy(0, 0, first.width(), top).toImage()
    previous = header()
    canvas.set_overlay_status("上次结果 · 已完成 3/4")
    assert previous != header()
    canvas.set_focus_output(OUT_Y)
    assert _footer(canvas.grab_pixmap(scale), canvas) != footer
    canvas.set_output_visible(OUT_X, False)
    footer = _footer(canvas.grab_pixmap(scale), canvas)
    assert _count_color(footer, colors[0], step=1, tol=0) == 0
    for color in colors[1:]:
        assert _count_color(footer, color, step=1, tol=0) > 5


def test_many_outputs_wrap_without_moving_live_canvas(canvas, qapp, qtbot):
    entries = [
        _entry(("hammer", f"Acceleration_measured_at_sensor_{i}"),
               _flat(range(4), 1 + i), i) for i in range(20)
    ]
    canvas.set_results(entries)
    qapp.processEvents()
    before = canvas._glw.geometry()
    original = canvas.grab_pixmap(1)
    narrow = _footer(original, canvas)
    panel = _open_panel(canvas._legend, qtbot)
    qtbot.waitExposed(panel)
    qapp.processEvents()
    assert canvas._glw.geometry() == before
    assert canvas.grab_pixmap(1).toImage() == original.toImage()
    for _ in range(19):
        qtbot.keyClick(panel.focusWidget(), Qt.Key_Down)
    assert canvas.grab_pixmap(1).toImage() == original.toImage()
    qtbot.mouseClick(_control(panel, "Info", entries[-1].output_key), Qt.LeftButton)
    assert canvas.grab_pixmap(1).toImage() == original.toImage()
    panel.hide()
    assert canvas._glw.geometry() == before
    canvas.resize(1400, 470)
    qapp.processEvents()
    wide = _footer(canvas.grab_pixmap(1), canvas)
    assert narrow.height() > wide.height()


@pytest.mark.parametrize("scale", [1, 2])
def test_capture_cursor_does_not_scale_into_frf_footer(qapp, qtbot, monkeypatch, scale):
    stack = _make_stack(qtbot, qapp)
    stack.set_mode("frf")
    canvas = stack.canvas_frf
    _overlay(canvas)
    qapp.processEvents()
    marker = QWidget(stack.stack)
    marker.resize(12, 12)
    y = canvas.height() - 8
    _place_on_canvas(stack, canvas, marker, x=30, y=y)
    magenta = QColor("#ff00aa")
    _install_chrome_colors(stack, {id(marker): magenta}, monkeypatch)
    monkeypatch.setattr(stack, "_iter_cursor_chrome_for_canvas", lambda _: (marker,))
    pix = stack.grab_presentation_pixmap(canvas, scale=scale, auto_preview=True)
    density = pix.width() / canvas.width()
    assert pix.toImage().pixelColor(round(36 * density), round((y + 6) * density)) == magenta
    assert _count_color(_footer(pix, canvas), magenta, step=1, tol=0) == 0


def test_export_and_ultraview_keep_static_key_even_during_handoff(shown, qtbot, monkeypatch):
    win, _, _, capture, page, ref = shown
    for ctx, result in _queue_group(win):
        _deliver(win, ctx, result)
    _flush()
    stack = win.chart_stack
    canvas = page.pane_canvas(0)
    exported = stack.capture_explicit_export_pixmap()
    assert not _footer(exported, canvas).isNull()
    previous = capture.current_digest_for(ref)
    panel = _open_panel(canvas._legend, qtbot)
    assert capture.current_digest_for(ref) == previous
    # A screen crop would include the menu button and omit the color key.
    transition = stack._page_transition
    monkeypatch.setattr(transition, "local_source_endpoint",
                        lambda *_: pytest.fail("Do not reuse a screen crop for FRF overlays"))
    image = capture._grab_image(page, ref)
    assert image is not None
    assert not _footer(QPixmap.fromImage(image), canvas).isNull()
    assert panel.isVisible()
    panel.hide()


def test_split_export_pins_and_footer_belong_to_each_pane(qapp, qtbot, monkeypatch):
    stack = _make_stack(qtbot, qapp, width=1400, height=840)
    stack.set_mode("frf")
    page = stack.page_frf
    page.enter_split()
    page.set_linked(False)
    qapp.processEvents()
    left, right = page.pane_canvas(0), page.pane_canvas(1)
    for canvas, output in ((left, OUT_X), (right, OUT_Y)):
        _overlay(canvas)
        canvas.set_output_visible(OUT_X if output == OUT_Y else OUT_Y, False)
        collection, _ = next_record(
            empty_collection(), replace(_pin(output, x=200.0), panel_expanded=True),
        )
        stack.set_pinned_cursors_for_canvas(canvas, collection)
    qapp.processEvents()
    pink, lime = QColor("#fa02fa"), QColor("#00ff00")
    mapping = {}
    for canvas, color in ((left, pink), (right, lime)):
        pill = stack._pinned_cursors.pills_for(canvas)[0]
        mapping[id(pill)] = color
    _install_chrome_colors(stack, mapping, monkeypatch)
    pix = page.grab_export_pixmap(scale=1.0)
    expected = [display_data_color(row.color) for row in left._legend.rows()]
    for canvas, color, index in ((left, pink, 0), (right, lime, 1)):
        width = round(canvas.width() * canvas.devicePixelRatioF())
        x = 0 if canvas is left else pix.width() - width
        pane = pix.copy(x, 0, width, pix.height())
        density = width / canvas.width()
        pill = stack._pinned_cursors.pills_for(canvas)[0]
        origin = canvas.mapTo(stack.stack, canvas.rect().topLeft())
        point = pill.geometry().center() - origin
        assert pane.toImage().pixelColor(round(point.x() * density),
                                         round(point.y() * density)) == color
        footer = _footer(pane, canvas)
        assert _count_color(footer, expected[index], step=1, tol=0) > 5
        assert _count_color(footer, expected[1 - index], step=1, tol=0) == 0


def test_comparison_exports_the_visible_key_for_each_view(shown):
    win, host, _, _, page, _ = shown
    manager = win.analysis_managers["frf"]
    manager.new_view(activate=False)
    peer = manager.get(1)
    peer.params = dict(host.params)
    win.open_comparison("frf", host.view_id, peer.view_id)
    left, right = page.pane_canvas(0), page.peer_cards()[0].canvas
    for canvas in (left, right):
        _overlay(canvas)
    left.set_output_visible(OUT_Y, False, user=False)
    right.set_output_visible(OUT_X, False, user=False)
    _flush()
    colors = [display_data_color(row.color) for row in left._legend.rows()]
    combined = page.grab_export_pixmap(scale=1)
    for view, canvas, index in ((host, left, 0), (peer, right, 1)):
        own = page.grab_view_pixmap(view.view_id, scale=1)
        x = 0 if canvas is left else combined.width() - own.width()
        footer = _footer(own, canvas)
        assert _footer(combined.copy(x, 0, own.width(), own.height()), canvas) == footer
        assert _count_color(footer, colors[index], step=1, tol=0) > 5
        assert _count_color(footer, colors[1 - index], step=1, tol=0) == 0
