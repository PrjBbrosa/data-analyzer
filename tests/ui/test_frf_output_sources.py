"""T5: FRF ordered outputs, project compatibility and reference cleanup.

Spec S5/S9, plan T5.  ``PaneState.output_sources`` is the only mutable
truth; ``output_source`` is a single-pair adapter that never answers with a
guessed first pair.  Multi-output content raises the project format (top
level 9, View 13) so an older reader refuses the file instead of silently
dropping outputs.  The multi-select UI is not open yet (T7).
"""
from __future__ import annotations

import dataclasses
import json
import logging

import pytest

from mf4_analyzer.ui import project_io as pio
from mf4_analyzer.ui.analysis_result_state import snapshot_request
from mf4_analyzer.ui.analysis_view_state import (
    AnalysisViewState,
    PaneState,
    analysis_payload_has_multi_output,
    analysis_view_has_sources,
    analysis_view_source_fids,
)
from mf4_analyzer.ui.main_window.analysis_source_scope import (
    collect_source_uses,
    detach_analysis_files,
)
from mf4_analyzer.ui.main_window.analysis_time_range import (
    FrfPairCoverage,
    bounds_from_frf_pairs,
    covered_range_adjustment,
    make_source_signature,
    validate_requested_span,
)

IN = ("fa", "Force")
X = ("fa", "Acc_X")
Y = ("fb", "Acc_Y")
Z = ("fc", "Acc_Z")


def _frf_view(outputs, *, attached=("fa", "fb", "fc"), **pane_kw):
    pane = PaneState(input_source=IN, output_sources=outputs, **pane_kw)
    return AnalysisViewState(
        name="FRF", tab_color="#2d7ff9", panes=[pane],
        params={"estimator": "H1"}, attached_file_ids=list(attached),
    )


# -- model -------------------------------------------------------------------

def test_single_pair_constructor_and_adapter_keep_one_truth():
    pane = PaneState(input_source=IN, output_source=X)
    assert pane.output_sources == (X,)
    assert pane.output_source == X
    pane.output_source = Y
    assert pane.output_sources == (Y,)
    pane.output_source = None
    assert pane.output_sources == ()
    assert "output_source" not in {f.name for f in dataclasses.fields(PaneState)}


def test_multi_output_adapter_never_answers_with_the_first_pair():
    pane = PaneState(input_source=IN, output_sources=[X, Y, X])
    assert pane.output_sources == (X, Y)  # ordered, de-duplicated
    assert pane.is_multi_output
    assert pane.output_source is None
    with pytest.raises(ValueError):
        PaneState(output_source=X, output_sources=[X, Y])


def test_display_preferences_stay_inside_the_output_set():
    pane = PaneState(
        input_source=IN, output_sources=[X, Y],
        frf_hidden_outputs=[X, Y, Z], frf_focus_output=Z,
    )
    # Every output hidden -> the first one is shown again; unknown dropped.
    assert pane.frf_hidden_outputs == (Y,)
    assert pane.frf_focus_output is None
    pane.set_output_sources([Y])
    assert pane.frf_hidden_outputs == () and pane.frf_focus_output is None


def test_view_helpers_walk_every_output():
    state = _frf_view([X, Y, Z])
    assert analysis_view_source_fids(state) == ["fa", "fb", "fc"]
    assert analysis_view_source_fids(state.to_dict()) == ["fa", "fb", "fc"]
    assert analysis_view_has_sources("frf", state)
    assert analysis_view_has_sources("frf", _frf_view([])) is False
    state.attached_file_ids = ["fa", "fb"]
    errors = state.validate(allow_overlay=True)
    assert errors == ["pane 0: output_source fid 'fc' not in attached_file_ids"]


def test_request_snapshot_freezes_the_whole_ordered_set():
    state = _frf_view([Y, X])
    snap = snapshot_request(state, state.panes[0])
    assert snap.output_sources == (Y, X)
    assert snap.output_source is None
    single = _frf_view([X])
    assert snapshot_request(single, single.panes[0]).output_source == X


