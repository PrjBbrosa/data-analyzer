"""Exercise the real spectrum viewport, including competing mouse gestures."""
import numpy as np
import pytest
from PyQt5.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtWidgets import QApplication

from mf4_analyzer.ui.pg_canvas.line_canvas import PgLineCanvas


def _entry(channel, fid="source", color="#276dee", note=""):
    samples = np.linspace(0, 1, 101)
    label = f"{fid} · {channel}"
    return dict(channel=channel, fid=fid, label=label, legend_label=label + note,
                freq=samples * 100, amp=samples, time=samples, signal=samples,
                color=color)


def _plot(canvas, *entries):
    canvas.plot_spectra(entries, xlim=(0., 100.), amp_label="Amplitude", title="FFT")
    QApplication.processEvents()


@pytest.fixture
def canvas(qtbot, monkeypatch):
    # Consecutive synthetic mouse moves must all reach the chart scene.
    import pyqtgraph as pg
    monkeypatch.setitem(pg.CONFIG_OPTIONS, "mouseRateLimit", 0)
    widget = PgLineCanvas()
    qtbot.addWidget(widget)
    widget.resize(940, 640)
    widget.show()
    _plot(widget, _entry("Rte_CenterFeelTorque_mCentFeel_NominalSteerTorque_xds16"),
          _entry("speed", color="#049a77"))
    return widget


def _hover(canvas, point):
    view = canvas._glw
    pos = view.mapFromScene(canvas._plot_amp.legend.mapToScene(point))
    event = QMouseEvent(QEvent.MouseMove, QPointF(pos),
                        QPointF(view.viewport().mapToGlobal(pos)),
                        Qt.NoButton, Qt.NoButton, Qt.NoModifier)
    QApplication.sendEvent(view.viewport(), event)
    QApplication.processEvents()


def _gesture(canvas, point, delta=QPoint()):
    _hover(canvas, point)
    view = canvas._glw
    start = view.mapFromScene(canvas._plot_amp.legend.mapToScene(point))
    for kind, pos, button, held in [
        (QEvent.MouseButtonPress, start, Qt.LeftButton, Qt.LeftButton),
        (QEvent.MouseMove, start + delta, Qt.NoButton, Qt.LeftButton),
        (QEvent.MouseButtonRelease, start + delta, Qt.LeftButton, Qt.NoButton),
    ]:
        event = QMouseEvent(kind, QPointF(pos), QPointF(view.viewport().mapToGlobal(pos)),
                            button, held, Qt.NoModifier)
        QApplication.sendEvent(view.viewport(), event)
    QApplication.processEvents()


def test_fixed_legend_does_not_steal_chart_drags_or_toggle_curves(canvas):
    plot = canvas._plot_amp
    legend = plot.legend
    body = legend.mapRectToItem(plot.vb, legend.shape().boundingRect())
    assert plot.vb.width() - body.right() == pytest.approx(12, abs=1)
    assert body.top() == pytest.approx(12)
    assert canvas._plot_time.legend is None
    plot.vb.setMouseMode(plot.vb.PanMode)
    start = legend.pos()
    ranges = plot.vb.viewRange()
    _gesture(canvas, QPointF(67, 24), QPoint(-90, 20))
    assert plot.vb.viewRange() != ranges
    assert legend.pos() == start
    _gesture(canvas, QPointF(24, 24))
    assert all(c.isVisible() for c in canvas._amp_curves)


