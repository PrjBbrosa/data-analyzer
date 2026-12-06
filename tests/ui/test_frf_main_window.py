from __future__ import annotations
from tests._helpers.import_tasks import wait_for_imports

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from mf4_analyzer.io import FileData
from mf4_analyzer.signal.frf import FrfEffectiveFacts, FrfResult
from mf4_analyzer.ui.main_window import MainWindow
from mf4_analyzer.ui.main_window._frf_mixin import FrfPreflightError
from mf4_analyzer.ui.time_xaxis import CustomXAxisSpec


def _window_with_pair(qtbot, *, n=2000, fs=1000.0):
    win = MainWindow()
    qtbot.addWidget(win)
    time = np.arange(n, dtype=float) / fs
    frame = pd.DataFrame(
        {
            "input": np.sin(2 * np.pi * 20.0 * time),
            "output": 2.0 * np.sin(2 * np.pi * 20.0 * time - 0.2),
        }
    )
    fid = "source-a"
    win.files[fid] = FileData(
        "source-a.csv",
        frame,
        list(frame.columns),
        {"input": "N", "output": "m/s2"},
        fs=fs,
    )
    win.files[fid].time_array = time
    win.view_manager.get(win.view_manager.active).attached_file_ids = [fid]
    state = win.analysis_managers["frf"].get(0)
    # Stage 1: FRF pickers / compute follow the analysis View attachments.
    # Keep the default Time mode here so view-in-time reuse tests are not
    # disturbed by a leave-FRF capture that clears pane.time_range.
    state.attached_file_ids = [fid]
    state.panes[0].input_source = (fid, "input")
    state.panes[0].output_source = (fid, "output")
    win._refresh_analysis_candidates("frf")
    win._update_combos()
    win.inspector.frf_ctx.set_input_source((fid, "input"))
    win.inspector.frf_ctx.set_output_source((fid, "output"))
    return win, fid, state, time


def _result(time, fs, *, segments=6, warnings=()):
    frequency = np.array([0.0, 10.0, 20.0])
    facts = FrfEffectiveFacts(
        requested_t_win_s=0.5,
        requested_nperseg=500,
        nperseg=500,
        nfft=500,
        noverlap=250,
        hop=250,
        segments=segments,
        fs=fs,
        df=2.0,
        n_samples=len(time),
        time_start=float(time[0]),
        time_end=float(time[-1]),
        window="hanning",
        periodic_window=True,
        detrend="constant",
        max_time_jitter=0.0,
        max_time_difference=0.0,
        invalid_bins=0,
    )
    return FrfResult(
        frequencies=frequency,
        transfer=np.array([1.0, 2.0, 2.0], dtype=complex),
        pxx=np.ones(3),
        pyy=np.ones(3),
        pxy=np.ones(3, dtype=complex),
        coherence=np.ones(3),
        effective=facts,
        warnings=tuple(warnings),
    )


def _seed_frf_cache(win, state, pane_idx, result):
    """Put ``result`` where a completed run for this pane would have left it."""
    pane = state.panes[pane_idx]
    pane.effective_time_range = (
        float(result.effective.time_start),
        float(result.effective.time_end),
    )
    key = win._frf_cache_key_for_pane(state, pane)
    assert key is not None
    win.analysis_caches["frf"].put(key, result)
    # This helper represents a completed explicit run, not merely shared cache.
    from mf4_analyzer.ui.analysis_result_state import bind_result, snapshot_request
    assert bind_result(pane, snapshot_request(state, pane), (key,))
    return key


def _publish_frf_test_result(win, state, result, cache_hit=False):
    from mf4_analyzer.ui.analysis_result_state import snapshot_request
    pane = state.panes[0]
    key = _seed_frf_cache(win, state, 0, result)
    context = {
        "view_id": state.view_id, "pane_idx": 0, "analysis_key": key,
        "request_snapshot": snapshot_request(state, pane), "request_pane": pane,
    }
    win._on_frf_render_requested(context, result, cache_hit)
    return context


def _ensure_frf_charts(win):
    """Materialize deferred FRF cards before a test reads a canvas or facts."""
    win.chart_stack.page_frf.ensure_ready()


def _complete_real_frf_job(win, state, pane_idx=0):
    """Run one production candidate and cache it under the coordinator key.

    The key is the job context, not ``_frf_cache_key_for_pane``. Seeding the
    restore key cannot prove that lookup and dispatch name the same result.
    """
    candidate = win._build_frf_candidate(state, pane_idx)
    context = win._frf_coordinator._build_context(candidate)
    result = candidate["job"](SimpleNamespace(
        cancelled=lambda: False,
        progress=SimpleNamespace(emit=lambda *_args: None),
    ))
    win._store_analysis_result(
        "frf", state.view_id, pane_idx, context["analysis_key"], result,
    )
    win._on_frf_render_requested(context, result, False)
    return candidate, context, result


def _set_nonuniform_time(win, fid):
    """Same bent axis the restore cases use. Does not change FileData.fs."""
    time = np.asarray(win.files[fid].time_array, dtype=float)
    axis = np.arange(len(time), dtype=float) / 1000.03
    axis[1700:] += 0.01
    win.files[fid].time_array = axis
    win.files[fid]._time_source = "column"
    return axis


def _watch_frf_dispatch(monkeypatch, win):
    """Record coordinator requests and job-service submits. No product counter."""
    submitted = []
    requested = []
    real_submit = win._analysis_jobs.submit
    real_request = win._frf_coordinator.request

    def submit(section, job, ctx=None, *, replace=False):
        submitted.append(section)
        return real_submit(section, job, ctx, replace=replace)

    def request(candidate):
        requested.append(candidate)
        return real_request(candidate)

    monkeypatch.setattr(win._analysis_jobs, "submit", submit)
    monkeypatch.setattr(win._frf_coordinator, "request", request)
    return submitted, requested


def test_main_window_builds_directional_frf_cache_and_coordinator(qtbot):
    win = MainWindow()
    qtbot.addWidget(win)

    assert "frf" in win.analysis_caches
    assert win._frf_coordinator._cache is win.analysis_caches["frf"]
    assert win.canvas_frf is win.chart_stack.canvas_frf


def test_global_tick_density_updates_all_frf_panes(qtbot, monkeypatch):
    win = MainWindow()
    qtbot.addWidget(win)
    page = win.chart_stack.page_frf
    _ensure_frf_charts(win)
    calls = []
    monkeypatch.setattr(
        page.pane_canvas(0), "set_tick_density",
        lambda x, y: calls.append((x, y)),
    )

    win._update_all_tick_density_pair(14, 9)

    assert calls == [(14, 9)]


