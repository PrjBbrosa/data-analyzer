"""Move real viewport events through the competing time and FFT tools."""

from unittest.mock import Mock

import numpy as np
import pytest
from PyQt5.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt5.QtGui import QMouseEvent, QNativeGestureEvent, QTouchDevice, QTouchEvent, QWheelEvent
from PyQt5.QtWidgets import QApplication

from mf4_analyzer.ui.pg_canvas.canvas import TimeDomainCanvasPG
from mf4_analyzer.ui.pg_canvas.line_canvas import PgLineCanvas


@pytest.fixture(params=("time", "amp", "preview"))
def graph(request, qtbot, qapp):
    panel = request.param
    canvas = TimeDomainCanvasPG() if panel == "time" else PgLineCanvas()
    qtbot.addWidget(canvas)
    canvas.resize(830, 600)
    canvas.show()
    t = np.linspace(0, 10, 101)
    y = np.sin(t)
    if panel == "time":
        canvas.plot_channels([("speed", True, t, y, "#138663", "rpm", "a")], mode="subplot")
        vb = canvas.axes_list[0].view_box
    else:
        entry = dict(label="speed", fid="a", channel="speed", color="#138663",
                     freq=t, amp=y, time=t, signal=y)
        canvas.plot_spectra([entry], xlim=(0., 10.), amp_label="Amplitude", title="FFT")
        vb = (canvas._plot_amp if panel == "amp" else canvas._plot_time).vb
    qapp.processEvents()
    # Let pyqtgraph measure the first set of tick labels before deriving
    # pointer positions. Cocoa defers this step until the first paint.
    canvas.grab()
    qapp.processEvents()
    point = canvas._glw.mapFromScene(vb.mapViewToScene(QPointF(t[45], y[45])))
    return canvas, point


def send(canvas, pos, kind=QEvent.MouseMove, down=False, modifiers=Qt.NoModifier):
    viewport = canvas._glw.viewport()
    btn = Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton
    event = QMouseEvent(kind, QPointF(pos), QPointF(viewport.mapToGlobal(pos)), btn,
                        Qt.LeftButton if down else Qt.NoButton, modifiers)
    QApplication.sendEvent(viewport, event)


def mode(canvas, value):
    if isinstance(canvas, PgLineCanvas):
        canvas.set_cursor_mode(value)
    else:
        canvas.set_cursor_visible(value != "off")
        canvas.set_dual_cursor_mode(value == "dual")


def reveal(canvas, point):
    send(canvas, point)
    hover = canvas._curve_hover
    assert hover.timer.isActive()
    hover.timer.stop()
    hover.refresh()
    assert hover.isVisible() and hover.sample is not None
    assert hover.action_rect.isEmpty()
    return hover._body.center()


def click(c, pos, modifiers=Qt.NoModifier):
    send(c, pos, QEvent.MouseButtonPress, True, modifiers)
    send(c, pos, QEvent.MouseButtonRelease, False, modifiers)


def finish_click(c):
    h = c._curve_hover
    assert h.isVisible() and h.timer.isActive()
    assert h.timer.interval() == QApplication.doubleClickInterval()
    h.timer.stop()
    h.timer.timeout.emit()


@pytest.mark.parametrize("value", ["single", "dual"])
def test_cursor_stops_shortcut_even_when_no_cursor_line_is_visible(graph, value, monkeypatch):
    c, p = graph
    send(c, p)
    h = c._curve_hover
    assert h.timer.isActive()
    mode(c, value)
    assert not h.timer.isActive()
    mode(c, "off")
    assert not h.timer.isActive()
    pos = reveal(c, p)
    send(c, pos, QEvent.MouseButtonPress, True)
    mode(c, value)
    assert not h.isVisible() and h.sample is None
    c.hide_live_cursor_items()
    monkeypatch.setattr("mf4_analyzer.ui.pg_canvas.curve_hover.pick_sample",
                        lambda *a, **k: pytest.fail("unexpected shortcut query"))
    send(c, pos, QEvent.MouseButtonRelease)
    for dx in range(10):
        send(c, p + QPoint(dx, 0))
        assert not h.timer.isActive()
    h.refresh()
    assert c.remark_count() == 0 and not h.isVisible()
    mode(c, "off")
    assert not h.timer.isActive() and not h.isVisible()


def test_move_to_readout_creates_one_regular_remark_and_delete_only_it(graph):
    c, p = graph
    pos = reveal(c, p)
    h = c._curve_hover
    expected = h.sample
    for j in range(1, 11):
        send(c, p + (pos - p) * (j / 10))
        assert h.sample is expected
    send(c, pos, QEvent.MouseButtonPress, True)
    send(c, pos, QEvent.MouseButtonRelease)
    assert c.remark_count() == 0
    finish_click(c)
    assert c.remark_count() == 1 and not h.isVisible()
    assert c.snapshot_remarks()[0]["x"] == pytest.approx(expected.x)
    assert c.snapshot_remarks()[0]["y"] == pytest.approx(expected.y)
    assert c.remark_count() == 1
    remarks = c._remarks if isinstance(c, PgLineCanvas) else c._annotations.remarks
    text = remarks[0]["text"]
    assert "X=" not in text.textItem.toPlainText()
    QApplication.processEvents()
    label = c._glw.mapFromScene(text.sceneBoundingRect().center())
    send(c, label + QPoint(15, 0))
    send(c, label)
    if h.timer.isActive():
        h.timer.stop()
        h.refresh()
    assert h.isVisible() and h.sample is None
    pos = h.action_rect.center()
    send(c, pos, QEvent.MouseButtonPress, True)
    send(c, pos, QEvent.MouseButtonRelease)
    assert not c.snapshot_remarks() and c.remark_count() == 0


def test_cancel_drag_and_expire_without_intercepting_normal_input(graph):
    c, p = graph
    pos = reveal(c, p)
    h = c._curve_hover
    send(c, pos, QEvent.MouseButtonPress, True)
    send(c, pos + QPoint(60, 0), down=True)
    send(c, pos, QEvent.MouseButtonRelease)
    assert c.remark_count() == 0 and not h.isVisible()
    send(c, p)
    c.set_remark_enabled(True)
    send(c, p)
    assert not h.timer.isActive()
    c.set_remark_enabled(False)
    send(c, p, down=True)
    assert not h.timer.isActive()
    send(c, p)
    h.set_focused(False)
    assert not h.timer.isActive()
    h.set_focused(True)
    assert not h.timer.isActive()
    send(c, p)
    c.hide()
    assert not h.timer.isActive()


def _interior_trigger(graph):
    c, p = graph
    if isinstance(c, PgLineCanvas) and c._plot_time.vb.sceneBoundingRect().contains(
            c._glw.mapToScene(p)):
        # The nice Y grid can put this trough just 2 px above the bottom
        # axis. Leave space for the 6–13 px motion away from the readout.
        vb = c._plot_time.vb
        vb.setYRange(-1.5, 1.5, padding=0)
        p = c._glw.mapFromScene(vb.mapViewToScene(QPointF(4.5, np.sin(4.5))))
    return c, p


def test_dwell_near_dot_allows_one_pixel_drift_only_for_same_sample(graph, monkeypatch):
    from mf4_analyzer.ui.pg_canvas import curve_hover

    c, p = _interior_trigger(graph)
    h = c._curve_hover
    reveal(c, p)
    original = h.sample
    # Approach the six-pixel boundary from the side away from the readout.
    sign = -1 if h._body.center().y() > p.y() else 1
    edge = p + QPoint(0, 6 * sign)
    delta = original.pos - QPointF(edge)
    if QPointF.dotProduct(delta, delta) > 36:
        edge -= QPoint(0, sign)
    outside = edge + QPoint(0, sign)
    h.cancel()
    reveal(c, edge)
    assert h.sample == original and h._preview_part(edge) == "dot"
    pick = Mock(wraps=curve_hover.pick_sample)
    monkeypatch.setattr(curve_hover, "pick_sample", pick)
    send(c, outside)
    click(c, outside)
    pick.assert_not_called()
    finish_click(c)
    assert c.snapshot_remarks()[0]["x"] == original.x


def _distance(a, b):
    delta = QPointF(a) - b
    return np.sqrt(QPointF.dotProduct(delta, delta))


@pytest.fixture
def two_spectra(qtbot, qapp, monkeypatch):
    c = PgLineCanvas()
    qtbot.addWidget(c)
    c.resize(830, 600)
    c.show()
    t = np.linspace(0., 10., 2001)
    y = .2 + .06 * t
    entries = [dict(label=n, fid="a", channel=n, color=color, freq=t, amp=data,
                    time=t, signal=data) for n, color, data in
               [("first", "#1a72db", y - .15), ("second", "#138663", y)]]
    c.plot_spectra(entries, xlim=(0., 10.), amp_label="Amplitude", title="FFT")
    vb = c._plot_amp.vb
    vb.setYRange(0., 1., padding=0)
    c.select_time_entry(0)
    qapp.processEvents()
    c.grab()
    qapp.processEvents()
    p = c._glw.mapFromScene(vb.mapViewToScene(QPointF(5., .5)))
    calls, signals = [], []
    select = c.select_time_entry

    def track(index):
        calls.append(index)
        return select(index)

    def emitted():
        signals.append(c._selected_time_entry_idx)

    monkeypatch.setattr(c, "select_time_entry", track)
    c.time_source_selected.connect(emitted)
    return c, p, calls, signals


