"""Device-pixel parity for tiled AA on time and analysis curves."""
import numpy as np
import pytest
from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QColor, QImage, QPainter, QPen, QPixmap, QTransform
from PyQt5.QtWidgets import QGraphicsItem

from mf4_analyzer.ui.pg_canvas.canvas import TimeDomainCanvasPG
from mf4_analyzer.ui.pg_canvas import time_tiled_aa as tiles
import pyqtgraph as pg


def _signal():
    x = np.linspace(-1, 17, 1010)
    y = np.sin(27 * x) + 0.05 * np.cos(67 * x)
    # Long cross-band segment with a sharp turn exactly at its endpoint.
    x[405:610] += np.linspace(0, 2, 205)
    x[610:] += 2
    x[402:405] = [x[400] + 0.02, x[400] + 0.021, x[400] + 0.022]
    y[402:405] = [1.08, -1.08, 1.08]
    x = np.delete(x, np.s_[435:604])
    y = np.delete(y, np.s_[435:604])
    return x, y


def _preview_pen(width, color='#0350bf'):
    pen = pg.mkPen(color, width=width)
    pen.setCapStyle(Qt.FlatCap)
    pen.setJoinStyle(Qt.MiterJoin)
    return pen


def _render(dpr, partial, tiled, dark, pen=None):
    x, y = _signal()
    image = (QPixmap(701, 278) if partial
             else QImage(701, 278, QImage.Format_ARGB32_Premultiplied))
    image.setDevicePixelRatio(dpr)
    image.fill(QColor('#0b121b') if dark else Qt.transparent)
    pen = pen or pg.mkPen('#74affa' if dark else '#0350bf', width=1.5)
    painter = QPainter(image)
    try:
        if partial:
            painter.setClipRect(QRectF(11.5, 8.75, 280, 128), Qt.IntersectClip)
        transform = (QTransform(42.25, 0, 0, -110.25, -79.75, 119.35) if partial
                     else QTransform(36.1, 0, 0, -99.25, -0.2, 132.35))
        painter.setWorldTransform(transform)
        if tiled:
            before = painter.worldTransform(), painter.clipBoundingRect(), painter.pen()
            assert tiles.draw_tiled_path(painter, x, y, pen)
            assert (painter.worldTransform(), painter.clipBoundingRect(), painter.pen()) == before
        else:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(pen)
            painter.drawPath(pg.functions.arrayToQPath(x, y, connect='finite' if partial else 'all'))
    finally:
        painter.end()
    if isinstance(image, QPixmap):
        image = image.toImage().convertToFormat(QImage.Format_ARGB32_Premultiplied)
    return image.constBits().asstring(image.sizeInBytes())


@pytest.mark.parametrize('width', [1.2, 1.4, 1.5, 1.6])
@pytest.mark.parametrize('dpr', [1, 1.25, 1.5, 2])
@pytest.mark.parametrize('partial,dark', [(False, False), (True, True)])
def test_curve_matches_every_premultiplied_rgba_byte(qapp, width, dpr, partial, dark):
    pen = pg.mkPen('#74affa' if dark else '#0350bf', width=width)
    expected = _render(dpr, partial, False, dark, pen)
    got = _render(dpr, partial, True, dark, pen)
    assert np.count_nonzero(np.frombuffer(expected, 'u1') != np.frombuffer(got, 'u1')) == 0


@pytest.mark.parametrize('width', [1.35, 1.5, 1.9])
@pytest.mark.parametrize('dpr', [1, 1.25, 1.5, 2])
@pytest.mark.parametrize('partial', [False, True])
def test_fft_preview_pen_matches_every_byte(qapp, width, dpr, partial):
    """The preview keeps mitred, flat-capped strokes at three widths."""
    pen = _preview_pen(width)
    assert _render(dpr, partial, True, partial, pen) == _render(dpr, partial, False, partial, pen)