def test_frf_scope_refresh_keeps_out_of_scope_pair_visible_and_pane_synced(qtbot):
    """Clearing the FRF analysis View attachments must not drop the pane pair."""
    win, _fid, state, _time = _window_with_pair(qtbot)
    ctx = win.inspector.frf_ctx

    state.attached_file_ids = []
    win._project_analysis_attachments("frf", state)
    win._update_combos()

    assert ctx.pair() == (("source-a", "input"), ("source-a", "output"))
    assert state.panes[0].input_source == ("source-a", "input")
    assert state.panes[0].output_source == ("source-a", "output")
    assert "来源不可用" in ctx.combo_input.currentText()
    assert not ctx.btn_compute.isEnabled()
    assert "当前分析 View" in ctx.validation_message()


def test_frf_candidate_forwards_both_real_times_and_one_physical_mask(
    qtbot, monkeypatch
):
    win, fid, state, time = _window_with_pair(qtbot)
    win.inspector.frf_ctx.spin_t_win.setValue(0.5)
    state.params["range_mode"] = "manual"
    state.panes[0].time_range = (0.25, 1.25)
    captured = {}

    def fake_compute(input_values, output_values, **kwargs):
        captured.update(
            input_values=np.asarray(input_values),
            output_values=np.asarray(output_values),
            input_time=np.asarray(kwargs["input_time"]),
            output_time=np.asarray(kwargs["output_time"]),
            fs=kwargs["fs"],
        )
        return _result(kwargs["input_time"], kwargs["fs"])

    monkeypatch.setattr(
        "mf4_analyzer.ui.main_window._frf_mixin.compute_frf", fake_compute
    )
    candidate = win._build_frf_candidate(state, 0)
    candidate["job"](SimpleNamespace(
        cancelled=lambda: False,
        progress=SimpleNamespace(emit=lambda *_args: None),
    ))

    expected = (time >= 0.25) & (time <= 1.25)
    assert np.array_equal(captured["input_time"], time[expected])
    assert np.array_equal(captured["output_time"], time[expected])
    assert captured["input_values"].shape == captured["output_values"].shape
    assert candidate["time_range"] == (
        float(time[expected][0]),
        float(time[expected][-1]),
    )
    assert candidate["view_id"] == state.view_id
    assert candidate["pane_idx"] == 0
    assert candidate["input_unit"] == "N"
    assert candidate["output_unit"] == "m/s2"


def test_frf_manual_range_ignores_time_jitter_outside_selected_samples(qtbot):
    win, fid, state, time = _window_with_pair(qtbot)
    jittered = time.copy()
    jittered[1500:] += 0.1
    win.files[fid].time_array = jittered
    win.inspector.frf_ctx.spin_t_win.setValue(0.5)
    state.params["range_mode"] = "manual"
    state.panes[0].time_range = (0.1, 0.9)

    candidate = win._build_frf_candidate(state, 0)

    assert candidate["time_range"] == (0.1, 0.9)


def test_frf_manual_range_auto_rebuilds_time_jitter_inside_selected_samples(qtbot):
    win, fid, state, time = _window_with_pair(qtbot)
    jittered = time.copy()
    jittered[500:] += 0.1
    win.files[fid].time_array = jittered
    win.files[fid]._time_source = "column"
    win.inspector.frf_ctx.spin_t_win.setValue(0.3)
    state.params["range_mode"] = "manual"
    state.panes[0].time_range = (0.1, 0.9)

    candidate = win._build_frf_candidate(state, 0)

    lo, hi = candidate["time_range"]
    assert 0.1 <= lo <= hi <= 0.9
    assert win.files[fid]._time_source == "column"
    np.testing.assert_array_equal(win.files[fid].time_array, jittered)
    assert not win.files[fid].is_time_axis_uniform()

def test_frf_auto_rebuild_dispatches_on_code_not_chinese_substring(qtbot, monkeypatch):
    """D11: nonuniform recovery keys off FrfPreflightError.code, not message text."""
    win, fid, state, time = _window_with_pair(qtbot)
    win.files[fid]._time_source = "column"
    win.inspector.frf_ctx.spin_t_win.setValue(0.5)
    state.params["range_mode"] = "manual"
    state.panes[0].time_range = (0.1, 0.9)

    rebuilt = {"n": 0}
    real_validate = win._frf_validate_time_axis

    def validate_once(*args, **kwargs):
        # First pass: raise with the recovery code but a message that does
        # NOT contain the old Chinese substring the dispatcher used to sniff.
        if rebuilt["n"] == 0:
            rebuilt["n"] = 1
            raise FrfPreflightError(
                "time axis jitter exceeded tolerance",
                code=FrfPreflightError.CODE_NONUNIFORM_TIME_AXIS,
            )
        return real_validate(*args, **kwargs)

    monkeypatch.setattr(win, "_frf_validate_time_axis", validate_once)

    # Must recover (rebuild path) rather than propagate the English message.
    candidate = win._frf_prepare_pair_samples(state, state.panes[0])
    assert candidate is not None
    assert rebuilt["n"] == 1


def test_register_file_data_uses_signature_not_typeerror_text():
    """D11: fs kwarg admission is inspect.signature, not TypeError sniffing."""
    import inspect
    from mf4_analyzer.ui.main_window import _project_io_mixin as mod

    prepare_src = inspect.getsource(mod.ProjectIOMixin._prepare_file_data)
    register_src = inspect.getsource(mod.ProjectIOMixin._register_file_data)
    assert "inspect.signature" in prepare_src
    assert "self._prepare_file_data(" in register_src
    src = prepare_src + register_src
    assert '"fs" not in str' not in src
    assert "'fs' not in str" not in src
    assert "fs" in inspect.signature(mod.FileData).parameters


def test_frf_preflight_rejects_uniform_but_generated_timebase(qtbot):
    win, _fid, state, _time = _window_with_pair(qtbot)
    win.files[state.panes[0].input_source[0]]._time_source = "generated"

    with pytest.raises(FrfPreflightError, match="真实时间轴"):
        win._build_frf_candidate(state, 0)


def test_frf_preflight_accepts_auto_rebuilt_timebase(qtbot):
    win, fid, state, _time = _window_with_pair(qtbot)
    win.files[fid]._time_source = "auto_rebuilt"
    win.inspector.frf_ctx.spin_t_win.setValue(0.5)

    arrays = win._frf_source_arrays(state.panes[0].input_source, "输入")
    candidate = win._build_frf_candidate(state, 0)

    assert arrays[0][0] == fid
    assert candidate is not None
    assert candidate["input_source"][0] == fid


@pytest.mark.parametrize(
    "time_values, message",
    [
        (None, "真实时间轴"),
        (np.zeros((2, 2)), "一维"),
    ],
)
def test_frf_preflight_reports_missing_or_non_vector_timebase(
    qtbot, time_values, message
):
    win, _fid, state, _time = _window_with_pair(qtbot)
    fd = win.files[state.panes[0].input_source[0]]
    fd.time_array = time_values

    with pytest.raises(FrfPreflightError, match=message):
        win._build_frf_candidate(state, 0)