def test_signature_covers_every_output_but_not_their_order():
    one = make_source_signature("frf", input_source=IN, output_source=X)
    assert one == make_source_signature("frf", input_source=IN, output_sources=[X])
    many = make_source_signature("frf", input_source=IN, output_sources=[X, Y])
    assert many != one
    assert many == make_source_signature("frf", input_source=IN, output_sources=[Y, X])
    assert many != make_source_signature("frf", input_source=IN, output_sources=[X, Z])
    # Direction still matters.
    assert many != make_source_signature("frf", input_source=X, output_sources=[IN, Y])


# -- persistence -------------------------------------------------------------

def test_single_pair_writes_the_legacy_fields_and_view_schema_12():
    payload = _frf_view([X]).to_dict()
    pane = payload["panes"][0]
    assert payload["schema"] == 12
    assert pane["output_source"] == list(X)
    assert "output_sources" not in pane and "frf_hidden_outputs" not in pane


def test_multi_output_round_trip_keeps_order_and_preferences():
    state = _frf_view([Z, X, Y], frf_hidden_outputs=[X], frf_focus_output=Y)
    payload = state.to_dict()
    pane = payload["panes"][0]
    assert payload["schema"] == 13
    assert pane["output_source"] is None
    assert pane["output_sources"] == [list(Z), list(X), list(Y)]
    restored = AnalysisViewState.from_dict(json.loads(json.dumps(payload)))
    assert restored.panes[0].output_sources == (Z, X, Y)
    assert restored.panes[0].frf_hidden_outputs == (X,)
    assert restored.panes[0].frf_focus_output == Y


def test_list_wins_over_a_conflicting_legacy_field(caplog):
    payload = _frf_view([X, Y]).to_dict()
    payload["panes"][0]["output_source"] = list(Z)
    with caplog.at_level(logging.WARNING):
        restored = AnalysisViewState.from_dict(payload)
    assert restored.panes[0].output_sources == (X, Y)
    assert "conflicts with legacy output_source" in caplog.text


def test_malformed_and_duplicate_entries_are_dropped_with_a_warning(caplog):
    payload = _frf_view([X, Y]).to_dict()
    payload["panes"][0]["output_sources"] = [list(X), ["fb"], list(X), 7, list(Y)]
    with caplog.at_level(logging.WARNING):
        restored = AnalysisViewState.from_dict(payload)
    assert restored.panes[0].output_sources == (X, Y)
    assert "malformed FRF output" in caplog.text
    assert "duplicate FRF output" in caplog.text


def test_absent_list_migrates_the_legacy_single_output():
    legacy = {
        "schema": 12, "name": "FRF", "tab_color": "#fff",
        "panes": [{"sources": [], "input_source": list(IN), "output_source": list(X)}],
    }
    assert AnalysisViewState.from_dict(legacy).panes[0].output_sources == (X,)


def _doc(states, *, files=()):
    return pio.ProjectDocument(
        active_file=None, current_mode="frf", files=list(files),
        analysis_views={"frf": {"active": 0, "views": [s.to_dict() for s in states]}},
    )


def test_project_schema_is_raised_only_by_multi_output_content(tmp_path):
    single = tmp_path / "single.tlproj"
    pio.save_project_to_json(_doc([_frf_view([X])]), single)
    assert json.loads(single.read_text())["schema_version"] == pio.SCHEMA_VERSION
    multi = tmp_path / "multi.tlproj"
    pio.save_project_to_json(_doc([_frf_view([X]), _frf_view([X, Y])]), multi)
    raw = json.loads(multi.read_text())
    assert raw["schema_version"] == pio.FRF_MULTI_OUTPUT_SCHEMA_VERSION == 9
    assert analysis_payload_has_multi_output(raw["analysis_views"])
    loaded = pio.load_project_from_json(multi)
    restored = AnalysisViewState.from_dict(loaded.analysis_views["frf"]["views"][1])
    assert restored.panes[0].output_sources == (X, Y)


