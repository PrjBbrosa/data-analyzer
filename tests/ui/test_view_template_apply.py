"""Exercise real focused controls, replot, and undo through MainWindow."""
from dataclasses import replace

import pytest

from mf4_analyzer.ui.plot_risk import PlotRiskLevel
from mf4_analyzer.ui.view_template import (
    CHANNELS_ONLY, KeepFlags, TemplateChannel, TemplateLayout, TemplateXAxis,
    ViewTemplate, compare, project_template,
)
from mf4_analyzer.ui.view_state import default_time_filter
from tests.ui.test_view_channel_scope import _loaded_window, _fid


@pytest.fixture
def host(qtbot, qapp, loaded_csv):
    w = _loaded_window(qtbot, qapp, loaded_csv)
    w.navigator.set_checked_channels([(_fid(w), "torque")])
    w.navigator.channels_changed.emit()
    qapp.processEvents()  # let the full-span overview synchronize the time fields
    w._capture_focused_view()
    cfg = default_time_filter()
    cfg["enabled"] = True
    cfg["spec"]["cutoff"] = 10.0
    template = ViewTemplate(
        "a", "动力", (TemplateChannel("speed"),), KeepFlags(),
        TemplateXAxis(mode="channel", name="torque", label="扭矩"),
        cfg, TemplateLayout("overlay"),
    )
    c = w._view_templates
    assert c.commit([template], None)
    return w, c, w.view_manager.get(0)


def test_apply_once_and_restore_snapshot(host, monkeypatch, qapp):
    w, c, state = host
    original = state.to_dict()
    plot = w._plot_time_on_canvas
    calls = []

    def count(*args, **kwargs):
        calls.append(args)
        return plot(*args, **kwargs)

    monkeypatch.setattr(w, "_plot_time_on_canvas", count)
    assert c.apply("a")
    qapp.processEvents()
    assert len(calls) == 1
    assert state.checked == [(_fid(w), "speed")]
    assert state.plot_mode == "overlay"
    assert state.time_filter["enabled"]
    assert w._custom_xaxis_spec.channel == "torque"
    assert w._custom_xaxis_spec.label == "扭矩"
    assert state.template_link == {"id": "a", "name": "动力"}
    projection = project_template(c.store.get("a"), state.attached_file_ids, w.files)
    assert not compare(w._snapshot_focused_view_readonly(), projection).differences
    assert c.undo()
    assert state.to_dict() == original
    assert w._snapshot_focused_view_readonly().to_dict() == original


def test_confirm_once_and_busy_declines(host, monkeypatch):
    w, c, state = host
    before = state.to_dict()
    with w._time_render_scope():
        assert not c.apply("a")
    assert state.to_dict() == before
    calls = []
    estimate = w._estimate_current_time_overlay_risk

    def danger(*args, **kwargs):
        assert args[0] == "overlay" and kwargs["time_filter"]["enabled"]
        return replace(estimate(*args, **kwargs), level=PlotRiskLevel.DANGER)

    monkeypatch.setattr(w, "_estimate_current_time_overlay_risk", danger)
    monkeypatch.setattr(w, "_confirm_overlay_risk", lambda risk: calls.append(risk) or True)
    assert c.apply("a")
    assert len(calls) == 1


def test_stale_undo_and_deleted_template_leave_plot_alone(host):
    w, c, state = host
    assert c.apply("a")
    saved = state.to_dict()
    assert c.commit([], None)
    assert state.to_dict() == saved
    state.name = "编辑后"
    assert not c.undo()
    assert state.name == "编辑后"


def test_partial_match_replace_only_missing_and_undo(host):
    w, c, state = host
    t = ViewTemplate("b", "缺失", (TemplateChannel("speed"), TemplateChannel("T")), CHANNELS_ONLY)
    assert c.commit([t], None)
    assert c.apply("b")
    before = state.to_dict()
    missing, = project_template(t, state.attached_file_ids, w.files).missing
    assert c.replace_missing(missing, "torque")
    assert set(state.checked) == {(_fid(w), "speed"), (_fid(w), "torque")}
    assert c.store.get("b").channels[1].also == ("torque",)
    assert c.undo()
    assert state.to_dict() == before
    assert not c.store.get("b").channels[1].also