def test_main_window_loaded_source_ids_are_canonical_strings(qtbot, tmp_path):
    path = tmp_path / "source.csv"
    pd.DataFrame({"time": [0.0, 0.1], "signal": [1.0, 2.0]}).to_csv(
        path, index=False
    )
    win = MainWindow()
    qtbot.addWidget(win)
    win._load_one(str(path))
    wait_for_imports(win)

    assert win.files
    assert all(isinstance(fid, str) for fid in win.files)


def test_frf_capture_keeps_directional_roles_and_three_y_ranges(qtbot):
    win, fid, state, _time = _window_with_pair(qtbot)
    _ensure_frf_charts(win)
    canvas = win.chart_stack.page_frf.pane_canvas(0)
    result = _result(np.arange(2000) / 1000.0, 1000.0)
    canvas.set_result(result)
    canvas.set_xlim(5.0, 20.0)
    canvas.set_ylim("magnitude", -30.0, 10.0)
    canvas.set_ylim("phase", -180.0, 180.0)
    canvas.set_ylim("coherence", 0.0, 1.0)

    win._capture_active_analysis_view("frf")

    pane = state.panes[0]
    assert pane.sources == []
    assert pane.input_source == (fid, "input")
    assert pane.output_source == (fid, "output")
    assert set(pane.ylims) == {"magnitude", "phase", "coherence"}
    assert pane.xlim is not None


def test_frf_cursor_mode_is_pane_local_and_restores_across_view_switches(qtbot):
    """The shared frequency toolbar must not leak A/B mode by focus or View."""
    win, _fid, state, _time = _window_with_pair(qtbot)
    # Card cursor signals bind only when the stack prepares the page.
    # page.ensure_ready() / enter_split() build the widgets without that bind.
    win.chart_stack.ensure_analysis_page_ready("frf")
    page = win.chart_stack.page_frf
    assert state.add_pane() is True
    page.enter_split()

    first_card = page._cards[0]
    first_card.set_cursor_mode("dual")
    assert state.panes[0].cursor_mode == "dual"
    assert state.panes[1].cursor_mode == "off"

    page.set_focused_index(1)
    assert first_card._cursor_buttons["off"].isChecked()
    assert page._cards[0].cursor_mode() == "dual"
    assert page._cards[1].cursor_mode() == "off"

    manager = win.analysis_managers["frf"]
    other_idx = manager.new_view()
    manager.set_active(other_idx)
    assert page.pane_count() == 1
    assert page._cards[0].cursor_mode() == "off"

    manager.set_active(0)
    assert page.pane_count() == 2
    assert page._cards[0].cursor_mode() == "dual"
    assert page._cards[1].cursor_mode() == "off"


def test_frf_main_window_runs_shared_worker_and_renders_result(qtbot):
    win, _fid, _state, _time = _window_with_pair(qtbot, n=4000)
    win.toolbar._set_mode("frf")
    win.inspector.frf_ctx.spin_t_win.setValue(0.5)

    assert win.do_frf() is True
    canvas = win.chart_stack.page_frf.pane_canvas(0)
    qtbot.waitUntil(canvas.has_result, timeout=3000)
    qtbot.waitUntil(
        lambda: not win._analysis_jobs.is_running("frf"), timeout=3000
    )

    assert canvas._result.effective.segments >= 2
    assert win._analysis_jobs.progress_token("frf") is None


def test_candidate_keeps_requested_snapshot_separate_from_effective_samples(qtbot):
    win, _fid, state, _time = _window_with_pair(qtbot)
    win.inspector.frf_ctx.spin_t_win.setValue(0.5)
    state.params["range_mode"] = "manual"
    pane = state.panes[0]
    pane.time_range = (0.2504, 1.2496)

    candidate = win._build_frf_candidate(state, 0)

    assert pane.time_range == (0.2504, 1.2496)
    assert candidate["time_range"] == (0.251, 1.249)


def test_view_wide_compute_change_invalidates_every_pane(qtbot, monkeypatch):
    win, _fid, state, _time = _window_with_pair(qtbot)
    win._on_analysis_split("frf", True)
    invalidated = []
    monkeypatch.setattr(
        win._frf_coordinator,
        "invalidate_pane",
        lambda view_id, pane_idx: invalidated.append((view_id, pane_idx)),
    )

    win._on_frf_compute_params_changed({"t_win_s": 0.25})

    assert invalidated == [(state.view_id, 0), (state.view_id, 1)]
    page = win.chart_stack.page_frf
    assert page.pane_canvas(0).state() == "stale"
    assert page.pane_canvas(1).state() == "stale"


def test_delete_frf_analysis_view_invalidates_its_pending_panes(qtbot, monkeypatch):
    win, _fid, state, _time = _window_with_pair(qtbot)
    state.add_pane()
    win.analysis_managers["frf"].new_view()
    win.analysis_managers["frf"].set_active(0)
    invalidated = []
    monkeypatch.setattr(
        win._frf_coordinator,
        "invalidate_pane",
        lambda view_id, pane_idx: invalidated.append((view_id, pane_idx)),
    )

    win._on_analysis_delete("frf", 0)

    assert invalidated == [(state.view_id, 0), (state.view_id, 1)]


def test_display_change_does_not_invalidate_and_completion_uses_latest_params(
    qtbot, monkeypatch
):
    win, _fid, state, time = _window_with_pair(qtbot)
    _ensure_frf_charts(win)
    canvas = win.chart_stack.page_frf.pane_canvas(0)
    invalidated = []
    rendered = []
    monkeypatch.setattr(
        win._frf_coordinator,
        "invalidate_pane",
        lambda view_id, pane_idx: invalidated.append((view_id, pane_idx)),
    )
    monkeypatch.setattr(
        canvas,
        "set_result",
        lambda result, *, display_params=None, context=None: rendered.append(
            dict(display_params or {})
        ),
    )

    win._on_frf_display_params_changed({"magnitude_scale": "linear"})
    _publish_frf_test_result(win, state, _result(time, 1000.0))

    assert invalidated == []
    assert rendered[-1]["magnitude_scale"] == "linear"


def test_view_in_time_reuses_exact_directional_pair_and_range(qtbot):
    win, fid, state, _time = _window_with_pair(qtbot)
    pane = state.panes[0]
    pane.time_range = (0.25, 1.25)
    state.params["range_mode"] = "manual"

    first = win._view_frf_pair_in_time_domain()
    win.view_manager.rename(first, "用户自定义名字")
    second = win._view_frf_pair_in_time_domain()
    assert first == second
    assert len(win.view_manager.views) == 2
    dedicated = win.view_manager.get(first)
    assert dedicated.name == "用户自定义名字"
    assert dedicated.checked == [(fid, "input"), (fid, "output")]
    assert dedicated.xlim == (0.25, 1.25)
    assert CustomXAxisSpec.from_axis_opts(
        dedicated.axis_opts.get("x_axis")
    ).mode == "time"

    state.panes[0].input_source = (fid, "output")
    state.panes[0].output_source = (fid, "input")
    third = win._view_frf_pair_in_time_domain()
    assert third != first
    assert win.view_manager.get(third).checked == [
        (fid, "output"),
        (fid, "input"),
    ]

    state.panes[0].input_source = (fid, "input")
    state.panes[0].output_source = (fid, "output")
    state.panes[0].time_range = (0.3, 1.25)
    fourth = win._view_frf_pair_in_time_domain()
    assert fourth not in {first, third}