def test_fft_blank_click_leaves_zoom_and_selection_alone(two_spectra, qapp):
    c, p, calls, signals = two_spectra
    vb = c._plot_time.vb
    vb.setRange(xRange=(2., 4.), yRange=(-1., 1.), padding=0)
    qapp.processEvents()
    before = vb.viewRange()
    for _ in range(3):
        click(c, p - QPoint(0, 90))
        qapp.processEvents()
    assert (calls, signals, c._selected_time_entry_idx) == ([], [], 0)
    assert vb.viewRange() == before


@pytest.mark.parametrize("log", [False, True])
def test_fft_pick_drawn_segment_not_nearest_bin_or_gap(two_spectra, qapp, log):
    c, _, calls, signals = two_spectra
    if log:
        c.set_user_appearances({"spectrum": {"x_scale": "log", "y_scale": "log"}})
    x = np.array([1., 10., 100.])
    # The first curve has a gap across the second curve's diagonal.
    entries = [dict(label="same", fid=str(i), channel="sig", time=x, signal=x,
                    freq=x, amp=y) for i, y in enumerate(
                        [np.array([10., np.nan, 10.]), np.array([1., 10., 100.])])]
    c.plot_spectra(entries, xlim=(1., 100.), amp_label="Amplitude", title="FFT",
                   y_auto=False, y_min=1., y_max=100.)
    qapp.processEvents()
    c.grab()
    qapp.processEvents()
    vb = c._plot_amp.vb

    def at(x, y):
        return c._glw.mapFromScene(vb.mapViewToScene(QPointF(x, y)))

    mid = 1.5 if log else 55.
    click(c, at(mid, 1. if log else 10.))
    assert (calls, signals) == ([], [])
    click(c, at(mid, mid))
    assert (calls, signals) == ([1], [1])
    c._amp_curves[1].hide()
    click(c, at(mid, mid))
    assert (calls, signals) == ([1], [1])


def test_fft_stale_spectrum_cannot_claim_an_unrelated_preview(two_spectra):
    c, p, calls, signals = two_spectra
    new = dict(c._entries[1], fid="replacement")
    c.plot_time_preview([new], clear_spectrum=False)
    preview, = c._time_curves
    click(c, p)
    assert not signals
    assert c._time_curves == [preview] and preview._overlay_source == ("replacement", "second")


def test_fft_pick_ignores_clipped_curve_just_outside_plot(two_spectra, qapp):
    c, _, calls, signals = two_spectra
    vb = c._plot_amp.vb
    c._amp_curves[1].setData([0., 10.], [1.005, 1.005])
    vb.setYRange(0., 1., padding=0)
    qapp.processEvents()
    pos = c._glw.mapFromScene(vb.mapViewToScene(QPointF(5., .995)))
    click(c, pos)
    assert (calls, signals) == ([], [])


def test_fft_tracking_trigger_owns_click_but_unarmed_click_selects(two_spectra):
    c, p, calls, signals = two_spectra
    reveal(c, c._glw.mapFromScene(c._plot_amp.vb.mapViewToScene(QPointF(4., .44))))
    h = c._curve_hover
    target = p - QPoint(0, 10)
    reveal(c, target)
    point = h.sample
    assert 7 < _distance(target, point.pos) <= 12
    assert point.source[:2] == ("a", "second")
    click(c, target)
    assert (calls, signals, c._selected_time_entry_idx) == ([], [], 0)
    finish_click(c)
    mark, = c._remarks
    assert (mark["source"], mark["panel"], mark["data_x"], mark["data_y"]) == (
        point.source, point.panel, point.x, point.y)
    c.clear_remarks()
    click(c, p)
    assert (calls, signals, c._selected_time_entry_idx) == ([1], [1], 1)


@pytest.mark.parametrize("target", ["hover", "dot", "text"])
def test_fft_existing_mark_does_not_select_or_offer_duplicate(two_spectra, target, qapp):
    c, p, calls, signals = two_spectra
    reveal(c, p)
    h = c._curve_hover
    pos = h.sample.pos.toPoint()
    click(c, pos)
    finish_click(c)
    qapp.processEvents()
    text = c._remarks[0]["text"]
    if target == "hover":
        send(c, pos + QPoint(35, 0))
        send(c, p)
        h.timer.stop()
        h.refresh()
        assert h.sample is None
    else:
        click(c, pos if target == "dot" else c._glw.mapFromScene(text.sceneBoundingRect().center()))
    assert c.remark_count() == 1
    assert (calls, signals, c._selected_time_entry_idx) == ([], [], 0)


def test_fft_leader_does_not_capture_source_click(two_spectra):
    from mf4_analyzer.ui.pg_canvas.remarks import RemarkArtist

    c, p, calls, signals = two_spectra
    reveal(c, p)
    click(c, p)
    finish_click(c)
    mark, = c._remarks
    # Aim the leader along the rising curve so its midpoint is a real hit.
    target = mark["vb"].mapViewToScene(QPointF(6.3, .2 + .06 * 6.3))
    RemarkArtist.move_label(mark, target.x(), target.y() - mark["text"].boundingRect().height())
    leader = mark["leader"]
    assert leader.isVisible()
    xs, ys = leader.getData()
    mid = mark["vb"].mapViewToScene(QPointF(np.mean(xs), np.mean(ys)))
    click(c, c._glw.mapFromScene(mid))
    assert (calls, signals, c._selected_time_entry_idx) == ([1], [1], 1)
    assert c.remark_count() == 1


def test_tracking_same_sample_refreshes_fixed_trigger(graph):
    from mf4_analyzer.ui.pg_canvas.hover_sampling import pick_sample

    c, p = _interior_trigger(graph)
    reveal(c, p)
    h = c._curve_hover
    point, layout = h.sample, h._layout
    # Move normal to the local slope, staying nearest to the same sample.
    for dx, dy in ((0, 10), (0, -10), (6, -8), (-6, 8)):
        pos = p + QPoint(dx, dy)
        if (not h._body.contains(pos)
                and pick_sample(c, pos, fft=h.fft, radius=12) == point):
            break
    else:
        pytest.fail("No off-centre hit on the same sample")
    # Cross the approach boundary before the next coalesced query.
    send(c, p + QPoint(110, -30))
    reveal(c, pos)
    assert h.sample == point and h._layout is layout
    step = QPoint(0, 1 if dy > 0 else -1)
    for i in (1, 2, 3):
        send(c, pos + step * i)
        assert bool(h._preview_part(pos + step * i)) == (i <= 2)
    send(c, p + QPoint(110, -30))
    reveal(c, pos)
    edge = pos + 2 * step
    send(c, edge)
    send(c, edge, QEvent.MouseButtonPress, True)
    send(c, edge + step, down=True)
    send(c, edge + step, QEvent.MouseButtonRelease)
    finish_click(c)
    assert c.snapshot_remarks()[0]["x"] == point.x


def _dense_time(qtbot, qapp, t, y):
    c = TimeDomainCanvasPG()
    qtbot.addWidget(c)
    c.resize(830, 440)
    c.show()
    c.plot_channels([("Torque", True, t, y, "#138663", "Nm", "a")], mode="subplot")
    vb = c.axes_list[0].view_box
    vb.setYRange(-.06, .06)
    qapp.processEvents()
    c.grab()
    qapp.processEvents()
    return c, vb


def _conflicting_pick(c, p):
    from mf4_analyzer.ui.pg_canvas.hover_sampling import pick_sample

    # An extra pixel of search radius can change peak snapping. Search
    # both sides of the peak, allowing for platform-specific tick margins.
    for dx in (-8, 8, -7, 7, -6, 6, -9, 9):
        for dy in (-6, 6, -7, 7):
            pos = p + QPoint(dx, dy)
            a = pick_sample(c, pos, fft=False, radius=7)
            if a is None or not 6 < _distance(pos, a.pos) <= 7:
                continue
            b = pick_sample(c, pos, fft=False, radius=8)
            if b is not None and a.index != b.index:
                return pos, a
    pytest.fail("No conflicting 7/8 px picks near this peak")