@pytest.mark.parametrize("shared", [True, False])
def test_replace_missing_applies_only_replacement_axis_and_range(host, qapp, monkeypatch, shared):
    from unittest.mock import Mock

    w, c, state = host
    template = ViewTemplate(
        "b", "带范围", (TemplateChannel("speed", y=(-1200., 1200.)),
                     TemplateChannel("T", y=(-50., 1350.))),
        KeepFlags(False, False, True, True),
        layout=TemplateLayout("overlay", (("speed", "T"),) if shared else ()),
    )
    assert c.commit([template], None) and c.apply("b")
    qapp.processEvents()
    if not shared:
        # A second full apply would discard this independent zoom.
        w.canvas_time.axes_list[0].set_ylim(-900., 1000.)
        w.canvas_time.visible_range_changed.emit()
        qapp.processEvents()
    before = w._snapshot_focused_view_readonly().to_dict()
    plot = Mock(wraps=w._plot_time_on_canvas)
    monkeypatch.setattr(w, "_plot_time_on_canvas", plot)
    missing, = project_template(template, state.attached_file_ids, w.files).missing
    assert c.replace_missing(missing, "torque")
    qapp.processEvents()
    assert plot.call_count == 1
    axes = w.canvas_time.axes_list
    if shared:
        assert len(axes) == 1
        assert axes[0].get_ylim() == pytest.approx((-1200., 1350.))
        assert "一致" in c.bar.status_button.text()
    else:
        assert sorted(tuple(a.get_ylim()) for a in axes) == [(-900., 1000.), (-50., 1350.)]
    assert c.undo()
    qapp.processEvents()
    assert w._snapshot_focused_view_readonly().to_dict() == before
    assert not c.store.get("b").channels[1].also


def test_secondary_apply_and_update_leave_primary_unchanged(host, qapp):
    w, c, primary = host
    index = w.view_manager.duplicate(0)
    w._switch_view(0)
    w.view_manager.set_split(index)
    w.chart_stack.set_focused_card(w.chart_stack._secondary_card)
    qapp.processEvents()
    frozen = primary.to_dict()
    secondary = w.view_manager.get(index)
    assert c.apply("a")
    qapp.processEvents()
    assert "一致" in c.bar.status_button.text()
    assert secondary.template_link["id"] == "a"
    assert secondary.checked == [(_fid(w), "speed")]
    assert w._custom_xaxis_spec.channel == "torque"
    w.navigator.set_checked_channels([(_fid(w), "torque")])
    w.navigator.channels_changed.emit()
    qapp.processEvents()
    assert "不同" in c.bar.status_button.text()
    saved = secondary.to_dict()
    assert c.update()
    assert c.store.get("a").channels[0].name == "torque"
    assert c.undo()
    assert c.store.get("a").channels[0].name == "speed"
    assert secondary.to_dict() == saved
    assert primary.to_dict() == frozen


def test_danger_confirmation_rechecks_target_after_focus_change(host, monkeypatch):
    w, c, state = host
    index = w.view_manager.new_view(activate=False)
    before = state.to_dict()

    def change_focus(target):
        w._switch_view(index)
        return True

    monkeypatch.setattr(c, "confirm_risk", change_focus)
    assert not c.apply("a")
    assert state.to_dict() == before
    assert w.view_manager.get(index).template_link is None


def test_undo_after_zoom_and_stale_action_does_not_undo_next_apply(host, qapp):
    w, c, state = host
    t = ViewTemplate("b", "通道", (TemplateChannel("speed"),), CHANNELS_ONLY)
    assert c.commit([t], None)
    w.canvas_time.restore_visible_xlim((0.2, 0.6))
    qapp.processEvents()
    assert c.apply("b")
    qapp.processEvents()
    assert w.canvas_time.get_visible_xlim() == pytest.approx((0.2, 0.6))
    old = c._undo
    assert c.restore()
    assert not c.undo(old)
    w.canvas_time.restore_visible_xlim((0.3, 0.5))
    qapp.processEvents()
    assert c.undo()
    assert state.xlim == pytest.approx((0.2, 0.6))


def test_alias_write_failure_keeps_both_view_and_template(host, monkeypatch):
    w, c, state = host
    t = ViewTemplate("b", "缺失", (TemplateChannel("speed"), TemplateChannel("T")), CHANNELS_ONLY)
    assert c.commit([t], None)
    assert c.apply("b")
    before = state.to_dict()
    missing, = project_template(t, state.attached_file_ids, w.files).missing

    def fail(*args):
        raise OSError("cannot write")

    monkeypatch.setattr(c.store, "commit_snapshot", fail)
    assert not c.replace_missing(missing, "torque")
    assert state.to_dict() == before
    assert not c.store.get("b").channels[1].also