def _fft_preview(qtbot, selected=1):
    from mf4_analyzer.ui.pg_canvas.line_canvas import PgLineCanvas

    canvas = PgLineCanvas()
    qtbot.addWidget(canvas)
    canvas.resize(801, 692)
    canvas.show()
    t = np.arange(20_000) / 1000.
    rng = np.random.default_rng(7)
    canvas.plot_spectra([
        dict(label=f'c{i}', color=color, time=t, freq=np.linspace(0, 500, 400), amp=np.ones(400),
             signal=(10 + i) * np.sin(2 * np.pi * (9 + i) * t) + .3 * rng.standard_normal(t.size))
        for i, color in enumerate(('#0350bf', '#c02020'))
    ], xlim=(0, 500), amp_label='Amplitude', title='FFT')
    canvas.select_time_entry(selected)
    qtbot.waitUntil(lambda: canvas._aa_on)
    return canvas


def test_fft_preview_tiles_once_then_reuses_its_cache(qtbot, monkeypatch):
    draw = tiles.draw_tiled_path
    hits = []

    def observe(*args, **kwargs):
        result = draw(*args, **kwargs)
        if not kwargs.get('analysis'):
            hits.append(result)
        return result

    monkeypatch.setattr(tiles, 'draw_tiled_path', observe)
    canvas = _fft_preview(qtbot)
    curves = [item.curve for item in canvas._time_curves]
    assert [item.opacity() for item in canvas._time_curves] == [pytest.approx(0.42), 1.0]
    canvas._glw.viewport().repaint()
    # Both the faded and the selected trace take the fast route.
    assert hits == [True, True]
    assert all(c.cacheMode() == QGraphicsItem.DeviceCoordinateCache for c in curves)
    canvas._glw.viewport().repaint()
    assert len(hits) == 2
    assert all(isinstance(item.curve, tiles.AnalysisPlotCurveItem)
               and item.curve.cacheMode() == QGraphicsItem.NoCache
               for item in canvas._amp_curves)
    canvas.disable_interactive_quality()
    assert all(c.cacheMode() == QGraphicsItem.NoCache for c in curves)
    canvas._glw.viewport().repaint()
    assert len(hits) == 2


def test_fft_preview_screen_and_copy_match_whole_path(qtbot, monkeypatch):
    canvas = _fft_preview(qtbot)
    curves = [item.curve for item in canvas._time_curves]

    def pixels():
        for curve in curves:
            curve.update()
        image = canvas.grab_pixmap(1.).toImage().convertToFormat(QImage.Format_ARGB32_Premultiplied)
        return image.constBits().asstring(image.sizeInBytes())

    tiled = pixels()
    with monkeypatch.context() as mp:
        mp.setattr(tiles, 'draw_tiled_path', lambda *args, **kwargs: False)
        whole = pixels()
    assert tiled == whole
    canvas.disable_interactive_quality()
    assert pixels() != tiled


def test_fft_preview_gap_keeps_original_route(qtbot, monkeypatch):
    canvas = _fft_preview(qtbot)
    curve = canvas._time_curves[0].curve
    calls = []
    monkeypatch.setattr(pg.PlotCurveItem, 'paint', lambda *args: calls.append(args[0]))
    y = curve.yData.copy()
    y[50] = np.nan
    curve.setData(curve.xData, y, antialias=True, connect='finite')
    canvas._glw.viewport().repaint()
    assert curve in calls


def test_time_strokes_bind_local_curve_but_companions_do_not(qtbot):
    canvas = TimeDomainCanvasPG()
    qtbot.addWidget(canvas)
    x, y = _signal()
    rows = [('a', True, x, y, '#0000ff', 'V', 'f0'),
            ('b', True, x, y, '#ff0000', 'V', 'f0'),
            ('filtered', True, x, y, '#ff0000', 'V', 'f0', {'companion_of': 'b'})]
    for mode in ('overlay', 'subplot'):
        canvas.plot_channels(rows, mode=mode)
        curve = canvas._channel_lines['a'][1].plot_data_item.curve
        assert isinstance(curve, tiles.TimePlotCurveItem)
        assert type(canvas._channel_lines['filtered'][1].plot_data_item.curve) is pg.PlotCurveItem