@pytest.mark.parametrize("case", ["peak", "repick", "follow_peak"])
def test_peak_trigger_commits_displayed_sample_without_repick(case, qtbot, qapp, monkeypatch):
    from mf4_analyzer.ui.pg_canvas import curve_hover

    t = np.linspace(70.55, 72.55, 2001)
    y = .0332 * np.cos(2 * np.pi * .9 * (t - 71.55))
    c, vb = _dense_time(qtbot, qapp, t, y)
    p = c._glw.mapFromScene(vb.mapViewToScene(QPointF(71.55, .0332)))
    if case == "repick":
        pos, expected = _conflicting_pick(c, p)
    else:
        pos = p + QPoint(8 if case == "peak" else 13, 0)
        if case == "follow_peak":
            reveal(c, c._glw.mapFromScene(vb.mapViewToScene(QPointF(t[800], y[800]))))
    reveal(c, pos)
    point = c._curve_hover.sample
    if case == "repick":
        assert point == expected
    else:
        assert point.extremum == "峰"
        low = 7 if case == "peak" else 12
        assert low < _distance(pos, point.pos) <= low + 2
    pick = Mock(wraps=curve_hover.pick_sample)
    monkeypatch.setattr(curve_hover, "pick_sample", pick)
    click(c, pos)
    finish_click(c)
    pick.assert_not_called()
    mark, = c.snapshot_remarks()
    assert (mark["x"], mark["y"]) == (t[point.index], y[point.index])


@pytest.mark.parametrize("target", ["dot", "body"])
def test_short_click_can_leave_target_edge(graph, target):
    c, p = graph
    reveal(c, p)
    h = c._curve_hover
    point = h.sample
    if target == "body":
        edge = QPoint(h._body.left(), h._body.center().y())
    else:
        edge = point.pos.toPoint() - QPoint(5, 0)
    send(c, edge)
    send(c, edge, QEvent.MouseButtonPress, True)
    send(c, edge - QPoint(2, 0), down=True)
    send(c, edge - QPoint(2, 0), QEvent.MouseButtonRelease)
    finish_click(c)
    assert c.snapshot_remarks()[0]["x"] == point.x


def test_long_hold_then_one_pixel_move_belongs_to_scene(graph, qtbot):
    c, p = graph
    reveal(c, p)
    vb = c._curve_hover.sample.vb
    before = vb.viewRange()[0]
    send(c, p, QEvent.MouseButtonPress, True)
    qtbot.wait(700)
    send(c, p + QPoint(1, 0), down=True)
    send(c, p + QPoint(1, 0), QEvent.MouseButtonRelease)
    qtbot.waitUntil(c._curve_hover.isHidden, timeout=500)
    assert vb.viewRange()[0] != before and c.remark_count() == 0


def test_release_only_at_scene_threshold_does_not_mark(graph):
    c, p = graph
    reveal(c, p)
    send(c, p, QEvent.MouseButtonPress, True)
    send(c, p + QPoint(5, 0), QEvent.MouseButtonRelease)
    assert c.remark_count() == 0 and not c._curve_hover.timer.isActive()


def test_bent_approach_keeps_sample_but_gap_is_not_clickable(graph):
    c, p = graph
    body = reveal(c, p)
    h = c._curve_hover
    original, layout = h.sample, h._layout
    turn = p + QPoint(-7 if body.x() < p.x() else 7, -8 if body.y() > p.y() else 8)
    for a, b in ((p, turn), (turn, body)):
        for j in range(1, 17):
            send(c, a + (b - a) * (j / 16))
            assert h.sample is original and h._layout is layout
    click(c, body)
    finish_click(c)
    assert c.snapshot_remarks()[0]["x"] == original.x
    c.clear_remarks()
    reveal(c, p)
    send(c, turn)
    click(c, turn)
    assert not c.remark_count() and not h.timer.isActive()


def _show_delete(c, p):
    pos = reveal(c, p)
    click(c, pos)
    finish_click(c)
    QApplication.processEvents()
    h = c._curve_hover
    text = h._labels()[0]["text"]
    center = c._glw.mapFromScene(text.sceneBoundingRect().center())
    send(c, center + QPoint(12, 0))
    send(c, center)
    h.timer.stop()
    h.refresh()
    assert h.isVisible() and not h.action_rect.isEmpty()
    return center, h.action_rect.center()


def test_move_from_label_to_delete_through_gap_and_back(graph):
    c, p = graph
    start, target = _show_delete(c, p)
    h = c._curve_hover
    for j in range(1, 101):
        send(c, start + (target - start) * (j / 100))
        assert h.isVisible() and not h.timer.isActive()
    outside = target - QPoint(0, 11)
    send(c, outside)
    assert h.isVisible() and h.timer.isActive()
    send(c, target)
    assert not h.timer.isActive()
    click(c, target)
    assert not c.remark_count()


@pytest.mark.parametrize("gesture", ["gap", "corner", "drag", "modified", "expire"])
def test_delete_requires_plain_click_inside_visible_cross(graph, gesture, qtbot):
    c, p = graph
    start, target = _show_delete(c, p)
    h = c._curve_hover
    if gesture == "gap":
        gap = QPoint(target.x() + (11 if start.x() > target.x() else -11), target.y())
        send(c, gap)
        click(c, gap)
    elif gesture == "corner":
        corner = h.action_rect.intersected(h._body).center()
        send(c, corner)
        click(c, corner)
    elif gesture == "drag":
        send(c, target, QEvent.MouseButtonPress, True)
        send(c, target + QPoint(6, 0), down=True)
        send(c, target, QEvent.MouseButtonRelease)
    elif gesture == "modified":
        click(c, target, Qt.ShiftModifier)
    else:
        send(c, target - QPoint(0, 11))
        qtbot.waitUntil(h.isHidden, timeout=600)
        click(c, target)
    assert c.remark_count() == 1 and not h.timer.isActive()


def test_drag_visible_label_corner_preserves_the_mark(graph):
    c, p = graph
    _show_delete(c, p)
    h = c._curve_hover
    corner = h.action_rect.intersected(h._body).center()
    text = h._labels()[0]["text"]
    origin = text.sceneBoundingRect().center()
    send(c, corner, QEvent.MouseButtonPress, True)
    assert not h.grabbed
    for dx in (6, 12, 18):
        send(c, corner + QPoint(dx, 0), down=True)
    send(c, corner + QPoint(18, 0), QEvent.MouseButtonRelease)
    assert c.remark_count() == 1
    assert text.sceneBoundingRect().center().x() > origin.x() + 10


def test_sweep_then_dwell_and_leave_no_stale_work(graph, monkeypatch, qtbot):
    from mf4_analyzer.ui.pg_canvas import curve_hover

    c, p = graph
    h = c._curve_hover
    calls = []
    original = curve_hover.pick_sample

    def spy(canvas, pos, **kwargs):
        calls.append(pos)
        return original(canvas, pos, **kwargs)

    monkeypatch.setattr(curve_hover, "pick_sample", spy)
    for n in range(60, -1, -1):
        send(c, p + QPoint(n * 4, 0))
    assert not calls and h.timer.isActive() and h.timer.interval() == 180
    qtbot.waitUntil(h.isVisible, timeout=900)
    assert calls == [p]
    send(c, p + QPoint(0, -90))
    assert h.timer.interval() == 33
    qtbot.waitUntil(h.isHidden, timeout=900)
    assert len(calls) == 2 and not h.timer.isActive()
    reveal(c, p)
    qtbot.keyClick(c._glw, Qt.Key_Escape)
    assert not h.isVisible() and not h.timer.isActive()
    h.set_enabled(False)
    send(c, p)
    assert not h.timer.isActive()


def test_capture_excludes_shortcut_and_does_not_clear_regular_remark(graph):
    c, p = graph
    reveal(c, p)
    h = c._curve_hover
    from mf4_analyzer.ui.ultraview_capture_facts import hide_transient_overlays

    with hide_transient_overlays(c):
        assert not h.isVisible()
    assert h.isVisible()
    screenshot = c.grab_pixmap(scale=1).toImage()
    h.cancel()
    assert c.grab_pixmap(scale=1).toImage() == screenshot
    pos = reveal(c, p)
    send(c, pos, QEvent.MouseButtonPress, True)
    send(c, pos, QEvent.MouseButtonRelease)
    assert h._pending and c.grab_pixmap(scale=1).toImage() == screenshot
    finish_click(c)
    assert c.grab_pixmap(scale=1).toImage() != screenshot
    assert c.remark_count() == 1


def test_action_cannot_open_options_change_preview_or_replay(graph, monkeypatch):
    c, p = graph
    leaked = []
    if isinstance(c, PgLineCanvas):
        monkeypatch.setattr(c, "select_time_entry", leaked.append)
        monkeypatch.setattr(c, "_handle_time_or_amp_double_click", leaked.append)
    else:
        monkeypatch.setattr(c, "_handle_viewport_double_click", leaked.append)
    pos = reveal(c, p)
    for kind in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick):
        send(c, pos, kind, True)
        send(c, pos, QEvent.MouseButtonRelease)
    assert not leaked and c.remark_count() == 1
    c.clear_remarks()
    pos = reveal(c, p)
    send(c, pos, QEvent.MouseButtonPress, True)
    c._curve_hover.set_focused(False)
    send(c, pos, QEvent.MouseButtonRelease)
    assert not leaked and c.remark_count() == 0


