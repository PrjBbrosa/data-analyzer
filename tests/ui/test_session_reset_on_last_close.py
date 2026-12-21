"""Empty-workspace session reset when the last logical source is closed (R6)."""
from __future__ import annotations
from tests._helpers.import_tasks import wait_for_imports

import json

import numpy as np
import pandas as pd
import pytest

from mf4_analyzer.ui.main_window import MainWindow
from mf4_analyzer.ui.pinned_cursor_state import empty_collection, next_record
from mf4_analyzer.ui.time_xaxis import (
    CHANNEL_MODE,
    PER_SOURCE_NAME,
    TIME_MODE,
    CustomXAxisSpec,
)
from mf4_analyzer.ui.view_state import ViewManager, is_reusable_blank_view


ANALYSIS_SECTIONS = ("fft", "fft_time", "frf", "order")


def _csv(path, channels=("sig", "rpm", "in", "out")):
    t = np.linspace(0.0, 1.0, 64)
    df = pd.DataFrame({"time": t})
    for name in channels:
        df[name] = np.sin(2 * np.pi * 3 * t)
    df.to_csv(path, index=False)
    return str(path)


def _load_two(qtbot, tmp_path):
    a = _csv(tmp_path / "a.csv")
    b = _csv(tmp_path / "b.csv")
    win = MainWindow()
    qtbot.addWidget(win)
    win._load_one(a)
    wait_for_imports(win)
    win._load_one(b)
    wait_for_imports(win)
    fid_a, fid_b = list(win.files)
    return win, fid_a, fid_b


def _set_per_source_xaxis(win, channel="sig", label="Speed"):
    spec = CustomXAxisSpec(
        mode=CHANNEL_MODE,
        resolver=PER_SOURCE_NAME,
        channel=channel,
        source_fid=None,
        label=label,
    )
    win._custom_xaxis.adopt(spec, xlabel=label)
    win.inspector.top.set_xaxis_mode("channel")
    win.inspector.top.set_xaxis_label(label)


def _dirty_session(win):
    """Leave extra Views, Custom-X, time-range, and filter away from defaults."""
    assert win.view_manager.new_view() == 1
    for section in ANALYSIS_SECTIONS:
        assert win.analysis_managers[section].new_view() == 1
    _set_per_source_xaxis(win)
    top = win.inspector.top
    top.chk_range.setChecked(True)
    top.set_range_values(0.1, 0.8)
    panel = win.inspector.filter_panel
    panel.set_enabled(True)
    panel.set_kind("高通")
    panel.set_cutoff(50.0)
    panel.set_order(6)


def _assert_empty_workspace_defaults(win):
    assert win.files == {}
    assert len(win.view_manager.views) == 1
    assert win.view_manager.active == 0
    assert win.view_manager.views[0].name == "View 1"
    assert is_reusable_blank_view(win.view_manager.views[0])
    for section in ANALYSIS_SECTIONS:
        mgr = win.analysis_managers[section]
        assert len(mgr.views) == 1, section
        assert mgr.active == 0
        assert mgr.views[0].name == "View 1"
        assert mgr.views[0].attached_file_ids == []
    assert win.inspector.top.xaxis_mode() == TIME_MODE
    assert win._custom_xaxis.spec == CustomXAxisSpec()
    assert win.inspector.top.xaxis_label() == ""
    assert win.inspector.top.range_enabled() is False
    assert win.inspector.top.range_values() == (0.0, 0.0)
    panel = win.inspector.filter_panel
    assert panel.is_enabled() is False
    assert panel.combo_kind.currentText() == "低通"
    assert panel.spin_cut.value() == pytest.approx(100.0)
    assert panel.combo_order.currentText() == "4"


def test_view_manager_reset_to_single_default_replaces_state(qapp):
    manager = ViewManager()
    manager.new_view()
    manager.new_view()
    manager.views[0].checked = [("f0", "sig")]
    manager.set_split(1)

    manager.reset_to_single_default()

    assert len(manager.views) == 1
    assert manager.active == 0
    assert manager.split_with is None
    assert manager.views[0].name == "View 1"
    assert manager.views[0].checked == []
    assert is_reusable_blank_view(manager.views[0])


