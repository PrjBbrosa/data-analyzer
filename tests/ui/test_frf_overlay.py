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
    chips = canvas._legend.chip_count()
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
    assert canvas._legend.chip_count() == chips == 3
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