def test_view_in_time_uses_common_effective_sample_crop_before_compute(qtbot):
    win, _fid, state, _time = _window_with_pair(qtbot)
    state.params["range_mode"] = "manual"
    state.panes[0].time_range = (0.2504, 1.2496)

    target = win._view_frf_pair_in_time_domain()

    assert target >= 0
    assert win.view_manager.get(target).xlim == (0.251, 1.249)


def test_view_in_time_rejects_cross_source_pair_without_creating_view(
    qtbot, monkeypatch
):
    win, _fid, state, time = _window_with_pair(qtbot)
    frame = pd.DataFrame({"output": np.cos(2 * np.pi * 20.0 * time)})
    win.files["source-b"] = FileData(
        "source-b.csv", frame, ["output"], {"output": "m/s2"}, fs=1000.0
    )
    win.files["source-b"].time_array = time
    state.panes[0].output_source = ("source-b", "output")
    messages = []
    monkeypatch.setattr(
        win, "toast", lambda message, level="info": messages.append((message, level))
    )
    before = len(win.view_manager.views)

    assert win._view_frf_pair_in_time_domain() == -1

    assert len(win.view_manager.views) == before
    assert any("同一个逻辑来源" in message for message, _level in messages)


def test_view_in_time_rejects_range_without_common_samples(qtbot, monkeypatch):
    win, _fid, state, _time = _window_with_pair(qtbot)
    state.params["range_mode"] = "manual"
    state.panes[0].time_range = (5.0, 6.0)
    messages = []
    monkeypatch.setattr(
        win, "toast", lambda message, level="info": messages.append((message, level))
    )

    assert win._view_frf_pair_in_time_domain() == -1

    assert any("共同" in message for message, _level in messages)


def test_restored_frf_view_dispatches_every_complete_pane_without_live_capture(
    qtbot, monkeypatch
):
    win, fid, state, _time = _window_with_pair(qtbot)
    state.add_pane()
    state.panes[1].input_source = (fid, "input")
    state.panes[1].output_source = (fid, "output")
    built = []
    requested = []
    monkeypatch.setattr(
        win,
        "_capture_active_analysis_view",
        lambda *_args, **_kwargs: pytest.fail("restore must not capture live combos"),
    )

    def fake_build(candidate_state, pane_idx, *, force=False):
        built.append((candidate_state.view_id, pane_idx, force))
        return {"view_id": candidate_state.view_id, "pane_idx": pane_idx}

    monkeypatch.setattr(win, "_build_frf_candidate", fake_build)
    monkeypatch.setattr(
        win._frf_coordinator,
        "request",
        lambda candidate: requested.append(candidate) or True,
    )

    win._recompute_restored_frf_view(state.view_id)

    assert built == [(state.view_id, 0, False), (state.view_id, 1, False)]
    assert [candidate["pane_idx"] for candidate in requested] == [0, 1]


def test_cache_restore_never_dispatches_legacy_pending_after_reorder(qapp, qtbot, monkeypatch):
    win, _fid, _state, _time = _window_with_pair(qtbot)
    manager = win.analysis_managers["frf"]
    target_idx = manager.new_view()
    target = manager.get(target_idx)
    target.panes[0].input_source = ("source-a", "input")
    target.panes[0].output_source = ("source-a", "output")
    win._analysis_restore_pending = {("frf", target.view_id)}
    dispatched = []
    monkeypatch.setattr(
        win,
        "_recompute_restored_frf_view",
        lambda view_id: dispatched.append(view_id),
    )

    win._render_analysis_view_from_cache("frf", target)
    manager.reorder(target_idx, 0)
    qapp.processEvents()

    assert dispatched == []
    assert not win.canvas_frf.has_result()


def test_frf_mode_does_not_enter_heatmap_levels_or_db_reference(qtbot, monkeypatch):
    win = MainWindow()
    qtbot.addWidget(win)
    touched = []
    monkeypatch.setattr(
        win, "_stamp_db_reference_nudge_facts", lambda section: touched.append(section)
    )

    win._on_mode_changed("frf")

    assert touched == []


def test_frf_file_invalidation_clears_pair_and_coordinator(qtbot, monkeypatch):
    win, fid, state, _time = _window_with_pair(qtbot)
    invalidated = []
    monkeypatch.setattr(
        win._frf_coordinator, "invalidate_fid", lambda value: invalidated.append(value)
    )

    win._remove_file_from_all_analysis_views(fid)
    win._invalidate_all_analysis_caches_for_fid(fid)

    pane = state.panes[0]
    assert pane.input_source is None and pane.output_source is None
    assert invalidated == [fid]


def test_project_restore_preserves_directional_frf_pair_without_compute(
    qapp, qtbot, tmp_path, monkeypatch
):
    time = np.arange(2000, dtype=float) / 1000.0
    csv_path = tmp_path / "pair.csv"
    pd.DataFrame({
        "time": time,
        "input": np.sin(2 * np.pi * 10 * time),
        "output": np.sin(2 * np.pi * 10 * time - 0.1),
    }).to_csv(csv_path, index=False)
    project = tmp_path / "pair.tlproj"

    source = MainWindow()
    qtbot.addWidget(source)
    source._load_one(str(csv_path))
    wait_for_imports(source)
    old_fid = next(iter(source.files))
    frf_state = source.analysis_managers["frf"].get(0)
    frf_state.attached_file_ids = [old_fid]
    pane = frf_state.panes[0]
    pane.input_source = (old_fid, "input")
    pane.output_source = (old_fid, "output")
    # Use the real toolbar/card path: saving captures live controls back to
    # state, so a bare field assignment would intentionally be overwritten.
    # Stay off the FRF mode so capture_sources does not replace the pair.
    source.chart_stack.page_frf.ensure_ready()
    source.chart_stack.page_frf._cards[0].set_cursor_mode("single")
    source.save_project(project)

    restored = MainWindow()
    qtbot.addWidget(restored)
    recomputed = []
    monkeypatch.setattr(
        restored,
        "_recompute_restored_frf_view",
        lambda view_id: recomputed.append(view_id),
    )
    restored.open_project(project)
    wait_for_imports(restored)
    qapp.processEvents()

    new_fid = next(iter(restored.files))
    restored_pane = restored.analysis_managers["frf"].get(0).panes[0]
    assert restored_pane.input_source == (new_fid, "input")
    assert restored_pane.output_source == (new_fid, "output")
    assert restored_pane.cursor_mode == "single"
    restored.toolbar._set_mode("frf")
    assert restored.chart_stack.page_frf._cards[0].cursor_mode() == "single"
    assert recomputed == []