def test_close_all_resets_session_and_reopen_uses_time_axis(qapp, qtbot, tmp_path):
    win, _fid_a, _fid_b = _load_two(qtbot, tmp_path)
    _dirty_session(win)
    before_options = win.chart_stack.cursor_display_options()

    win.close_all(force=True)
    _assert_empty_workspace_defaults(win)
    assert win.chart_stack.cursor_display_options() == before_options

    win._load_one(_csv(tmp_path / "c.csv"))
    wait_for_imports(win)
    win.plot_time()
    assert win.inspector.top.xaxis_mode() == TIME_MODE
    assert win._custom_xaxis.spec.mode == TIME_MODE
    assert win._custom_xaxis.spec.resolver is None


def _pinned(fid, channel="sig"):
    collection = empty_collection()
    collection, _intent = next_record(collection, {
        "mode": "single",
        "domain": "time",
        "x": 0.4,
        "x_unit": "s",
        "bindings": [{"fid": fid, "channel": channel}],
        "presentation": "full",
    })
    return collection


def test_close_last_file_clears_pins_not_display_prefs(qapp, qtbot, tmp_path):
    win, fid_a, fid_b = _load_two(qtbot, tmp_path)
    before_options = win.chart_stack.cursor_display_options()
    pins = _pinned(fid_a)
    win.chart_stack.set_pinned_cursors_for_canvas(win.canvas_time, pins)
    win.view_manager.views[0].pinned_cursors = pins
    assert win.chart_stack.pinned_cursors_for_canvas(win.canvas_time).records

    win._close(fid_a, force=True)
    assert fid_b in win.files
    remaining = win.view_manager.views[0].pinned_cursors.records
    assert remaining == ()
    assert win.chart_stack.pinned_cursors_for_canvas(win.canvas_time).records == ()

    win._close(fid_b, force=True)
    _assert_empty_workspace_defaults(win)
    assert win.chart_stack.pinned_cursors_for_canvas(win.canvas_time).records == ()
    assert win.chart_stack._pinned_cursors.pills_for(win.canvas_time) == ()
    assert win.chart_stack.cursor_display_options() == before_options


def test_close_all_clears_pins_while_restoring_project(qapp, qtbot, tmp_path):
    """F-P0-2: close_all must wipe pins even under ``_restoring_project``."""
    win, fid_a, _fid_b = _load_two(qtbot, tmp_path)
    page = win.chart_stack.page_fft
    page.ensure_ready()
    canvas = page.pane_canvas(0)
    pins = _pinned(fid_a)
    win.chart_stack.set_pinned_cursors_for_canvas(canvas, pins)
    page._overlay_session_bound = True
    assert win.chart_stack.pinned_cursors_for_canvas(canvas).records

    win._restoring_project = True
    try:
        win.close_all(force=True)
    finally:
        win._restoring_project = False

    assert win.chart_stack.pinned_cursors_for_canvas(canvas).records == ()
    assert win.chart_stack.pinned_cursors_for_canvas(win.canvas_time).records == ()


def test_close_last_file_one_by_one_resets_session(qapp, qtbot, tmp_path):
    win, fid_a, fid_b = _load_two(qtbot, tmp_path)
    _dirty_session(win)

    win._close(fid_a, force=True)
    assert fid_b in win.files
    assert len(win.view_manager.views) == 2
    assert win._custom_xaxis.spec.resolver == PER_SOURCE_NAME
    assert win.inspector.top.xaxis_mode() == CHANNEL_MODE

    win._close(fid_b, force=True)
    _assert_empty_workspace_defaults(win)


def test_close_files_group_resets_when_workspace_empties(
    qapp, qtbot, tmp_path, monkeypatch,
):
    win, fid_a, fid_b = _load_two(qtbot, tmp_path)
    _dirty_session(win)
    monkeypatch.setattr(win, "_confirm_last_source_removal", lambda *a, **k: "keep")

    win._close_files([fid_a, fid_b])
    _assert_empty_workspace_defaults(win)


def test_closing_one_of_two_files_keeps_custom_x_and_extra_views(
    qapp, qtbot, tmp_path,
):
    win, fid_a, fid_b = _load_two(qtbot, tmp_path)
    _dirty_session(win)

    win._close(fid_a, force=True)

    assert list(win.files) == [fid_b]
    assert len(win.view_manager.views) == 2
    for section in ANALYSIS_SECTIONS:
        assert len(win.analysis_managers[section].views) == 2
    assert win._custom_xaxis.spec == CustomXAxisSpec(
        mode=CHANNEL_MODE,
        resolver=PER_SOURCE_NAME,
        channel="sig",
        source_fid=None,
        label="Speed",
    )
    assert win.inspector.top.xaxis_mode() == CHANNEL_MODE
    assert win.inspector.top.range_enabled() is True
    assert win.inspector.filter_panel.is_enabled() is True