@pytest.mark.parametrize('kind', ['peak', 'flat', 'gap', 'opacity', 'export'])
def test_uncached_analysis_stroke_matches_original(qapp, monkeypatch, kind):
    x = np.linspace(0, 1, 1200)
    y = np.exp(-((x - .4) / .02) ** 2) + .005 * np.sin(x * 1300)
    if kind == 'flat':
        y[:] = .5
    if kind == 'gap':
        y[470:490] = np.nan
    item = pg.PlotCurveItem(x, y, pen=pg.mkPen('#0350bf', width=1.2),
                            antialias=True, connect='finite')
    if kind == 'export':
        item._exportOpts = {'antialias': True}
    calls = []
    original_paint = pg.PlotCurveItem.paint

    def observe(*args):
        calls.append(args[0])
        return original_paint(*args)

    def render():
        image = QImage(1200, 420, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.white)
        painter = QPainter(image)
        try:
            if kind == 'opacity':
                painter.setOpacity(.42)
            painter.setWorldTransform(QTransform(1189.1, 0, 0, -380., 6.5, 400.))
            item.paint(painter, None, None)
        finally:
            painter.end()
        return image.constBits().asstring(image.sizeInBytes())

    expected = render()
    tiles.bind_analysis_curve(item)
    assert item.cacheMode() == QGraphicsItem.NoCache
    monkeypatch.setattr(pg.PlotCurveItem, 'paint', observe)
    assert render() == expected
    assert calls == ([] if kind == 'peak' else [item])


def test_slice_tiles_cover_nested_viewport_to_bottom_right(qtbot, monkeypatch):
    from PyQt5.QtWidgets import QWidget

    from mf4_analyzer.ui.pg_canvas.heatmap_canvas import PgHeatmapCanvas

    host = QWidget()
    qtbot.addWidget(host)
    host.resize(900, 720)
    canvas = PgHeatmapCanvas(with_slice=True)
    canvas.setParent(host)
    canvas.setGeometry(24, 48, 840, 640)
    host.show()
    col = .5 + .1 * np.random.default_rng(10).standard_normal(1200)
    col[960] = 8.
    canvas.plot_or_update_heatmap(
        matrix=np.tile(col[:, None], (1, 20)), x_extent=(0., 10.), y_extent=(0., 1000.),
        amplitude_mode='amplitude', z_auto=True,
    )
    canvas._seed_slice()
    curve = canvas._slice_curve.curve
    qtbot.waitUntil(lambda: bool(curve.opts['antialias']))
    assert curve.cacheMode() == QGraphicsItem.NoCache
    hits = []
    draw = tiles.draw_tiled_path

    def observe(*args, **kwargs):
        hits.append(draw(*args, **kwargs))
        return hits[-1]

    def pixels():
        image = host.grab().toImage()
        return image.constBits().asstring(image.sizeInBytes())

    monkeypatch.setattr(tiles, 'draw_tiled_path', observe)
    tiled = pixels()
    assert any(hits)
    monkeypatch.setattr(tiles, 'draw_tiled_path', lambda *args, **kwargs: False)
    assert tiled == pixels()


