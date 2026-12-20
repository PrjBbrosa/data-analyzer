"""Bounded physical samples on the actual time and FFT surfaces."""
import numpy as np
import pytest
from PyQt5.QtCore import QPointF

from mf4_analyzer.ui.pg_canvas.canvas import TimeDomainCanvasPG
from mf4_analyzer.ui.pg_canvas.line_canvas import PgLineCanvas


def _point(canvas, vb, x, y):
    return canvas._glw.mapFromScene(vb.mapViewToScene(QPointF(x, y)))


def _pick(canvas, vb, x, y):
    from mf4_analyzer.ui.pg_canvas.hover_sampling import pick_sample
    return pick_sample(canvas, _point(canvas, vb, x, y),
                       fft=isinstance(canvas, PgLineCanvas), radius=7.)


@pytest.fixture
def chart(qtbot, qapp):
    c = TimeDomainCanvasPG()
    qtbot.addWidget(c)
    c.resize(858, 694)
    c.show()
    qapp.processEvents()
    return c


def test_time_hover_measured_only_and_no_requery_at_commit(chart, qapp, monkeypatch):
    from mf4_analyzer.ui.pg_canvas.hover_sampling import commit_sample

    rows = [("speed", True, np.arange(5.), np.array([0., 2., 1., np.nan, 4.]),
             "#1100ef", "rpm", "file", {"measured_rows": np.array([1, 0, 1, 0, 1], bool)})]
    chart.plot_channels(rows, mode="subplot")
    qapp.processEvents()
    vb = chart.axes_list[0].view_box
    assert _pick(chart, vb, 1, 2) is None
    assert _pick(chart, vb, 3, 2) is None
    p = _pick(chart, vb, 2, 1)
    assert (p.x, p.y, p.unit_x, p.unit_y) == (2., 1., "s", "rpm")
    monkeypatch.setattr(chart._annotations, "_nearest_data_point", lambda pos: pytest.fail("requery"))
    assert commit_sample(chart, p, fft=False)
    assert chart.snapshot_remarks()[0]["source"] == ["file", "speed"]
    chart.clear()
    assert not commit_sample(chart, p, fft=False)


def test_time_hover_same_label_respects_axis_and_ties(chart, qapp):
    x = np.arange(5.)
    a = ("v", True, x, x, "#1769e0", "V", "a")
    b = ("v", True, x, x, "#ed3b0b", "V", "b")
    chart.plot_channels([a, b], mode="subplot")
    qapp.processEvents()
    assert _pick(chart, chart.axes_list[1].view_box, 2, 2).source == ("b", "v")
    chart.plot_channels([a, b], mode="overlay")
    qapp.processEvents()
    assert _pick(chart, chart.axes_list[1].view_box, 2, 2) is None


def test_million_points_hover_does_not_build_index_or_scan_all(chart, qapp, monkeypatch):
    from mf4_analyzer.ui.pg_canvas import cursor

    x = np.linspace(0., 20., 1_000_001)
    y = np.sin(x)
    chart.plot_channels([("v", True, x, y, "#1769e0", "V", "a")], mode="subplot")
    qapp.processEvents()
    vb = chart.axes_list[0].view_box
    monkeypatch.setattr(cursor, "prepare_sample_axes", lambda *a: pytest.fail("cold preparation"))
    real = np.isfinite

    def small(values, *args, **kwargs):
        assert np.size(values) < 50000
        return real(values, *args, **kwargs)

    monkeypatch.setattr(np, "isfinite", small)
    p = _pick(chart, vb, 10, y[500000])
    assert p is not None and p.y == pytest.approx(np.sin(p.x))


@pytest.mark.parametrize("preview", [False, True])
def test_fft_hover_uses_current_owner_and_commits(qtbot, qapp, preview):
    from mf4_analyzer.ui.pg_canvas.hover_sampling import commit_sample

    chart = PgLineCanvas()
    qtbot.addWidget(chart)
    chart.resize(858, 694)
    chart.show()
    t = np.linspace(0., 20., 100001)
    x = np.linspace(0., 50., 101)
    entries = [dict(fid="g", channel="one", label="shared", time=t, signal=np.sin(t),
                    freq=x, amp=x / 50, color="#2bff99"),
               dict(fid="f", channel="two", label="shared", time=t, signal=100*np.cos(t),
                    freq=x, amp=1-x / 50, color="#1769e0")]
    chart.plot_spectra(entries, xlim=(0., 50.), amp_label="Amplitude", title="FFT")
    qapp.processEvents()
    if preview:
        vb = chart._time_overlay_vbs[0]
        p = _pick(chart, vb, 3.6, 100*np.cos(3.6))
        assert p.panel == "time" and p.y == pytest.approx(100*np.cos(p.x))
        assert p.x not in chart._time_curves[1].getData()[0]
    else:
        p = _pick(chart, chart._plot_amp.vb, 10., .8)
        assert p.panel == "amp" and p.x == 10. and p.y == .8
    assert p.source == ("f", "two") and "[f]" in p.name
    assert commit_sample(chart, p, fft=True)
    assert chart._remarks[-1]["vb"] is p.vb
    chart.plot_time_preview([entries[0]])
    assert not commit_sample(chart, p, fft=True)