def test_close_one_wwt_file_resets_only_its_now_empty_view(
    qapp, qtbot, tmp_path, monkeypatch,
):
    from tests._helpers import wwt_factory as wwt

    win = MainWindow()
    qtbot.addWidget(win)
    monkeypatch.setattr(
        win._wwt_import, "_ask_layout", lambda *_args, **_kwargs: True,
    )
    first_path = wwt.rack_travel_force_initial_view(tmp_path / "first.wwt")
    second_path = wwt.rack_travel_force_initial_view(tmp_path / "second.wwt")
    win._load_one(str(first_path))
    wait_for_imports(win)
    win._load_one(str(second_path))
    wait_for_imports(win)
    qapp.processEvents()

    assert len(win.view_manager.views) == 2
    first_fid = next(
        fid for fid, data in win.files.items()
        if str(data.filepath) == str(first_path)
    )
    first_before, second_before = win.view_manager.views
    first_view_id = first_before.view_id
    second_view_id = second_before.view_id
    assert first_before.name.startswith("WinWert")
    assert second_before.name.startswith("WinWert")
    win.view_manager.set_active(0)
    qapp.processEvents()

    win._close(first_fid, force=True)
    qapp.processEvents()

    first_after, second_after = win.view_manager.views
    assert first_after.view_id == first_view_id
    assert first_after.name == "View 1"
    assert is_reusable_blank_view(first_after)
    assert second_after.view_id == second_view_id
    assert second_after.name == second_before.name
    assert second_after.attached_file_ids == second_before.attached_file_ids
    assert win.inspector.top.xaxis_mode() == TIME_MODE
    assert win._custom_xaxis.spec == CustomXAxisSpec()
    assert win.inspector.top.choice_xaxis.buttons()[1].text() == "指定通道"
    assert win.inspector.top.choice_xaxis.isEnabled()
    assert win.inspector.top.btn_apply_xaxis.isEnabled()


def test_merged_imported_axis_group_survives_project_reload(
    qapp, qtbot, tmp_path, monkeypatch,
):
    from tests._helpers import wwt_factory as wwt

    win = MainWindow()
    qtbot.addWidget(win)
    monkeypatch.setattr(win._wwt_import, "_ask_layout", lambda *_args, **_kwargs: True)
    win._load_one(str(wwt.speed_unit_alias_shared_axis(tmp_path / "axis.wwt")))
    wait_for_imports(win)
    qapp.processEvents()

    state = win.view_manager.get(win.view_manager.active)
    assert len(state.checked) == 2
    win.channel_list.merge_axis_group(state.checked)
    qapp.processEvents()
    expected_axis = next(iter(
        state.axis_opts["channel_axis_groups"].values()
    ))
    project = tmp_path / "axis-groups.tlproj"
    win.save_project(project)

    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.open_project(project)
    wait_for_imports(restored)

    reloaded = restored.view_manager.get(restored.view_manager.active)
    groups = reloaded.axis_opts["channel_axis_groups"]
    assert {channel for _fid, channel in reloaded.checked} == {
        channel for _fid, channel in state.checked
    }
    assert set(groups.values()) == {expected_axis}
    assert {json.loads(key)[1] for key in groups} == {
        channel for _fid, channel in state.checked
    }


@pytest.mark.parametrize("flag", ("_restoring_project", "_opening_project", "_applying_view"))
def test_empty_workspace_reset_skipped_while_restore_guards_hold(
    qapp, qtbot, flag,
):
    win = MainWindow()
    qtbot.addWidget(win)
    win.view_manager.new_view()
    leftover_id = win.view_manager.views[0].view_id
    assert not win.files

    setattr(win, flag, True)
    win._reset_empty_workspace_session()

    assert len(win.view_manager.views) == 2
    assert win.view_manager.views[0].view_id == leftover_id


def test_open_project_does_not_collapse_views_or_custom_x(qapp, qtbot, tmp_path):
    win, _fid_a, _fid_b = _load_two(qtbot, tmp_path)
    assert win.view_manager.new_view() == 1
    _set_per_source_xaxis(win)
    win._capture_current_view()
    project = tmp_path / "session.tlproj"
    win.save_project(project)

    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.open_project(project)
    wait_for_imports(restored)

    assert len(restored.files) == 2
    assert len(restored.view_manager.views) == 2
    assert restored._custom_xaxis.spec == CustomXAxisSpec(
        mode=CHANNEL_MODE,
        resolver=PER_SOURCE_NAME,
        channel="sig",
        source_fid=None,
        label="Speed",
    )
    assert restored.inspector.top.xaxis_mode() == CHANNEL_MODE


