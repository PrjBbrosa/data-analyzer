"""T7: one FRF canvas drawing an ordered set of directed pairs (spec S6).

Plan ``2026-12-18-multichannel-heatmap-views-and-frf-overlay-plan.md`` T7.
The assertions read plot-item data (x arrays, pens, visibility), not just
curve-object counts: every pair must be drawn on its OWN grid, keep its
invalid gaps, and share one color across the three panels.
"""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest
from PyQt5.QtCore import QCoreApplication, Qt
from PyQt5.QtWidgets import QAbstractButton, QLabel, QPlainTextEdit, QScrollArea

from mf4_analyzer.ui.data_color import display_data_color
from mf4_analyzer.ui.frf_overlay_model import (
    FrfPairEntry,
    frf_pair_color,
    nearest_valid_index,
)
from tests.ui.test_frf_canvas import _frf_noise_result

INPUT = ("hammer", "Hammer_Force")
OUT_X = ("hammer", "Acc_X")
OUT_Y = ("hammer", "Acc_Y")
OUT_Z = ("hammer", "Acc_Z")


def _result(frequencies, transfer, coherence):
    return SimpleNamespace(
        frequencies=np.asarray(frequencies, dtype=float),
        transfer=np.asarray(transfer, dtype=complex),
        coherence=np.asarray(coherence, dtype=float),
        effective=SimpleNamespace(fs=1024.0, df=1.0, segments=8,
                                  time_start=0.0, time_end=8.0),
        warnings=(),
    )


def _flat(frequencies, gain, *, invalid=None, coherence=None):
    frequencies = np.asarray(frequencies, dtype=float)
    transfer = np.full(frequencies.size, gain, dtype=complex)
    coh = np.full(frequencies.size, 0.99) if coherence is None else np.asarray(coherence)
    if invalid is not None:
        transfer[invalid] = np.nan
        coh = coh.copy()
        coh[invalid] = np.nan
    return _result(frequencies, transfer, coh)


def _entry(output, result, index):
    return FrfPairEntry(
        pair=(INPUT, output), result=result,
        context={"input_label": INPUT[1], "output_label": output[1],
                 "input_unit": "N", "output_unit": "g"},
        color=frf_pair_color(index),
        detail=f"{output[1]}/{INPUT[1]}",
    )


def _three_pairs():
    grid_a = np.arange(0.0, 513.0)            # 1 Hz grid, 0..512
    grid_b = np.arange(0.0, 1025.0) * 0.5     # 0.5 Hz grid, other length
    invalid = np.zeros(grid_a.size, dtype=bool)
    invalid[100:120] = True                   # an invalid band
    return [
        _entry(OUT_X, _flat(grid_a, 2.0), 0),
        _entry(OUT_Y, _flat(grid_b, 0.5), 1),
        _entry(OUT_Z, _flat(grid_a, 1.0, invalid=invalid), 2),
    ]


@pytest.fixture
def canvas(qtbot):
    from mf4_analyzer.ui.pg_canvas.frf_canvas import PgFrfCanvas

    widget = PgFrfCanvas()
    qtbot.addWidget(widget)
    widget.resize(1200, 820)
    widget.show()
    qtbot.wait(20)
    return widget


def _curve_color(item):
    return item.opts["pen"].color().name()


def test_each_pair_draws_on_its_own_grid_with_one_color_in_three_panels(canvas):
    entries = _three_pairs()
    canvas.set_results(entries, {"frequency_scale": "linear", "fade_low_coherence": False})

    assert canvas.overlay_mode() is True
    assert canvas.pair_outputs() == (OUT_X, OUT_Y, OUT_Z)
    for index, entry in enumerate(entries):
        slot = canvas._slots[index]
        expected_x = np.asarray(entry.result.frequencies)
        # x arrays come from THIS pair's grid, not the first pair's.
        np.testing.assert_array_equal(slot.magnitude.xData, expected_x)
        np.testing.assert_array_equal(slot.phase.xData, expected_x)
        np.testing.assert_array_equal(slot.coherence.xData, expected_x)
        color = display_data_color(entry.color)
        assert _curve_color(slot.magnitude) == color
        assert _curve_color(slot.phase) == color
        assert _curve_color(slot.coherence) == color
        assert slot.magnitude.isVisible() and slot.coherence.isVisible()
    assert canvas._slots[1].magnitude.xData.size == 1025
    assert canvas._slots[0].magnitude.xData.size == 513
    # The invalid band stays a gap (NaN + connect="finite"); missing
    # coherence is a gap too, never drawn as zero.
    z = canvas._slots[2]
    assert np.all(np.isnan(z.magnitude.yData[100:120]))
    assert np.all(np.isnan(z.coherence.yData[100:120]))
    assert z.magnitude.opts["connect"] == "finite"
    assert z.coherence.opts["connect"] == "finite"
    assert not np.any(z.coherence.yData[100:120] == 0.0)
    # Distinct pair colors.
    assert len({_curve_color(canvas._slots[i].magnitude) for i in range(3)}) == 3


def _open_panel(legend, qtbot):
    qtbot.mouseClick(legend.btn_all, Qt.LeftButton)
    panel = legend._popup
    assert panel is not None and panel.isVisible()
    return panel


def _control(panel, action, key):
    return next(btn for btn in panel.findChildren(QAbstractButton, "frfLegend" + action)
                if btn.property("outputKey") == key)


@pytest.mark.parametrize("width", [360, 620, 1600])
def test_legend_has_one_trigger_at_every_width(canvas, qtbot, width):
    canvas.resize(width, 820)
    legend = canvas._legend
    heights = set()
    for count in (2, 3, 8, 20):
        entries = [_entry(("hammer", f"Acc_{i}"), _flat([1, 2, 3], 1), i)
                   for i in range(count)]
        canvas.set_results(entries, input_text="输入 x：Hammer_Force [N]",
                           status_text=f"已完成 {count}/{count}")
        QCoreApplication.processEvents()
        heights.add(legend.height())
        assert legend.findChildren(QAbstractButton) == [legend.btn_all]
        assert legend.rect().contains(legend.btn_all.geometry())
        assert INPUT[1] in legend.lbl_input.toolTip()
    assert len(heights) == 1
    before = canvas._glw.geometry()
    panel = _open_panel(legend, qtbot)
    # Wait for native-popup exposure and the parent window's queued DPI layout.
    QCoreApplication.processEvents()
    assert canvas._glw.geometry() == before
    assert len(panel.findChildren(QAbstractButton, "frfLegendName")) == 20
    assert _control(panel, "Name", entries[0].output_key).text() == "Acc_0"
    qtbot.keyClick(panel, Qt.Key_Escape)
    assert not panel.isVisible()
    QCoreApplication.processEvents()
    assert canvas._glw.geometry() == before


