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
        # The visible text is elided to the width the dialog happens to have.
        assert c.store.load_warning and dialog.load_warning.full_text() == c.store.load_warning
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


def test_applied_ranges_on_a_second_amplitude(host, qapp):
    """Fixed holds, automatic follows the data, unrecorded keeps the View."""
    w, c, state = host
    fid = _fid(w)

    def drawn():
        qapp.processEvents()
        w.canvas_time.settle_view_restore()
        (lo, hi), = [v for k, v in w.canvas_time.get_visible_ylims().items() if "speed" in str(k)]
        return lo, hi

    base = replace(c.store.get("a"), x=TemplateXAxis(), keep=KeepFlags(True, False, True, True))
    old = (-1234., 1234.)
    for scale in (1., 50.):
        w.files[fid].data["speed"] *= scale
        values = w.files[fid].data["speed"]
        low, high = float(values.min()), float(values.max())
        for row, expected in ((TemplateChannel("speed", y=(-3., 7.)), (-3., 7.)),
                              (TemplateChannel("speed", y_auto=True), None),
                              (TemplateChannel("speed"), old)):
            keep = replace(base.keep, y=row.y is not None or row.y_auto)
            assert c.commit([replace(base, channels=(row,), keep=keep)], None)
            w.navigator.set_checked_channels([(fid, "speed")])
            w.navigator.channels_changed.emit()
            qapp.processEvents()
            for key in list(w.canvas_time.get_visible_ylims()):
                w.canvas_time.restore_visible_ylims({key: old})
            w._capture_focused_view()
            assert c.apply("a")
            shown = drawn()
            if expected:
                assert shown == pytest.approx(expected)
            else:
                span = high - low
                assert low - span <= shown[0] <= low and high <= shown[1] <= high + span


@pytest.mark.parametrize("field", ["y", "filter"])
def test_edited_template_redraws_its_curves_on_the_next_apply(host, qapp, field):
    w, c, state = host
    template = c.store.get("a")
    # With the original shown, the preview draws that one and ignores the filter.
    template = replace(template, filter=dict(template.filter, show_original=False))
    assert c.commit([template], None)
    assert c.apply("a")
    qapp.processEvents()
    drawn = c.previews.get("a")
    if field == "y":
        edited = replace(template, keep=replace(template.keep, y=True), channels=tuple(
            replace(row, y=None, y_auto=True) for row in template.channels))
    else:
        spec = dict(template.filter["spec"], cutoff=1.)
        edited = replace(template, filter=dict(template.filter, spec=spec))
    assert c.commit([edited], None)
    c.previews.put("a", replace(drawn, stale=True))
    assert c.previews.get("a").stale
    before = c.previews.get("a")
    state.ylims = {key: (-1234., 1234.) for key in state.ylims}
    c.refresh()
    qapp.processEvents()
    assert c.apply("a")
    qapp.processEvents()
    fresh = c.previews.get("a")
    assert fresh and not fresh.stale and len(fresh.curves) == len(before.curves)
    assert fresh.curves != before.curves or field == "y"
    if field == "y":
        assert (-1234., 1234.) not in state.ylims.values()
    assert not compare(state, c._projection(edited, state)).differences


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


@pytest.fixture
def other_window(host, tmp_path):
    """A second TraceLab process sharing the template library of the host window."""
    from PyQt5.QtCore import QSettings
    from mf4_analyzer.ui.view_template_store import ViewTemplateStore

    w, c, _ = host
    path = str(tmp_path / "shared.ini")
    rows = c.store.list()
    c.store = ViewTemplateStore(QSettings(path, QSettings.IniFormat))
    assert c.commit(rows, None)
    return ViewTemplateStore(QSettings(path, QSettings.IniFormat))


def _elsewhere(store, *rows):
    store.reload()
    ids = {row.id for row in rows}
    store.commit_snapshot([*(t for t in store.list() if t.id not in ids), *rows], store.default_id)


