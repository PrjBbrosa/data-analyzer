"""First-frame contracts for the simplified WWT TimeDomain import path."""
from __future__ import annotations
from tests._helpers.import_tasks import wait_for_imports

from types import SimpleNamespace

import numpy as np

from mf4_analyzer.io.wwt_document import load_wwt_document
from mf4_analyzer.ui import hints
from mf4_analyzer.ui.time_curve_bindings import bound_time_plot_rows
from mf4_analyzer.ui.time_xaxis import (
    CHANNEL_MODE,
    PER_SOURCE_NAME,
    CustomXAxisSpec,
)
from mf4_analyzer.ui.view_state import ViewState
from mf4_analyzer.ui.wwt_view_import import (
    build_wwt_view_proposals,
    register_groups_for_test,
)
from tests._helpers import wwt_factory as wwt


def _load_rack_initial_view(qapp, qtbot, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    path = wwt.rack_travel_force_initial_view(tmp_path / "rack-initial.wwt")
    window = MainWindow()
    qtbot.addWidget(window)
    window.resize(1200, 760)
    window.show()
    qapp.processEvents()
    monkeypatch.setattr(
        window._wwt_import, "_ask_layout", lambda *_args, **_kwargs: True,
    )
    window._load_one(str(path))
    wait_for_imports(window)
    qapp.processEvents()
    window._apply_active_view(window.view_manager.active)
    qapp.processEvents()
    return window, window.view_manager.get(window.view_manager.active)


def _ordinary_rack_row(rows):
    return next(row for row in rows if "Rack Force" in str(row[0]))


def test_wwt_first_frame_keeps_imported_ranges_with_generic_density(
    qapp, qtbot, tmp_path, monkeypatch,
):
    window, state = _load_rack_initial_view(qapp, qtbot, tmp_path, monkeypatch)
    canvas = window.canvas_time
    controller = canvas._tick_density_controller
    handle = canvas.axes_list[0]

    assert state.xlim == (wwt.SFNS_NATIVE_X_LO, wwt.SFNS_NATIVE_X_HI)
    assert tuple(state.ylims.values()) == ((
        wwt.RACK_INITIAL_Y_LO, wwt.RACK_INITIAL_Y_HI,
    ),)
    assert handle.get_xlim() == (wwt.SFNS_NATIVE_X_LO, wwt.SFNS_NATIVE_X_HI)
    assert handle.get_ylim() == (
        wwt.RACK_INITIAL_Y_LO, wwt.RACK_INITIAL_Y_HI,
    )
    assert tuple(float(value) for value in handle.y_axis_item().range) == (
        wwt.RACK_INITIAL_Y_LO, wwt.RACK_INITIAL_Y_HI,
    )
    assert controller.density == (20, 15)
    assert not hasattr(controller, "native_tick_policy")


def test_record_only_wwt_first_frame_may_intentionally_clip_data_union(
    qapp, qtbot, tmp_path, monkeypatch,
):
    """A committed WinWert first frame is not a stale carried viewport."""
    from mf4_analyzer.ui.main_window import MainWindow

    path = wwt.record_only_clipped_initial_view(tmp_path / "record-only-clip.wwt")
    window = MainWindow()
    qtbot.addWidget(window)
    monkeypatch.setattr(
        window._wwt_import, "_ask_layout", lambda *_args, **_kwargs: True,
    )

    window._load_one(str(path))
    wait_for_imports(window)
    qapp.processEvents()

    state = window.view_manager.get(window.view_manager.active)
    assert state.checked == []
    assert len(state.curve_bindings) == 2
    assert all(
        binding.y_ref.kind == "wwt_record" for binding in state.curve_bindings
    )
    assert state.xlim == (-2.5, 2.5)
    assert window.canvas_time.get_data_x_union() == (
        0.0042724609375, 4.853515625,
    )
    assert window.canvas_time.get_visible_xlim() == (-2.5, 2.5)
    top = window.inspector.top
    assert top.xaxis_mode() == "channel"
    assert top.choice_xaxis.buttons()[1].text() == "曲线自带"
    assert top._combo_xaxis_ch.currentText() == "文件内绑定 · 2 条曲线"
    assert not top.choice_xaxis.isEnabled()
    assert not top.btn_apply_xaxis.isEnabled()
    assert top._xaxis_source_label.toolTip() == hints.XAXIS_CURVE_BOUND_HINT
    assert top.choice_xaxis.toolTip() == hints.XAXIS_CURVE_BOUND_HINT

    window._capture_range_change_into_view(state, window.canvas_time)

    assert top.choice_xaxis.buttons()[1].text() == "曲线自带"
    assert top._combo_xaxis_ch.currentText() == "文件内绑定 · 2 条曲线"
    assert not top.choice_xaxis.isEnabled()
    assert top._xaxis_source_label.toolTip() == hints.XAXIS_CURVE_BOUND_HINT


def test_channel_backed_wwt_filter_builds_normal_companion(
    qapp, qtbot, tmp_path, monkeypatch,
):
    window, _state = _load_rack_initial_view(qapp, qtbot, tmp_path, monkeypatch)
    panel = window.inspector.filter_panel
    panel.set_enabled(True)
    panel.set_kind("低通")
    panel.set_cutoff(100.0)
    panel.set_order(4)

    rows = window._build_time_plot_data().rows
    assert len(rows) == 2
    primary = _ordinary_rack_row(rows)
    companion = next(row for row in rows if len(row) > 7 and row[7].get("dash"))
    assert primary[1] is True
    assert companion[1] is True
    assert companion[7]["companion_of"] == primary[0]
    np.testing.assert_array_equal(companion[2], primary[2])


def test_channel_backed_wwt_custom_x_change_is_not_binding_pinned(
    qapp, qtbot, tmp_path, monkeypatch,
):
    window, state = _load_rack_initial_view(qapp, qtbot, tmp_path, monkeypatch)
    original = np.asarray(_ordinary_rack_row(window._build_time_plot_data().rows)[2])
    state.axis_opts = {
        **state.axis_opts,
        "x_axis": CustomXAxisSpec(label="Time").to_axis_opts(),
    }
    window._apply_active_view(window.view_manager.active)
    qapp.processEvents()

    changed = np.asarray(_ordinary_rack_row(window._build_time_plot_data().rows)[2])
    assert not np.array_equal(changed, original)
    np.testing.assert_allclose(changed, window.files[state.checked[0][0]].time_array)


def test_mixed_initial_axis_groups_do_not_overwrite_wwt_custom_x_on_open(
    qapp, qtbot, tmp_path, monkeypatch,
):
    """Programmatic axis-group restore must not masquerade as a user edit."""
    from mf4_analyzer.ui.main_window import MainWindow

    path = wwt.speed_unit_alias_shared_axis(tmp_path / "mixed-axis-custom-x.wwt")
    window = MainWindow()
    qtbot.addWidget(window)
    monkeypatch.setattr(
        window._wwt_import, "_ask_layout", lambda *_args, **_kwargs: True,
    )

    window._load_one(str(path))
    wait_for_imports(window)
    qapp.processEvents()

    state = window.view_manager.get(window.view_manager.active)
    spec = CustomXAxisSpec.from_axis_opts(state.axis_opts.get("x_axis"))
    assert state.axis_opts.get("channel_axis_groups")
    assert spec.mode == CHANNEL_MODE
    assert spec.resolver == PER_SOURCE_NAME
    assert spec.channel == wwt.CHAN_X

    result = window._build_time_plot_data()
    assert result.issues == []
    matched = 0
    for row in result.rows:
        if row[6] not in window.files or row[0] not in {
            window.files[row[6]].get_prefixed_channel(wwt.SPEED_ALIAS_TORQUE),
            window.files[row[6]].get_prefixed_channel(wwt.SPEED_ALIAS_STEER),
        }:
            continue
        matched += 1
        expected_x = window.files[row[6]].data[wwt.CHAN_X].to_numpy(copy=False)
        np.testing.assert_array_equal(row[2], expected_x)
    assert matched == 2


def test_record_only_and_independent_xy_still_render_exact_arrays(tmp_path):
    loaded = load_wwt_document(wwt.record_only_gap_curves(tmp_path / "gap.wwt"))
    registered = register_groups_for_test(loaded.groups, owner_fid="f1")
    proposals = build_wwt_view_proposals(loaded.document, registered)
    assert len(proposals) == 1
    bindings = proposals[0].state.curve_bindings
    assert bindings and all(binding.y_ref.kind == "wwt_record" for binding in bindings)
    files = {
        "f1": SimpleNamespace(
            data=loaded.groups[0]["data"],
            source_metadata={"wwt_record_store": loaded.document.records},
            time_array=loaded.groups[0]["data"][wwt.TIME_NAME].to_numpy(),
        ),
    }

    result = bound_time_plot_rows(bindings, files)
    assert result.issues == []
    assert len(result.rows) == len(bindings)
    records = {record.index: record for record in loaded.document.records}
    rows_by_name = {str(row[0]): row for row in result.rows}
    for binding in bindings:
        row = rows_by_name[binding.display_name]
        expected_x = np.asarray(records[binding.x_ref.record_index].values)
        expected_y = np.asarray(records[binding.y_ref.record_index].values)
        np.testing.assert_equal(row[2], expected_x)
        np.testing.assert_equal(row[3], expected_y)
        assert row[4] == binding.color
        assert np.isnan(row[3]).any()


def test_legacy_project_native_fields_do_not_reactivate_wwt_policy(
    qapp, qtbot, tmp_path, monkeypatch,
):
    window, state = _load_rack_initial_view(qapp, qtbot, tmp_path, monkeypatch)
    legacy_payload = state.to_dict()
    legacy_payload["axis_opts"] = {
        **legacy_payload["axis_opts"],
        "native_ticks": {
            "x": {"major": 20.0, "grid": 10.0},
            "y": {"legacy-axis": {"lo": -1500.0, "hi": 1500.0}},
        },
    }
    legacy_payload["x_viewport_intent"] = {
        "source": "wwt_native",
        "initial_range": [-100.0, 100.0],
        "home_range": [-100.0, 100.0],
    }
    legacy_state = ViewState.from_dict(legacy_payload)
    assert legacy_state.checked == state.checked
    assert legacy_state.xlim == (wwt.SFNS_NATIVE_X_LO, wwt.SFNS_NATIVE_X_HI)
    window.view_manager.views[window.view_manager.active] = legacy_state

    window._apply_active_view(window.view_manager.active)
    qapp.processEvents()

    assert not hasattr(
        window.canvas_time._tick_density_controller, "native_tick_policy",
    )
    assert window.canvas_time.axes_list[0].get_xlim() == (
        wwt.SFNS_NATIVE_X_LO, wwt.SFNS_NATIVE_X_HI,
    )


def test_wwt_ordinary_replot_preserves_imported_viewport(qapp, qtbot, tmp_path, monkeypatch):
    window, _ = _load_rack_initial_view(qapp, qtbot, tmp_path, monkeypatch)
    canvas = window.canvas_time
    # Model the user's zoom after importing the WWT View. These deliberately
    # non-round limits also exercise ordinary refresh outside View restore.
    canvas.axes_list[0].set_ylim(-7.123, 12.875)
    expected_x = canvas.get_visible_xlim()
    expected_y = [handle.get_ylim() for handle in canvas.axes_list]
    for _ in range(2):
        window.plot_time()
        qapp.processEvents()
        assert canvas.get_visible_xlim() == expected_x
        assert [handle.get_ylim() for handle in canvas.axes_list] == expected_y


def test_wwt_restore_keeps_progress_writes_outside_suppressed_canvas(
    qapp, qtbot, tmp_path, monkeypatch,
):
    from mf4_analyzer.ui.main_window import MainWindow

    observed = []
    begin = MainWindow._begin_compute_progress

    def record(window, *args, **kwargs):
        observed.append(window.canvas_time.updatesEnabled())
        return begin(window, *args, **kwargs)

    monkeypatch.setattr(MainWindow, "_begin_compute_progress", record)
    window, _ = _load_rack_initial_view(qapp, qtbot, tmp_path, monkeypatch)
    assert window.canvas_time.axes_list
    assert observed and all(observed)


def test_record_axis_readouts_and_pin_survive_project_reopen(
    qapp, qtbot, tmp_path, monkeypatch,
):
    from tests.ui.test_custom_x_cursor_contract import _emit_dual, _emit_single
    from tests.ui.test_wwt_record_only_plot import _load_wwt_and_plot, _window

    path = wwt.record_only_clipped_initial_view(tmp_path / "record.wwt")
    project = tmp_path / "record.tlproj"
    for reopen in (False, True):
        window = _window(qapp, qtbot)
        if reopen:
            window.open_project(project)
            wait_for_imports(window)
        else:
            _load_wwt_and_plot(window, monkeypatch, path)
        qapp.processEvents()
        stack = window.chart_stack
        canvas = window.canvas_time
        assert canvas.axes_list[0].get_xlabel() == "Symmetry X [Nm]"
        assert canvas.get_visible_xlim() == (-2.5, 2.5)
        stack.set_cursor_mode_for_canvas(canvas, "single")
        header, rows = _emit_single(canvas, .2)
        assert "X=0.2 Nm" in header
        assert "X=0.2 Nm" in stack._pill.primary_text()
        assert len(rows) == 2
        np.testing.assert_allclose(
            sorted(row.branches[0].current_value for row in rows),
            [0.2 + 15.4 / 6, 15.6 - 15.4 / 6], atol=1e-5,
        )
        stack.set_cursor_mode_for_canvas(canvas, "dual")
        header, _, rows = _emit_dual(canvas, .2, .8)
        for text in (header, stack._pill.primary_text()):
            assert "A=0.2 Nm" in text and "B=0.8 Nm" in text
            assert "ΔX=0.6 Nm" in text and "ΔT" not in text and "Hz" not in text
        assert len(rows) == 2 and all(row.x_unit == "Nm" for row in rows)
        if not reopen:
            stack._pinned_cursors.pin_live_readout(canvas)
            qapp.processEvents()
        pin, = stack.pinned_cursors_for_canvas(canvas).records
        assert (pin.domain, pin.ax, pin.bx, pin.x_unit) == ("channel", .2, .8, "")
        assert pin.axis_identity is None
        pill, = stack._pinned_cursors.pills_for(canvas)
        assert "A=0.2 Nm" in pill.primary_text() and "B=0.8 Nm" in pill.primary_text()
        if not reopen:
            assert window.save_project(project)
        window._project_dirty.mark_saved()


def test_mixed_axis_samples_each_row_and_reclassifies_visible_bindings(
    qapp, qtbot, tmp_path, monkeypatch,
):
    from tests.ui.test_custom_x_cursor_contract import _emit_dual, _emit_single
    from tests.ui.test_wwt_record_only_plot import _load_wwt_and_plot, _window

    window = _window(qapp, qtbot)
    _load_wwt_and_plot(window, monkeypatch, wwt.record_only_clipped_initial_view(
        tmp_path / "mixed.wwt",
    ))
    canvas = window.canvas_time
    stack = window.chart_stack
    state = window.view_manager.get(window.view_manager.active)
    fid = state.curve_bindings[0].y_ref.fid
    window.navigator.set_checked_channels([(fid, wwt.CHAN_Y)])
    window.channel_list.channels_changed.emit()
    for mode in ("overlay", "subplot"):
        stack.set_plot_mode(mode)
        window.plot_time()
        qapp.processEvents()
        ctx = canvas._cursor.x_axis_context
        assert (ctx.mode, ctx.unit) == ("mixed", "")
        stack.set_cursor_mode_for_canvas(canvas, "single")
        header, channels = _emit_single(canvas, .03)
        assert "X=0.03</span>" in header
        assert len(channels) == 3
        assert sum(bool(row.branches) for row in channels) == 2
        time_channel, = [row for row in channels if not row.branches]
        expected = np.linspace(wwt.CHAN_Y_LO, wwt.CHAN_Y_HI, wwt.CHANNEL_N)
        np.testing.assert_allclose(time_channel.current_value, expected[30], atol=1e-5)
        stack.set_cursor_mode_for_canvas(canvas, "dual")
        header, _, rows = _emit_dual(canvas, .01, .10)
        assert "A=0.01</span>" in header and "B=0.1</span>" in header
        assert all(token not in header for token in ("ΔX", "ΔT", "Hz"))
        assert len(rows) == 3
        time_row, = [row for row in rows if row.mode == "time"]
        np.testing.assert_allclose(time_row.delta, expected[100] - expected[10], atol=1e-5)
        np.testing.assert_allclose(time_row.avg, expected[10:101].mean(), atol=1e-5)
        sample = canvas._cursor.evaluate_dual_cursor_sample(.01, .10)
        assert sample.binding_x_unit == ""
        assert len(sample.channels) == 3

    mixed_key = canvas._selection_context_key
    for binding in state.curve_bindings:
        window._on_record_curve_visibility_toggled(state.view_id, binding.binding_id, False)
    assert canvas._selection_context_key != mixed_key
    header, _, _ = _emit_dual(canvas, .01, .1)
    assert "ΔT=0.0900s" in header and "1/ΔT=" in header
    window._on_record_curve_visibility_toggled(state.view_id, binding.binding_id, True)
    assert canvas._cursor.x_axis_context.mode == "mixed"
    window.navigator.set_checked_channels([])
    window.channel_list.channels_changed.emit()
    window.plot_time()
    assert canvas._cursor.x_axis_context.mode == "physical"
    window._on_record_curve_visibility_toggled(state.view_id, binding.binding_id, False)
    assert canvas._cursor.x_axis_context is None
    assert canvas._selection_context_key is None
    assert id(canvas) not in window._last_time_render_context_by_canvas
    window._project_dirty.mark_saved()


def test_record_and_time_readouts_are_owned_by_their_panes(
    qapp, qtbot, tmp_path, monkeypatch,
):
    from tests.ui.test_custom_x_cursor_contract import _emit_dual
    from tests.ui.test_wwt_record_only_plot import _load_wwt_and_plot, _window

    window = _window(qapp, qtbot)
    _load_wwt_and_plot(window, monkeypatch, wwt.record_only_clipped_initial_view(
        tmp_path / "split.wwt",
    ))
    manager = window.view_manager
    partner = manager.new_view(activate=False)
    fid = manager.get(manager.active).curve_bindings[0].y_ref.fid
    manager.get(partner).attached_file_ids = [fid]
    manager.get(partner).checked = [(fid, wwt.CHAN_Y)]
    manager.set_split(partner)
    qapp.processEvents()
    stack = window.chart_stack
    left, right = window.canvas_time, window._canvas_for_view_index(partner)
    for card in (stack._secondary_card, stack._time_card):
        stack.set_focused_card(card)
        for canvas, expected in ((left, "ΔX=0.6 Nm"), (right, "ΔT=0.6000s")):
            stack.set_cursor_mode_for_canvas(canvas, "dual")
            header, _, _ = _emit_dual(canvas, .2, .8)
            assert expected in header
            assert expected in stack._pill_for_canvas(canvas).primary_text()
    window._project_dirty.mark_saved()


def test_conflicting_record_unit_keeps_title_and_numeric_pin(qapp, qtbot, tmp_path, monkeypatch):
    from dataclasses import replace
    from tests.ui.test_custom_x_cursor_contract import _emit_dual
    from tests.ui.test_wwt_record_only_plot import _load_wwt_and_plot, _window

    encode = wwt.write_wwt_bytes

    def conflicting_record(records, windows):
        records = list(records)
        records[4] = replace(records[4], unit="kN")
        return encode(records, windows)

    monkeypatch.setattr(wwt, "write_wwt_bytes", conflicting_record)
    window = _window(qapp, qtbot)
    _load_wwt_and_plot(window, monkeypatch, wwt.record_only_clipped_initial_view(
        tmp_path / "conflict.wwt",
    ))
    canvas = window.canvas_time
    stack = window.chart_stack
    assert canvas.axes_list[0].get_xlabel() == "Symmetry X [Nm]"
    stack.set_cursor_mode_for_canvas(canvas, "single")
    canvas._cursor.sync_single_cursor_line(.2)
    canvas._emit_single_cursor_html(.2)
    qapp.processEvents()
    assert "X=0.2</span>" in stack._pill.primary_text()
    stack._pinned_cursors.pin_live_readout(canvas)
    qapp.processEvents()
    pill, = stack._pinned_cursors.pills_for(canvas)
    assert "X=0.2</span>" in pill.primary_text()
    stack.set_cursor_mode_for_canvas(canvas, "dual")
    header, _, rows = _emit_dual(canvas, .2, .8)
    assert "ΔX=0.6</span>" in header
    assert all(unit not in header for unit in ("Nm", "kN", "ΔT", "Hz"))
    assert all(not row.x_unit for row in rows)
    window._project_dirty.mark_saved()