def test_close_all_keeps_save_binding_close_project_unbinds(
    qapp, qtbot, tmp_path,
):
    win, _fid_a, _fid_b = _load_two(qtbot, tmp_path)
    project = tmp_path / "keep-binding.tlproj"
    assert win.save_project(project) is True
    win.close_all(force=True)
    _assert_empty_workspace_defaults(win)
    assert str(win._project_path) == str(project)
    assert win._project_dirty.path == str(project)

    assert win.close_project(already_confirmed=True) is True
    _assert_empty_workspace_defaults(win)
    assert win._project_path is None
    assert win._project_dirty.path is None
    assert win._project_dirty.saved_digest is None
    assert not win._project_dirty.is_dirty
    assert win.toolbar.lbl_project_session.isHidden()


def test_last_source_keep_retains_binding_and_marks_dirty(
    qapp, qtbot, tmp_path, monkeypatch,
):
    win, fid_a, fid_b = _load_two(qtbot, tmp_path)
    project = tmp_path / "keep-empty.tlproj"
    assert win.save_project(project) is True
    digest = win._project_dirty.saved_digest
    monkeypatch.setattr(win, "_confirm_last_source_removal", lambda *a, **k: "keep")

    win._close_files([fid_a, fid_b])
    _assert_empty_workspace_defaults(win)
    assert str(win._project_path) == str(project)
    assert win._project_dirty.path == str(project)
    assert win._project_dirty.saved_digest == digest
    assert win._project_dirty.is_dirty
    assert win.navigator._close_project_available is True
    assert "*" in win.toolbar.lbl_project_session.text()


@pytest.mark.parametrize("decision", ["keep", "close"])
def test_closing_all_files_drops_comparison_and_projects_default(
    qapp, qtbot, tmp_path, monkeypatch, decision,
):
    win, fid_a, fid_b = _load_two(qtbot, tmp_path)
    project = tmp_path / "comparison-close.tlproj"
    assert win.save_project(project) is True
    win.toolbar._set_mode("fft")
    mgr = win.analysis_managers["fft"]
    mgr.new_view(activate=False)
    host, peer = mgr.get(0), mgr.get(1)
    host.params["window"] = "hanning"
    peer.params["window"] = "hamming"
    assert win.open_comparison("fft", host.view_id, peer.view_id)
    assert win.focus_comparison("fft", peer.view_id, 0)
    assert win._analysis_ctx("fft").current_params()["window"] == "hamming"
    monkeypatch.setattr(
        win, "_confirm_last_source_removal", lambda *args, **kwargs: decision,
    )
    win._close_files([fid_a, fid_b])
    assert win._comparison().relations_payload("fft") == {}
    visible = win._analysis_ctx("fft").current_params()["window"]
    survivor = win.analysis_managers["fft"].get(0)
    assert visible == "hanning"
    win._capture_active_analysis_view("fft")
    assert survivor.params.get("window") == visible
    assert survivor.params.get("window") != "hamming"


def test_last_source_close_project_unbinds_once(
    qapp, qtbot, tmp_path, monkeypatch,
):
    win, fid_a, fid_b = _load_two(qtbot, tmp_path)
    project = tmp_path / "close-last.tlproj"
    assert win.save_project(project) is True
    prompts = []
    monkeypatch.setattr(
        win, "_confirm_last_source_removal",
        lambda fids, uses, **k: prompts.append(tuple(fids)) or "close",
    )
    monkeypatch.setattr(
        win, "_confirm_global_file_close",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("dep confirm must not run")),
    )

    win._close_files([fid_a, fid_b])
    assert len(prompts) == 1
    assert set(prompts[0]) == {fid_a, fid_b}
    _assert_empty_workspace_defaults(win)
    assert win._project_path is None
    assert win._project_dirty.path is None


# ---------------------------------------------------------------------------
# 2026-12-07 time subplot stale curves (spec D1/D3, plan T0).
#
# A placeholder row (``empty_after_time_range``) used to stay out of the
# retained subplot order, so the next ordinary request appended onto its
# physical row ("Cell (1, 0) already taken"), the first layout clear then
# aborted half-way and every later clear left the scene populated.  The
# sequence below drives the real MainWindow selection path, not a canvas
# seeded by hand.