def test_pin_drag_repin_and_clamp_without_placing_fft_cursors(canvas):
    plot = canvas._plot_amp
    legend = plot.legend
    canvas.set_cursor_mode("dual")
    ranges = plot.vb.viewRange()
    start = legend.pos()
    pin = legend.pin_rect().center()
    _gesture(canvas, pin)
    assert not legend.fixed
    _gesture(canvas, QPointF(45, 24), QPoint(-125, 55))
    assert legend.pos() == start + QPointF(-125, 55)
    assert plot.vb.viewRange() == ranges
    assert canvas._cursor_a_frequency is None and canvas._cursor_b_frequency is None
    _gesture(canvas, QPointF(65, 24), QPoint(-1500, 1500))
    assert not legend._hover
    assert legend.pos().x() - plot.vb.pos().x() == pytest.approx(12)
    _gesture(canvas, pin)
    assert legend.fixed
    canvas.resize(510, 480)
    QApplication.processEvents()
    assert plot.vb.sceneBoundingRect().contains(legend.sceneBoundingRect())
    assert legend.pos().x() - plot.vb.pos().x() == pytest.approx(12)
    _plot(canvas, _entry("speed"))
    assert legend.fixed and legend.pos().x() - plot.vb.pos().x() == pytest.approx(12)
    canvas.full_reset()
    assert not legend.isVisible() and not legend.items
    _plot(canvas, _entry("speed"))
    assert legend.fixed and legend.pos().x() - plot.vb.pos().x() > 12


def test_full_channel_names_only_elide_when_the_plot_is_narrow(canvas):
    channels = ["Rte_TAS_mTorsionBarTorque_xds16", "Rte_TLC_mLimMotorTorque_xds16"]
    entries = [_entry(channel) for channel in channels]
    _plot(canvas, *entries)
    legend = canvas._plot_amp.legend
    assert legend._rows == channels

    canvas.resize(280, 480)
    QApplication.processEvents()
    assert legend.isVisible()
    assert all(row.startswith("Rte_") and "…" in row and row.endswith("16")
               for row in legend._rows)
    _hover(canvas, QPointF(32, 10))
    assert legend.toolTip() == entries[0]["legend_label"]
    canvas.resize(940, 640)
    QApplication.processEvents()
    assert legend._rows == channels


def test_channel_names_are_display_only_and_preserve_source_and_reference(canvas):
    legend = canvas._plot_amp.legend
    assert legend.labels == ["Rte_CenterFeelTorque_mCentFeel_NominalSteerTorque_xds16", "speed"]
    assert canvas._amp_curves[0].name().startswith("source · Rte_")
    note = " · dBA re 1×10⁻⁶ m/s²"
    _plot(canvas, _entry("Rte_TAS_mTorsionBarTorque_xds16", note=note))
    assert legend._rows == ["Rte_TAS_mTorsionBarTorque_xds16" + note]
    entries = [_entry("vib", fid, note=note) for fid in ("left", "right")]
    _plot(canvas, *entries)
    assert legend.labels == [e["legend_label"] for e in entries]
    _plot(canvas, _entry("Rte_Speed_mFront_xds16"), _entry("Rte_Speed_mRear_xds16"))
    assert len(set(legend.labels)) == 2
    canvas.plot_time_preview([], clear_spectrum=True)
    assert not legend.isVisible() and not legend.items


def test_capture_keeps_live_swatch_color_and_omits_pin(canvas):
    from mf4_analyzer.ui._axis_handle import PgAxisHandle

    view = canvas._glw
    legend = canvas._plot_amp.legend
    line = PgAxisHandle(canvas._plot_amp, owner_canvas=canvas).get_lines()[0]
    line.set_color("#a64b85")
    expected = canvas._amp_curves[0].opts["pen"].color()
    _hover(canvas, legend.pin_rect().center())
    screen = view.grab()
    exported = canvas.grab_pixmap(scale=1)

    def patch(pixmap, point):
        p = view.mapFromScene(legend.mapToScene(point))
        scale = pixmap.devicePixelRatioF()
        image = pixmap.toImage()
        return [image.pixelColor(round((p.x() + dx) * scale), round((p.y() + dy) * scale))
                for dx in range(-4, 5) for dy in range(-4, 5)]

    for pixmap in (screen, exported):
        assert expected in patch(pixmap, QPointF(15, 13))
    pin = legend.pin_rect().center()
    assert patch(screen, pin) != patch(exported, pin)
    assert patch(view.grab(), pin) == patch(screen, pin)