def test_old_reader_refuses_a_multi_output_project(tmp_path, monkeypatch):
    path = tmp_path / "multi.tlproj"
    pio.save_project_to_json(_doc([_frf_view([X, Y, Z])]), path)
    # An 8.x reader knows versions 1-8 only.
    monkeypatch.setattr(pio, "SUPPORTED_SCHEMA_VERSIONS", {1, 2, 3, 4, 5, 6, 7, 8})
    with pytest.raises(pio.UnsupportedProjectVersion) as caught:
        pio.load_project_from_json(path)
    assert caught.value.schema_version == 9


def test_multi_output_format_keeps_time_shift_and_native_file_fields(tmp_path):
    row = pio.ProjectFileRef(
        fid="fa", path_abs="/data/a.mf4", path_rel=None, fs=1000.0,
        time_source="file", sampling_policy="native",
        channel_edits=[{"fn": "time_shift", "name": "Force_s", "src": "Force"}],
    )
    path = tmp_path / "mixed.tlproj"
    pio.save_project_to_json(_doc([_frf_view([X, Y])], files=[row]), path)
    raw = json.loads(path.read_text())
    assert raw["schema_version"] == 9
    assert raw["files"][0]["sampling_policy"] == "native"
    assert raw["files"][0]["channel_edits"][0]["fn"] == "time_shift"
    loaded = pio.load_project_from_json(path)
    assert loaded.files[0].sampling_policy == "native"


def test_remap_moves_every_output_and_drops_only_missing_ones():
    payload = {"frf": {"active": 0, "views": [
        _frf_view([X, Y, Z], frf_hidden_outputs=[Y], frf_focus_output=Z).to_dict()
    ]}}
    remapped = pio.remap_analysis_view_fids(payload, {"fa": "A", "fc": "C"})
    pane = remapped["frf"]["views"][0]["panes"][0]
    assert pane["input_source"] == ["A", "Force"]
    assert pane["output_sources"] == [["A", "Acc_X"], ["C", "Acc_Z"]]
    assert pane["frf_hidden_outputs"] == []
    assert pane["frf_focus_output"] == ["C", "Acc_Z"]
    assert remapped["frf"]["views"][0]["attached_file_ids"] == ["A", "C"]
    dropped = pio.collect_dropped_analysis_refs(payload, {"fa": "A", "fc": "C"})
    assert [item[3] for item in dropped] == ["output"]
    missing_input = pio.collect_dropped_analysis_refs(payload, {"fb": "B", "fc": "C"})
    assert [item[3] for item in missing_input] == ["input", "output"]


# -- reference lifecycle -----------------------------------------------------

def _manager(*states):
    class _M:
        views = list(states)
    return _M()


def test_source_uses_list_every_output():
    state = _frf_view([X, Y])
    uses = collect_source_uses("fb", analysis_managers={"frf": _manager(state)})
    assert [(u.role, u.channel) for u in uses if u.role != "attachment"] == [("output", "Acc_Y")]


def test_detaching_one_output_file_keeps_the_rest_of_the_group():
    state = _frf_view([X, Y, Z])
    impact = detach_analysis_files(state, ["fb"])
    pane = state.panes[0]
    assert pane.input_source == IN
    assert pane.output_sources == (X, Z)
    assert impact.cleared_roles == [(0, "output", "Acc_Y")]


def test_detaching_the_input_file_voids_the_whole_group():
    state = _frf_view([X, Y])
    impact = detach_analysis_files(state, ["fa"])
    pane = state.panes[0]
    assert pane.input_source is None and pane.output_sources == ()
    assert impact.cleared_roles == [
        (0, "input", "Force"), (0, "output", "Acc_X"), (0, "output", "Acc_Y"),
    ]


def test_single_pair_output_loss_still_clears_its_input():
    state = _frf_view([Y])
    detach_analysis_files(state, ["fb"])
    assert state.panes[0].input_source is None
    assert state.panes[0].output_sources == ()


# -- full-range facts --------------------------------------------------------

