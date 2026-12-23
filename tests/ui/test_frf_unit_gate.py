"""T8: the multi-output unit check is enforced at the compute entry.

Spec S5 / A6: a known output-unit conflict is refused before anything is
submitted; a missing unit needs an explicit confirmation that covers exactly
one submission of exactly the confirmed (input, outputs) intent -- never a
persistent preference.  The Inspector disabling its button is not the gate:
``do_frf`` and the group-candidate builder refuse on their own.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from mf4_analyzer.ui.main_window import MainWindow
from tests._helpers import multichannel_fixtures as fx

H_IN = ("hammer", "Hammer_Force")
H_2F = ("hammer", "resp_2f")
H_HALF = ("hammer", "resp_half")
H_DELAY = ("hammer", "resp_delay")


def _window(qtbot, units):
    window = MainWindow()
    qtbot.addWidget(window)
    window.files.clear()
    case = fx.frf_broadband_case()
    outputs = [
        replace(series, unit=units.get(series.name, series.unit))
        for series in case.outputs.values()
    ]
    fx.register_series_file(window, "hammer", [case.input, *outputs])
    window.toolbar._set_mode("frf")
    manager = window.analysis_managers["frf"]
    state = manager.get(manager.active)
    state.attached_file_ids = ["hammer"]
    window._refresh_analysis_candidates("frf")
    return window, state


def _select(win, state, outputs):
    pane = state.panes[0]
    pane.input_source = H_IN
    pane.set_output_sources(list(outputs))
    win._apply_frf_sources(state, pane_idx=0)
    return pane


def _spy_submissions(win):
    calls = []
    win._analysis_jobs.submit_batch = lambda section, jobs, *, replace=False: (
        calls.append(("batch", len(jobs))) or len(jobs)
    )
    win._analysis_jobs.submit = lambda *a, **k: calls.append(("one", 1)) or 1
    return calls


def test_known_unit_conflict_is_refused_before_submit(qtbot):
    win, state = _window(qtbot, {"resp_half": "m/s²"})
    pane = _select(win, state, (H_2F, H_HALF))
    calls = _spy_submissions(win)
    revision = pane.request_revision
    binding = pane.result_binding

    assert win.do_frf() is False

    assert calls == []
    assert win._frf_coordinator.group_for(state.view_id, 0) is None
    # Nothing was superseded: the refusal is not a new request.
    assert pane.request_revision == revision
    assert pane.result_binding is binding
    assert "单位不一致" in win.inspector.frf_ctx.validation_message()


def test_unknown_unit_needs_an_explicit_one_shot_confirmation(qtbot):
    win, state = _window(qtbot, {"resp_half": ""})
    _select(win, state, (H_2F, H_HALF))
    calls = _spy_submissions(win)

    assert win.do_frf() is False
    assert calls == []
    assert "resp_half" in win.inspector.frf_ctx.validation_message()

    ctx = win.inspector.frf_ctx
    assert ctx.chk_confirm_units.isVisibleTo(ctx.action_card)
    ctx.chk_confirm_units.setChecked(True)
    assert win.do_frf() is True
    assert calls == [("batch", 2)]
    # The confirmation covered that submission only.
    assert ctx.chk_confirm_units.isChecked() is False
    calls.clear()
    assert win.do_frf() is False
    assert calls == []


def test_confirmation_does_not_carry_to_another_intent(qtbot):
    win, state = _window(qtbot, {"resp_half": "", "resp_delay": ""})
    pane = _select(win, state, (H_2F, H_HALF))
    calls = _spy_submissions(win)
    ctx = win.inspector.frf_ctx
    ctx.chk_confirm_units.setChecked(True)
    # The pane's intent changes behind the confirmed Inspector picture.
    pane.set_output_sources([H_2F, H_DELAY])

    assert win.do_frf() is False
    assert calls == []


def test_group_candidates_refuse_unconfirmed_unknown_units(qtbot):
    win, state = _window(qtbot, {"resp_half": ""})
    _select(win, state, (H_2F, H_HALF))

    candidates = win._frf_group_candidates(state, 0)
    assert len(candidates) == 2
    assert all("preflight_error" in c for c in candidates)
    assert all("单位缺失" in str(c["preflight_error"]) for c in candidates)

    confirmed = win._frf_group_candidates(state, 0, units_confirmed=True)
    assert not any("preflight_error" in c for c in confirmed)


def test_group_candidates_refuse_a_conflict_even_when_confirmed(qtbot):
    win, state = _window(qtbot, {"resp_half": "m/s²"})
    _select(win, state, (H_2F, H_HALF))
    candidates = win._frf_group_candidates(state, 0, units_confirmed=True)
    assert all("单位不一致" in str(c["preflight_error"]) for c in candidates)


def test_restore_recompute_path_never_submits_an_unconfirmed_group(qtbot):
    win, state = _window(qtbot, {"resp_half": ""})
    _select(win, state, (H_2F, H_HALF))
    calls = _spy_submissions(win)
    assert win._recompute_restored_frf_view(state.view_id) == 0
    assert calls == []


@pytest.mark.parametrize("units", [{"resp_2f": ""}, {"resp_2f": "m/s²"}])
def test_single_pair_keeps_its_existing_behavior(qtbot, units):
    win, state = _window(qtbot, units)
    pane = state.panes[0]
    pane.input_source = H_IN
    pane.output_source = H_2F
    win._apply_frf_sources(state, pane_idx=0)
    calls = _spy_submissions(win)
    assert win.do_frf() is True
    assert calls == [("one", 1)]