def test_reopen_after_undo_preserves_project_and_link(host, tmp_path, qapp):
    from tests._helpers.import_tasks import wait_for_imports

    w, c, state = host
    assert c.apply("a")
    qapp.processEvents()
    path = tmp_path / "linked.tlproj"
    assert w.save_project(path)
    before = state.to_dict()
    assert c.commit([*c.store.list(), ViewTemplate(
        "b", "通道", (TemplateChannel("torque"),), CHANNELS_ONLY,
    )], None)
    assert c.apply("b")
    assert c.undo()
    qapp.processEvents()
    assert w._snapshot_focused_view_readonly().to_dict() == before
    assert not w._project_session_is_dirty()
    w.open_project(path)
    wait_for_imports(w)
    qapp.processEvents()
    assert w.view_manager.get(0).template_link == {"id": "a", "name": "动力"}
    assert "一致" in c.bar.status_button.text()
    assert not w._project_session_is_dirty()


def test_y_limits_after_filter_render_and_zoom_update_status(host, qapp):
    w, c, state = host
    template = replace(
        c.store.get("a"), keep=KeepFlags(y=True),
        channels=(TemplateChannel("speed", y=(-1333.25, 1222.75)),),
    )
    assert c.commit([template], None)
    assert c.apply("a")
    qapp.processEvents()
    handle = w.canvas_time.axes_list[0]
    assert handle.get_ylim() == pytest.approx((-1333.25, 1222.75))
    assert "一致" in c.bar.status_button.text()
    handle.set_ylim(-1000, 1000)
    w.canvas_time.visible_range_changed.emit()
    qapp.processEvents()
    assert "1 处不同" == c.bar.status_button.text()
    assert c.restore()
    qapp.processEvents()
    assert "一致" in c.bar.status_button.text()


def test_undo_rejects_reused_view_id_and_later_notes(host):
    w, c, state = host
    assert c.apply("a")
    w.canvas_time.restore_remarks([{"source": [_fid(w), "speed"], "x": 50, "y": 0}])
    assert w.canvas_time.snapshot_remarks()
    assert not c.undo()
    assert w.canvas_time.snapshot_remarks()
    assert c.apply("a")
    replacement = replace(state)
    w.view_manager.views[0] = replacement
    assert not c.undo()
    assert replacement.template_link == {"id": "a", "name": "动力"}


def test_upgrading_legacy_template_through_manager_survives_reopen(host, tmp_path, monkeypatch):
    import json
    from PyQt5.QtCore import QSettings
    from mf4_analyzer.ui.view_template_store import ViewTemplateStore
    from mf4_analyzer.ui.widgets.view_template_manager import ViewTemplateManagerDialog

    w, c, state = host
    settings = QSettings(str(tmp_path / "legacy.ini"), QSettings.IniFormat)
    original = json.dumps([{
        "schema_version": 2, "config_id": "legacy", "name": "旧配置" * 30,
        "created_at": "old", "updated_at": "old",
        "channel_names": ["torque", "speed", "absent"],
        "channel_unit_hints": {"torque": "u" * 33},
    }, {"broken": True}])
    settings.setValue(ViewTemplateStore.LEGACY_KEY, original)
    c.store = ViewTemplateStore(settings)
    previous = c.store.get("legacy")
    before = state.to_dict()

    def edit(dialog):
        subtitle = dialog.load_warning
        assert c.store.load_warning and c.store.load_warning in subtitle.text()
        for key in ("x", "filter", "layout", "y"):
            dialog.checks[key].click()
            assert dialog.checks[key].isChecked()
        assert not settings.contains(ViewTemplateStore.SETTINGS_KEY)
        dialog.btn_save.click()
        return dialog.result()

    monkeypatch.setattr(ViewTemplateManagerDialog, "exec_", edit)
    c.manage()
    reopened = ViewTemplateStore(settings)
    saved = reopened.get("legacy")
    assert saved.keep == KeepFlags(y=True)
    assert saved.name == previous.name and saved.created_at == "old"
    assert saved.channels[0].y is not None
    assert replace(saved.channels[0], y=None) == previous.channels[0]
    assert saved.channels[1:] == previous.channels[1:]
    assert reopened.load_warning == c.store.load_warning
    assert settings.value(ViewTemplateStore.LEGACY_KEY) == original
    assert state.to_dict() == before