def test_multi_output_bounds_are_per_pair_not_the_all_pair_intersection():
    import numpy as np

    axis = np.linspace
    bounds = bounds_from_frf_pairs(
        (IN, axis(0.0, 10.0, 101)),
        [(X, axis(0.0, 10.0, 101)), (Y, axis(2.0, 6.0, 41))],
    )
    assert isinstance(bounds.per_source, FrfPairCoverage)
    assert bounds.per_source[X] == (0.0, 10.0)
    assert bounds.per_source[Y] == (2.0, 6.0)
    assert bounds.display_range == (0.0, 10.0)
    # A range only the long pair covers is admitted; the short pair fails
    # on its own later.
    assert validate_requested_span(bounds.per_source, (1.0, 9.0)).ok
    assert covered_range_adjustment(bounds, (-1.0, 9.0)) == (0.0, 9.0)


# -- window adapters ---------------------------------------------------------

H_IN = ("hammer", "Hammer_Force")
H_2F = ("hammer", "resp_2f")
H_HALF = ("hammer", "resp_half")
H_DELAY = ("hammer", "resp_delay")


@pytest.fixture
def frf_win(qtbot):
    from mf4_analyzer.ui.main_window import MainWindow
    from tests._helpers import multichannel_fixtures as fx

    window = MainWindow()
    qtbot.addWidget(window)
    window.files.clear()
    case = fx.frf_broadband_case()
    fx.register_series_file(window, "hammer", [case.input, *case.outputs.values()])
    window.toolbar._set_mode("frf")
    manager = window.analysis_managers["frf"]
    state = manager.get(manager.active)
    state.attached_file_ids = ["hammer"]
    window._refresh_analysis_candidates("frf")
    return window, state


def test_single_select_inspector_capture_never_collapses_a_group(frf_win):
    win, state = frf_win
    pane = state.panes[0]
    pane.input_source = H_IN
    pane.set_output_sources([H_2F, H_HALF])
    ctx = win.inspector.frf_ctx
    win._apply_frf_sources(state, pane_idx=0)
    # The single-select control cannot show a group: it shows no output.
    assert ctx.output_source() is None
    win._capture_frf_sources(state, 0)
    assert pane.output_sources == (H_2F, H_HALF)
    # A member echoed by the control is not an edit either.
    ctx.set_output_source(H_HALF)
    win._capture_frf_sources(state, 0)
    assert pane.output_sources == (H_2F, H_HALF)
    # T7: while 2+ outputs are selected the single combo is hidden and
    # cannot edit the group at all; reducing to one output is an explicit
    # edit through the multi-select (``outputs_changed``).
    ctx.set_output_source(H_DELAY)
    win._capture_frf_sources(state, 0)
    assert pane.output_sources == (H_2F, H_HALF)
    ctx.set_output_sources((H_DELAY,))
    ctx.outputs_changed.emit((H_DELAY,))
    assert pane.output_sources == (H_DELAY,)
    assert ctx.output_source() == H_DELAY


def test_channel_removal_drops_only_the_removed_output(frf_win):
    win, state = frf_win
    pane = state.panes[0]
    pane.input_source = H_IN
    pane.set_output_sources([H_2F, H_HALF, H_DELAY])
    win._remove_channels_from_all_analysis_views("hammer", ["resp_half"])
    assert pane.input_source == H_IN
    assert pane.output_sources == (H_2F, H_DELAY)
    win._remove_channels_from_all_analysis_views("hammer", ["Hammer_Force"])
    assert pane.input_source is None and pane.output_sources == ()


def test_multi_output_pane_signature_and_bounds_come_from_every_output(frf_win):
    win, state = frf_win
    pane = state.panes[0]
    pane.input_source = H_IN
    pane.set_output_sources([H_2F, H_HALF])
    signature = win._analysis_source_signature_for_pane("frf", pane, state)
    pane.set_output_sources([H_HALF, H_2F])
    assert win._analysis_source_signature_for_pane("frf", pane, state) == signature
    pane.set_output_sources([H_2F, H_DELAY])
    assert win._analysis_source_signature_for_pane("frf", pane, state) != signature
    bounds = win._analysis_context._source_bounds_from_files("frf", state.view_id, 0)
    assert isinstance(bounds.per_source, FrfPairCoverage)
    assert set(bounds.per_source) == {H_2F, H_DELAY}
    assert bounds.status == "ok"