def test_theme_switch_recolors_every_pair_and_keeps_them_distinct(canvas):
    from mf4_analyzer.ui_kit import theme_runtime
    from mf4_analyzer.ui_kit.themes import active

    grid = np.arange(0.0, 65.0)
    entries = [
        _entry(("hammer", f"out{i}"), _flat(grid, float(i + 1)), i) for i in range(8)
    ]
    canvas.set_results(entries, {"frequency_scale": "linear", "fade_low_coherence": False})

    def shown():
        colors = [_curve_color(canvas._slots[i].magnitude) for i in range(8)]
        assert colors == [display_data_color(entry.color) for entry in entries]
        for i, color in enumerate(colors):
            assert _curve_color(canvas._slots[i].phase) == color
            assert _curve_color(canvas._slots[i].coherence) == color
        assert len(set(colors)) == 8
        return colors

    initial = active.theme_id()
    other = "graphite" if initial == "precision_light" else "precision_light"
    before = shown()
    try:
        theme_runtime._activate(other)
        canvas.refresh_theme()
        assert shown() != before
    finally:
        theme_runtime._activate(initial)
        canvas.refresh_theme()
    assert shown() == before


def test_entries_are_validated_before_anything_changes(canvas):
    canvas.set_results(_three_pairs(), {"frequency_scale": "linear"})
    before_outputs = canvas.pair_outputs()
    before_x = canvas._slots[0].magnitude.xData.copy()
    broken = _result(np.arange(4.0), np.ones(3, dtype=complex), np.ones(4))

    with pytest.raises(ValueError):
        canvas.set_results(
            [_entry(OUT_X, _flat(np.arange(8.0), 1.0), 0), _entry(OUT_Y, broken, 1)],
        )

    assert canvas.pair_outputs() == before_outputs
    np.testing.assert_array_equal(canvas._slots[0].magnitude.xData, before_x)
    with pytest.raises(ValueError):
        canvas.set_results([
            _entry(OUT_X, _flat(np.arange(8.0), 1.0), 0),
            _entry(OUT_X, _flat(np.arange(8.0), 2.0), 1),
        ])
    assert canvas.pair_outputs() == before_outputs


def test_legend_hide_focus_and_autorange_use_only_visible_pairs(canvas, qtbot):
    entries = [
        _entry(OUT_X, _flat(np.arange(1.0, 257.0), 1.0), 0),
        _entry(OUT_Y, _flat(np.arange(1.0, 257.0), 1000.0), 1),
        _entry(OUT_Z, _flat(np.arange(1.0, 257.0), 10.0), 2),
    ]
    seen = []
    canvas.pair_display_changed.connect(seen.append)
    canvas.set_results(entries, {"frequency_scale": "linear",
                                 "magnitude_scale": "db"}, focus_output=OUT_Y)
    assert canvas.focus_output() == OUT_Y
    canvas._plot_magnitude.vb.updateAutoRange()
    lo, hi = canvas._plot_magnitude.vb.viewRange()[1]
    assert hi > 55.0          # 1000 -> 60 dB is in range

    assert canvas.set_output_visible(OUT_Y, False) is True
    canvas._plot_magnitude.vb.updateAutoRange()
    lo, hi = canvas._plot_magnitude.vb.viewRange()[1]
    assert hi < 40.0          # the hidden 60 dB pair no longer drives range
    slot_y = canvas._slots[1]
    assert not slot_y.magnitude.isVisible()
    assert not slot_y.phase.isVisible()
    assert not slot_y.coherence.isVisible()
    # Focus was hidden -> falls back to the first visible pair (display
    # only), while the user's saved focus is reported unchanged.
    assert canvas.focus_output() == OUT_X
    assert seen[-1] == {"hidden": (OUT_Y,), "focus": OUT_Y}

    # At least one pair stays visible.
    assert canvas.set_output_visible(OUT_X, False) is True
    assert canvas.set_output_visible(OUT_Z, False) is False
    assert canvas.hidden_outputs() == (OUT_X, OUT_Y)
    assert canvas._slots[2].magnitude.isVisible()

    # Re-show keeps identity, and the saved focus comes back.
    assert canvas.set_output_visible(OUT_Y, True) is True
    assert canvas.focus_output() == OUT_Y
    np.testing.assert_array_equal(slot_y.magnitude.xData, np.arange(1.0, 257.0))


def test_focus_change_never_recomputes_and_mirrors_focus_arrays(canvas):
    entries = _three_pairs()
    canvas.set_results(entries, {"frequency_scale": "linear"})
    results = [entry.result for entry in entries]
    revision = canvas._cursor_data_revision

    assert canvas.set_focus_output(OUT_Y) is True

    assert canvas.focus_output() == OUT_Y
    assert canvas._result is results[1]
    np.testing.assert_array_equal(canvas._draw_frequencies, results[1].frequencies)
    assert canvas._cursor_data_revision > revision
    # Focus is drawn above the others.
    assert canvas._slots[1].magnitude.zValue() > canvas._slots[0].magnitude.zValue()