def test_menu_auto_switch_and_clear_persist_without_applying(host, other_window, qtbot, qapp, monkeypatch):
    from PyQt5.QtCore import Qt

    w, c, state = host
    other = ViewTemplate("b", "台架", (TemplateChannel("missing"),), CHANNELS_ONLY)
    assert c.commit([c.store.get("a"), other], "b")
    before = state.to_dict()
    messages = []
    monkeypatch.setattr(w, "toast", lambda text, *a, **kw: messages.append(text))

    def toggle(checked):
        c.bar.menu_button.click()
        menu = qapp.activePopupWidget()
        check = menu.rows.indexWidget(menu.rows.model().index(0, 0))
        assert check.isChecked() == checked
        qtbot.mouseClick(check, Qt.LeftButton)
        other_window.reload()
        assert state.to_dict() == before
        return other_window.default_id

    assert toggle(False) == "a"
    assert "台架" in messages[-1] and "动力" in messages[-1]
    assert c.undo() and c.store.default_id == "b"
    assert toggle(False) == "a"
    assert toggle(True) is None


def test_menu_auto_rejects_a_stale_library(host, other_window, qapp):
    _, c, _ = host
    c.show_menu()
    menu = qapp.activePopupWidget()
    _elsewhere(other_window, replace(c.store.get("a"), name="已修改"))
    menu.rows.indexWidget(menu.rows.model().index(0, 0)).click()
    assert c.store.default_id is None and c.store.get("a").name == "已修改"


def test_commands_keep_templates_saved_by_another_window(host, other_window, qapp):
    w, c, state = host
    assert c.apply("a")
    _elsewhere(other_window, ViewTemplate("b", "台架", (TemplateChannel("speed"),), CHANNELS_ONLY))
    w.navigator.set_checked_channels([(_fid(w), "speed"), (_fid(w), "torque")])
    w.navigator.channels_changed.emit()
    qapp.processEvents()
    assert c.update()
    assert len(c.store.get("a").channels) == 2
    other_window.reload()
    assert {t.name for t in other_window.list()} == {"动力", "台架"}
    # An undo must not roll back what the other window saves afterwards.
    _elsewhere(other_window, ViewTemplate("d", "又一个", (TemplateChannel("speed"),), CHANNELS_ONLY))
    assert not c.undo()
    assert {t.id for t in c.store.list()} == {"a", "b", "d"}


def test_manager_save_merges_with_another_window(host, other_window, monkeypatch):
    from mf4_analyzer.ui.widgets.view_template_manager import ViewTemplateManagerDialog

    w, c, _ = host

    def edit(dialog):
        dialog.name_edit.setText("本窗口")
        _elsewhere(other_window, ViewTemplate("b", "本窗口", (TemplateChannel("speed"),), CHANNELS_ONLY))
        dialog.btn_save.click()
        assert not dialog.result() and dialog.is_dirty()  # the draft survives a name clash
        dialog.name_edit.setText("改名后")
        dialog.btn_save.click()
        return dialog.result()

    monkeypatch.setattr(ViewTemplateManagerDialog, "exec_", edit)
    c.manage()
    other_window.reload()
    assert {t.id: t.name for t in other_window.list()} == {"a": "改名后", "b": "本窗口"}


def test_replacing_a_template_keeps_learned_names_and_can_be_undone(host, monkeypatch):
    from mf4_analyzer.ui.widgets.view_template_dialogs import ViewTemplateSaveDialog

    w, c, state = host
    fid = _fid(w)
    old = ViewTemplate("b", "台架", (
        TemplateChannel("SteerTrq", "Nm", ("torque", "Trq")), TemplateChannel("gone", also=("speed",)),
    ), CHANNELS_ONLY)
    assert c.commit([c.store.get("a"), old], "b")
    link = {"id": "a", "name": "动力"}
    state.template_link = dict(link)
    shape = c.previews.get("b")

    def accept(dialog):
        dialog.name_edit.setText("台架")
        return True

    monkeypatch.setattr(ViewTemplateSaveDialog, "exec_", accept)
    assert c.save()
    saved = c.store.get("b")
    assert [(row.name, row.also) for row in saved.channels] == [("SteerTrq", ("torque", "Trq"))]
    assert saved.keep == KeepFlags() and c.store.default_id == "b"
    assert state.template_link["id"] == "b" and state.checked == [(fid, "torque")]
    assert [curve.name for curve in c.previews.get("b").curves] == ["SteerTrq"]
    c.refresh()
    assert c.bar.status_button.text() == "✓ 一致"
    assert c.undo()
    assert replace(c.store.get("b"), updated_at="") == replace(old, created_at=saved.created_at)
    assert state.template_link == link and c.previews.get("b") == shape