@pytest.mark.parametrize("xs,ys", [
    ([], []), ([1.], [1., 2.]), ([1., 2.], [np.nan, np.inf]),
    ([[1., 2.]], [[1., 2.]]), ([np.nan], [2.]),
])
def test_unusable_rows_never_produce_a_sample(xs, ys):
    from mf4_analyzer.ui.pg_canvas.cursor_sampling import SampleBudget
    assert SampleBudget().nearest(
        np.asarray(xs), np.asarray(ys), None, ordered=False,
        center=(1., 2.), scales=(10., -1.), radius=7.,
    ) is None


@pytest.mark.parametrize("cached", [False, True])
def test_hits_match_exhaustive_screen_distances_with_or_without_index(cached):
    from mf4_analyzer.ui.pg_canvas.cursor_sampling import SampleBudget, prepare_sample_axes

    for xs in (np.array([1.]), np.array([1., 1., 1.5, 4., 1., 3.]),
               np.linspace(0., 8., 61, dtype="f4")[::3]):
        ys = np.arange(xs.size, dtype="i2")
        mask = ys % 4 != 3
        axes = prepare_sample_axes(xs, ys, mask) if cached else None
        for x, y in [(1., 0.), (1., 4.), (1.001, 1.1), (2., 3.9), (7., 13.)]:
            d2 = ((xs.astype(float) - x) * 5) ** 2 + ((ys - y) * 1.5) ** 2
            d2[~mask] = np.inf
            hit = SampleBudget().nearest(
                xs, ys, mask, ordered=np.all(xs[1:] >= xs[:-1]),
                center=(x, y), scales=(5., -1.5), radius=7., cached=axes,
            )
            if d2.min() > 49.:
                assert hit is None
            else:
                assert hit[0] == int(d2.argmin())
                assert hit[1] == pytest.approx(d2.min())


def test_large_folded_x_requires_existing_index(chart, qapp, monkeypatch):
    from mf4_analyzer.ui.pg_canvas import cursor
    from mf4_analyzer.ui.pg_canvas.hover_sampling import commit_sample

    x = np.abs(np.arange(-4500., 4501.))
    y = np.arange(len(x), dtype=float)
    chart.plot_channels([("v", True, x, y, "#1769e0", "V", "a")], mode="subplot")
    qapp.processEvents()
    vb = chart.axes_list[0].view_box
    key = chart.channel_data.resolve_unique("v")
    assert _pick(chart, vb, 500., 5000.) is None
    chart._cursor._sample_axis(key, *chart.channel_data[key][:2])
    monkeypatch.setattr(cursor, "prepare_sample_axes", lambda *a: pytest.fail("rebuild"))
    p = _pick(chart, vb, 500., 5000.)
    assert p.y > 4500. and p.x == p.y - 4500.
    assert commit_sample(chart, p, fft=False)
    chart.restore_remarks(chart.snapshot_remarks())
    assert chart.snapshot_remarks()[0]["y"] == p.y


def test_over_budget_or_ambiguous_records_cannot_be_picked():
    from mf4_analyzer.ui.pg_canvas.cursor_sampling import SampleBudget, SampleBudgetExceeded

    for xs, ys in [(np.ones(513), np.arange(513)), (np.ones(2), np.ones(2)),
                   (np.arange(50000), np.ones(50000))]:
        with pytest.raises(SampleBudgetExceeded):
            SampleBudget().nearest(
                xs, ys, None, ordered=True, center=(1., 1.), scales=(0.0001, -1.), radius=7.,
            )


def test_filtered_companion_reuses_axis_and_cannot_be_committed_hidden(chart, qapp):
    from mf4_analyzer.ui.pg_canvas.hover_sampling import commit_sample

    x = np.arange(5.)
    rows = [("v", True, x, x, "#1769e0", "V", "a"),
            ("filtered", True, x, x / 4, "#1769e0", "V", "a",
             {"companion_of": "v", "dash": True, "sample_kind": "computed"})]
    chart.plot_channels(rows, mode="subplot")
    qapp.processEvents()
    vb = chart.axes_list[0].view_box
    p = _pick(chart, vb, 2, .5)
    assert p.source == ("a", "filtered") and p.vb is vb
    chart._channel_lines["filtered"][1].plot_data_item.hide()
    assert _pick(chart, vb, 2, .5) is None
    assert not commit_sample(chart, p, fft=False)