def test_project_restore_preserves_complete_frf_panes_until_compute(
    qapp, qtbot, tmp_path, monkeypatch
):
    time = np.arange(4000, dtype=float) / 1000.0
    csv_path = tmp_path / "split-pair.csv"
    pd.DataFrame({
        "time": time,
        "input": np.sin(2 * np.pi * 10 * time),
        "output": np.sin(2 * np.pi * 10 * time - 0.1),
    }).to_csv(csv_path, index=False)
    project = tmp_path / "split-pair.tlproj"

    source = MainWindow()
    qtbot.addWidget(source)
    source._load_one(str(csv_path))
    wait_for_imports(source)
    old_fid = next(iter(source.files))
    state = source.analysis_managers["frf"].get(0)
    state.attached_file_ids = [old_fid]
    state.panes[0].input_source = (old_fid, "input")
    state.panes[0].output_source = (old_fid, "output")
    assert state.add_pane() is True
    state.panes[1].input_source = (old_fid, "input")
    state.panes[1].output_source = (old_fid, "output")
    source.save_project(project)

    restored = MainWindow()
    qtbot.addWidget(restored)
    requested = []
    monkeypatch.setattr(
        restored._frf_coordinator,
        "request",
        lambda candidate: requested.append(candidate) or True,
    )
    restored.open_project(project)
    wait_for_imports(restored)
    qapp.processEvents()

    restored_state = restored.analysis_managers["frf"].get(0)
    assert requested == []
    assert len(restored_state.panes) == 2
    for pane in restored_state.panes:
        assert pane.input_source[1] == "input"
        assert pane.output_source[1] == "output"
    restored.toolbar._set_mode("frf")
    restored.inspector.frf_ctx.btn_compute.click()
    assert [candidate["pane_idx"] for candidate in requested] == [0]
    restored.chart_stack.page_frf.set_focused_index(1)
    restored.inspector.frf_ctx.btn_compute.click()
    assert [candidate["pane_idx"] for candidate in requested] == [0, 1]
    assert {candidate["view_id"] for candidate in requested} == {
        restored_state.view_id
    }


def test_project_restore_does_not_relabel_generated_axis_as_real(
    qapp, qtbot, tmp_path, monkeypatch
):
    from mf4_analyzer.ui.main_window import _project_io_mixin

    csv_path = tmp_path / "generated.csv"
    frame = pd.DataFrame({
        "input": np.arange(4000, dtype=float),
        "output": np.arange(4000, dtype=float) * 2.0,
    })
    frame.to_csv(csv_path, index=False)
    project = tmp_path / "generated.tlproj"

    source = MainWindow()
    qtbot.addWidget(source)
    # Recreate an old project whose importer silently generated a 1 kHz axis.
    # The current CSV importer must not be used to manufacture that history.
    fd = source._register_file_data(
        str(csv_path), frame, list(frame.columns), {},
    )
    old_fid = next(iter(source.files))
    assert fd._time_source == "generated"
    frf_state = source.analysis_managers["frf"].get(0)
    frf_state.attached_file_ids = [old_fid]
    pane = frf_state.panes[0]
    pane.input_source = (old_fid, "input")
    pane.output_source = (old_fid, "output")

    good_path = tmp_path / "verified.csv"
    good_time = np.arange(40, dtype=float) / 200.0
    pd.DataFrame({"Time": good_time, "signal": np.arange(40.)}).to_csv(
        good_path, index=False,
    )
    source._load_one(str(good_path))
    wait_for_imports(source)
    assert source.save_project(project)

    restored = MainWindow()
    qtbot.addWidget(restored)
    diagnostics = []
    monkeypatch.setattr(
        _project_io_mixin.QMessageBox, "critical",
        lambda _parent, title, message: diagnostics.append((title, message)),
    )
    monkeypatch.setattr(
        _project_io_mixin.QMessageBox, "warning",
        lambda _parent, title, message: diagnostics.append((title, message)),
    )
    monkeypatch.setattr(
        restored, "_recompute_restored_analysis_view",
        lambda _section, _view_id: None,
    )
    restored.open_project(project)
    wait_for_imports(restored)
    qapp.processEvents()

    assert any("无法确定时间轴" in message for _title, message in diagnostics)
    assert old_fid in restored._project_restore_health.missing_old_fids
    assert len(restored.files) == 1
    retained = next(iter(restored.files.values()))
    assert retained.filepath == good_path
    np.testing.assert_allclose(retained.time_array, good_time)
    assert retained._time_source not in {"generated", "manual"}
    restored_pane = restored.analysis_managers["frf"].get(0).panes[0]
    assert restored_pane.input_source is None
    assert restored_pane.output_source is None


def test_project_restore_preserves_explicit_manual_time_axis(
    qapp, qtbot, tmp_path, monkeypatch
):
    csv_path = tmp_path / "manual.csv"
    frame = pd.DataFrame({
        "input": np.arange(4000, dtype=float),
        "output": np.arange(4000, dtype=float) * 2.0,
    })
    frame.to_csv(csv_path, index=False)
    project = tmp_path / "manual.tlproj"

    source = MainWindow()
    qtbot.addWidget(source)
    # Preserve explicit calibration in a legacy project without asking the
    # current importer to invent an axis before the calibration is applied.
    fd = source._register_file_data(
        str(csv_path), frame, list(frame.columns), {},
    )
    fd.rebuild_time_axis(2000.0)
    assert fd._time_source == "manual"
    assert source.save_project(project)

    restored = MainWindow()
    qtbot.addWidget(restored)
    monkeypatch.setattr(
        restored, "_recompute_restored_analysis_view",
        lambda _section, _view_id: None,
    )
    restored.open_project(project)
    wait_for_imports(restored)
    qapp.processEvents()

    new_fid = next(iter(restored.files))
    assert restored.files[new_fid]._time_source == "manual"
    assert restored.files[new_fid].fs == pytest.approx(2000.0)
    np.testing.assert_allclose(
        restored.files[new_fid].time_array, np.arange(4000) / 2000.0,
    )