def test_redraws_do_not_accumulate_plot_items_widgets_or_connections(canvas, qtbot):
    entries = _three_pairs()
    canvas.set_results(entries)
    counts = [len(plot.items) for plot in canvas.plots]
    assert canvas._legend._popup is None
    receivers = (
        canvas._legend.receivers(canvas._legend.visibility_toggled),
        canvas._legend.receivers(canvas._legend.focus_requested),
        canvas.receivers(canvas.presentation_content_invalidated),
    )
    children = len(canvas._legend.findChildren(object))
    for _ in range(5):
        canvas.set_results(list(reversed(entries)))
        canvas.set_results(entries)
        canvas.set_output_visible(OUT_Y, False)
        canvas.set_output_visible(OUT_Y, True)
    QCoreApplication.processEvents()
    assert [len(plot.items) for plot in canvas.plots] == counts
    assert canvas._legend._popup is None
    assert (
        canvas._legend.receivers(canvas._legend.visibility_toggled),
        canvas._legend.receivers(canvas._legend.focus_requested),
        canvas.receivers(canvas.presentation_content_invalidated),
    ) == receivers
    assert len(canvas._legend.findChildren(object)) == children
    # Fewer pairs: spare slots are emptied and hidden, not deleted/rebuilt.
    canvas.set_results(entries[:1])
    assert [len(plot.items) for plot in canvas.plots] == counts
    assert canvas._slots[2].magnitude.xData is None or canvas._slots[2].magnitude.xData.size == 0
    assert not canvas._slots[2].magnitude.isVisible()


def test_single_pair_adapter_keeps_the_historical_look(canvas):
    canvas.set_results(_three_pairs())
    canvas.set_result(_flat(np.arange(0.0, 64.0), 2.0), {"frequency_scale": "linear"}, {})

    assert canvas.overlay_mode() is False
    assert canvas._legend.isHidden()
    assert canvas._magnitude_curve is canvas._slots[0].magnitude
    assert _curve_color(canvas._magnitude_curve) == display_data_color("#1769e0")
    assert _curve_color(canvas._coherence_curve) == display_data_color("#0f9f83")
    assert not canvas._slots[1].magnitude.isVisible()


def test_overlay_copy_image_includes_the_legend(canvas, qtbot):
    canvas.set_results(_three_pairs())
    qtbot.wait(10)
    plots_only = canvas._glw.grab()
    pixmap = canvas.grab_pixmap(scale=1.0)
    assert pixmap.height() > plots_only.height()
    assert canvas._legend.isVisible()


# -- AA settlement over ALL visible curves ------------------------------------


def _noise_entries(bins, count):
    return [
        FrfPairEntry(
            pair=(INPUT, ("hammer", f"out{i}")),
            result=_frf_noise_result(bins, "noise", seed=7 + i),
            color=frf_pair_color(i),
        )
        for i in range(count)
    ]


def _no_mouse(monkeypatch):
    from mf4_analyzer.ui.pg_canvas import frf_canvas

    monkeypatch.setattr(
        frf_canvas, "QApplication",
        SimpleNamespace(mouseButtons=lambda: Qt.NoButton),
    )
    return frf_canvas


def _big_canvas(qtbot):
    from mf4_analyzer.ui.pg_canvas.frf_canvas import PgFrfCanvas

    widget = PgFrfCanvas()
    qtbot.addWidget(widget)
    widget.resize(1400, 900)
    widget.show()
    qtbot.wait(20)
    return widget


def test_set_results_returns_with_aa_off_and_the_discrete_timer_armed(qtbot):
    canvas = _big_canvas(qtbot)
    canvas.set_results(_noise_entries(257, 3), {"frequency_scale": "log"})

    assert canvas._aa_on is False
    assert all(curve.opts["antialias"] is False for curve in canvas._interactive_curves())
    assert canvas._discrete_aa_timer.isActive()
    assert canvas._aa_idle_timer.interval() == 150
    assert canvas._discrete_aa_timer.interval() == 0


def test_overlay_ink_is_the_sum_of_every_visible_curve(qtbot, monkeypatch):
    """Each pair alone is affordable; three together exceed the ink band."""
    frf_canvas = _no_mouse(monkeypatch)
    single = _big_canvas(qtbot)
    single.set_results(_noise_entries(769, 1), {"frequency_scale": "log"})
    qtbot.wait(30)
    QCoreApplication.processEvents()
    single_ink, single_points = single._frf_draw_totals()
    assert single_ink < frf_canvas._FRF_INK_AA_ON
    assert single._aa_on is True

    canvas = _big_canvas(qtbot)
    canvas.set_results(_noise_entries(769, 3), {"frequency_scale": "log"})
    qtbot.wait(30)
    QCoreApplication.processEvents()
    ink, points = canvas._frf_draw_totals()
    assert ink > frf_canvas._FRF_INK_AA_OFF
    assert points == 3 * single_points
    assert points <= frf_canvas._FRF_POINT_AA_ON   # ink leg is the one refusing
    assert canvas._aa_on is False
    status = canvas.quality_status()
    assert status["state"] == "preview" and status["block_reason"] == "high-ink"

    # Hiding two pairs removes their ink and re-arms a discrete settle.
    canvas.set_output_visible(("hammer", "out1"), False)
    canvas.set_output_visible(("hammer", "out2"), False)
    assert canvas._discrete_aa_timer.isActive()
    qtbot.wait(30)
    QCoreApplication.processEvents()
    hidden_ink, hidden_points = canvas._frf_draw_totals()
    assert hidden_points == single_points
    assert hidden_ink < frf_canvas._FRF_INK_AA_ON
    assert canvas._aa_on is True


def test_overlay_backstop_signature_covers_visible_pairs(qtbot, monkeypatch):
    _no_mouse(monkeypatch)
    canvas = _big_canvas(qtbot)
    canvas.set_results(_noise_entries(257, 3), {"frequency_scale": "log"})
    qtbot.wait(30)
    QCoreApplication.processEvents()
    assert canvas._aa_on is True
    signature = canvas._frf_view_signature()
    canvas._note_aa_frame(1500.0)
    QCoreApplication.processEvents()
    qtbot.wait(10)
    assert canvas._aa_on is False
    assert canvas._aa_latch.blocked(signature)

    canvas.set_output_visible(("hammer", "out2"), False)
    assert canvas._frf_view_signature() != signature


# -- Qt-free grid lookup -----------------------------------------------------


def test_nearest_valid_index_never_clamps_or_crosses_invalid_bins():
    grid = np.array([10.0, 11.0, 12.0, 13.0, 14.0])
    valid = np.array([True, True, False, True, True])
    assert nearest_valid_index(grid, valid, 11.2) == 1
    assert nearest_valid_index(grid, valid, 11.5) == 1      # midpoint -> lower bin
    assert nearest_valid_index(grid, valid, 12.1) is None   # invalid, no neighbour
    assert nearest_valid_index(grid, valid, 14.4) == 4      # inside half a bin
    assert nearest_valid_index(grid, valid, 14.6) is None   # beyond coverage
    assert nearest_valid_index(grid, valid, 9.4) is None
    assert nearest_valid_index(grid, valid, float("nan")) is None