@pytest.mark.parametrize("target", [0, 3])
def test_four_million_points_narrow_pass_checks_every_axis_before_expanding(
        chart, qapp, monkeypatch, target):
    from mf4_analyzer.ui.pg_canvas import hover_sampling
    from mf4_analyzer.ui.pg_canvas.cursor_sampling import SampleBudget

    x = np.linspace(0., 20., 1_000_000)
    rows = [(str(i), True, x, np.sin(x + i * .6), "#1769e0", "V", "a") for i in range(4)]
    chart.plot_channels(rows, mode="overlay")
    qapp.processEvents()
    vb = chart.axes_list[target].view_box
    calls = []
    nearest = SampleBudget.nearest

    def record(self, *args, **kwargs):
        calls.append((id(self), kwargs["radius"]))
        return nearest(self, *args, **kwargs)

    monkeypatch.setattr(SampleBudget, "nearest", record)
    point = _point(chart, vb, x[500000], rows[target][3][500000])
    p = hover_sampling.pick_sample(chart, point, fft=False, radius=12.)
    assert p.source == ("a", str(target))
    assert [r for _, r in calls] == [1.5] * 4
    assert len({budget for budget, _ in calls}) == 1


def test_both_radii_match_exhaustive_projected_distance(chart, qapp):
    from PyQt5.QtCore import QPoint
    from mf4_analyzer.ui.pg_canvas.hover_sampling import pick_sample

    x = np.linspace(0., 1., 4201)
    rows = [(str(i), True, x, (i + 1) * np.sin(x * 7 + i), "#1769e0", "V", "a")
            for i in range(2)]
    chart.plot_channels(rows, mode="overlay")
    qapp.processEvents()
    projected = []
    for handle, row in zip(chart.axes_list, rows):
        projected.append(np.array([
            (point.x(), point.y())
            for xv, yv in zip(x, row[3])
            for point in [chart._glw.viewportTransform().map(
                handle.view_box.mapViewToScene(QPointF(xv, yv)))]
        ]))
    xy = np.stack(projected)
    for anchor in (xy[0, 1300], xy[1, 2500]):
        for offset in range(-8, 10):
            pos = QPoint(round(anchor[0]) + offset, round(anchor[1]) + 3)
            distances = ((xy - (pos.x(), pos.y())) ** 2).sum(axis=2)
            best = np.unravel_index(distances.argmin(), distances.shape)
            p = pick_sample(chart, pos, fft=False, radius=7.)
            if distances[best] > 49.:
                assert p is None
            else:
                assert (p.source, p.index) == (("a", str(best[0])), best[1])


def test_native_display_binding_excludes_invalid_records_and_rejects_closed_source(chart, qapp):
    from types import SimpleNamespace

    from mf4_analyzer.ui.pg_canvas.hover_sampling import commit_sample
    from mf4_analyzer.ui.time_curve_bindings import build_native_display_binding
    from mf4_analyzer.ui.time_xaxis import make_native_query

    source = SimpleNamespace(source_closed=False)
    series = SimpleNamespace(time=np.arange(5.), values=np.arange(10., 15.), segments=(),
                             validity=np.array([False, True, False, False, False]), revision="1")
    query = make_native_query(source, series)
    x = series.time + 40.0
    binding = build_native_display_binding(
        source_fid="a", channel="v", query=query, display_x=x, display_y=series.values,
        record_indices=np.arange(len(x)),
    )
    chart.plot_channels([("v", True, binding.display_x, binding.display_y, "#1769e0", "V", "a",
                          {"native_query": binding, "display_binding": binding})], mode="subplot")
    qapp.processEvents()
    vb = chart.axes_list[0].view_box
    assert _pick(chart, vb, 41., 11.) is None
    p = _pick(chart, vb, 42., 12.)
    assert (p.x, p.y) == (42., 12.)
    source.source_closed = True
    assert not commit_sample(chart, p, fft=False)
    assert _pick(chart, vb, 42., 12.) is None