def test_frf_completion_publishes_resident_effective_facts_and_warnings(qtbot):
    """spec §5.3/§13: a real low-segment run must leave a resident warning."""
    from mf4_analyzer.signal.frf import compute_frf

    win, fid, state, time = _window_with_pair(qtbot)
    win.toolbar._set_mode("frf")
    ctx = win.inspector.frf_ctx
    # 2000 samples @ 1 kHz with 1 s segments and no overlap = exactly 2 segments.
    ctx.apply_params({"t_win_s": 1.0, "overlap": 0.0}, emit_changes=True)
    frame = win.files[fid].data
    result = compute_frf(
        frame["input"].to_numpy(),
        frame["output"].to_numpy(),
        fs=1000.0,
        # Product path: the prepare-layer field (align_then_compute) is
        # split off before FrfParams, exactly as the compute job does.
        params=win._frf_canonical_params(state, 1000.0)[0],
        input_time=time,
        output_time=time,
    )
    assert result.effective.segments == 2
    assert any("2 complete segments" in warning for warning in result.warnings)
    _seed_frf_cache(win, state, 0, result)

    assert win.do_frf() is False  # served synchronously from the cache

    facts = ctx.effective_facts_text()
    assert "实际 Fs" in facts and "1000 Hz" in facts
    assert "完整段数" in facts
    assert "有效时间范围" in facts
    assert "最大时间抖动" in facts
    assert "无效频点" in facts
    assert "only 2 complete segments" in ctx.effective_warnings_text()
    assert not ctx.effective_facts_is_stale()


def test_frf_fresh_and_cached_renders_both_fill_the_inspector_facts(qtbot):
    win, _fid, state, time = _window_with_pair(qtbot)
    _ensure_frf_charts(win)
    ctx = win.inspector.frf_ctx

    for cache_hit in (False, True):
        ctx.clear_effective_facts()
        _publish_frf_test_result(
            win, state, _result(
                time,
                1000.0,
                segments=2,
                warnings=(
                    "statistical stability is low: only 2 complete segments",
                ),
            ),
            cache_hit,
        )

        assert "完整段数" in ctx.effective_facts_text()
        assert "only 2 complete segments" in ctx.effective_warnings_text()


def test_frf_view_switch_syncs_effective_facts_once_after_cache_restore(
    qtbot, monkeypatch,
):
    """FRF's renderer already owns the final facts sync for a View switch."""
    win, _fid, state, time = _window_with_pair(qtbot)
    _seed_frf_cache(win, state, 0, _result(time, 1000.0))

    calls = []
    real_sync = win._sync_frf_effective_facts

    def spy_sync(target=None):
        calls.append(target.view_id if target is not None else None)
        return real_sync(target)

    monkeypatch.setattr(win, "_sync_frf_effective_facts", spy_sync)
    win._on_analysis_view_switched("frf", 0)

    assert calls == [state.view_id]


def test_frf_display_only_change_leaves_the_effective_facts_untouched(qtbot):
    win, _fid, state, time = _window_with_pair(qtbot)
    _ensure_frf_charts(win)
    ctx = win.inspector.frf_ctx
    _publish_frf_test_result(win, state, _result(time, 1000.0))
    before = ctx.effective_facts_text()
    assert before

    win._on_frf_display_params_changed({"magnitude_scale": "linear"})

    assert ctx.effective_facts_text() == before
    assert not ctx.effective_facts_is_stale()


def test_frf_compute_param_change_marks_the_effective_facts_stale(qtbot):
    win, _fid, state, time = _window_with_pair(qtbot)
    _ensure_frf_charts(win)
    ctx = win.inspector.frf_ctx
    _publish_frf_test_result(win, state, _result(time, 1000.0))

    win._on_frf_compute_params_changed({"t_win_s": 1.0})

    facts = ctx.effective_facts_text()
    assert ctx.effective_facts_is_stale()
    assert "（已过期）" in facts
    assert "完整段数" in facts  # the previous numbers stay readable


def test_frf_focus_switch_follows_each_panes_effective_facts(qtbot):
    win, fid, state, time = _window_with_pair(qtbot)
    ctx = win.inspector.frf_ctx
    page = win.chart_stack.page_frf
    state.add_pane()
    page.enter_split()
    state.panes[1].input_source = (fid, "input")
    state.panes[1].output_source = (fid, "output")
    _seed_frf_cache(win, state, 0, _result(time, 1000.0))
    _publish_frf_test_result(win, state, _result(time, 1000.0), True)
    assert "完整段数" in ctx.effective_facts_text()

    page.set_focused_index(1)
    assert ctx.effective_facts_text() == ""  # pane 1 never computed

    page.set_focused_index(0)
    assert "完整段数" in ctx.effective_facts_text()


def test_switching_to_a_frf_view_without_results_clears_the_facts_card(qtbot):
    win, _fid, state, time = _window_with_pair(qtbot)
    _ensure_frf_charts(win)
    ctx = win.inspector.frf_ctx
    _publish_frf_test_result(win, state, _result(time, 1000.0))
    assert ctx.effective_facts_text()

    manager = win.analysis_managers["frf"]
    manager.set_active(manager.new_view())

    assert ctx.effective_facts_text() == ""


def test_frf_restore_blocks_invalid_enabled_without_draft_dialog(
    qtbot, monkeypatch
):
    win, fid, state, _time = _window_with_pair(qtbot)
    state.add_pane()
    state.panes[1].input_source = (fid, "input")
    state.panes[1].output_source = (fid, "output")
    state.panes[0].time_range = (0.0, 0.0)
    asked = []
    monkeypatch.setattr(
        win,
        "_ask_use_local_time_range",
        lambda *a, **k: asked.append(True) or "full",
    )
    built = []
    requested = []
    monkeypatch.setattr(
        win,
        "_build_frf_candidate",
        lambda candidate_state, pane_idx, **k: built.append(pane_idx) or {
            "view_id": candidate_state.view_id,
            "pane_idx": pane_idx,
        },
    )
    monkeypatch.setattr(
        win._frf_coordinator,
        "request",
        lambda candidate: requested.append(candidate) or True,
    )

    win._recompute_restored_frf_view(state.view_id)

    assert asked == []
    assert built == [1]
    assert requested[0]["preflight_error"].message.startswith("已启用时间范围无效")
    assert [item.get("pane_idx") for item in requested] == [0, 1]
    assert state.panes[0].time_range == (0.0, 0.0)


def test_frf_full_choice_still_runs_pair_preflight(qtbot, monkeypatch):
    win, _fid, state, _time = _window_with_pair(qtbot)
    win.chart_stack.set_mode("frf")
    win.inspector.set_mode("frf")
    win.inspector.top.chk_range.setChecked(False)
    win.inspector.top.spin_start.setValue(0.2)
    win.inspector.top.spin_end.setValue(0.8)
    win.inspector.top.flush_pending_range_edit(emit=True)
    monkeypatch.setattr(win, "_ask_use_local_time_range", lambda *a, **k: "full")

    def boom(*_a, **_k):
        raise FrfPreflightError("输入和输出采样率不一致")

    monkeypatch.setattr(win, "_frf_prepare_pair_samples", boom)
    routed = []
    monkeypatch.setattr(
        win._frf_coordinator,
        "request",
        lambda candidate: routed.append(candidate) or True,
    )
    assert win.do_frf() is False
    assert state.panes[0].time_range is None
    assert routed and isinstance(
        routed[0].get("preflight_error"), FrfPreflightError
    )
    assert "采样率" in str(routed[0]["preflight_error"])