def test_preview_fill_only_improves_coverage_and_update_undo_restores(host, qapp):
    w, c, state = host
    template = c.store.get("a")
    assert c.apply("a")
    qapp.processEvents()
    original = c.previews.get("a")
    assert original.x == ("channel", "torque")
    assert [curve.name for curve in original.curves] == ["speed"]
    assert c.store.get("a") == template
    assert c.undo()
    assert c.apply("a")
    qapp.processEvents()
    assert c.previews.get("a") == original
    w.navigator.set_checked_channels([(_fid(w), "torque")])
    w.navigator.channels_changed.emit()
    qapp.processEvents()
    assert c.update()
    assert c.previews.get("a").curves[0].name == "torque"
    assert c.undo()
    # Undo of a library edit retains the store’s normal write timestamp.
    assert replace(c.store.get("a"), updated_at=template.updated_at) == template
    assert c.previews.get("a") == original


def test_partial_preview_gains_a_curve_on_replacement(host, qapp):
    w, c, _ = host
    template = replace(c.store.get("a"), channels=(TemplateChannel("speed"), TemplateChannel("T")))
    assert c.commit([template], None) and c.apply("a")
    qapp.processEvents()
    assert len(c.previews.get("a").curves) == 1
    missing, = c._projection(template, w.view_manager.get(0)).missing
    assert c.replace_missing(missing, "torque")
    qapp.processEvents()
    assert [curve.name for curve in c.previews.get("a").curves] == ["speed", "T"]
    assert c.undo()


def test_missing_status_can_fill_available_curve_with_a_layout_difference(host, qapp):
    w, c, state = host
    template = replace(c.store.get("a"), channels=(TemplateChannel("speed"), TemplateChannel("T")))
    assert c.commit([template], None) and c.apply("a")
    qapp.processEvents()
    c.previews.remove("a")
    state.plot_mode = "subplot"
    status = compare(state, c._projection(template, state))
    assert status.missing and status.differences
    c.refresh()
    assert [curve.name for curve in c.previews.get("a").curves] == ["speed"]


def test_partial_preview_waits_for_filtered_redraw(host, qapp):
    w, c, state = host
    template = c.store.get("a")
    template = replace(
        template, channels=(TemplateChannel("speed"), TemplateChannel("T")),
        filter=dict(template.filter, show_original=False),
    )
    assert c.commit([template], None) and c.apply("a")
    qapp.processEvents()
    filtered = c.previews.get("a")
    assert filtered and w.canvas_time._companion_source
    c.previews.remove("a")

    panel = w.inspector.filter_panel
    panel.set_enabled(False)
    w.inspector.time_ctx.btn_plot.click()
    qapp.processEvents()
    status = compare(state, c._projection(template, state))
    assert status.missing and not w.canvas_time._companion_source
    raw, _ = c._capture(state, state, template)
    assert raw.curves[0].points != filtered.curves[0].points
    c.refresh()
    assert c.previews.get("a") is None
    assert [d.field for d in status.differences] == ["filter"]
    panel.set_enabled(True)
    qapp.processEvents()
    assert not compare(state, c._projection(template, state)).differences
    assert c.previews.get("a") is None  # The canvas is still showing the original.
    w.inspector.time_ctx.btn_plot.click()
    qapp.processEvents()
    assert c.previews.get("a") == filtered


def test_partial_preview_requires_matching_y_limits(host, qapp):
    w, c, state = host
    template = replace(
        c.store.get("a"), keep=KeepFlags(y=True),
        channels=(TemplateChannel("speed", y=(-1200., 1200.)), TemplateChannel("T")),
    )
    assert c.commit([template], None) and c.apply("a")
    qapp.processEvents()
    c.previews.remove("a")
    w.canvas_time.axes_list[0].set_ylim(-300., 300.)
    w.canvas_time.visible_range_changed.emit()
    qapp.processEvents()
    status = compare(state, c._projection(template, state))
    assert status.missing and status.differences
    assert c.previews.get("a") is None
    assert [d.field for d in status.differences] == ["y"]
    assert c.restore()
    qapp.processEvents()
    assert c.previews.get("a")


def test_preview_write_failure_does_not_fail_save(host, monkeypatch, caplog):
    from mf4_analyzer.ui.widgets.view_template_dialogs import ViewTemplateSaveDialog

    w, c, state = host
    messages = []
    monkeypatch.setattr(w, "toast", lambda text, kind: messages.append(kind))

    def fail(*args):
        raise OSError("preview write failed")

    def accept(dialog):
        dialog.name_edit.setText("new")
        return True

    monkeypatch.setattr(c.previews, "put", fail)
    monkeypatch.setattr(ViewTemplateSaveDialog, "exec_", accept)
    assert c.save()
    assert c.store.get(state.template_link["id"]).name == "new"
    assert messages == ["success"]
    assert "preview write failed" in caplog.text