def test_rejected_geometry_and_pens_do_not_write_partial_pixels(qapp):
    x, y = _signal()
    pen = pg.mkPen('#0050ff', width=1.5)
    image = QImage(701, 278, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    try:
        transform = QTransform(36.1, 0, 0, -99.25, -0.2, 132.35)
        painter.setWorldTransform(transform)
        for bad_x, bad_y in [
            (x[:0], y[:0]), (x[:1], y[:1]), (x, y[:-1]), (x[::-1], y),
            (x, np.sin(x)), (np.repeat(x, 2), np.repeat(y, 2)),
            (np.arange(100_000.), np.arange(100_000.)),
        ]:
            assert not tiles.draw_tiled_path(painter, bad_x, bad_y, pen)
        for data, value in [(x, np.nan), (y, np.inf), (x, x[-3]), (y, np.nan)]:
            old = data[-2]
            data[-2] = value
            assert not tiles.draw_tiled_path(painter, x, y, pen)
            data[-2] = old
        for change in [
            ('setCapStyle', Qt.FlatCap), ('setJoinStyle', Qt.MiterJoin),
            ('setWidthF', 1.), ('setCosmetic', False), ('setStyle', Qt.DashLine),
            ('setColor', QColor(50, 100, 150, 125)),
        ]:
            other = QPen(pen)
            getattr(other, change[0])(change[1])
            assert not tiles.draw_tiled_path(painter, x, y, other)
        for tr in [QTransform(transform).rotate(0.1), QTransform(transform).scale(-1, 1),
                   QTransform(transform).scale(1, 0), QTransform(transform).shear(0.1, 0)]:
            painter.setWorldTransform(tr)
            assert not tiles.draw_tiled_path(painter, x, y, pen)
        painter.setWorldTransform(transform)
        painter.setViewport(36, 30, image.width(), image.height())
        assert not tiles.draw_tiled_path(painter, x, y, pen)
    finally:
        painter.end()
    assert image.constBits().asstring(image.sizeInBytes()) == bytes(image.sizeInBytes())


def test_cache_repaint_on_live_canvas_and_grab_bypass(qtbot, monkeypatch):
    from mf4_analyzer.ui.pg_canvas.renderer import auto_preview_grab_scope

    canvas = TimeDomainCanvasPG()
    qtbot.addWidget(canvas)
    canvas.resize(740, 500)
    canvas.show()
    qtbot.waitUntil(lambda: not canvas._resize_settle_timer.isActive())
    x, y = _signal()
    hits = []
    draw = tiles.draw_tiled_path

    def observe(*args):
        result = draw(*args)
        hits.append(result)
        return result

    monkeypatch.setattr(tiles, 'draw_tiled_path', observe)
    canvas.plot_channels([('a', True, x, y, '#007cff', 'V', 'f0'),
                          ('b', True, x, y, '#ff0000', 'V', 'f0')], mode='subplot')
    canvas.settle_view_restore()
    curve = canvas._channel_lines['a'][1].plot_data_item.curve
    qtbot.waitUntil(lambda: canvas._quality.aa_on)
    curve.update()
    canvas._glw.viewport().update()
    qtbot.waitUntil(lambda: any(hits))
    assert curve.cacheMode() == QGraphicsItem.DeviceCoordinateCache
    hits.clear()
    curve.update()
    assert not canvas.grab_pixmap().isNull()
    with auto_preview_grab_scope():
        curve.update()
        assert not canvas.grab_pixmap().isNull()
    assert not hits
    curve.update()
    canvas._glw.viewport().update()
    qtbot.waitUntil(lambda: any(hits))
    canvas.disable_interactive_quality()
    assert curve.cacheMode() == QGraphicsItem.NoCache
    hits.clear()
    canvas._glw.viewport().repaint()
    assert not hits


def test_scroll_reuses_three_cached_rows_until_zoom_or_replot(qtbot, monkeypatch, request):
    import sys

    from PyQt5.QtGui import QPixmapCache

    from mf4_analyzer.app import _configure_pixmap_cache

    previous = QPixmapCache.cacheLimit()
    request.addfinalizer(lambda: QPixmapCache.setCacheLimit(previous))
    with monkeypatch.context() as mp:
        mp.setattr(sys, 'platform', 'win32')
        _configure_pixmap_cache()
    canvas = TimeDomainCanvasPG()
    qtbot.addWidget(canvas)
    # Match the bitmap footprint of an 856 x 692 viewport at DPR 2.
    dpr = canvas.devicePixelRatioF()
    canvas.resize(round(1712 / dpr), round(1384 / dpr))
    canvas.show()
    qtbot.waitUntil(lambda: not canvas._resize_settle_timer.isActive())
    view = canvas._subplot_viewport
    view.set_rows_choice(2)
    x = np.linspace(0., 18., 1000)
    colors = ('#0050ff', '#ff0000', '#008800')
    rows = [(str(i), True, x, np.sin(4 * np.pi * x + i), color, 'V', 'f0')
            for i, color in enumerate(colors)]
    draw = tiles.draw_tiled_path
    hits = set()

    def observe(painter, x, y, pen):
        result = draw(painter, x, y, pen)
        if result:
            hits.add(pen.color().name())
        return result

    monkeypatch.setattr(tiles, 'draw_tiled_path', observe)

    def warm():
        assert view.bar.maximum() > 0
        view.bar.setValue(view.bar.maximum() // 2)
        qtbot.waitUntil(lambda: canvas._quality.aa_on)
        canvas._glw.viewport().repaint()
        assert hits == set(colors)
        hits.clear()

    canvas.plot_channels(rows, mode='subplot')
    warm()
    curves = [line.plot_data_item.curve for _, line in canvas._channel_lines.values()]
    # Two complete rows fit, so three curves intersect the viewport mid-scroll.
    for pos in (0, view.bar.maximum(), view.bar.maximum() // 2):
        view.bar.setValue(pos)
        canvas._glw.viewport().repaint()
        assert all(curve.cacheMode() == QGraphicsItem.DeviceCoordinateCache for curve in curves)
        assert not hits

    canvas.axes_list[0].view_box.setXRange(1, 16, padding=0)
    assert all(curve.cacheMode() == QGraphicsItem.NoCache for curve in curves)
    warm()
    canvas.plot_channels(rows, mode='subplot')
    warm()


def test_unsupported_curve_states_delegate_once(qtbot, monkeypatch):
    from types import SimpleNamespace

    canvas = TimeDomainCanvasPG()
    qtbot.addWidget(canvas)
    x, y = _signal()
    canvas.plot_channels([('a', True, x, y, '#0050ff', 'V', 'f0')], mode='subplot')
    curve = canvas._channel_lines['a'][1].plot_data_item.curve
    curve.opts['antialias'] = True
    curve.setCacheMode(QGraphicsItem.DeviceCoordinateCache)
    fallback = []
    tiled = []
    monkeypatch.setattr(pg.PlotCurveItem, 'paint', lambda *args: fallback.append(1))
    monkeypatch.setattr(tiles, 'draw_tiled_path', lambda *args: tiled.append(1) or True)

    def check():
        curve.paint(None, None, None)
        assert fallback == [1]
        assert not tiled
        fallback.clear()

    for key, value in [
        ('stepMode', 'left'), ('segmentedLineMode', 'on'), ('connect', 'pairs'),
        ('connect', np.ones(len(x), dtype=bool)), ('antialias', False),
        ('fillLevel', 0.), ('shadowPen', QPen()),
    ]:
        with monkeypatch.context() as mp:
            mp.setitem(curve.opts, key, value)
            check()
    with monkeypatch.context() as mp:
        mp.setattr(curve, '_exportOpts', {'antialias': True})
        check()
    with monkeypatch.context() as mp:
        mp.setattr(canvas._dense_raster, 'entry_for', lambda key: object())
        check()
    canvas.set_cursor_x_axis_context(SimpleNamespace(mode='channel'))
    check()
    canvas.set_cursor_x_axis_context(None)
    curve.paint(None, None, None)
    assert tiled == [1] and not fallback


def test_real_section_return_accelerates_the_refreshed_envelope(qtbot, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow
    from scripts._switch_probe_inputs import make_csv
    from tests._helpers.import_tasks import wait_for_imports

    path = tmp_path / 'return.csv'
    make_csv(path, 20000, 3, 1000.)
    window = MainWindow()
    qtbot.addWidget(window)
    window.resize(1450, 850)
    window.show()
    try:
        window.load_file(str(path))
        wait_for_imports(window)
        fid, = window.files
        window.navigator.set_checked_channels([(fid, f'ch{i}') for i in range(3)])
        window._ch_changed()
        canvas = window.canvas_time
        qtbot.waitUntil(lambda: canvas._quality.aa_on and not canvas._resize_settle_timer.isActive())
        window.toolbar._set_mode('fft_time')
        qtbot.waitUntil(lambda: window.chart_stack.current_mode() == 'fft_time')
        # A warm blit is also legal. Request a cold cache to exercise the
        # actual refreshed 'finite' connection on every platform.
        canvas.disable_interactive_quality()
        draw = tiles.draw_tiled_path
        hits = set()

        def observe(painter, x, y, pen):
            result = draw(painter, x, y, pen)
            if result:
                hits.add(id(x))
            return result

        monkeypatch.setattr(tiles, 'draw_tiled_path', observe)
        window.toolbar._set_mode('time')
        qtbot.waitUntil(lambda: window._time_render.pending_section_view is None)
        qtbot.waitUntil(lambda: canvas._quality.aa_on)
        canvas._glw.viewport().update()
        qtbot.waitUntil(lambda: len(hits) >= 2)
        assert window.chart_stack.current_mode() == 'time'
    finally:
        window._project_dirty.mark_saved()


@pytest.mark.parametrize("dpr, expected_cache", [
    (1., QGraphicsItem.DeviceCoordinateCache),
    (1.5, QGraphicsItem.NoCache),
    (2., QGraphicsItem.DeviceCoordinateCache),
])
def test_windows_scroll_preserves_high_ink_strokes(qtbot, monkeypatch, dpr, expected_cache):
    from mf4_analyzer.ui.pg_canvas import quality

    monkeypatch.setattr(quality, "_WINDOWS", True)
    canvas = TimeDomainCanvasPG()
    qtbot.addWidget(canvas)
    canvas.resize(856, 692)
    canvas.show()
    qtbot.waitUntil(lambda: not canvas._resize_settle_timer.isActive())
    monkeypatch.setattr(canvas._glw, "devicePixelRatioF", lambda: dpr)
    t = np.linspace(0, 1, 301)
    y = np.sin(80 * np.pi * t) / dpr
    rows = [("signal", True, t, y, "#1267da", "Nm", str(i)) for i in range(8)]
    canvas.plot_channels(rows, mode="subplot")
    for handle in canvas.axes_list:
        handle.set_ylim(-1, 1)
    view = canvas._subplot_viewport
    view.set_rows_choice(1)
    curves = canvas._quality._collect_curve_items()
    canvas.try_enable_idle_quality()
    assert not canvas._quality.aa_on
    assert not canvas._quality.ink_allowed
    assert curves and all(c.cacheMode() == expected_cache for c in curves)
    view.bar.setValue(145)
    assert all(not c.opts["antialias"] for c in curves)
    canvas.axes_list[0].view_box.setXRange(.2, .7, padding=0)
    assert all(c.cacheMode() == QGraphicsItem.NoCache for c in curves)


def test_overlay_both_viewboxes_tile_without_caching_or_changing_capture(qtbot, monkeypatch):
    canvas = TimeDomainCanvasPG()
    qtbot.addWidget(canvas)
    canvas.resize(740, 500)
    canvas.show()
    qtbot.waitUntil(lambda: not canvas._resize_settle_timer.isActive())
    x, y = _signal()
    canvas.plot_channels([('a', True, x, y, '#007cff', 'V', 'f0'),
                          ('b', True, x, 1000 * y[::-1], '#ff0000', 'A', 'f0')],
                         mode='overlay')
    canvas.settle_view_restore()
    qtbot.waitUntil(lambda: canvas._quality.aa_on)
    curves = [canvas._channel_lines[k][1].plot_data_item.curve for k in ('a', 'b')]
    hits = []
    draw = tiles.draw_tiled_path

    def observe(painter, x, y, pen):
        if draw(painter, x, y, pen):
            hits.append(id(y))
            return True
        return False

    monkeypatch.setattr(tiles, 'draw_tiled_path', observe)
    viewport = canvas._glw.viewport()
    first = viewport.grab().toImage()
    assert set(hits) == {id(curve.yData) for curve in curves}
    assert all(curve.cacheMode() == QGraphicsItem.NoCache for curve in curves)
    hits.clear()
    assert not canvas.grab_pixmap().isNull()
    assert not hits
    monkeypatch.setattr(tiles, 'draw_tiled_path', lambda *args: False)
    assert first == viewport.grab().toImage()