@pytest.mark.parametrize("values, index, expected", [
    ([0, 1, 4, 3, 0], 3, (2, "峰")),
    ([0, -1, -4, -3, 0], 3, (2, "谷")),
    ([0, 3, 3, 3, 0], 2, (2, "峰")),  # flat top, retain the closest real row
    ([0, 1, 2, 3, 4], 2, (2, "")),
    ([2, 2, 2, 2, 2], 2, (2, "")),
    ([0, 5, 3, 4, 8], 2, (2, "")),  # edge extremes, ignore smaller interior bumps
    ([0, 2, 9, 5, -1, 4, 0], 3, (2, "峰")),
    ([0, 2, 9, 0, -1, 4, 0], 3, (4, "谷")),
    ([0., 2., 1e250, 3., 0.], 3, (3, "")),
    ([0, 2, 15, 3, 0], 3, (3, "")),  # peak outside hit radius + 2
    ([0, np.nan, 4, 3, 0], 3, (3, "")),
])
def test_extremum_is_a_real_interior_record_near_mouse(values, index, expected):
    from types import SimpleNamespace
    from mf4_analyzer.ui.pg_canvas.hover_sampling import snap_extremum

    curve = SimpleNamespace(xs=np.arange(len(values)), ys=np.asarray(values), ordered=True, mask=None)
    assert snap_extremum(curve, index, (1., 1.), 7.) == expected


def test_extremum_requires_ordered_contiguous_measured_axis_within_budget(monkeypatch):
    from types import SimpleNamespace
    from mf4_analyzer.ui.pg_canvas.hover_sampling import snap_extremum

    for xs, mask in [([0, 1, 1, 2, 3], None), ([0, 3, 2, 1, 4], None),
                     ([0, 1, 2, 3, 4], np.array([True, False, True, True, True]))]:
        curve = SimpleNamespace(xs=np.asarray(xs), ys=np.array([0., 3., 4., 2., 0.]),
                                ordered=bool(np.all(np.diff(xs) >= 0)), mask=mask)
        assert snap_extremum(curve, 3, (1., 1.), 7.) == (3, "")
    dense = SimpleNamespace(xs=np.linspace(0., 10., 49153), ys=np.ones(49153),
                            ordered=True, mask=None)
    monkeypatch.setattr(np, "isfinite", lambda a: pytest.fail("scan over budget"))
    assert snap_extremum(dense, 200, (1., 1.), 7.) == (200, "")


@pytest.mark.parametrize("panel", ["time", "amp", "preview"])
def test_peak_sampling_matches_toolbar_and_keeps_real_bin(panel, qapp, qtbot):
    from mf4_analyzer.ui.pg_canvas.hover_sampling import pick_sample

    fft = panel != "time"
    canvas = PgLineCanvas() if fft else TimeDomainCanvasPG()
    qtbot.addWidget(canvas)
    canvas.resize(858, 694)
    canvas.show()
    x = np.linspace(0., 1., 201)
    y = 1. - (x - .5) ** 2
    if fft:
        entry = dict(label="curve", channel="curve", fid="a", color="#138663",
                     freq=x, amp=y, time=x, signal=y)
        canvas.plot_spectra([entry], xlim=(0., 1.), amp_label="Amplitude", title="FFT")
        vb = (canvas._plot_amp if panel == "amp" else canvas._plot_time).vb
    else:
        canvas.plot_channels([("curve", True, x, y, "#138663", "V", "a")], mode="subplot")
        vb = canvas.axes_list[0].view_box
    qapp.processEvents()
    pos = _point(canvas, vb, x[99], y[99])
    sample = pick_sample(canvas, pos, fft=fft, radius=7.)
    assert (sample.x, sample.y, sample.index, sample.extremum) == (x[100], y[100], 100, "峰")
    canvas.set_remark_enabled(True)
    if fft:
        canvas._add_remark_at_viewport_pos(pos)
    else:
        canvas._annotations._add_remark(pos)
    record, = canvas.snapshot_remarks()
    assert (record["x"], record["y"]) == (sample.x, sample.y)


def test_extremum_window_scales_with_zoom_and_respects_cursor_radius():
    from types import SimpleNamespace
    from mf4_analyzer.ui.pg_canvas.hover_sampling import snap_extremum

    curve = SimpleNamespace(xs=np.array([0., 1., 2., 8., 13.]),
                            ys=np.array([0., 1., 3., 2., 0.]), ordered=True, mask=None)
    assert snap_extremum(curve, 3, (1., 1.), 7., center=(8., 2.)) == (2, "峰")
    # Moving the pointer 4 px away or zooming in retains this shoulder.
    assert snap_extremum(curve, 3, (1., 1.), 7., center=(12., 2.)) == (3, "")
    assert snap_extremum(curve, 3, (.2, 1.), 7.) == (3, "")