def test_cursor_sorted_grid_lookup_respects_half_step_edges_and_lower_ties():
    grid = np.array([1., 3., 5.])
    for margin in (None, 1.):
        for query, expected in ((0., 0), (2., 0), (6., 2), (6.01, None)):
            assert nearest_valid_index(grid, None, query, ordered_margin=margin) == expected
        assert nearest_valid_index(grid, [1, 0, 1], 4., ordered_margin=margin) is None
    assert nearest_valid_index([3., np.nan, 1.], None, 2.) == 2
    assert nearest_valid_index([], None, 1., ordered_margin=0) is None
    assert nearest_valid_index([1.], None, 1.01, ordered_margin=0) is None
    assert nearest_valid_index([1.], None, 1., ordered_margin=0) == 0


# -- cursor: the current output's Hz is the reference (spec S6.3) ------------


_LINEAR = {"frequency_scale": "linear", "magnitude_scale": "linear"}


def _cursor_pairs():
    focus_grid = np.arange(0.0, 101.0)                 # 1 Hz, 0..100
    other_grid = np.arange(0.0, 41.0) * 2.5 + 0.25     # 2.5 Hz, 0.25..100.25
    narrow_grid = np.arange(20.0, 41.0)                # covers 20..40 Hz only
    invalid = np.zeros(other_grid.size, dtype=bool)
    invalid[20:23] = True                              # 50.25..55.25 Hz invalid
    return [
        _entry(OUT_X, _flat(focus_grid, 2.0), 0),
        _entry(OUT_Y, _flat(other_grid, 4.0, invalid=invalid), 1),
        _entry(OUT_Z, _flat(narrow_grid, 8.0), 2),
    ]


def _last_facts(canvas):
    seen = []
    canvas.frf_cursor_facts.connect(seen.append)
    return seen


def test_single_cursor_reads_each_pair_on_its_own_grid(canvas):
    canvas.set_results(_cursor_pairs(), _LINEAR)
    canvas.set_cursor_mode("single")
    seen = _last_facts(canvas)

    canvas.set_cursor_frequency(30.2)

    facts = seen[-1]
    assert facts.sample.frequency_hz == 30.0          # snapped on the focus grid
    by_key = {reading.output_key: reading for reading in facts.pairs}
    assert [r.output_key for r in facts.pairs] == [OUT_X, OUT_Y, OUT_Z]
    assert by_key[OUT_X].focus and by_key[OUT_X].point.frequency_hz == 30.0
    # Nearest bin on Y's own grid, with its actual frequency.
    assert by_key[OUT_Y].point.frequency_hz == pytest.approx(30.25)
    assert by_key[OUT_Y].point.magnitude == pytest.approx(4.0)
    assert by_key[OUT_Z].point.frequency_hz == 30.0

    canvas.set_cursor_frequency(52.0)                 # Y is invalid there
    by_key = {reading.output_key: reading for reading in seen[-1].pairs}
    assert by_key[OUT_Y].point is None                # "—", no jump to a neighbour
    assert by_key[OUT_Z].point is None                # outside Z coverage, no clamp
    assert by_key[OUT_X].point.frequency_hz == 52.0


def test_cursor_uses_anchor_not_previous_projection_and_rejects_outside_pins(canvas):
    canvas.set_results(_cursor_pairs(), _LINEAR)
    seen = _last_facts(canvas)
    canvas.set_cursor_mode("single")
    canvas.set_cursor_frequency(29.2)
    assert seen[-1].pairs[1].point.frequency_hz == 27.75
    canvas.set_focus_output(OUT_Y)
    assert seen[-1].sample.frequency_hz == 27.75
    canvas.set_focus_output(OUT_X)
    assert seen[-1].sample.frequency_hz == 29.0
    canvas.set_cursor_mode("dual")
    canvas.set_dual_cursor_frequencies(29.2, 61)
    canvas.set_output_visible(OUT_X, False)
    assert seen[-1].sample.a.frequency_hz == 27.75
    canvas.set_output_visible(OUT_X, True)
    assert seen[-1].sample.a.frequency_hz == 29.0
    canvas.set_focus_output(OUT_Z)
    assert seen[-1].sample.b.frequency_hz == 61
    assert seen[-1].sample.delta_frequency_hz is None
    assert seen[-1].pairs[-1].b is None
    assert seen[-1].pairs[0].b.frequency_hz == 61
    assert canvas.evaluate_dual_frequency_cursor_sample(29, 61) is None
    assert canvas.evaluate_frequency_cursor_sample(61) is None
    canvas.set_focus_output(OUT_X)
    assert seen[-1].sample.b.frequency_hz == 61


def test_cursor_overlay_partial_metric_missing_keeps_valid_coherence(canvas):
    entries = _cursor_pairs()
    entries[1].result.coherence[21] = .7
    canvas.set_results(entries, _LINEAR)
    seen = _last_facts(canvas)
    canvas.set_cursor_mode("single")
    canvas.set_cursor_frequency(52)
    point = seen[-1].pairs[1].point
    assert point is not None and point.coherence == .7 and point.magnitude is None
    rings = canvas._cursor_markers.rings
    assert [len(item.getData()[0]) for item in rings] == [1, 1, 2]
    canvas.set_cursor_frequency(float("nan"))
    assert seen[-1].mode == "off"
    assert not any(item.isVisible() for item in (*rings, *canvas._cursor_lines))