def test_dragging_free_legend_over_existing_cursor_does_not_move_cursor(canvas):
    plot = canvas._plot_amp
    legend = plot.legend
    canvas.set_cursor_mode("dual")
    start = QPointF(60, 24)
    hz = plot.vb.mapSceneToView(legend.mapToScene(start)).x()
    canvas.set_dual_cursor_frequencies(hz, 20.)
    original = (canvas._cursor_a_frequency, canvas._cursor_b_frequency)
    before = legend.pos()
    _gesture(canvas, legend.pin_rect().center())
    _gesture(canvas, start, QPoint(-80, 60))
    assert legend.pos() == before + QPointF(-80, 60)
    assert (canvas._cursor_a_frequency, canvas._cursor_b_frequency) == original


def test_legend_light_pixels_and_decoration_only_while_hovered(canvas, monkeypatch):
    from PyQt5.QtGui import QImage, QPainter

    _plot(canvas, _entry("FricCompensation"), _entry("MotPlausi_Core0"))
    legend = canvas._plot_amp.legend
    rect = legend.shape().boundingRect()
    assert rect.width() * rect.height() <= 211 * 74 * .60
    assert legend._rows == ["FricCompensation", "MotPlausi_Core0"]

    def painted():
        image = QImage(rect.size().toSize(), QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        try:
            legend.paint(painter, None)
        finally:
            painter.end()
        return image

    pin = legend.pin_rect().center()
    _hover(canvas, QPointF(-10, 20))
    idle = painted()
    assert idle.pixelColor(pin.toPoint()).alpha() == pytest.approx(255 * .54, abs=1)
    assert idle.pixelColor(0, 0).alpha() == 0
    _hover(canvas, pin)
    locked = painted()
    assert locked.pixelColor(pin.toPoint()).alpha() > 230
    _gesture(canvas, pin)
    assert not legend.fixed
    assert painted() != locked
    with legend.capture():
        assert painted() == idle
    with monkeypatch.context() as m:
        m.setattr(canvas._glw.scene(), "_moveEventIsAllowed", lambda: False)
        _hover(canvas, QPointF(-10, 20))
    assert not legend.fixed
    assert painted() == idle
    assert legend.shape().boundingRect() == rect
    for event_type in (QEvent.Leave, QEvent.FocusOut, QEvent.WindowDeactivate):
        _hover(canvas, pin)
        assert painted() != idle
        QApplication.sendEvent(canvas._glw.viewport(), QEvent(event_type))
        assert painted() == idle


def test_hidden_pin_does_not_claim_press(canvas):
    legend = canvas._plot_amp.legend
    view = canvas._glw
    _hover(canvas, QPointF(-10, 20))
    pos = view.mapFromScene(legend.mapToScene(legend.pin_rect().center()))
    event = QMouseEvent(QEvent.MouseButtonPress, QPointF(pos),
                        Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    assert not legend.handle_event(view, event)


def test_narrow_legend_overflow_keeps_full_names(canvas):
    canvas.resize(330, 300)
    entries = [_entry("left" * 12 + str(i) + "right" * 12) for i in range(20)]
    _plot(canvas, *entries)
    legend = canvas._plot_amp.legend
    count = len(legend._rows)
    assert 2 <= count < len(entries)
    assert len(set(legend._rows)) == count
    assert canvas._plot_amp.vb.sceneBoundingRect().contains(legend.sceneBoundingRect())
    _hover(canvas, QPointF(32, 10))
    assert legend.toolTip() == entries[0]["legend_label"]
    _hover(canvas, QPointF(32, legend.boundingRect().bottom() - 10))
    assert legend.toolTip().split("<br>") == [
        entry["legend_label"] for entry in entries[count - 1:]
    ]
