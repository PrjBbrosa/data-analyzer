"""A retained FRF pane must still prove ownership of every accepted pair."""
from dataclasses import replace
from unittest.mock import Mock

import pytest

from .test_frf_overlay_window import (
    GROUP, H_2F, H_HALF, H_DELAY, frf_win, _compute, _select,
)


def test_frf_section_returns_keep_single_and_group_draws(frf_win, qtbot, monkeypatch):
    win, first = frf_win
    win.show()
    qtbot.waitExposed(win)
    _select(win, first, GROUP)
    _compute(win, qtbot)
    win._on_analysis_new("frf")
    second = win.analysis_managers["frf"].get(1)
    second.attached_file_ids = ["hammer"]
    win._refresh_analysis_candidates("frf")
    _select(win, second, (H_2F,))
    _compute(win, qtbot, submits=False)
    assert win.open_comparison("frf", second.view_id, first.view_id)
    page = win._analysis_page("frf")
    a, b = page.pane_canvas(0), page.peer_cards()[0].canvas
    assert b.set_focus_output(H_HALF)
    assert b.set_output_visible(H_DELAY, False)
    old = (a._pair_draws[0], *b._pair_draws)
    win.toolbar._set_mode("time")
    qtbot.waitUntil(lambda: win.chart_stack.current_mode() == "time")
    spies = []
    for canvas in (a, b):
        for name in ("set_result", "set_results", "full_reset"):
            spy = Mock(wraps=getattr(canvas, name))
            monkeypatch.setattr(canvas, name, spy)
            spies.append(spy)
    win.toolbar._set_mode("frf")
    qtbot.waitUntil(lambda: win.chart_stack.current_mode() == "frf")
    for spy in spies:
        spy.assert_not_called()
    assert (a._pair_draws[0], *b._pair_draws) == old
    assert b.focus_output() == H_HALF
    assert b.hidden_outputs() == (H_DELAY,)
    assert b.pair_outputs() == GROUP


def test_frf_queued_flush_after_restore_is_a_noop(frf_win, qtbot, monkeypatch, qapp):
    win, state = frf_win
    pane = _select(win, state, GROUP)
    _compute(win, qtbot)
    canvas = win.chart_stack.page_frf.pane_canvas(0)
    old = canvas._pair_draws[0]
    key = pane.result_binding.keys[1]
    result = win.analysis_caches["frf"].get(key)
    replacement = replace(result, transfer=result.transfer * 2.)
    win.analysis_caches["frf"].put(key, replacement)
    win._schedule_frf_overlay_render(state.view_id, 0)
    win._render_bound_frf_pane(state, 0, canvas)
    assert canvas._pair_draws[0] is not old
    assert canvas._pair_draws[1].result is replacement
    new = canvas._pair_draws[1]
    cancelled = Mock()
    monkeypatch.setattr(win, "_cancel_frf_page_transition_cover", cancelled)
    qapp.processEvents()
    assert not win._frf_overlay_pending
    cancelled.assert_not_called()
    assert canvas._pair_draws[1] is new
    pane.result_binding = None
    win._render_bound_frf_pane(state, 0, canvas)
    assert not canvas.has_result()


def test_frf_retained_overlay_checks_every_pair_and_display(frf_win, qtbot):
    win, state = frf_win
    pane = _select(win, state, GROUP)
    _compute(win, qtbot)
    canvas = win.chart_stack.page_frf.pane_canvas(0)
    draws = tuple(canvas._pair_draws)
    pane.frf_focus_output = H_DELAY
    pane.frf_hidden_outputs = (H_HALF,)
    pane.xlim = (3., 200.)
    pane.ylims = {"magnitude": (-8., 10.), "phase": (-180., 180.)}
    win._render_bound_frf_pane(state, 0, canvas)
    assert tuple(canvas._pair_draws) == draws
    assert canvas.focus_output() == H_DELAY
    assert canvas.hidden_outputs() == (H_HALF,)
    assert canvas.get_xlim() == pytest.approx(pane.xlim)
    for name, limits in pane.ylims.items():
        assert canvas.get_ylim(name) == pytest.approx(limits)

    key = pane.result_binding.keys[0]
    cache = win.analysis_caches["frf"]
    other = [(k, cache.get(k)) for k in pane.result_binding.keys[1:]]
    cache.clear()
    for k, result in other:
        cache.put(k, result)
    win._render_bound_frf_pane(state, 0, canvas)
    assert canvas.pair_outputs() == GROUP[1:]
    assert canvas.focus_output() == H_DELAY
    assert canvas.overlay_status()[0].startswith("已完成 2/3")
    assert key.output_channel in canvas.overlay_status()[1]

    cache.clear()
    win._render_bound_frf_pane(state, 0, canvas)
    assert not canvas.has_result()


def test_frf_queued_render_cannot_target_same_id_replacement(frf_win, qtbot, qapp, monkeypatch):
    win, state = frf_win
    _select(win, state, GROUP)
    _compute(win, qtbot)
    win._schedule_frf_overlay_render(state.view_id, 0)
    replacement = replace(state)
    assert replacement.view_id == state.view_id
    cancelled = Mock()
    monkeypatch.setattr(win, "_frf_state_by_id", lambda _vid: replacement)
    monkeypatch.setattr(win, "_cancel_frf_page_transition_cover", cancelled)
    qapp.processEvents()
    assert not win._frf_overlay_pending
    cancelled.assert_not_called()


def test_frf_first_return_retains_computed_source_labels(frf_win, qtbot):
    win, state = frf_win
    _select(win, state, (H_2F,))
    _compute(win, qtbot)
    canvas = win.chart_stack.page_frf.pane_canvas(0)
    old = canvas._pair_draws[0]
    assert win.files["hammer"].short_name in old.context["output_label"]
    win._render_bound_frf_pane(state, 0, canvas)
    assert canvas._pair_draws[0] is old
    win.files["hammer"].short_name = "renamed"
    win._render_bound_frf_pane(state, 0, canvas)
    assert canvas._context["output_label"] == f"renamed · {H_2F[1]}"


def test_reveal_leaves_aligned_time_view_intact(frf_win):
    from tests._helpers import multichannel_fixtures as fx

    win, state = frf_win
    _select(win, state, (H_HALF,))
    first = win._view_frf_pair_in_time_domain()
    assert first >= 0
    view = win.view_manager.get(first)
    fx.register_series_file(win, "other", [fx.frf_broadband_case().input])
    win._attach_files_to_focused_view(["other"])
    view.time_alignment = {"reference": "other", "shifts": {"hammer": -0.2}}
    second = win._view_frf_pair_in_time_domain()
    assert second >= 0 and second != first
    assert not win.view_manager.get(second).time_alignment
    assert view.time_alignment == {"reference": "other", "shifts": {"hammer": -0.2}}
    assert "other" in view.attached_file_ids
    assert win._view_frf_pair_in_time_domain() == second