def _stale_primary_csv(path):
    t = np.linspace(0.0, 1.0, 1000)
    pd.DataFrame(
        {
            "time": t,
            "torque": np.sin(2 * np.pi * 5 * t),
            "angle": np.cos(2 * np.pi * 3 * t),
            "speed": 1000.0 + 50.0 * np.sin(2 * np.pi * 2 * t),
        }
    ).to_csv(path, index=False)
    return str(path)


def _stale_late_csv(path):
    t = 2000.0 + np.arange(1000) / 20.0
    pd.DataFrame({"time": t, "A": t, "B": t + 1.0}).to_csv(path, index=False)
    return str(path)


class _QtMessages:
    def __init__(self):
        from PyQt5.QtCore import qInstallMessageHandler

        self.messages = []
        self._install = qInstallMessageHandler
        self._previous = None

    def __enter__(self):
        def handler(_kind, _context, message):
            self.messages.append(str(message))

        self._previous = self._install(handler)
        return self

    def __exit__(self, *_exc):
        self._install(self._previous)
        return False

    def cell_conflicts(self):
        return [m for m in self.messages if "already taken" in m]


def _stale_scene_curves(canvas):
    """Effective-visible PlotDataItems that sit in this canvas's scene."""
    import pyqtgraph as pg

    curves = []
    for item in canvas._glw.scene().items():
        if not isinstance(item, pg.PlotDataItem):
            continue
        if not item.isVisible():
            continue
        x_data = item.xData
        if x_data is None or len(x_data) == 0:
            continue
        curves.append((float(np.nanmin(x_data)), float(np.nanmax(x_data))))
    return sorted(curves)


def _stale_scene_plot_items(canvas):
    """Effective-visible PlotItems in this canvas's scene."""
    import pyqtgraph as pg

    return [
        item for item in canvas._glw.scene().items()
        if isinstance(item, pg.PlotItem) and item.isVisible()
    ]


def _stale_select(win, qapp, checked):
    win.navigator.set_checked_channels(list(checked))
    # set_checked_channels is a silent batch restore; consume the user-intent
    # replot exactly once through the real selection slot.
    win._ch_changed()
    qapp.processEvents()


def _stale_drain(qtbot, qapp):
    for _ in range(3):
        qapp.processEvents()
        qtbot.wait(20)


def _stale_window(qtbot, qapp, tmp_path):
    first = _stale_primary_csv(tmp_path / "first.csv")
    late = _stale_late_csv(tmp_path / "late.csv")
    win = MainWindow()
    qtbot.addWidget(win)
    win.resize(1200, 800)
    win.show()
    qtbot.waitExposed(win)
    win.load_file(first)
    wait_for_imports(win)
    win.load_file(late)
    wait_for_imports(win)
    qapp.processEvents()
    fid_first, fid_late = list(win.files)
    canvas = win.canvas_time
    attached = set(win.navigator.get_attached_file_ids())
    assert {str(fid_first), str(fid_late)} <= attached
    win.chart_stack._time_card.btn_subplot.click()
    qapp.processEvents()
    return win, canvas, fid_first, fid_late