def _frf_section_with_real_job(qtbot):
    """Enter FRF, run one real job, and require a current facts card."""
    win, fid, state, time = _window_with_pair(qtbot, n=5000)
    win.toolbar._set_mode("frf")
    ctx = win.inspector.frf_ctx
    ctx.spin_t_win.setValue(0.3)
    state.params = ctx.current_params()
    _candidate, context, result = _complete_real_frf_job(win, state)
    assert win.canvas_frf.has_result()
    assert ctx.effective_facts_text()
    assert not ctx.effective_facts_is_stale()
    return win, fid, state, time, ctx, context, result


@pytest.mark.parametrize(
    "kind",
    ("uniform-full", "uniform-range", "nonuniform-full", "nonuniform-range"),
)
def test_real_frf_job_restores_after_leaving_the_view(qtbot, kind):
    """Job key, cache, and View restore must name the same completed result."""
    win, fid, state, time = _window_with_pair(qtbot, n=5000)
    if kind.startswith("nonuniform"):
        axis = np.arange(len(time), dtype=float) / 1000.03
        axis[1700:] += 0.01
        win.files[fid].time_array = axis
        win.files[fid]._time_source = "column"
    original = np.array(win.files[fid].time_array, copy=True)
    original_fs = float(win.files[fid].fs)
    win.toolbar._set_mode("frf")
    win.inspector.frf_ctx.spin_t_win.setValue(0.3)
    state.params = win.inspector.frf_ctx.current_params()
    requested = (0.1, 3.8) if kind.endswith("range") else None
    if requested is not None:
        state.panes[0].time_range = requested
    win._apply_analysis_time_range("frf", state)
    _candidate, context, result = _complete_real_frf_job(win, state)
    assert win.canvas_frf.has_result()

    win._on_analysis_new("frf")
    win._on_analysis_switch("frf", 0)

    np.testing.assert_array_equal(win.files[fid].time_array, original)
    assert float(win.files[fid].fs) == original_fs
    assert state.panes[0].time_range == requested
    assert win.analysis_caches["frf"].get(context["analysis_key"]) is result
    restore_key = win._frf_cache_key_for_pane(state, state.panes[0])
    assert context["analysis_key"] == restore_key
    assert win.canvas_frf.has_result(), (
        "unchanged View must restore the completed real FRF job"
    )
    assert context["analysis_key"] in win._pinned_keys_for_section("frf")
    facts = win.inspector.frf_ctx.effective_facts_text()
    assert facts
    assert "完整段数" in facts
    assert not win.inspector.frf_ctx.effective_facts_is_stale()


def test_direct_magnitude_edit_keeps_frf_cache_and_current_facts(qtbot):
    win, _fid, state, _time, ctx, _context, result = _frf_section_with_real_job(
        qtbot
    )
    ctx.apply_params({"magnitude_scale": "linear"}, emit_changes=True)

    assert win._frf_cached_result_for_pane(state, state.panes[0]) is result
    assert ctx.display_params()["magnitude_scale"] == "linear"
    assert not ctx.effective_facts_is_stale()


def test_display_only_preset_keeps_frf_cache_and_current_facts(qtbot):
    """Loading a display-only preset must not mark the computed facts stale."""
    win, _fid, state, _time, ctx, _context, result = _frf_section_with_real_job(
        qtbot
    )
    payload = dict(ctx.current_params(), magnitude_scale="linear")
    ctx.preset_bar._write(4, "Display only", payload)
    ctx.preset_bar._load(4)

    assert win._frf_cached_result_for_pane(state, state.panes[0]) is result
    assert ctx.display_params()["magnitude_scale"] == "linear"
    assert not ctx.effective_facts_is_stale(), (
        "display only should not stale compute facts"
    )


def test_frf_compute_param_revert_stays_pending_until_explicit_compute(qtbot):
    """Returning to the old request still requires explicit acceptance."""
    win, _fid, state, _time, ctx, _context, result = _frf_section_with_real_job(
        qtbot
    )
    ctx.spin_t_win.setValue(0.4)

    assert win._frf_cached_result_for_pane(state, state.panes[0]) is None
    assert ctx.effective_facts_is_stale()
    assert state.params["t_win_s"] == pytest.approx(0.4)

    ctx.spin_t_win.setValue(0.3)

    assert win._frf_cached_result_for_pane(state, state.panes[0]) is result
    assert state.params["t_win_s"] == pytest.approx(0.3)
    assert ctx.effective_facts_is_stale()
    assert win.do_frf() is False  # explicit acceptance reuses the cached job
    assert not ctx.effective_facts_is_stale()


def _prepare_nonuniform_frf_job(qtbot, *, requested=None):
    win, fid, state, _time = _window_with_pair(qtbot, n=5000)
    original = _set_nonuniform_time(win, fid)
    original_fs = float(win.files[fid].fs)
    win.toolbar._set_mode("frf")
    win.inspector.frf_ctx.spin_t_win.setValue(0.3)
    state.params = win.inspector.frf_ctx.current_params()
    if requested is not None:
        state.panes[0].time_range = requested
    win._apply_analysis_time_range("frf", state)
    _candidate, context, result = _complete_real_frf_job(win, state)
    assert win.canvas_frf.has_result()
    return win, fid, state, original, original_fs, context, result


def test_cached_nonuniform_frf_round_trip_submits_no_job(qtbot, monkeypatch):
    """A/B/A and leaving the section must restore the cached job, not recompute."""
    win, fid, state, original, original_fs, context, result = (
        _prepare_nonuniform_frf_job(qtbot)
    )
    submitted, requested = _watch_frf_dispatch(monkeypatch, win)

    win._on_analysis_new("frf")
    win._on_analysis_switch("frf", 0)
    win.toolbar._set_mode("fft")
    win.toolbar._set_mode("frf")

    assert submitted == []
    assert requested == []
    assert context["analysis_key"] == win._frf_cache_key_for_pane(
        state, state.panes[0]
    )
    assert win.analysis_caches["frf"].get(context["analysis_key"]) is result
    assert win.canvas_frf.has_result()
    assert win.inspector.frf_ctx.effective_facts_text()
    assert "完整段数" in win.inspector.frf_ctx.effective_facts_text()
    assert not win.inspector.frf_ctx.effective_facts_is_stale()
    np.testing.assert_array_equal(win.files[fid].time_array, original)
    assert float(win.files[fid].fs) == original_fs