@pytest.mark.parametrize("log", [True, False])
def test_cursor_rings_use_same_drawn_point_and_delta_in_all_panels(canvas, log):
    entries = _cursor_pairs()
    for entry in entries:
        f = entry.result.frequencies
        entry.result.transfer = (f + 1.) * np.exp(1j * f * .03)
        entry.result.coherence = f / 120.
    canvas.set_results(entries, dict(
        frequency_scale="log" if log else "linear",
        magnitude_scale="db" if log else "linear", fade_low_coherence=True,
    ))
    canvas.set_cursor_mode("dual")
    seen = _last_facts(canvas)
    for a, b, sign in [(25, 61, 1), (61, 25, -1)]:
        canvas.set_dual_cursor_frequencies(a, b)
        x, y, z = seen[-1].pairs
        assert x.delta_frequency_hz == sign * 36
        assert y.delta_frequency_hz == sign * 35
        assert z.delta_frequency_hz is None
        for item, attr in zip(canvas._cursor_markers.rings, ("magnitude", "phase_deg", "coherence")):
            expected = {}
            for reading in seen[-1].pairs:
                for side, point in (("a", reading.point), ("b", reading.b)):
                    if point is not None:
                        f = point.frequency_hz
                        expected[(reading.output_key, side)] = (
                            np.log10(f) if log else f, getattr(point, attr),
                        )
            assert item.isVisible() and len(item.data) == 5
            for spot in item.data:
                assert (spot["x"], spot["y"]) == pytest.approx(expected.pop(spot["data"]))
            assert not expected
    canvas.set_dual_cursor_frequencies(25, None)
    assert seen[-1].sample is None and seen[-1].awaiting_b
    assert all(len(item.data) == 3 for item in canvas._cursor_markers.rings)
    canvas.set_cursor_mode("off")
    assert all(not item.isVisible() for item in canvas._cursor_markers.rings)


def test_cursor_extrema_and_ring_settings_are_independent_of_resampling(canvas, monkeypatch):
    from mf4_analyzer.ui.cursor_display_model import FrfCursorDisplayOptions

    entries = _cursor_pairs()
    entries[0].result.transfer[25:31] = (1, 5, np.nan, 5, 3, 1)
    canvas.set_results(entries, _LINEAR)
    canvas.set_cursor_mode("dual")
    canvas.set_dual_cursor_frequencies(30, 25)
    markers = canvas._cursor_markers
    assert not markers.extrema.isVisible()
    before = canvas.capture_markup_revision()
    with monkeypatch.context() as m:
        def forbidden(*args):
            raise AssertionError("a display toggle resampled the live cursor")

        m.setattr(canvas, "_cursor_reference", forbidden)
        canvas.set_frf_cursor_display_options(FrfCursorDisplayOptions(
            show_rings=False, show_max_point=True, show_min_point=True,
        ))
        assert not any(item.isVisible() for item in (*markers.rings, *markers.edges))
        assert markers.extrema.isVisible()
        assert list(markers.extrema.data["data"]) == ["max", "min"]
        np.testing.assert_allclose(markers.extrema.getData(), [[26, 25], [5, 1]])
        assert canvas.capture_markup_revision() > before
    canvas.set_focus_output(OUT_Y)  # constant magnitudes, both extrema at the lower bin
    assert list(markers.extrema.data["data"]) == ["both"]
    np.testing.assert_allclose(markers.extrema.getData(), [[25.25], [4]])
    assert canvas.capture_cursor_facts() == (True, ("dual", 30.25, 25.25))
    assert canvas.snapshot_cursor_placement()["ax"] == 30
    canvas.set_dual_cursor_frequencies(51, 54)
    assert not markers.extrema.isVisible()
    canvas.set_dual_cursor_frequencies(25, 61)
    canvas.set_focus_output(OUT_Z)
    assert not markers.extrema.isVisible()
    canvas.hide_live_cursor_items()
    canvas.set_frf_cursor_display_options(FrfCursorDisplayOptions())
    assert not any(item.isVisible() for item in markers.rings)
    assert canvas.capture_cursor_facts() == (True, None)
    canvas.set_focus_output(OUT_X)
    assert not any(item.isVisible() for item in markers.rings)


def test_cursor_reuses_layers_and_hides_only_hover_during_capture(canvas):
    canvas.set_results(_cursor_pairs(), _LINEAR)
    canvas.set_cursor_mode("single")
    markers = canvas._cursor_markers
    layers = (*markers.rings, *markers.edges)
    counts = [len(plot.vb.addedItems) for plot in canvas.plots]
    for hz in range(20, 60, 4):
        canvas.set_cursor_frequency(hz)
    assert layers == (*markers.rings, *markers.edges)
    assert set(layers) <= set(canvas.iter_transient_overlay_items())
    assert counts == [len(plot.vb.addedItems) for plot in canvas.plots]
    assert all(item.opts["brush"].style() == Qt.NoBrush for item in layers)
    canvas.set_cursor_mode("dual")
    canvas.set_dual_cursor_frequencies(29, None)
    canvas.set_focus_output(OUT_Y)
    assert not set(layers).intersection(canvas.iter_transient_overlay_items())
    assert canvas.capture_cursor_facts() == (True, ("dual", 27.75, None))
    canvas.clear()
    assert all(not item.isVisible() and not len(item.data) for item in layers)


def test_second_click_after_focus_switch_preserves_a_anchor(canvas):
    from PyQt5.QtCore import QPointF

    canvas.set_results(_cursor_pairs(), _LINEAR)
    canvas.set_cursor_mode("dual")
    canvas.set_dual_cursor_frequencies(29, None)
    canvas.set_focus_output(OUT_Y)
    pos = canvas.plots[0].vb.mapViewToScene(QPointF(61., 4.))
    event = SimpleNamespace(button=lambda: Qt.LeftButton, scenePos=lambda: pos, accept=lambda: None)
    canvas._on_scene_mouse_clicked(event)
    assert canvas.capture_cursor_facts() == (True, ("dual", 27.75, 60.25))
    canvas.set_focus_output(OUT_X)
    assert canvas.capture_cursor_facts() == (True, ("dual", 29., 60.))
    assert canvas.snapshot_cursor_placement()["bx"] == 60.25


def test_dual_cursor_delta_is_per_pair_and_absent_when_one_side_is_missing(canvas):
    canvas.set_results(_cursor_pairs(), _LINEAR)
    canvas.set_cursor_mode("dual")
    seen = _last_facts(canvas)

    canvas.set_dual_cursor_frequencies(25.0, 60.0)

    by_key = {reading.output_key: reading for reading in seen[-1].pairs}
    x = by_key[OUT_X]
    assert x.delta_frequency_hz == pytest.approx(35.0)
    assert x.delta_magnitude == pytest.approx(0.0)
    z = by_key[OUT_Z]
    assert z.point is not None and z.b is None        # B outside Z coverage
    assert z.delta_magnitude is None and z.delta_frequency_hz is None
    y = by_key[OUT_Y]
    assert y.point.frequency_hz == pytest.approx(25.25)
    assert y.b.frequency_hz == pytest.approx(60.25)