def test_undo_waits_for_the_time_page_and_the_edited_view(host, qapp, monkeypatch):
    w, c, state = host
    before = state.to_dict()
    shown = []
    monkeypatch.setattr(w, "toast", lambda text, level="info", actions=(), **k: shown.append((text, actions)))
    assert c.apply("a")
    w.chart_stack.set_mode("fft")
    assert not c.undo()
    assert shown[-1][0] == "请先切回时域，再撤销" and shown[-1][1]
    w.chart_stack.set_mode("time")
    w._on_view_new()
    qapp.processEvents()
    assert not c.undo()
    assert shown[-1][0] == f"请先切回“{state.name}”，再撤销"
    w._switch_view(0)
    qapp.processEvents()
    shown[-1][1][0][1]()  # the repeated toast still offers a working 撤销
    assert {k: v for k, v in state.to_dict().items() if k not in ("xlim", "ylims")} == {
        k: v for k, v in before.items() if k not in ("xlim", "ylims")}


def test_update_with_only_missing_channels_changes_nothing(host, monkeypatch):
    w, c, state = host
    t = ViewTemplate("b", "缺失", (TemplateChannel("speed"), TemplateChannel("T")), CHANNELS_ONLY)
    assert c.commit([t], None) and c.apply("b")
    stored, shape = c.store.get("b"), c.previews.get("b")
    shown = []
    monkeypatch.setattr(w, "toast", lambda text, *a, **k: shown.append(text))
    c.update()
    assert shown == ["“缺失”没有可更新的内容"]
    assert c.store.get("b") == stored and c.previews.get("b") == shape


def test_replacing_from_the_popup_goes_on_with_the_next_missing_channel(host, monkeypatch):
    from mf4_analyzer.ui.widgets.view_template_popups import ViewTemplateStatusPopup

    w, c, state = host
    popups = []
    monkeypatch.setattr(ViewTemplateStatusPopup, "popup", lambda popup, anchor: popups.append(popup))
    t = ViewTemplate("b", "改名", (TemplateChannel("T"), TemplateChannel("S")), CHANNELS_ONLY)
    assert c.commit([t], None)
    state.template_link = {"id": "b", "name": "改名"}
    c.show_status()
    popups[0].replacements[0].chosen.emit("torque")
    assert len(popups) == 2 and len(popups[1].replacements) == 1
    popups[1].replacements[0].chosen.emit("speed")
    assert len(popups) == 2
    assert {row.name: row.also for row in c.store.get("b").channels} == {"T": ("torque",), "S": ("speed",)}
    assert {name for _, name in state.checked} == {"torque", "speed"}


def test_alignment_survives_template_commands_and_blocks_stale_undo(
    host, loaded_csv, tmp_path, monkeypatch, qapp,
):
    import shutil

    from mf4_analyzer.ui.view_template_store import template_dict
    from tests._helpers.import_tasks import wait_for_imports
    from tests.ui.test_view_channel_scope import _use_save_dialog

    w, c, state = host
    second = tmp_path / "other.csv"
    shutil.copyfile(loaded_csv, second)
    w.load_file(str(second))
    wait_for_imports(w)
    a, b = w.files
    w.navigator.set_checked_channels([(a, "torque"), (b, "torque")])
    w.navigator.channels_changed.emit()
    state.time_alignment = {"reference": a, "shifts": {b: -0.05}}
    w.plot_time()
    qapp.processEvents()
    expected = {"reference": a, "shifts": {b: -0.05}}
    assert c.apply("a")
    assert state.time_alignment == expected
    assert c.undo()
    assert state.time_alignment == expected
    _use_save_dialog(monkeypatch, ("另存", True))
    assert c.save()
    saved, = (template for template in c.store.list() if template.name == "另存")
    assert "time_alignment" not in template_dict(saved)
    assert state.time_alignment == expected
    assert c.apply(saved.id)
    state.time_alignment = {"reference": a, "shifts": {b: 0.01}}
    assert not c.undo()
    assert state.time_alignment["shifts"][b] == 0.01