def test_subplot_placeholder_selection_does_not_leave_stale_rows(
    qapp, qtbot, tmp_path,
):
    win, canvas, fid_first, fid_late = _stale_window(qtbot, qapp, tmp_path)
    # Each step records its own verdict so an early cell conflict cannot hide
    # the later stale-scene evidence (plan T0 判定).
    failures = []

    def check(step, condition, detail=""):
        if not condition:
            failures.append(f"{step}: {detail}")

    with _QtMessages() as qt_messages:
        # Step 2: one valid row and one empty_after_time_range placeholder.
        win.inspector.top.set_range_from_span(0.1, 0.7)
        _stale_select(win, qapp, [(fid_first, "torque"), (fid_late, "A")])
        handles = list(canvas.axes_list)
        assert [bool(getattr(h, "placeholder", False)) for h in handles] == [
            False, True,
        ], "precondition: torque row + empty_after_time_range placeholder"
        assert len(_stale_scene_curves(canvas)) == 1

        # Step 3: replace the selection by two drawable rows of file 1.
        calls = {"plot_channels": 0, "settle_view_restore": 0}
        originals = {name: getattr(canvas, name) for name in calls}

        def counting(name):
            def wrapper(*args, **kwargs):
                calls[name] += 1
                return originals[name](*args, **kwargs)
            return wrapper

        for name in calls:
            setattr(canvas, name, counting(name))
        try:
            _stale_select(
                win, qapp, [(fid_first, "angle"), (fid_first, "speed")]
            )
        finally:
            for name in originals:
                delattr(canvas, name)
        check("step3 one rebuild", calls["plot_channels"] == 1, str(calls))
        check("step3 one settle", calls["settle_view_restore"] <= 1, str(calls))
        plot_items = _stale_scene_plot_items(canvas)
        check("step3 rows", len(plot_items) == 2, f"{len(plot_items)} visible PlotItems")
        check(
            "step3 placeholder",
            not any(getattr(h, "placeholder", False) for h in canvas.axes_list),
        )
        check("step3 curves", len(_stale_scene_curves(canvas)) == 2)
        check("step3 cells", qt_messages.cell_conflicts() == [],
              str(qt_messages.cell_conflicts()))

        # Step 4: clear, re-plot without the range, then switch source.
        _stale_select(win, qapp, [])
        curves = _stale_scene_curves(canvas)
        check("step4 clear", curves == [], str(curves))
        win.inspector.top.set_range_enabled(False)
        _stale_select(
            win, qapp,
            [(fid_first, "torque"), (fid_first, "speed"), (fid_first, "angle")],
        )
        curves = _stale_scene_curves(canvas)
        check("step4 three rows", len(curves) == 3, str(curves))
        _stale_select(win, qapp, [(fid_late, "A")])
        curves = _stale_scene_curves(canvas)
        check(
            "step4 switch source",
            len(curves) == 1 and curves[0][0] >= 1999.0,
            str(curves),
        )
        plot_items = _stale_scene_plot_items(canvas)
        check("step4 rows", len(plot_items) == 1, f"{len(plot_items)} visible PlotItems")

        # Step 5: a new empty View keeps the files but shows no curves.
        win._on_view_new()
        _stale_drain(qtbot, qapp)
        check("step5 files kept", len(win.files) == 2)
        focused = win.chart_stack.focused_canvas()
        curves = _stale_scene_curves(focused)
        check("step5 empty view", curves == [], str(curves))

        win.close_project(already_confirmed=True)
        _stale_drain(qtbot, qapp)
        check("close files", len(win.files) == 0)
        for label, c in (("closed canvas", canvas), ("closed focused", focused)):
            curves = _stale_scene_curves(c)
            items = _stale_scene_plot_items(c)
            check(label, curves == [] and items == [], f"{curves} / {len(items)} PlotItems")

        # Re-import and clear again.
        win.load_file(str(tmp_path / "first.csv"))
        wait_for_imports(win)
        qapp.processEvents()
        fid_again = next(iter(win.files))
        target = win.chart_stack.focused_canvas()
        _stale_select(win, qapp, [(fid_again, "torque")])
        curves = _stale_scene_curves(target)
        check("reimport", len(curves) == 1 and curves[0][1] <= 1.0 + 1e-9, str(curves))
        _stale_select(win, qapp, [])
        _stale_drain(qtbot, qapp)
        curves = _stale_scene_curves(target)
        check("reimport clear", curves == [], str(curves))
        check("cells overall", qt_messages.cell_conflicts() == [],
              str(qt_messages.cell_conflicts()))

    assert failures == [], "\n".join(failures)


def _stale_curve_keys(canvas):
    return sorted(
        str(ck) for ck, _name, _pair in canvas._channel_lines.composite_items()
    )


def _stale_colored_pixels(canvas):
    """Saturated pixels in the drawn chart: curves, not background/grid/hint.

    Background is white, grid/axes/empty hint are grey (#64748b and lighter),
    so any strongly coloured pixel comes from a data curve.
    """
    from PyQt5.QtGui import QImage

    image = canvas._glw.grab().toImage().convertToFormat(QImage.Format_RGB32)
    width, height = image.width(), image.height()
    ptr = image.constBits()
    ptr.setsize(image.byteCount())
    pixels = np.frombuffer(ptr, dtype=np.uint8).reshape(
        height, image.bytesPerLine() // 4, 4
    )[:, :width, :3].astype(np.int16)
    saturation = pixels.max(axis=2) - pixels.min(axis=2)
    return int(np.count_nonzero(saturation > 90))