def test_hidden_pairs_are_not_read_and_focus_change_only_rereads(canvas, monkeypatch):
    from mf4_analyzer.ui.pg_canvas import frf_canvas

    canvas.set_results(_cursor_pairs(), _LINEAR)
    canvas.set_cursor_mode("single")
    seen = _last_facts(canvas)
    canvas.set_cursor_frequency(30.0)
    canvas.set_output_visible(OUT_Z, False)
    assert [r.output_key for r in seen[-1].pairs] == [OUT_X, OUT_Y]

    def _forbidden(*_args, **_kwargs):
        raise AssertionError("focus change must not recompute FRF data")

    monkeypatch.setattr(frf_canvas, "magnitude_db", _forbidden)
    monkeypatch.setattr(frf_canvas, "magnitude_linear", _forbidden)
    monkeypatch.setattr(frf_canvas, "phase_wrapped_deg", _forbidden)
    canvas.set_focus_output(OUT_Y)

    facts = seen[-1]
    assert facts.sample.frequency_hz == pytest.approx(30.25)   # Y's grid now
    by_key = {reading.output_key: reading for reading in facts.pairs}
    assert by_key[OUT_Y].focus
    assert by_key[OUT_X].point.frequency_hz == 30.0


def test_full_and_compact_readouts_project_the_same_pair_facts(canvas):
    from mf4_analyzer.ui.chart_stack.cursor_display import build_frf_cursor_presentation

    canvas.set_results(_cursor_pairs(), _LINEAR)
    canvas.set_cursor_mode("dual")
    seen = _last_facts(canvas)
    canvas.set_dual_cursor_frequencies(25.0, 60.0)
    facts = seen[-1]

    full = build_frf_cursor_presentation(facts.sample, mini=False, pairs=facts.pairs)
    assert [block.identity[1:] for block in full.blocks] == [OUT_X, OUT_Y, OUT_Z]
    assert full.branch_header == "指标"
    z_block = full.blocks[2]
    magnitude_row = z_block.table_rows[0]
    assert magnitude_row.metric_texts == ("8", "—", "—")      # no Δ without B
    assert "B — Hz" in z_block.qualified_label or "B —" in z_block.qualified_label
    assert "A 25.25 · B 60.25 Hz" in full.blocks[1].qualified_label
    from mf4_analyzer.ui.chart_stack.cursor_display import render_cursor_presentation
    from mf4_analyzer.ui.chart_stack.cursor_table_layout import choose_table_layout

    plan = choose_table_layout(
        content_width=600, value_envelope_width=60,
        field_labels=("A", "B", "Δ"), field_label_widths=(10, 10, 10),
        branch_width=60,
    )
    html = render_cursor_presentation(full, layout_plan=plan)
    assert "指标" in html and "方向" not in html

    compact = build_frf_cursor_presentation(facts.sample, mini=True, pairs=facts.pairs)
    labels = [block.qualified_label for block in compact.blocks]
    assert labels[0] == "Acc_X/Hammer_Force"
    assert "另 2 个输出" in labels
    # Single-pair callers (pins, legacy canvases) are unchanged.
    plain = build_frf_cursor_presentation(facts.sample, mini=False)
    assert [block.identity for block in plain.blocks] == ["magnitude", "phase", "coherence"]


# -- pair-level remarks and pins (spec S6.4) ---------------------------------


def _magnitude_remarks(canvas):
    return [r for r in canvas._remarks if r.get("panel") == "magnitude"]


def test_remarks_keep_their_pair_identity_across_focus_and_visibility(canvas):
    canvas.set_results(_cursor_pairs(), _LINEAR, focus_output=OUT_Y)
    canvas.set_remark_enabled(True)
    canvas.add_remark_at("magnitude", 30.2)          # on Y, the current output

    [remark] = _magnitude_remarks(canvas)
    assert tuple(remark["source"]) == OUT_Y
    assert tuple(remark["input_source"]) == INPUT
    assert remark["data_y"] == pytest.approx(4.0)
    [saved] = canvas.snapshot_remarks()
    assert saved["source"] == list(OUT_Y) and saved["input_source"] == list(INPUT)
    assert saved["x"] == pytest.approx(30.25)        # Y's own bin

    canvas.set_focus_output(OUT_X)                   # focus moves, remark stays
    [remark] = _magnitude_remarks(canvas)
    assert tuple(remark["source"]) == OUT_Y and remark["data_y"] == pytest.approx(4.0)

    canvas.set_output_visible(OUT_Y, False)          # hidden pair: not drawn
    assert _magnitude_remarks(canvas) == []
    assert canvas.snapshot_remarks()[0]["source"] == list(OUT_Y)   # intent kept
    canvas.set_output_visible(OUT_Y, True)
    assert len(_magnitude_remarks(canvas)) == 1


def test_restored_remarks_project_on_their_own_pair_or_not_at_all(canvas):
    canvas.set_results(_cursor_pairs(), _LINEAR)
    canvas.restore_remarks([
        {"source": list(OUT_Z), "input_source": list(INPUT),
         "x": 30.0, "y": 8.0, "panel": "magnitude"},
        # Legacy single-pair remark: no input_source, matched by output.
        {"source": list(OUT_Y), "x": 30.25, "y": 4.0, "panel": "magnitude"},
        # Pair that is not in the result: never rebound to another curve.
        {"source": ["hammer", "Acc_Gone"], "input_source": list(INPUT),
         "x": 30.0, "y": 1.0, "panel": "magnitude"},
        # Same output, different input: a different directed pair.
        {"source": list(OUT_X), "input_source": ["hammer", "Other_Force"],
         "x": 30.0, "y": 1.0, "panel": "magnitude"},
    ])

    drawn = {tuple(r["source"]): r["data_y"] for r in _magnitude_remarks(canvas)}
    assert drawn == {OUT_Z: pytest.approx(8.0), OUT_Y: pytest.approx(4.0)}
    assert len(canvas.snapshot_remarks()) == 4       # nothing silently dropped