def test_split_restore_and_zoom_stop_queries_independently(qtbot, qapp):
    from mf4_analyzer.ui.chart_stack import ChartStack

    stack = ChartStack()
    qtbot.addWidget(stack)
    stack.resize(1260, 700)
    stack.show()
    stack.enter_split()
    qapp.processEvents()
    first, second = stack.canvas_time, stack._secondary_card.canvas
    pos = QPoint(50, 70)
    stack.set_focused_card(stack._time_card)
    stack.restore_cursor_mode_for_canvas(first, "off")
    stack.restore_cursor_mode_for_canvas(second, "single")
    send(first, pos)
    send(second, pos)
    assert first._curve_hover.timer.isActive() and not second._curve_hover.timer.isActive()
    stack.set_focused_card(stack._secondary_card)
    assert not first._curve_hover.timer.isActive()
    send(second, pos)
    assert not second._curve_hover.timer.isActive()
    stack.restore_cursor_mode_for_canvas(second, "off")
    send(second, pos)
    assert second._curve_hover.timer.isActive()
    stack._time_toolbar.set_mouse_mode_broadcast("zoom")
    send(second, pos)
    assert not second._curve_hover.timer.isActive()
    stack._time_toolbar.set_mouse_mode_broadcast("pan")
    stack._time_card.cursor_display_popover().curve_hover_switch.setChecked(False)
    assert not first._curve_hover.enabled and not second._curve_hover.enabled
    assert not stack.canvas_fft._curve_hover.enabled
    assert not stack._fft_card.cursor_display_popover().curve_hover_switch.isChecked()
    stack._fft_card.cursor_display_popover().curve_hover_switch.setChecked(True)
    send(second, pos)
    assert second._curve_hover.timer.isActive()
    stack.exit_split()
    assert not second._curve_hover.timer.isActive()


def test_fft_split_focus_retirement_and_legend_priority(qtbot, qapp):
    from mf4_analyzer.ui.chart_stack import ChartStack

    stack = ChartStack()
    qtbot.addWidget(stack)
    stack.resize(1200, 700)
    stack.show()
    stack.set_mode("fft")
    page = stack.page_fft
    page.enter_split()
    page.set_focused_index(1)
    c = page.pane_canvas(1)
    t = np.arange(10.)
    entry = dict(label="speed", fid="a", channel="speed", color="#138663",
                 freq=t, amp=t, time=t, signal=t)
    c.plot_spectra([entry], xlim=(0., 10.), amp_label="Amplitude", title="FFT")
    qapp.processEvents()
    p = c._glw.mapFromScene(c._plot_amp.vb.mapViewToScene(QPointF(4, 4)))
    h = c._curve_hover
    reveal(c, p)
    legend = c._plot_amp.legend
    send(c, c._glw.mapFromScene(legend.sceneBoundingRect().center()))
    assert h.isHidden() and not h.timer.isActive()
    reveal(c, p)
    page.set_focused_index(0)
    assert h.isHidden() and not h.timer.isActive()
    page.set_focused_index(1)
    send(c, p)
    assert h.timer.isActive()
    page.exit_split()
    assert not h.focused and not h.timer.isActive()
    h.refresh()
    assert h.isHidden()


def test_replacement_with_same_source_cancels_pressed_action(graph):
    c, p = graph
    pos = reveal(c, p)
    send(c, pos, QEvent.MouseButtonPress, True)
    t = np.linspace(0, 10, 101)
    if isinstance(c, PgLineCanvas):
        entry = dict(label="speed", fid="a", channel="speed", color="#138663",
                     freq=t, amp=t, time=t, signal=t)
        c.plot_spectra([entry], xlim=(0., 10.), amp_label="Amplitude", title="FFT")
    else:
        c.plot_channels([("speed", True, t, t, "#138663", "rpm", "a")], mode="subplot")
    send(c, pos, QEvent.MouseButtonRelease)
    assert not c._curve_hover.timer.isActive() and c._curve_hover.isHidden()
    assert not c.snapshot_remarks()


def test_other_curve_must_stay_closer_before_switching(graph, monkeypatch):
    from dataclasses import replace
    from mf4_analyzer.ui.pg_canvas import curve_hover

    c, p = graph
    reveal(c, p)
    h = c._curve_hover
    first = h.sample
    other = replace(first, key=("second",), name="second")
    clock = [0.]
    monkeypatch.setattr(curve_hover, "monotonic", lambda: clock[0])
    monkeypatch.setattr(curve_hover, "pick_sample", lambda *a, **kw: other)
    h.refresh()
    assert h.sample is first and h.timer.interval() == 100
    clock[0] = .11
    h.timer.stop()
    h.refresh()
    assert h.sample is other
    mode(c, "dual")
    assert not h.isVisible() and not h.timer.isActive()


def test_readout_feedback_reuses_layout_and_resets_on_cancel(graph, monkeypatch):
    from mf4_analyzer.ui.pg_canvas import curve_hover

    c, p = graph
    body = reveal(c, p)
    h = c._curve_hover
    original = curve_hover.place_label
    placed = []

    def place(*args, **kwargs):
        placed.append(args)
        return original(*args, **kwargs)

    monkeypatch.setattr(curve_hover, "place_label", place)
    h.refresh()
    assert not placed
    before = h.grab().toImage()
    send(c, body)
    assert h.grab().toImage() != before
    assert not placed
    h.cancel()
    reveal(c, p)
    assert len(placed) == 1


def test_click_marker_waits_for_scene_and_system_double_click(graph, qtbot, monkeypatch):
    c, p = graph
    if isinstance(c, PgLineCanvas):
        monkeypatch.setattr(c, "select_time_entry", lambda *_: pytest.fail("leaked selection"))
    reveal(c, p)
    h = c._curve_hover
    point = h.sample
    seen = []
    c._glw.scene().sigMouseClicked.connect(seen.append)
    before = h.grab().toImage()
    click(c, point.pos.toPoint())
    assert len(seen) == 1 and seen[0].isAccepted()
    assert h.timer.isActive() and c.remark_count() == 0
    assert h.grab().toImage() != before
    assert not c.snapshot_remarks()
    send(c, point.pos.toPoint() + QPoint(2, 1))
    assert h.sample is point and h.isVisible()
    limit = QApplication.styleHints().mouseDoubleClickDistance()
    send(c, point.pos.toPoint() + QPoint(limit, limit))
    assert h._pending and not c.remark_count()
    assert h.timer.interval() == QApplication.doubleClickInterval()
    qtbot.waitUntil(lambda: c.remark_count() == 1,
                    timeout=QApplication.doubleClickInterval() + 750)
    assert not h.timer.isActive() and not h.isVisible()
    assert c.snapshot_remarks()[0]["x"] == pytest.approx(point.x)


@pytest.mark.parametrize("touch", [False, True])
def test_double_click_on_marker_opens_options_without_mark_or_selection(graph, monkeypatch, touch, qtbot):
    c, p = graph
    settings, sources = [], []
    if isinstance(c, PgLineCanvas):
        monkeypatch.setattr(c, "select_time_entry", sources.append)
        monkeypatch.setattr(c, "_handle_time_or_amp_double_click", settings.append)
    else:
        monkeypatch.setattr(c, "_handle_viewport_double_click", settings.append)
    reveal(c, p)
    h = c._curve_hover
    pos = h.sample.pos.toPoint()
    click(c, pos)
    if touch:
        _boundary(c, pos, "touch")
        d = QApplication.styleHints().mouseDoubleClickDistance()
        send(c, pos + QPoint(d, d))
        send(c, pos)
        assert h._pending
    send(c, pos, QEvent.MouseButtonDblClick, True)
    send(c, pos, QEvent.MouseButtonRelease)
    if touch:
        qtbot.wait(QApplication.doubleClickInterval() + 30)
    assert settings == [pos] and not sources
    assert not h.timer.isActive() and not h.isVisible() and not c.remark_count()


@pytest.mark.parametrize("stop", ["escape", "single", "dual", "focus", "range", "y", "tool", "hide", "theme"])
def test_pending_click_is_revoked_without_a_late_commit(graph, stop, qtbot):
    c, p = graph
    pos = reveal(c, p)
    h = c._curve_hover
    click(c, pos)
    assert h.timer.isActive() and h.timer.interval() == QApplication.doubleClickInterval()
    if stop == "escape":
        qtbot.keyClick(c._glw, Qt.Key_Escape)
    elif stop == "focus":
        h.set_focused(False)
    elif stop == "tool":
        c.set_remark_enabled(True)
    elif stop == "range":
        h.sample.vb.setXRange(2, 8)
    elif stop == "y":
        h.sample.vb.setYRange(-2, 2)
    elif stop == "hide":
        c.hide()
    elif stop == "theme":
        c.refresh_theme()
    else:
        mode(c, stop)
        mode(c, "off")
    assert not h.timer.isActive() and not h.isVisible()
    h.timer.timeout.emit()
    assert c.remark_count() == 0