def test_split_pane_clear_and_source_close_keep_other_pane(
    qapp, qtbot, tmp_path, monkeypatch,
):
    """Spec D3: clearing one pane / closing one source spares the rest."""
    win, canvas, fid_first, fid_late = _stale_window(qtbot, qapp, tmp_path)
    stack = win.chart_stack

    # View 0 (primary pane): file 1, two rows, a zoomed X window.
    _stale_select(win, qapp, [(fid_first, "torque"), (fid_first, "speed")])
    canvas.set_xlim(0.2, 0.6)
    qapp.processEvents()

    # View 1 (comparison pane): only the late file, two rows.
    win._on_view_new()
    _stale_drain(qtbot, qapp)
    win._attach_files_to_focused_view([fid_late])
    _stale_drain(qtbot, qapp)
    _stale_select(win, qapp, [(fid_late, "A"), (fid_late, "B")])
    win._switch_view(0)
    _stale_drain(qtbot, qapp)
    win.view_manager.set_split(1)
    _stale_drain(qtbot, qapp)
    secondary = stack.secondary_canvas()
    assert secondary is not None and secondary is not canvas
    assert len(_stale_scene_curves(secondary)) == 2
    assert len(_stale_scene_curves(canvas)) == 2
    secondary_xlim = secondary.get_visible_xlim()
    secondary_keys = _stale_curve_keys(secondary)
    assert _stale_colored_pixels(secondary) > 0

    # Clear the primary pane only.
    stack.set_focused_card(stack._time_card)
    qapp.processEvents()
    assert stack.focused_canvas() is canvas
    _stale_select(win, qapp, [])
    _stale_drain(qtbot, qapp)
    assert _stale_scene_curves(canvas) == []
    assert _stale_scene_plot_items(canvas) == []
    assert _stale_colored_pixels(canvas) == 0
    assert _stale_curve_keys(secondary) == secondary_keys
    assert len(_stale_scene_curves(secondary)) == 2
    assert secondary.get_visible_xlim() == pytest.approx(secondary_xlim)

    # Re-plot the primary pane, then close only the late source: the
    # comparison pane loses its curves, the primary keeps file 1.
    _stale_select(win, qapp, [(fid_first, "torque")])
    assert len(_stale_scene_curves(canvas)) == 1
    win._close(fid_late, force=True)
    _stale_drain(qtbot, qapp)
    assert list(win.files) == [fid_first]
    for c in (canvas, stack.secondary_canvas()):
        if c is None:
            continue
        for lo, _hi in _stale_scene_curves(c):
            assert lo < 1999.0, "closed source still drawn"
    curves = _stale_scene_curves(canvas)
    assert len(curves) == 1 and curves[0][1] <= 1.0 + 1e-9

    # Close the last source: every time canvas ends empty, also after the
    # deferred callbacks drain.
    monkeypatch.setattr(
        win, "_confirm_last_source_removal", lambda *a, **k: "keep",
    )
    win._close_files([fid_first])
    _stale_drain(qtbot, qapp)
    qtbot.wait(200)
    _stale_drain(qtbot, qapp)
    assert len(win.files) == 0
    for c in {id(canvas): canvas, id(secondary): secondary}.values():
        assert _stale_scene_curves(c) == []
        assert _stale_scene_plot_items(c) == []


def test_repeated_placeholder_cycles_do_not_accumulate_rows(
    qapp, qtbot, tmp_path,
):
    """Spec D3: a repeated placeholder → valid → empty loop leaves nothing."""
    win, canvas, fid_first, fid_late = _stale_window(qtbot, qapp, tmp_path)
    expected_keys = None
    for _cycle in range(3):
        win.inspector.top.set_range_from_span(0.1, 0.7)
        _stale_select(win, qapp, [(fid_first, "torque"), (fid_late, "A")])
        assert [getattr(h, "placeholder", False) for h in canvas.axes_list] == [
            False, True,
        ]
        _stale_select(win, qapp, [(fid_first, "angle"), (fid_first, "speed")])
        keys = _stale_curve_keys(canvas)
        if expected_keys is None:
            expected_keys = keys
        assert keys == expected_keys and len(keys) == 2
        assert len(_stale_scene_plot_items(canvas)) == 2
        assert canvas._glw.ci.layout.count() == 2
        assert _stale_colored_pixels(canvas) > 0
        _stale_select(win, qapp, [])
        win.inspector.top.set_range_enabled(False)
        assert _stale_scene_curves(canvas) == []
        assert canvas._glw.ci.layout.count() == 0
        assert _stale_colored_pixels(canvas) == 0
    assert canvas._layout_recovery_count == 0