def test_remap_remarks_remaps_the_input_end_too():
    from mf4_analyzer.ui.view_overlay_state import remap_remarks

    remarks = [
        {"source": ["a", "Acc_X"], "input_source": ["a", "Force"], "x": 1.0, "y": 2.0},
        {"source": ["a", "Acc_Y"], "input_source": ["gone", "Force"], "x": 1.0, "y": 2.0},
        {"source": ["a", "Acc_Z"], "x": 1.0, "y": 2.0},
    ]
    out = remap_remarks(remarks, {"a": "b"})
    assert out[0]["source"] == ["b", "Acc_X"] and out[0]["input_source"] == ["b", "Force"]
    assert [item["source"][1] for item in out] == ["Acc_X", "Acc_Z"]
    assert "input_source" not in out[1]


def _pin(output, *, mode="single", x=None, ax=None, bx=None):
    from mf4_analyzer.ui.pinned_cursor_state import PinnedCursorBinding, PinnedCursorIntent

    return PinnedCursorIntent(
        record_id=f"pin-{output[1]}", ordinal=1, mode=mode, domain="frf",
        x=x, ax=ax, bx=bx,
        bindings=(
            PinnedCursorBinding(INPUT[0], INPUT[1], role="input"),
            PinnedCursorBinding(output[0], output[1], role="output"),
        ),
    )


def test_pins_resample_their_own_pair_hidden_and_missing_are_explicit(canvas):
    from mf4_analyzer.ui.chart_stack.pinning.sampling import PinSampleEvaluator
    from mf4_analyzer.ui.pinned_cursor_facts import HIDDEN_CHANNEL_TEXT

    canvas.set_results(_cursor_pairs(), _LINEAR)       # focus = X
    evaluator = PinSampleEvaluator()

    sample = evaluator.evaluate_intent(canvas, _pin(OUT_Y, x=30.25))
    assert sample.frf_sample.frequency_hz == pytest.approx(30.25)
    assert sample.frf_sample.magnitude == pytest.approx(4.0)
    assert {(b.role, b.channel) for b in sample.bindings} == {
        ("input", INPUT[1]), ("output", OUT_Y[1]),
    }
    dual = evaluator.evaluate_intent(canvas, _pin(OUT_Z, mode="dual", ax=25.0, bx=35.0))
    assert dual.frf_sample.a.magnitude == pytest.approx(8.0)
    assert dual.frf_sample.delta_frequency_hz == pytest.approx(10.0)
    # Outside the pair's own coverage: no clamp to its end point.
    assert evaluator.evaluate_intent(canvas, _pin(OUT_Z, x=80.0)) is None

    canvas.set_output_visible(OUT_Y, False)
    hidden = evaluator.evaluate_intent(canvas, _pin(OUT_Y, x=30.25))
    assert hidden.frf_sample is None and hidden.diagnostic == HIDDEN_CHANNEL_TEXT
    assert canvas.pin_marker_suppressed(_pin(OUT_Y, x=30.25)) is True
    assert canvas.pin_marker_suppressed(_pin(OUT_X, x=30.0)) is False

    gone = evaluator.evaluate_intent(canvas, _pin(("hammer", "Acc_Gone"), x=30.0))
    assert gone is None                               # source changed, never re-snapped
    assert canvas.pin_marker_suppressed(_pin(("hammer", "Acc_Gone"), x=30.0)) is True
    # New pins bind to the current output's pair.
    assert {(b.role, b.channel) for b in canvas.cursor_source_bindings()} == {
        ("input", INPUT[1]), ("output", OUT_X[1]),
    }


def test_pair_remarks_round_trip_through_the_multi_output_project(tmp_path):
    """Pair identity needs no new format: multi-output panes already write 9."""
    import json

    from mf4_analyzer.ui import project_io as pio
    from mf4_analyzer.ui.analysis_view_state import AnalysisViewState, PaneState

    remark = {"source": ["fa", "Acc_Y"], "input_source": ["fa", "Force"],
              "x": 30.25, "y": 4.0, "panel": "magnitude"}
    pane = PaneState(input_source=("fa", "Force"),
                     output_sources=[("fa", "Acc_X"), ("fa", "Acc_Y")],
                     remarks=[remark])
    state = AnalysisViewState(name="FRF", tab_color="#2d7ff9", panes=[pane],
                              params={}, attached_file_ids=["fa"])
    doc = pio.ProjectDocument(
        active_file=None, current_mode="frf", files=[],
        analysis_views={"frf": {"active": 0, "views": [state.to_dict()]}},
    )
    path = tmp_path / "pairs.tlproj"
    pio.save_project_to_json(doc, path)
    raw = json.loads(path.read_text())
    assert raw["schema_version"] == pio.FRF_MULTI_OUTPUT_SCHEMA_VERSION
    loaded = pio.load_project_from_json(path)
    restored = AnalysisViewState.from_dict(loaded.analysis_views["frf"]["views"][0])
    assert restored.panes[0].remarks == [remark]

    remapped = pio.remap_analysis_view_fids(loaded.analysis_views, {"fa": "A"})
    [moved] = remapped["frf"]["views"][0]["panes"][0]["remarks"]
    assert moved["source"] == ["A", "Acc_Y"] and moved["input_source"] == ["A", "Force"]


def test_clicking_a_curve_makes_it_the_current_output(canvas, qtbot):
    from PyQt5.QtCore import QPointF

    entries = [
        _entry(OUT_X, _flat(np.arange(1.0, 101.0), 1.0), 0),
        _entry(OUT_Y, _flat(np.arange(1.0, 101.0), 100.0), 1),
    ]
    canvas.set_results(entries, _LINEAR)
    qtbot.wait(20)
    seen = []
    canvas.pair_display_changed.connect(seen.append)
    vb = canvas._plot_magnitude.vb
    on_y = vb.mapViewToScene(QPointF(50.0, 100.0))
    assert canvas.pick_output_at_scene_pos(on_y) == OUT_Y
    away = vb.mapViewToScene(QPointF(50.0, 50.0))
    assert canvas.pick_output_at_scene_pos(away) is None
    canvas.set_output_visible(OUT_Y, False)
    assert canvas.pick_output_at_scene_pos(on_y) is None     # hidden: not pickable