def test_modified_press_and_stale_preview_never_commit(graph):
    c, p = graph
    h = c._curve_hover
    click(c, reveal(c, p), Qt.ShiftModifier)
    assert not h.timer.isActive() and not c.remark_count()
    body = reveal(c, p)
    send(c, p + QPoint(140, 40))
    h.timer.stop()
    h.refresh()
    assert h._leaving
    send(c, body)  # Back before the next frame is still stale.
    click(c, body)
    assert not h.timer.isActive() and not c.remark_count()


@pytest.mark.parametrize("target", ["dot", "body"])
def test_six_pixel_scene_drag_keeps_pan_and_does_not_commit(graph, target, monkeypatch):
    import pyqtgraph as pg

    monkeypatch.setitem(pg.CONFIG_OPTIONS, "mouseRateLimit", 0)
    c, p = graph
    body = reveal(c, p)
    h = c._curve_hover
    vb = h.sample.vb
    initial = vb.viewRange()[0]
    pos = body if target == "body" else h.sample.pos.toPoint()
    send(c, pos, QEvent.MouseButtonPress, True)
    send(c, pos + QPoint(6, 0), down=True)
    send(c, pos + QPoint(6, 0), QEvent.MouseButtonRelease)
    QApplication.processEvents()
    assert vb.viewRange()[0] != initial
    assert not c.remark_count() and not h.timer.isActive()


def test_unarmed_click_preserves_fft_source_selection(graph, monkeypatch):
    c, p = graph
    if not isinstance(c, PgLineCanvas):
        click(c, p)
        assert not c.remark_count()
        return
    selected = []
    monkeypatch.setattr(c, "select_time_entry", selected.append)
    expected = [0] if c._plot_amp.vb.sceneBoundingRect().contains(c._glw.mapToScene(p)) else []
    click(c, p)
    assert selected == expected
    reveal(c, p)
    click(c, p + QPoint(60, 0))
    assert selected == expected  # Away from the readout and the drawn curve.
    if expected:
        scene = c._plot_amp.vb.mapViewToScene(QPointF(6.8, np.sin(6.8)))
        click(c, c._glw.mapFromScene(scene))
    assert selected == expected * 2 and not c.remark_count()


def test_preview_value_position_and_landed_distance_guard(graph):
    c, p = graph
    pos = reveal(c, p)
    h = c._curve_hover
    placement = h._placement
    assert not h.sample.show_name
    send(c, pos, QEvent.MouseButtonPress, True)
    send(c, pos, QEvent.MouseButtonRelease)
    finish_click(c)
    for dx in range(7):
        send(c, pos + QPoint(dx, 0))
        assert not h.timer.isActive() and h.isHidden()
    send(c, pos + QPoint(7, 0))
    assert h.timer.isActive()
    h.cancel()
    QApplication.processEvents()
    remarks = c._remarks if isinstance(c, PgLineCanvas) else c._annotations.remarks
    text = remarks[0]["text"]
    origin = text.sceneBoundingRect().topLeft()
    assert abs(origin.x() - placement.x) <= 1 and abs(origin.y() - placement.y) <= 1
    assert "label_dx" not in c.snapshot_remarks()[0]