def test_cached_nonuniform_frf_dual_pane_copy_and_tour_submit_no_job(
    qtbot, monkeypatch,
):
    """View tours restore accepted results; duplicates remain uncomputed."""
    from mf4_analyzer.ui.view_state import MAX_VIEWS

    win, fid, state, original, original_fs, context, result = (
        _prepare_nonuniform_frf_job(qtbot, requested=(0.1, 3.8))
    )
    assert win._on_analysis_split("frf", True) is None
    state.panes[1].input_source = state.panes[0].input_source
    state.panes[1].output_source = state.panes[0].output_source
    state.panes[1].time_range = None
    _candidate_b, context_b, result_b = _complete_real_frf_job(win, state, 1)
    assert context_b["analysis_key"] != context["analysis_key"]
    submitted, requested = _watch_frf_dispatch(monkeypatch, win)
    page = win.chart_stack.page_frf
    page.set_focused_index(1)
    page.set_focused_index(0)

    manager = win.analysis_managers["frf"]
    assert manager.max_views == MAX_VIEWS
    copied = manager.duplicate(0)
    assert copied > 0
    while len(manager.views) < manager.max_views:
        assert manager.duplicate(0) >= 0
    assert len(manager.views) == manager.max_views
    order = list(range(manager.max_views)) + list(range(manager.max_views - 1, -1, -1))
    for idx in order:
        if manager.active != idx:
            win._on_analysis_switch("frf", idx)
        viewed = manager.get(idx)
        assert page.pane_count() == 2
        # A duplicate copies intent, not authorization to display old results.
        assert page.pane_canvas(0).has_result() is (idx == 0)
        assert page.pane_canvas(1).has_result() is (idx == 0)
        assert win._frf_cache_key_for_pane(viewed, viewed.panes[0]) == (
            context["analysis_key"]
        )
        assert win._frf_cache_key_for_pane(viewed, viewed.panes[1]) == (
            context_b["analysis_key"]
        )

    assert submitted == []
    assert requested == []
    assert win.analysis_caches["frf"].get(context["analysis_key"]) is result
    assert win.analysis_caches["frf"].get(context_b["analysis_key"]) is result_b
    assert win.inspector.frf_ctx.effective_facts_text()
    assert not win.inspector.frf_ctx.effective_facts_is_stale()
    np.testing.assert_array_equal(win.files[fid].time_array, original)
    assert float(win.files[fid].fs) == original_fs


def test_real_nonuniform_frf_result_stays_pinned_under_cache_pressure(qtbot):
    """The residency harness pins synthetic keys, so the real job key is checked here."""
    win, _fid, state, _original, _original_fs, context, result = (
        _prepare_nonuniform_frf_job(qtbot)
    )
    win._on_analysis_new("frf")
    win._on_analysis_switch("frf", 0)
    key = context["analysis_key"]
    assert key == win._frf_cache_key_for_pane(state, state.panes[0])
    assert key in win._pinned_keys_for_section("frf")
    cache = win.analysis_caches["frf"]
    for index in range(cache._capacity + 2):
        cache.put(
            cache.make_key(
                ("storm", f"in-{index}"),
                ("storm", f"out-{index}"),
                {"fs": float(index + 1), "t_win_s": 0.2},
                (0.0, 1.0),
            ),
            _result(np.arange(4), 1000.0),
        )
    assert cache.get(key) is result
    assert win.canvas_frf.has_result()


def test_frf_cache_lookup_does_not_copy_signals_or_allocate_the_grid(
    qtbot, monkeypatch,
):
    """Lookup plans Fs with materialize=False and does not read pair samples."""
    import pandas as pd

    import mf4_analyzer.analysis_time_axis as axis_mod

    win, _fid, state, _original, _original_fs, context, _result_obj = (
        _prepare_nonuniform_frf_job(qtbot, requested=(0.1, 3.8))
    )
    signal_reads = []
    real_to_numpy = pd.Series.to_numpy
    real_source_arrays = win._frf_source_arrays
    real_prepare = axis_mod.prepare_analysis_time_axis
    real_arange = axis_mod.np.arange
    prepared = []

    def to_numpy(series, *args, **kwargs):
        signal_reads.append(getattr(series, "name", None))
        return real_to_numpy(series, *args, **kwargs)

    def source_arrays(*args, **kwargs):
        signal_reads.append("source-arrays")
        return real_source_arrays(*args, **kwargs)

    def prepare(time, fs, **kwargs):
        prepared.append(kwargs.get("materialize", True))
        axis, rate, facts = real_prepare(time, fs, **kwargs)
        assert np.shares_memory(axis, np.asarray(time))
        return axis, rate, facts

    def arange(*args, **kwargs):
        raise AssertionError("lookup must not allocate the rebuilt time grid")

    monkeypatch.setattr(pd.Series, "to_numpy", to_numpy)
    monkeypatch.setattr(win, "_frf_source_arrays", source_arrays)
    monkeypatch.setattr(axis_mod, "prepare_analysis_time_axis", prepare)
    monkeypatch.setattr(axis_mod.np, "arange", arange)

    restore_key = win._frf_cache_key_for_pane(state, state.panes[0])

    assert restore_key == context["analysis_key"]
    assert prepared == [False]
    assert signal_reads == []


def test_native_frf_window_passes_owner_limit_and_reports_refusal(qtbot, tmp_path, monkeypatch):
    """GUI 生产入口传入同一中立额度；低预算变成预检错误，而不是静默准备。"""
    from mf4_analyzer.analysis_signal_prepare import prepare_pair
    from mf4_analyzer.io.import_limits import ImportLimits, budget_context
    from mf4_analyzer.io.native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore

    win, _fid, state, _time = _window_with_pair(qtbot, n=100, fs=100.0)
    count = 100
    rate = 100.0
    axis = np.arange(count) / rate
    store = NativeSignalStore.build(
        "gui-budget",
        [AxisSpec("t0", "clock", "time", "s", axis, fs_status="known", fs_hz=rate)],
        [
            ChannelSpec(0, 0, "input", "t0", np.linspace(0.0, 1.0, count), unit="Nm"),
            ChannelSpec(0, 1, "output", "t0", np.linspace(1.0, 2.0, count), unit="Nm"),
        ],
    )
    fd = FileData.from_native_store(tmp_path / "gui-budget.mf4", store)
    captured = {}
    real = prepare_pair

    def spy(*args, **kwargs):
        captured["byte_limit"] = kwargs.get("byte_limit", "missing")
        captured["resource_budget"] = kwargs.get("resource_budget", "missing")
        return real(*args, **kwargs)

    monkeypatch.setattr("mf4_analyzer.analysis_signal_prepare.prepare_pair", spy)
    with budget_context(ImportLimits(max_memory_bytes=65536, max_output_bytes=32768)) as budget:
        prepared = win._frf_prepare_native_pair(
            state, state.panes[0], fd, fd, materialize=True,
        )
        assert captured["byte_limit"] == 65536
        assert captured["resource_budget"] is budget
    assert prepared["input_fs"] == pytest.approx(rate)

    with budget_context(ImportLimits(max_memory_bytes=1600, max_output_bytes=800)):
        with pytest.raises(FrfPreflightError, match="预算") as caught:
            win._frf_prepare_native_pair(
                state, state.panes[0], fd, fd, materialize=True,
            )
    assert "缩小" in str(caught.value)