def test_legend_panel_controls_drive_visibility_focus_and_counts(canvas, qtbot):
    canvas.set_results(_three_pairs(), _LINEAR, status_text="已完成 3/4 · 1 对未完成",
                       status_detail="Failed acceleration: invalid signal")
    legend = canvas._legend
    panel = _open_panel(legend, qtbot)
    seen = []

    def remember(*args):
        seen.append(args)

    legend.visibility_toggled.connect(remember)
    qtbot.mouseClick(_control(panel, "Name", OUT_Y), Qt.LeftButton)
    assert canvas.focus_output() == OUT_Y
    eye = _control(panel, "Eye", OUT_Y)
    row = eye.parentWidget()
    visible_icon = eye.icon().pixmap(20, 20).toImage()
    visible_line = row.line.grab().toImage().pixelColor(2, 1)
    qtbot.mouseClick(eye, Qt.LeftButton)
    assert eye.icon().pixmap(20, 20).toImage() != visible_icon
    assert row.line.grab().toImage().pixelColor(2, 1) != visible_line
    assert canvas.hidden_outputs() == (OUT_Y,)
    assert canvas.focus_output() == OUT_X and panel.isVisible()
    assert not _control(panel, "Name", OUT_Y).isEnabled()
    assert "3/4" in legend.lbl_status.text()
    assert any("2/3" in label.text() for label in panel.findChildren(QLabel))
    qtbot.mouseClick(_control(panel, "Eye", OUT_X), Qt.LeftButton)
    assert not _control(panel, "Eye", OUT_Z).isEnabled()
    assert canvas.focus_output() == OUT_Z
    qtbot.mouseClick(eye, Qt.LeftButton)
    assert canvas.focus_output() == OUT_Y
    assert eye.icon().pixmap(20, 20).toImage() == visible_icon
    assert row.line.grab().toImage().pixelColor(2, 1) == visible_line
    assert seen == [(OUT_Y, False), (OUT_X, False), (OUT_Y, True)]
    QCoreApplication.processEvents()
    children = len(panel.findChildren(object))
    for _ in range(3):
        qtbot.keyClick(panel, Qt.Key_Escape)
        assert _open_panel(legend, qtbot) is panel
        QCoreApplication.processEvents()
    assert len(panel.findChildren(object)) == children
    qtbot.mouseClick(eye, Qt.LeftButton)
    assert len(seen) == 4


def test_legend_panel_scroll_details_and_keyboard(canvas, qtbot):
    entries = [_entry(("hammer", f"Acceleration_{i}"), _flat([0, 1], 1), i)
               for i in range(20)]
    canvas.set_results(entries, _LINEAR)
    legend = canvas._legend
    qtbot.keyClick(legend.btn_all, Qt.Key_Return)
    panel = legend._popup
    assert panel.isVisible()
    scroll = panel.findChild(QScrollArea)
    assert scroll.horizontalScrollBar().maximum() == 0
    for _ in range(19):
        qtbot.keyClick(panel.focusWidget(), Qt.Key_Down)
    last = entries[-1].output_key
    assert panel.focusWidget() is _control(panel, "Name", last)
    qtbot.keyClick(panel.focusWidget(), Qt.Key_Return)
    assert canvas.focus_output() == last
    qtbot.keyClick(panel.focusWidget(), Qt.Key_Space)
    assert canvas.hidden_outputs() == (last,)
    assert _control(panel, "Eye", last).isEnabled()
    offset = scroll.verticalScrollBar().value()
    assert offset > 0
    info = _control(panel, "Info", last)
    qtbot.mouseClick(info, Qt.LeftButton)
    detail = panel.findChild(QPlainTextEdit)
    assert detail.isVisible()
    assert last[1] in detail.toPlainText() and INPUT[1] in detail.toPlainText()
    canvas.set_overlay_status("已完成 20/20")
    assert detail.isVisible()
    qtbot.keyClick(panel, Qt.Key_Escape)
    assert not detail.isVisible() and panel.focusWidget() is info
    assert scroll.verticalScrollBar().value() == offset
    qtbot.keyClick(info, Qt.Key_Escape)
    assert not panel.isVisible()


def test_legend_old_panel_cannot_control_replacement_with_same_keys(canvas, qtbot):
    canvas.set_results(_three_pairs(), _LINEAR)
    panel = _open_panel(canvas._legend, qtbot)
    old_eye = _control(panel, "Eye", OUT_Z)
    canvas.set_results(_three_pairs(), _LINEAR)
    assert not panel.isVisible()
    new = _open_panel(canvas._legend, qtbot)
    assert new is not panel
    old_eye.click()
    assert canvas.hidden_outputs() == ()
    canvas.clear()
    assert not new.isVisible()


def test_legend_long_status_wraps_and_no_redundant_footer(canvas, qtbot):
    canvas.set_results(_three_pairs(), _LINEAR, status_text="已完成 3/3")
    legend = canvas._legend
    panel = _open_panel(legend, qtbot)
    assert not panel._summary.isVisible()
    canvas.set_overlay_status("上次结果 · 已完成 3/4", "A" * 500)
    QCoreApplication.processEvents()
    assert panel._summary.isVisible()
    assert panel._summary.height() >= 10 * panel._summary.fontMetrics().height()
    assert panel._scroll.horizontalScrollBar().maximum() == 0
    assert panel._scroll.verticalScrollBar().maximum() > 0


def test_legend_single_success_details_fit_and_click_outside_is_consumed(canvas, qtbot):
    from PyQt5.QtCore import QPoint

    canvas.set_results(_three_pairs()[:1], _LINEAR, status_text="已完成 1/3")
    panel = _open_panel(canvas._legend, qtbot)
    before = panel.geometry()
    assert not _control(panel, "Eye", OUT_X).isEnabled()
    qtbot.mouseClick(_control(panel, "Info", OUT_X), Qt.LeftButton)
    detail = panel.findChild(QPlainTextEdit)
    assert detail.height() >= 8 * detail.fontMetrics().height()
    qtbot.keyClick(panel, Qt.Key_Escape)
    assert panel.geometry() == before
    qtbot.mousePress(panel, Qt.LeftButton, pos=QPoint(-10, -10))
    assert not panel.isVisible()
    assert panel.testAttribute(Qt.WA_NoMouseReplay)
    qtbot.mouseRelease(panel, Qt.LeftButton, pos=QPoint(-10, -10))