@pytest.mark.parametrize("keyword, selected", [
    ("NOT_THIS", False), ("", True), ("NOT_THIS", True), ("", False),
])
@pytest.mark.parametrize("replace", [False, True])
def test_filters_end_only_with_project(
    qapp, qtbot, tmp_path, monkeypatch, keyword, selected, replace,
):
    from PyQt5.QtCore import Qt

    from mf4_analyzer.ui.main_window.project_dirty import DirtyGuardResult

    win, a, b = _load_two(qtbot, tmp_path)
    project = tmp_path / "next.tlproj"
    assert win.save_project(project)
    channels = win.channel_list
    channels.search.setText(keyword)
    channels.btn_selected_only.setChecked(selected)
    with monkeypatch.context() as guard:
        guard.setattr(
            win, "confirm_leave_unsaved_project", lambda **kw: DirtyGuardResult.CANCELLED,
        )
        assert not win.close_project()
        assert (channels.search.text(), channels.btn_selected_only.isChecked()) == (keyword, selected)
    win._close(b, force=True)
    win.close_all(force=True)
    assert (channels.search.text(), channels.btn_selected_only.isChecked()) == (keyword, selected)

    if not replace:
        assert win.close_project(already_confirmed=True)
        assert not channels.search.text() and not channels.btn_selected_only.isChecked()
    win.open_project(project)
    wait_for_imports(win)
    qapp.processEvents()
    assert len(win.files) == 2
    assert not channels.search.text() and not channels.btn_selected_only.isChecked()
    assert not channels._filter_restore_pending and channels._filter_snapshot is None
    assert not channels.search.hasFocus()
    assert any(
        not item.isHidden() and item.data(0, Qt.UserRole)[0] == "channel"
        for item in channels._iter_tree_items() if item.data(0, Qt.UserRole)
    )


def test_failed_open_keeps_filter_and_project_reset_does_not_focus_search(
    qtbot, tmp_path, monkeypatch, qapp,
):
    from PyQt5.QtTest import QSignalSpy
    from PyQt5.QtWidgets import QMessageBox

    win, a, b = _load_two(qtbot, tmp_path)
    win.show()
    qtbot.waitExposed(win)
    channels = win.channel_list
    channels.search.setText("NOT_THIS")
    channels.btn_selected_only.setChecked(True)
    invalid = tmp_path / "broken.tlproj"
    invalid.write_text("not-json", encoding="utf8")
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args))
    win.open_project(invalid)
    assert warnings and list(win.files) == [a, b]
    assert channels.search.text() == "NOT_THIS" and channels.btn_selected_only.isChecked()
    channels.btn_selected_only.setFocus()
    qapp.processEvents()
    changes = QSignalSpy(channels.channels_changed)
    assert win.close_project(already_confirmed=True)
    qapp.processEvents()
    assert not channels.search.hasFocus()
    assert not channels.search.text() and not channels.btn_selected_only.isChecked()
    assert len(changes) == 0


def test_close_exact_x_source_preserves_signal_filter_and_pin(qtbot, tmp_path, qapp):
    from mf4_analyzer.ui.time_xaxis import EXACT_SOURCE

    win, a, b = _load_two(qtbot, tmp_path)
    state = win.view_manager.get(0)
    state.attached_file_ids = [a, b]
    state.checked = [(a, "sig")]
    state.axis_opts["x_axis"] = CustomXAxisSpec(
        mode=CHANNEL_MODE, resolver=EXACT_SOURCE, source_fid=b,
        channel="rpm", label="rpm",
    ).to_axis_opts()
    state.time_filter["enabled"] = True
    state.time_filter["spec"]["cutoff"] = 8.
    win._apply_active_view(0)
    qapp.processEvents()
    assert win._custom_xaxis.spec.source_fid == b
    pins = _pinned(a)
    win.chart_stack.set_pinned_cursors_for_canvas(win.canvas_time, pins)
    state.pinned_cursors = pins
    win._close(b, force=True)
    qapp.processEvents()
    assert win._custom_xaxis.spec.mode == TIME_MODE
    assert win.canvas_time.has_plotted_result()
    assert state.checked == [(a, "sig")]
    assert win.inspector.filter_panel.is_enabled()
    assert state.time_filter["spec"]["cutoff"] == 8.
    assert win.chart_stack.pinned_cursors_for_canvas(win.canvas_time).records == pins.records
    project = tmp_path / "filtered.tlproj"
    assert win.save_project(project)
    win.open_project(project)
    wait_for_imports(win)
    new_a, = win.files
    restored = win.view_manager.get(0)
    assert restored.checked == [(new_a, "sig")]
    assert restored.time_filter["enabled"]
    assert restored.time_filter["spec"]["cutoff"] == 8.
    assert restored.pinned_cursors.records[0].bindings[0].fid == new_a