@pytest.mark.parametrize("panel", ["time", "amp", "preview"])
@pytest.mark.parametrize("header", [True, False])
def test_overlay_header_disappears_without_moving_value(panel, qtbot, qapp, header, monkeypatch):
    fft = panel != "time"
    c = PgLineCanvas() if fft else TimeDomainCanvasPG()
    qtbot.addWidget(c)
    c.resize(858, 694)
    c.show()
    x = np.linspace(0., 1., 201)
    y = 1. - (x - .5)**2
    rows = [(name, True, x, ys, color, "V", "a") for name, ys, color in
            [("first", y, "#138663"), ("second", 1. - y, "#1769e0")]]
    if fft:
        entries = [dict(label=r[0], channel=r[0], fid=r[6], color=r[4],
                        freq=x, amp=r[3], time=x, signal=r[3]) for r in rows]
        c.plot_spectra(entries, xlim=(0., 1.), amp_label="Amplitude", title="FFT")
        vb = (c._plot_amp if panel == "amp" else c._plot_time).vb
    else:
        c.plot_channels(rows, mode="overlay")
        vb = c.axes_list[0].view_box
    qapp.processEvents()
    # FFT label measurement during first paint schedules a second layout.
    # Sample a settled ViewBox, as after the real 180 ms dwell.
    c.grab()
    qapp.processEvents()
    start = c._glw.mapFromScene(vb.mapViewToScene(QPointF(x[98], y[98])))
    pos = reveal(c, start)
    h = c._curve_hover
    assert h.sample.show_name and h.sample.extremum == "峰"
    original, layout = h.sample, h._layout
    assert h._layout.name_height > 0
    leaked = []
    if fft:
        monkeypatch.setattr(c, "select_time_entry", leaked.append)
        monkeypatch.setattr(c, "_handle_time_or_amp_double_click", leaked.append)
    else:
        monkeypatch.setattr(c, "_handle_viewport_double_click", leaked.append)
    if header:
        pos = QPoint(pos.x(), h._body.top() + layout.name_height // 2)
    for j in range(1, 11):
        send(c, start + (pos - start) * (j / 10))
        assert h.sample is original and h._layout is layout
    value_top = c._glw.mapToScene(h._body.topLeft() + QPoint(0, round(h._layout.name_height)))
    send(c, pos, QEvent.MouseButtonPress, True)
    send(c, pos, QEvent.MouseButtonRelease)
    if header:
        _boundary(c, pos, "touch")
    send(c, pos, QEvent.MouseButtonDblClick, True)
    send(c, pos, QEvent.MouseButtonRelease)
    qapp.processEvents()
    assert not leaked and c.remark_count() == 1
    text = (c._remarks if fft else c._annotations.remarks)[0]["text"]
    delta = text.sceneBoundingRect().topLeft() - value_top
    assert max(abs(delta.x()), abs(delta.y())) <= 1.
    assert "峰" not in text.textItem.toPlainText() and "first" not in text.textItem.toPlainText()


def test_quiet_capture_hides_hover_without_discarding_it(graph):
    from PyQt5.QtGui import QImage
    from mf4_analyzer.ui.pg_canvas.remarks import quiet_capture

    c, p = graph
    reveal(c, p)
    h = c._curve_hover
    image = QImage(h.size(), QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    blank = image.copy()
    with quiet_capture():
        h.render(image)
    assert image == blank
    h.render(image)
    assert image != blank


@pytest.mark.parametrize("left", [False, True])
def test_delete_cross_flips_to_free_side_at_top_corners(graph, left, qapp):
    from PyQt5.QtGui import QImage

    c, p = graph
    pos = reveal(c, p)
    send(c, pos, QEvent.MouseButtonPress, True)
    send(c, pos, QEvent.MouseButtonRelease)
    finish_click(c)
    qapp.processEvents()
    h = c._curve_hover
    mark, = h._labels()
    if isinstance(c, PgLineCanvas):
        # Exercise the text corner without stealing the legend's own hover.
        c._plot_amp.legend.hide()
    label, vb = mark["text"], mark["vb"]
    view = c._glw
    bounds = view.viewport().rect().intersected(
        view.mapFromScene(vb.sceneBoundingRect()).boundingRect())
    x = bounds.left() + 1 if left else bounds.right() - label.boundingRect().width() - 1
    top = view.mapToScene(QPoint(round(x), bounds.top() + 1))
    label.setPos(vb.mapSceneToView(top))
    center = view.mapFromScene(label.sceneBoundingRect().center())
    send(c, center)
    h.timer.stop()
    h.refresh()
    assert h.isVisible() and h.sample is None
    assert bounds.contains(h.action_rect)
    assert h.action_rect.intersects(h._body)
    assert (h.action_rect.center().x() > h._body.right()) == left
    image = QImage(h.size(), QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    h.render(image)
    ink = [QPoint(i, j) + h._origin for i in range(image.width()) for j in range(image.height())
           if image.pixelColor(i, j).alpha()]
    assert ink and all(not h._body.contains(pt) for pt in ink)
    for j in range(1, 11):
        send(c, center + (h.action_rect.center() - center) * (j / 10))
        assert h.isVisible()


def test_switch_delay_rejects_click_on_old_marker(graph, monkeypatch):
    from dataclasses import replace
    from mf4_analyzer.ui.pg_canvas import curve_hover

    c, p = graph
    reveal(c, p)
    h = c._curve_hover
    original = h.sample
    other = replace(original, key=("second",), name="second")
    monkeypatch.setattr(curve_hover, "pick_sample", lambda *a, **kw: other)
    h.refresh()
    assert h.timer.isActive() and h.sample is original
    click(c, original.pos.toPoint())
    assert not h.timer.isActive() and not c.remark_count()


def test_right_click_clears_preview_and_is_delivered_to_scene(graph):
    c, p = graph
    pos = reveal(c, p)
    viewport = c._glw.viewport()
    mouse = QMouseEvent(QEvent.MouseButtonPress, QPointF(pos), Qt.RightButton,
                        Qt.RightButton, Qt.NoModifier)
    QApplication.sendEvent(viewport, mouse)
    assert not c._curve_hover.isVisible() and not c._curve_hover.timer.isActive()
    assert any(e.button() == Qt.RightButton for e in c._glw.scene().clickEvents)
    assert not c.remark_count()


def test_pending_click_never_reaches_replaced_source(graph, monkeypatch):
    from mf4_analyzer.ui.pg_canvas import curve_hover

    c, p = graph
    click(c, reveal(c, p))
    h = c._curve_hover
    assert h.timer.isActive()
    monkeypatch.setattr(curve_hover, "commit_sample", lambda *a, **kw: pytest.fail("stale commit"))
    if isinstance(c, PgLineCanvas):
        c.full_reset()
    else:
        c.clear()
    assert not h.timer.isActive() and not h.isVisible()
    h.timer.timeout.emit()
    assert c.remark_count() == 0


def test_fast_return_before_query_does_not_rearm_stale_marker(graph, monkeypatch):
    c, p = graph
    selected = []
    if isinstance(c, PgLineCanvas):
        monkeypatch.setattr(c, "select_time_entry", selected.append)
    reveal(c, p)
    h = c._curve_hover
    pos = h.sample.pos.toPoint()
    expected = [0] if h.sample.panel == "amp" else []
    send(c, pos + QPoint(100, -20))
    assert h.timer.isActive()
    send(c, pos)
    click(c, pos)
    assert not h.timer.isActive() and not c.remark_count()
    assert selected == expected


def test_continuous_moves_over_empty_space_do_not_extend_grace(graph, monkeypatch):
    from mf4_analyzer.ui.pg_canvas import curve_hover

    c, p = graph
    reveal(c, p)
    h = c._curve_hover
    clock = [0.]
    monkeypatch.setattr(curve_hover, "monotonic", lambda: clock[0])
    monkeypatch.setattr(curve_hover, "pick_sample", lambda *a, **kw: None)
    for step in range(6):
        clock[0] = step * .034
        send(c, p + QPoint(130 + step, -10))
        h.timer.stop()
        h.refresh()
    assert h.isHidden() and h.sample is None and not h.timer.isActive()


@pytest.mark.parametrize("duration", [.009, .017])
def test_slow_measurement_skips_scene_and_never_commits_expired_preview(graph, monkeypatch, duration):
    from mf4_analyzer.ui.pg_canvas import curve_hover

    c, p = graph
    h = c._curve_hover
    clock = [0.]
    layout = curve_hover.remarks.remark_layout

    def measure(*args, **kwargs):
        clock[0] += duration
        return layout(*args, **kwargs)

    monkeypatch.setattr(curve_hover, "perf_counter", lambda: clock[0])
    monkeypatch.setattr(curve_hover.remarks, "remark_layout", measure)
    monkeypatch.setattr(curve_hover, "scene_geometry",
                        lambda *a, **k: pytest.fail("scene work past budget"))
    send(c, p)
    h.timer.stop()
    h.refresh()
    if duration < .016:
        assert h.isVisible() and h._placement.crowded
    else:
        assert not h.isVisible() and h.sample is None
        click(c, p)
        assert not h.timer.isActive() and not h._labels()


@pytest.mark.parametrize("index, side", [(8, 1), (13, -1), (11, -1), (18, -1)])
def test_approach_entire_readout_without_resampling(graph, index, side, monkeypatch):
    from mf4_analyzer.ui.pg_canvas import curve_hover

    c, p = graph
    reveal(c, p)
    h = c._curve_hover
    vb = h.sample.vb
    h.cancel()
    x = index / 10
    start = c._glw.mapFromScene(vb.mapViewToScene(QPointF(x, np.sin(x))))
    reveal(c, start)
    original, layout = h.sample, h._layout
    start = original.pos.toPoint()
    target = QPoint(h._body.left() + 5 if side < 0 else h._body.right() - 5,
                    h._body.center().y())
    monkeypatch.setattr(curve_hover, "pick_sample", lambda *a, **kw: pytest.fail("resampled"))
    for step in range(1, 13):
        send(c, start + (target - start) * (step / 12))
        assert h.sample is original and h._layout is layout
    click(c, target)
    finish_click(c)
    assert c.snapshot_remarks()[0]["x"] == pytest.approx(original.x)


def test_throttled_short_drag_on_text_never_marks(graph, monkeypatch):
    import pyqtgraph as pg

    monkeypatch.setitem(pg.CONFIG_OPTIONS, "mouseRateLimit", 100)
    c, p = graph
    body = reveal(c, p)
    send(c, body)
    send(c, body, QEvent.MouseButtonPress, True)
    end = body + QPoint(8, 0)
    send(c, end, down=True)
    send(c, end, QEvent.MouseButtonRelease)
    QApplication.processEvents()
    assert not c._curve_hover.timer.isActive() and c.remark_count() == 0


def next_position(c, h):
    return c._glw.mapFromScene(h.sample.vb.mapViewToScene(QPointF(6.8, np.sin(6.8))))


def _wheel(view, pos, dy, modifiers=Qt.NoModifier, *, pixel=False):
    delta = QPoint(0, dy)
    event = QWheelEvent(QPointF(pos), QPointF(view.mapToGlobal(pos)),
                        delta if pixel else QPoint(), QPoint() if pixel else delta,
                        Qt.NoButton, modifiers, Qt.NoScrollPhase if dy else Qt.ScrollBegin, False)
    QApplication.sendEvent(view, event)


def _boundary(c, pos, kind):
    if kind == "wheel":
        _wheel(c._glw.viewport(), pos, 0)
        return
    view = c._glw.viewport()
    device = QTouchDevice()
    device.setType(QTouchDevice.TouchPad)
    if kind == "touch":
        event = QTouchEvent(QEvent.TouchBegin, device, Qt.NoModifier, Qt.TouchPointPressed, [])
        # Windows Qt cannot dispatch a synthetic touch with no contact points.
        assert not c.eventFilter(view, event)
        return
    event = QNativeGestureEvent(kind, device, QPointF(pos), QPointF(pos),
                                QPointF(view.mapToGlobal(pos)), 0., 0, 0)
    QApplication.sendEvent(view, event)


@pytest.mark.parametrize("entry", ["dot", "body"])
@pytest.mark.parametrize("kind", ["touch", Qt.BeginNativeGesture, Qt.EndNativeGesture, "wheel"])
def test_release_survives_input_boundaries_and_commits_first_sample(graph, monkeypatch, entry, kind):
    from mf4_analyzer.ui.pg_canvas import curve_hover

    c, p = graph
    h = c._curve_hover
    body = reveal(c, p)
    point = h.sample
    pos = body if entry == "body" else point.pos.toPoint()
    commit = Mock(wraps=curve_hover.commit_sample)
    monkeypatch.setattr(curve_hover, "commit_sample", commit)
    click(c, pos)
    _boundary(c, pos, kind)
    assert h._pending and not c.remark_count()
    send(c, pos + QPoint(QApplication.styleHints().mouseDoubleClickDistance() + 1, 0))
    assert c.remark_count() == 1 and not h._pending
    assert commit.call_args.args[1] is point
    mark, = h._labels()
    assert (mark.get("source"), mark["data_x"], mark["data_y"]) == (
        point.source, point.x, point.y)
    send(c, pos)
    h.timer.timeout.emit()
    assert commit.call_count == c.remark_count() == 1


@pytest.mark.parametrize("axis", [(1, 0), (0, -1), (1, -1)])
def test_release_double_click_distance_is_per_axis_even_inside_label(graph, axis, monkeypatch):
    c, p = graph
    selected = []
    if isinstance(c, PgLineCanvas):
        monkeypatch.setattr(c, "select_time_entry", selected.append)
    h = c._curve_hover
    pos = reveal(c, p)
    limit = QApplication.styleHints().mouseDoubleClickDistance()
    direction = QPoint(*axis)
    click(c, pos)
    send(c, pos + direction * limit)
    assert h._pending and h.timer.interval() == QApplication.doubleClickInterval()
    assert not c.remark_count()
    send(c, pos + direction * (limit + 1))
    assert c.remark_count() == 1 and not h._pending
    send(c, pos)
    click(c, pos)  # Qt sends an ordinary press after the excursion.
    assert c.remark_count() == 1 and not selected and not h._pending


def test_release_first_independent_move_starts_next_dwell(qtbot, qapp):
    t = np.linspace(70.55, 72.55, 2001)
    c, vb = _dense_time(qtbot, qapp, t, .02 * (t - 71.55))
    p = c._glw.mapFromScene(vb.mapViewToScene(QPointF(71.55, 0.)))
    reveal(c, p)
    h = c._curve_hover
    first = h.sample
    dx = QApplication.styleHints().mouseDoubleClickDistance() + 1
    if h._body.center().x() > p.x():
        dx = -dx
    click(c, p)
    send(c, p + QPoint(dx, 0))
    assert c.remark_count() == 1 and h.timer.isActive() and not h._pending
    qtbot.waitUntil(lambda: h.sample is not None, timeout=900)
    assert h.sample.index != first.index


@pytest.mark.parametrize("route", ["return", "dwell", "title", "expired"])
def test_release_return_to_offset_trigger_does_not_select_until_expiry(
    two_spectra, qtbot, route, monkeypatch,
):
    c, p, calls, signals = two_spectra
    reveal(c, c._glw.mapFromScene(c._plot_amp.vb.mapViewToScene(QPointF(4., .44))))
    pos = p - QPoint(0, 10)
    reveal(c, pos)
    h = c._curve_hover
    assert 9 < _distance(pos, h.sample.pos) <= 12
    if route == "title":
        assert h.sample.show_name
        pos = h._body.topLeft() + QPoint(5, 4)
    click(c, pos)
    send(c, pos + QPoint(QApplication.styleHints().mouseDoubleClickDistance() + 1, 0))
    assert c.remark_count() == 1 and not h._pending
    send(c, pos)
    if route == "dwell":
        h.timer.stop()
        h.refresh()  # A miss at the original trigger must not enable selection.
    elif route == "expired":
        qtbot.wait(QApplication.doubleClickInterval() + 30)
    # After expiry this click must reach normal picking again. The original
    # hover tracking point (10 px) lies outside the ordinary click radius.
    pick = Mock(wraps=c._nearest_entry_index)
    monkeypatch.setattr(c, "_nearest_entry_index", pick)
    click(c, pos)
    assert pick.call_count == (1 if route == "expired" else 0)
    assert c.remark_count() == 1 and (calls, signals, c._selected_time_entry_idx) == ([], [], 0)


def test_release_close_rearms_just_outside_six_pixel_guard(two_spectra):
    c, p, calls, signals = two_spectra
    h = c._curve_hover
    center = reveal(c, p)
    direction = QPoint(1 if center.x() < p.x() else -1, 0)
    click(c, center)
    if QApplication.styleHints().mouseDoubleClickDistance() >= 6:
        finish_click(c)
    send(c, center + direction * 6)
    h.timer.stop()
    h.refresh()
    assert h.action_rect.isEmpty()
    send(c, center + direction * 7)
    assert h.timer.isActive()
    h.timer.stop()
    h.refresh()
    assert not h.action_rect.isEmpty()
    assert c.remark_count() == 1 and not calls and not signals


def test_release_return_from_neighbor_hides_preview_inside_close_guard(two_spectra, qtbot):
    c, p, calls, signals = two_spectra
    h = c._curve_hover
    center = reveal(c, p)
    step = QPoint(3 if center.x() < p.x() else -3, 0)
    click(c, p)
    send(c, p + step * 2)
    if h._pending:  # The platform can allow more than 5 px of double-click drift.
        finish_click(c)
        assert not h.isVisible()
        return
    qtbot.waitUntil(lambda: h.sample is not None and h.isVisible())
    send(c, p - step)
    qtbot.waitUntil(lambda: not h.isVisible())
    assert h.sample is None and h.action_rect.isEmpty()
    assert c.remark_count() == 1 and not calls and not signals


@pytest.mark.parametrize("stop", ["zoom", "native_zoom", "disallowed"])
def test_release_boundary_does_not_override_invalidation(graph, stop, monkeypatch):
    c, p = graph
    reveal(c, p)
    h = c._curve_hover
    click(c, p)
    _boundary(c, p, Qt.BeginNativeGesture)
    assert h._pending
    if stop == "zoom":
        h.sample.vb.setXRange(1., 9.)
    elif stop == "native_zoom":
        _boundary(c, p, Qt.ZoomNativeGesture)
    else:
        monkeypatch.setattr(h, "_allowed", lambda: False)
        send(c, p + QPoint(40, 0))
    assert not h._pending and not h.timer.isActive() and not h.isVisible()
    h.timer.timeout.emit()
    assert not c.remark_count()


@pytest.mark.parametrize("stop", ["escape", "focus", "tool"])
def test_release_move_then_cancel_keeps_first_mark(graph, stop, qtbot):
    c, p = graph
    reveal(c, p)
    h = c._curve_hover
    click(c, p)
    send(c, p + QPoint(20, 0))
    if stop == "escape":
        qtbot.keyClick(c._glw, Qt.Key_Escape)
    elif stop == "focus":
        h.set_focused(False)
    else:
        c.set_remark_enabled(True)
    assert not h.timer.isActive() and not h.isVisible() and c.remark_count() == 1


@pytest.mark.parametrize("edge", ["left", "right", "top", "bottom", "center"])
def test_double_click_text_uses_first_press_even_outside_edge(graph, edge, monkeypatch):
    c, p = graph
    leaked = []
    if isinstance(c, PgLineCanvas):
        monkeypatch.setattr(c, "select_time_entry", leaked.append)
        monkeypatch.setattr(c, "_handle_time_or_amp_double_click", leaked.append)
    else:
        monkeypatch.setattr(c, "_handle_viewport_double_click", leaked.append)
    center = reveal(c, p)
    h = c._curve_hover
    point, rect = h.sample, h._body
    first, step = {
        "left": (QPoint(rect.left(), center.y()), QPoint(-1, 0)),
        "right": (QPoint(rect.right(), center.y()), QPoint(1, 0)),
        "top": (QPoint(center.x(), rect.top()), QPoint(0, -1)),
        "bottom": (QPoint(center.x(), rect.bottom()), QPoint(0, 1)),
        "center": (center, QPoint()),
    }[edge]
    click(c, first)
    if edge == "center":
        _boundary(c, first, "touch")
    second = first + step
    send(c, second)
    send(c, second, QEvent.MouseButtonDblClick, True)
    send(c, second, QEvent.MouseButtonRelease)
    assert not leaked and not h.grabbed and not h.timer.isActive()
    assert c.remark_count() == 1 and c.snapshot_remarks()[0]["x"] == point.x


@pytest.mark.parametrize("modifiers", [Qt.NoModifier, Qt.ControlModifier])
def test_wheel_commits_before_view_changes(graph, modifiers):
    c, p = graph
    reveal(c, p)
    h = c._curve_hover
    point = h.sample
    old_x = point.vb.viewRange()[0]
    click(c, p)
    _wheel(c._glw.viewport(), p, 120, modifiers)
    assert not h._pending and c.remark_count() == 1
    assert c.snapshot_remarks()[0]["x"] == point.x
    assert (point.vb.viewRange()[0] != old_x) == (modifiers == Qt.ControlModifier)


def test_independent_hover_during_double_click_interval_marks_both(graph, qtbot, monkeypatch):
    c, p = graph
    h = c._curve_hover
    if isinstance(c, PgLineCanvas):
        monkeypatch.setattr(c, "select_time_entry", lambda *_: pytest.fail("leaked selection"))
    reveal(c, p)
    first = h.sample
    b = next_position(c, h)
    click(c, first.pos.toPoint())
    send(c, b)
    assert h.sample is None and c.remark_count() == 1
    qtbot.waitUntil(lambda: h.sample is not None and h.sample.x > 6, timeout=900)
    assert h.isVisible() and c.remark_count() == 1
    second = h.sample
    click(c, second.pos.toPoint())
    assert c.remark_count() == 1
    qtbot.waitUntil(lambda: c.remark_count() == 2, timeout=QApplication.doubleClickInterval() + 600)
    assert [r["x"] for r in c.snapshot_remarks()] == pytest.approx([first.x, second.x])


@pytest.mark.parametrize("move", [False, True])
def test_ordinary_press_confirms_first_and_preserves_fft_selection(graph, monkeypatch, move):
    c, p = graph
    h = c._curve_hover
    selected = []
    if isinstance(c, PgLineCanvas):
        monkeypatch.setattr(c, "select_time_entry", selected.append)
    reveal(c, p)
    first = h.sample
    b = next_position(c, h)
    click(c, first.pos.toPoint())
    if move:
        send(c, b)
    click(c, b)
    assert c.remark_count() == 1 and not h.timer.isActive()
    assert c.snapshot_remarks()[0]["x"] == pytest.approx(first.x)
    assert selected == ([0] if first.panel == "amp" else [])


@pytest.mark.parametrize("lose_focus", [False, True])
def test_leave_after_release_keeps_single_until_real_focus_loss(graph, lose_focus):
    c, p = graph
    h = c._curve_hover
    reveal(c, p)
    click(c, h.sample.pos.toPoint())
    QApplication.sendEvent(c._glw.viewport(), QEvent(QEvent.Leave))
    assert h.timer.isActive()
    if lose_focus:
        h.set_focused(False)
        assert not h.timer.isActive()
    h.timer.stop()
    h.timer.timeout.emit()
    assert c.remark_count() == int(not lose_focus)
    assert not h.isVisible() and not h.timer.isActive()


@pytest.fixture
def scrolling_graph(qtbot, qapp):
    c = TimeDomainCanvasPG()
    qtbot.addWidget(c)
    c.resize(830, 440)
    c.show()
    view = c._subplot_viewport
    view.enabled = True
    t = np.linspace(0, 10, 101)
    c.plot_channels([(str(i), True, t, np.sin(t), "#138663", "rpm", "a")
                     for i in range(12)], mode="subplot")
    qapp.processEvents()
    c.grab()
    qapp.processEvents()
    vb = c.axes_list[0].view_box
    p = c._glw.mapFromScene(vb.mapViewToScene(QPointF(t[32], np.sin(t[32]))))
    return c, p, view, vb


@pytest.mark.parametrize("dy,pixel,rail", [(0, False, False), (-120, False, False),
                                          (-17, True, False), (-120, False, True)])
def test_wheel_settles_before_subplot_scroll(scrolling_graph, dy, pixel, rail):
    c, p, view, _ = scrolling_graph
    reveal(c, p)
    h = c._curve_hover
    point = h.sample
    click(c, p)
    start = view.bar.value()
    if rail:
        QApplication.sendEvent(c._glw.viewport(), QEvent(QEvent.Leave))
        assert h._pending
        _wheel(view.bar, view.bar.rect().center(), dy)
    else:
        _wheel(c._glw.viewport(), p, dy, pixel=pixel)
    if not dy:
        assert h._pending and not c.remark_count()
        finish_click(c)
    assert (view.bar.value() != start) == bool(dy)
    assert c.remark_count() == 1 and c.snapshot_remarks()[0]["x"] == point.x


@pytest.mark.parametrize("move", [True, False])
def test_release_then_move_across_fixed_axis_keeps_first_mark(scrolling_graph, qtbot, move):
    c, p, view, vb = scrolling_graph
    t = np.linspace(0, 10, 101)
    band = view.axis_rect().center()
    h = c._curve_hover
    reveal(c, p)
    original = h.sample
    click(c, p)
    assert h._pending
    if move:
        send(c, p + QPoint(15, 8))
        assert not h._pending and c.remark_count() == 1
    send(c, band)
    if not move:
        assert h._pending and h.isVisible() and not c.remark_count()
    qtbot.waitUntil(lambda: c.remark_count() == 1,
                    timeout=QApplication.doubleClickInterval() + 500)
    assert c.snapshot_remarks()[0]["x"] == pytest.approx(original.x)
    assert not h.timer.isActive() and not h.isVisible()
    reveal(c, c._glw.mapFromScene(vb.mapViewToScene(QPointF(t[55], np.sin(t[55])))))
    send(c, band)
    assert not h.timer.isActive() and not h.isVisible()


def test_reentrant_cursor_switch_during_first_revision_cancels_next_hover(graph, qtbot):
    c, p = graph
    reveal(c, p)
    h = c._curve_hover
    b = next_position(c, h)

    def on_revision():
        mode(c, "dual")
        mode(c, "off")

    c.markup_revision_changed.connect(on_revision)
    click(c, h.sample.pos.toPoint())
    send(c, b)
    qtbot.waitUntil(lambda: c.remark_count() == 1, timeout=1000)
    assert not h.isVisible() and not h.timer.isActive() and h.sample is None


def test_following_same_size_readout_reuses_clear_offset(graph, monkeypatch):
    from mf4_analyzer.ui.pg_canvas import curve_hover

    c, p = graph
    h = c._curve_hover
    # Fix a clear patch, away from all edges. Following the next sample
    # should need only an occupancy check, not another candidate search.
    def clear_patch(_canvas, vb, _xy, **kwargs):
        return vb.sceneBoundingRect().getCoords(), [], []

    monkeypatch.setattr(curve_hover, "scene_geometry", clear_patch)
    reveal(c, p)
    previous = h._previous
    vb = h.sample.vb
    # Isolate placement from the approach corridor and OS font metrics.
    layout = h._layout
    monkeypatch.setattr(curve_hover.remarks, "remark_layout", lambda *args, **kw: layout)
    h._pos = c._glw.mapFromScene(vb.mapViewToScene(QPointF(4.3, np.sin(4.3))))

    def no_search(*args, **kwargs):
        pytest.fail("a clear, translated label should not need a new search")

    monkeypatch.setattr(np, "argpartition", no_search)
    h.refresh()
    assert h.sample.x == pytest.approx(4.3)
    assert h._previous == pytest.approx(previous)


@pytest.fixture
def readout_on_right(monkeypatch):
    from mf4_analyzer.ui.pg_canvas import curve_hover

    # Keep the direction and available travel independent of font/placement.
    def place(xy, size, *args, **kwargs):
        return curve_hover.Placement(xy[0] + 50, xy[1] - size[1], False)

    monkeypatch.setattr(curve_hover, "place_label", place)


@pytest.mark.parametrize("direction", [-1, 1])
def test_stalled_path_finds_same_sample_as_direct_entry(direction, readout_on_right, qtbot, qapp):
    t = np.linspace(70.55, 72.55, 2001)
    c, vb = _dense_time(qtbot, qapp, t, .02 * (t - 71.55))
    p = c._glw.mapFromScene(vb.mapViewToScene(QPointF(71.55, 0.)))
    target = p + QPoint(7 * direction, -direction)
    h = c._curve_hover
    reveal(c, target)
    expected = h.sample
    h.cancel()
    reveal(c, p)
    assert h.sample.index != expected.index and _distance(target, h.sample.pos) > 6
    for step in range(1, 8):
        send(c, p + (target - p) * (step / 7))
        qtbot.wait(5)
    # No further mouse events: a real timeout must recheck the last position.
    qtbot.waitUntil(lambda: h.sample == expected, timeout=450)
    assert not h.timer.isActive()
    click(c, target)
    finish_click(c)
    assert c.snapshot_remarks()[0]["x"] == expected.x


def test_path_jitter_does_not_renew_stall_or_lose_same_sample_trigger(
        graph, readout_on_right, monkeypatch, qtbot):
    from mf4_analyzer.ui.pg_canvas import curve_hover

    c, p = graph
    h = c._curve_hover
    reveal(c, p)
    original, layout = h.sample, h._layout
    pick = Mock(return_value=original)
    monkeypatch.setattr(curve_hover, "pick_sample", pick)
    # Oscillate within a single pixel. Extending the timeout on every
    # movement would indefinitely prevent a recheck at this new position.
    for dx in (8, 7) * 4:
        target = p + QPoint(dx, 0)
        send(c, target)
        assert h._preview_part(target) is None
        qtbot.wait(25)
        if pick.called:
            break
    assert pick.call_count == 1 and pick.call_args.args[1] == target
    assert h.sample == original and h._layout is layout
    click(c, target)
    finish_click(c)
    assert pick.call_count == 1 and c.remark_count() == 1


def test_progress_fades_only_after_200ms_and_reentry_restores_immediately(
        graph, readout_on_right, monkeypatch):
    from mf4_analyzer.ui.pg_canvas import curve_hover

    c, p = graph
    h = c._curve_hover
    reveal(c, p)
    original, layout = h.sample, h._layout
    clock = [0.]
    monkeypatch.setattr(curve_hover, "monotonic", lambda: clock[0])
    monkeypatch.setattr(curve_hover, "pick_sample", lambda *a, **kw: pytest.fail("resampled"))

    def pixels():
        from PyQt5.QtGui import QImage

        image = QImage(h.size(), QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        h.render(image)
        return image

    bright = pixels()
    for n, dx in enumerate((8, 14, 20, 26)):
        clock[0] = n * .060
        send(c, p + QPoint(dx, 0))
        assert pixels() == bright
    # Fade deadline comes before the stall deadline. A fade must not re-pick.
    assert h.timer.isActive() and h.timer.interval() <= 21
    clock[0] = .201
    h.timer.stop()
    h.refresh()
    assert h.isVisible() and pixels() != bright
    assert h.timer.isActive()
    send(c, p)
    assert not h.timer.isActive() and h._preview_part(p)
    assert h.sample is original and h._layout is layout
    assert pixels() == bright
