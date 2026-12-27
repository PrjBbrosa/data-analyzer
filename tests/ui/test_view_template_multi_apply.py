"""Atomic time View creation with import ownership and stale-dialog checks."""
from dataclasses import replace

import pytest
from PyQt5.QtTest import QSignalSpy

from mf4_analyzer.ui.view_template import CHANNELS_ONLY, TemplateChannel, ViewTemplate, add_alias
from tests.ui.test_import_coordinator import _csv_file, _csv_result, _main_window
from tests.ui.test_import_registration_contract import _groups


@pytest.fixture
def setup(qtbot, monkeypatch, tmp_path):
    def broker(method, *args, **kwargs):
        return _groups() if method == "load_mat" else _csv_result()

    w, errors = _main_window(qtbot, monkeypatch, broker)
    w._start_import_paths([_csv_file(tmp_path / "a.csv"), tmp_path / "split.mat"])
    qtbot.waitUntil(lambda: not w._imports.busy)
    assert not errors
    c = w._view_templates
    template = ViewTemplate("t", "对比", (TemplateChannel("sig"), TemplateChannel("right")), CHANNELS_ONLY)
    assert c.commit([template], None)
    return w, c, c.creation, c.store.get(template.id)


def test_partial_file_selection_matches_after_save_and_update_without_limiting_multi_apply(
    qtbot, qapp, monkeypatch, tmp_path,
):
    from mf4_analyzer.ui.widgets.view_template_dialogs import ViewTemplateSaveDialog

    w, errors = _main_window(qtbot, monkeypatch, lambda *args, **kwargs: _csv_result())
    w._start_import_paths([_csv_file(tmp_path / f"run-{i}.csv") for i in range(7)])
    qtbot.waitUntil(lambda: not w._imports.busy)
    state = w.view_manager.get(0)
    assert not errors and len(state.attached_file_ids) == 7
    selection = [(state.attached_file_ids[2], "sig")]
    w.navigator.set_checked_channels(selection)
    w.navigator.channels_changed.emit()
    qapp.processEvents()
    w._capture_focused_view()
    c = w._view_templates

    def accept(dialog):
        dialog.name_edit.setText("单通道")
        return True

    monkeypatch.setattr(ViewTemplateSaveDialog, "exec_", accept)
    assert c.save()
    c.refresh()
    assert c.bar.status_button.text() == "✓ 一致"
    assert c.update()
    c.refresh()
    assert c.bar.status_button.text() == "✓ 一致" and state.checked == selection
    template = c.store.get(state.template_link["id"])
    assert len(c.creation.plan(template).targets) == 7
    plan = c.creation.plan(template, overlay=True)
    assert not c.creation.submit(plan)
    assert set(w.view_manager.get(w.view_manager.active).checked) == {(fid, "sig") for fid in w.files}
    assert state.checked == selection


def test_atomic_lazy_create_duplicate_skip_and_partial_undo(setup, monkeypatch):
    w, c, creation, template = setup
    vm = w.view_manager
    changes = QSignalSpy(vm.views_changed)
    plots = []
    render = w._render_view_to_canvas

    def record(index, *args, **kwargs):
        plots.append(index)
        return render(index, *args, **kwargs)

    monkeypatch.setattr(w, "_render_view_to_canvas", record)
    plan = creation.plan(template)
    assert len(plan.rows) == 2
    assert not creation.submit(plan)
    assert len(changes) == 1
    assert len(vm.views) == 3 and vm.active == 1
    assert plots == [1]
    a, left, right = w.files
    assert vm.get(1).attached_file_ids == [a]
    assert vm.get(2).attached_file_ids == [left, right]
    assert vm.get(2).checked == [(right, "right")]
    assert not creation.plan(template).targets
    vm.rename(2, "改过了")
    assert c.undo()
    assert [v.name for v in vm.views] == ["View 1", "改过了"]


def test_overlay_draft_undo_and_stale_undo(setup):
    w, c, creation, template = setup
    vm = w.view_manager
    plan = creation.plan(template, overlay=True)
    alias = add_alias(template, plan.rows[1].missing[0], "left")
    plan = creation.plan(alias, overlay=True)
    assert c.store.get("t") == template
    assert not creation.submit(plan)
    assert len(vm.views) == 2
    assert vm.get(1).plot_mode == "overlay"
    assert vm.get(1).checked == list(zip(w.files, ("sig", "left", "right")))
    assert c.store.get("t").channels[0].also == ("left",)
    assert c.undo()
    assert len(vm.views) == 1
    assert not c.store.get("t").channels[0].also


def test_capacity_stale_input_and_alias_write_failure_never_publish(setup, monkeypatch):
    w, c, creation, template = setup
    vm = w.view_manager
    changes = QSignalSpy(vm.views_changed)
    vm.max_views = 2
    assert creation.submit(creation.plan(template))
    vm.max_views = 3
    plan = creation.plan(template)
    assert c.commit([replace(template, name="新名字")], None)
    assert creation.submit(plan)
    plan = creation.plan(c.store.get("t"))
    alias = add_alias(plan.template, plan.rows[1].missing[0], "left")
    monkeypatch.setattr(c, "commit", lambda *a: False)
    assert creation.submit(creation.plan(alias))
    assert len(changes) == 0 and len(vm.views) == 1


def test_file_closed_after_preview_and_risk_cancellation(setup, monkeypatch):
    w, c, creation, template = setup
    vm = w.view_manager
    plan = creation.plan(template)
    monkeypatch.setattr(c, "confirm_risk", lambda state: False)
    assert creation.submit(plan)
    w._close(next(iter(w.files)), force=True)
    assert creation.submit(plan)
    assert len(creation.plan(template).rows) == 1
    assert len(vm.views) == 1


def test_reuse_blank_restores_original_id_and_contents(setup):
    w, c, creation, template = setup
    vm = w.view_manager
    w._on_view_new()
    original = vm.get(vm.active).to_dict()
    vm.max_views = 3
    assert not creation.submit(creation.plan(template))
    assert vm.get(1).view_id == original["view_id"]
    assert len(vm.views) == 3
    assert c.undo()
    assert len(vm.views) == 2
    assert vm.get(1).to_dict() == original


def test_deferred_activation_does_not_steal_focus(setup, monkeypatch, qapp):
    from mf4_analyzer.ui.main_window import view_activation

    w, c, creation, template = setup
    monkeypatch.setattr(view_activation, "defer_new_view_activation_after_pointer_release", lambda: True)
    assert not creation.submit(creation.plan(template))
    assert w.view_manager.active == 0
    w._switch_view(2)
    qapp.processEvents()
    assert w.view_manager.active == 2


def test_multi_dialog_previews_one_row_per_file_and_drafts_aliases(setup, qtbot, qapp):
    from PyQt5.QtWidgets import QCheckBox
    from mf4_analyzer.ui.widgets.view_template_multi import ViewTemplateMultiDialog
    from mf4_analyzer.ui.widgets.view_template_popups import ReplacementCombo

    w, c, creation, template = setup
    dialog = ViewTemplateMultiDialog(w, c.store.list, template.id, w.files, creation.plan, creation.submit)
    qtbot.addWidget(dialog)
    dialog.show()
    qapp.processEvents()
    assert len(dialog.scroll.widget().findChildren(QCheckBox)) == 2
    assert dialog.scroll.horizontalScrollBar().maximum() == 0
    assert dialog.create.isEnabled()
    dialog.mode.buttons()[1].click()
    assert len(dialog._plan.targets) == 1
    combo = next(item for item in dialog.scroll.widget().findChildren(ReplacementCombo)
                 if item.findData("left") >= 0)
    combo.setCurrentIndex(combo.findData("left"))
    combo.activated.emit(combo.currentIndex())
    assert dialog.reset.isVisible()
    assert not c.store.get("t").channels[0].also
    dialog.create.click()
    assert dialog.result() == dialog.Accepted
    assert c.store.get("t").channels[0].also == ("left",)
    assert w.view_manager.get(1).plot_mode == "overlay"


def test_multi_dialog_stale_file_refresh_without_publish(setup, qtbot, qapp):
    from mf4_analyzer.ui.widgets.view_template_multi import ViewTemplateMultiDialog

    w, c, creation, template = setup
    dialog = ViewTemplateMultiDialog(w, c.store.list, template.id, w.files, creation.plan, creation.submit)
    qtbot.addWidget(dialog)
    dialog.show()
    qapp.processEvents()
    w._close(next(iter(w.files)), force=True)
    dialog.create.click()
    assert dialog.isVisible()
    assert len(dialog._plan.rows) == 1
    assert len(w.view_manager.views) == 1


@pytest.mark.parametrize("reuse", [False, True])
def test_deferred_activation_can_be_undone_after_first_render(setup, monkeypatch, qapp, reuse):
    from mf4_analyzer.ui.main_window import view_activation

    w, c, creation, template = setup
    if reuse:
        w._on_view_new()
    original = [view.view_id for view in w.view_manager.views]
    monkeypatch.setattr(view_activation, "defer_new_view_activation_after_pointer_release", lambda: True)
    assert not creation.submit(creation.plan(template))
    qapp.processEvents()
    assert w.view_manager.active == 1
    assert c.undo()
    assert [view.view_id for view in w.view_manager.views] == original
    assert not any(view.template_link for view in w.view_manager.views)


def test_apply_to_winwert_bound_view_only_creates_an_ordinary_sibling(qtbot, monkeypatch, tmp_path):
    from mf4_analyzer.ui.main_window import MainWindow
    from tests._helpers import wwt_factory as wwt
    from tests._helpers.import_tasks import wait_for_imports
    from tests.ui.test_wwt_import_flow import _stub_wwt_ui

    w = MainWindow()
    qtbot.addWidget(w)
    _stub_wwt_ui(w, monkeypatch)
    path = wwt.speed_unit_alias_shared_axis(tmp_path / "mixed.wwt")
    w._load_one(str(path))
    wait_for_imports(w)
    origin = w.view_manager.get(0)
    assert origin.curve_bindings
    original = w._snapshot_focused_view_readonly().to_dict()
    c = w._view_templates
    template = ViewTemplate("t", "对比", (TemplateChannel(wwt.SPEED_ALIAS_TORQUE),), CHANNELS_ONLY)
    assert c.commit([template], None)
    assert c.apply("t")
    assert len(w.view_manager.views) == 2 and not w.view_manager.get(1).curve_bindings
    assert origin.to_dict() == original
    assert c.undo()
    assert len(w.view_manager.views) == 1


def test_visit_without_edit_does_not_break_batch_undo(setup):
    w, c, creation, template = setup
    assert not creation.submit(creation.plan(template))
    w._switch_view(2)
    w._switch_view(0)
    assert c.undo()
    assert len(w.view_manager.views) == 1


def test_multi_apply_fills_focused_preview_and_preserves_undo(setup, qtbot):
    from mf4_analyzer.ui.view_template import KeepFlags, TemplateXAxis

    w, c, creation, template = setup
    assert c.commit([replace(template, keep=KeepFlags(True, False, False), x=TemplateXAxis())], None)
    template = c.store.get("t")
    assert not creation.submit(creation.plan(template))
    qtbot.waitUntil(lambda: c.previews.get("t") is not None)
    assert [curve.name for curve in c.previews.get("t").curves] == ["sig"]
    assert c.store.get("t") == template
    assert c.undo()
    assert len(w.view_manager.views) == 1


@pytest.mark.parametrize("count", [1, 20])
def test_multi_window_keeps_focus_and_expands_missing_per_checked_file(setup, qtbot, qapp, count):
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QLabel
    from mf4_analyzer.ui.widgets.view_template_multi import ViewTemplateMultiDialog
    from mf4_analyzer.ui.widgets.view_template_popups import ReplacementCombo

    w, c, creation, template = setup
    template = replace(template, channels=tuple(TemplateChannel(name) for name in ("sig", "A", "B", "C")))
    assert c.commit([template], None)
    base = creation.plan(c.store.get("t"))
    row = base.rows[0]
    files = {str(i): w.files[row.fids[0]] for i in range(count)}
    rows = tuple(replace(row, key=k, fids=(k,), name=f"{k}.csv",
                         existing=count > 1 and k == "0", matched=k != "1",
                         missing=tuple(replace(m, group=k) for m in row.missing)) for k in files)

    def plan(template, selected=None, **kwargs):
        return replace(base, rows=rows, selected=tuple(files) if selected is None else tuple(selected))

    dialog = ViewTemplateMultiDialog(w, c.store.list, template.id, files, plan, creation.submit)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    qapp.processEvents()
    assert dialog.width() == 640
    if count > 1:
        labels = {label.text() for label in dialog.scroll.widget().findChildren(QLabel)}
        assert {"已有这个 View", "没有匹配，跳过"} <= labels
    key = str(count // 2)
    check = dialog._checks[key]
    check.setFocus()
    dialog.scroll.ensureWidgetVisible(check)
    qapp.processEvents()
    position = dialog.scroll.verticalScrollBar().value()
    combos = len(dialog.scroll.widget().findChildren(ReplacementCombo))
    qtbot.keyClick(check, Qt.Key_Space)
    qapp.processEvents()
    assert not dialog._checks[key].isChecked()
    assert dialog._checks[key].hasFocus()
    assert dialog.scroll.verticalScrollBar().value() == position
    assert len(dialog.scroll.widget().findChildren(ReplacementCombo)) == combos - 3


def test_multi_footer_skips_zero_counts_and_emphasizes_missing_files(setup, qtbot, qapp):
    from PyQt5.QtGui import QColor
    from PyQt5.QtWidgets import QLabel, QPushButton
    from mf4_analyzer.ui.widgets.view_template_multi import ViewTemplateMultiDialog
    from mf4_analyzer.ui_kit import load_stylesheet
    from mf4_analyzer.ui_kit.themes.active import SURFACE_COLORS

    w, c, creation, template = setup
    previous = qapp.styleSheet()
    load_stylesheet(qapp)
    try:
        dialog = ViewTemplateMultiDialog(w, c.store.list, template.id, w.files, creation.plan, creation.submit)
        qtbot.addWidget(dialog)
        dialog.show()
        qtbot.waitExposed(dialog)
        qapp.processEvents()
        assert "跳过" not in dialog.note.text()
        assert {b.height() for b in dialog.findChildren(QPushButton) if b.text() in ("取消", dialog.create.text())} == {32}
        labels = [label for label in dialog.scroll.widget().findChildren(QLabel) if label.text() == "缺 1 个"]
        assert len(labels) == 2
        assert all(label.palette().color(label.foregroundRole()) == QColor(SURFACE_COLORS["SURFACE_WARNING_TEXT"])
                   for label in labels)
    finally:
        qapp.setStyleSheet(previous)


def test_edited_batch_view_can_be_built_again_on_request(setup, qtbot, qapp):
    from mf4_analyzer.ui.widgets.view_template_multi import ViewTemplateMultiDialog

    w, c, creation, template = setup
    assert not creation.submit(creation.plan(template))
    first = w.view_manager.get(2)
    first.plot_mode = "overlay"
    before = first.to_dict()
    dialog = ViewTemplateMultiDialog(w, c.store.list, template.id, w.files, creation.plan, creation.submit)
    qtbot.addWidget(dialog)
    dialog.show()
    qapp.processEvents()
    assert not any(check.isChecked() for check in dialog._checks.values())
    assert not dialog.create.isEnabled() and "勾选后可再建一个" in dialog.note.text()
    key = list(dialog._checks)[-1]
    dialog._checks[key].click()
    dialog._checks[key].click()
    assert not dialog.create.isEnabled()
    dialog._checks[key].click()
    assert dialog._checks[key].isChecked() and dialog.create.text() == "创建 1 个 View"
    dialog.create.click()
    assert dialog.result() == dialog.Accepted
    views = w.view_manager.views
    assert len(views) == 4 and views[-1].name == f"{first.name} (2)" and views[-1].plot_mode == "subplot"
    assert first.to_dict() == before
    assert c.undo()
    assert len(views) == 3


def test_extra_view_choice_does_not_leak_to_another_template_or_merging(setup, qtbot):
    from mf4_analyzer.ui.widgets.view_template_multi import ViewTemplateMultiDialog

    w, c, creation, template = setup
    assert c.commit([template, replace(template, id="u", name="另一个")], None)
    assert not creation.submit(creation.plan(c.store.get("t")))
    dialog = ViewTemplateMultiDialog(w, c.store.list, "t", w.files, creation.plan, creation.submit)
    qtbot.addWidget(dialog)
    next(iter(dialog._checks.values())).click()
    dialog.mode.setCurrentIndex(1)
    assert all(check.isChecked() for check in dialog._checks.values())
    dialog.mode.setCurrentIndex(0)
    assert len(dialog._plan.targets) == 1
    dialog.templates.setCurrentIndex(1)
    assert len(dialog._plan.targets) == 2
    dialog.templates.setCurrentIndex(0)
    assert not dialog._plan.targets


@pytest.fixture
def linked(qtbot, qapp, monkeypatch, tmp_path):
    """One checked file and a second file attached to the same View."""
    from mf4_analyzer.ui.widgets.view_template_dialogs import ViewTemplateSaveDialog

    w, errors = _main_window(qtbot, monkeypatch, lambda *args, **kwargs: _csv_result())

    def load(name):
        w._start_import_paths([_csv_file(tmp_path / name)])
        qtbot.waitUntil(lambda: not w._imports.busy)
        qapp.processEvents()
        assert not errors

    def accept(dialog):
        dialog.name_edit.setText(f"模板 {len(w._view_templates.store.list())}")
        return True

    load("a.csv")
    state = w.view_manager.get(0)
    w.navigator.set_checked_channels([(state.attached_file_ids[0], "sig")])
    w.navigator.channels_changed.emit()
    qapp.processEvents()
    w._capture_focused_view()
    monkeypatch.setattr(ViewTemplateSaveDialog, "exec_", accept)
    assert w._view_templates.save()
    load("b.csv")
    assert len(state.attached_file_ids) == 2
    return w, w._view_templates, state, load


def test_template_commands_work_after_another_file_is_opened(linked, qapp, monkeypatch):
    from mf4_analyzer.ui.widgets.view_template_manager import ViewTemplateManagerDialog
    from mf4_analyzer.ui.widgets.view_template_popups import ViewTemplateStatusPopup

    w, c, state, _ = linked
    assert not len(w.canvas_time._channel_is_monotonic)
    first = c.store.list()[0]
    expected = c.previews.get(first.id)
    assert expected is not None and c.save()
    assert c.previews.get(state.template_link["id"]) == expected
    popups = []
    monkeypatch.setattr(ViewTemplateStatusPopup, "popup", lambda popup, anchor: popups.append(popup))
    c.show_status()
    assert len(popups) == 1
    popups[0].close()

    created = []

    def create(dialog):
        dialog._create_from_checked()
        created.append(dialog._previews[dialog.active_config_id])
        return False

    monkeypatch.setattr(ViewTemplateManagerDialog, "exec_", create)
    c.manage()
    assert created == [expected]
    c.previews.remove(state.template_link["id"])
    c.refresh()
    assert c.previews.get(state.template_link["id"]) == expected


def test_restore_keeps_other_attached_files_unchecked(linked, qapp):
    w, c, state, _ = linked
    c.refresh()
    assert c.bar.status_button.text() == "✓ 一致"
    checked = list(state.checked)
    template = c._linked(state)
    other = "overlay" if template.layout.plot_mode == "subplot" else "subplot"
    assert c.commit([replace(template, layout=replace(template.layout, plot_mode=other))], None)
    c.refresh()
    assert c.bar.status_button.text() == "1 处不同"
    assert c.restore()
    qapp.processEvents()
    assert state.checked == checked and state.plot_mode == other
    c.refresh()
    assert c.bar.status_button.text() == "✓ 一致"
    # Picking a template from the menu still covers every attached file.
    assert c.apply(template.id)
    assert len(state.checked) == 2


def test_replacement_adds_the_curve_even_if_another_file_shows_that_channel(qtbot, qapp, monkeypatch, tmp_path):
    import pandas as pd

    def broker(method, *args, **kwargs):
        gain = "gain" if "a.csv" in str(args[0]) else "renamed"
        columns = ["Time", "sig", gain]
        return pd.DataFrame(dict(zip(columns, ([0., .1, .2], [1., 2., 3.], [3., 2., 1.])))), columns, {}

    w, errors = _main_window(qtbot, monkeypatch, broker)
    w._start_import_paths([_csv_file(tmp_path / name) for name in ("a.csv", "b.csv")])
    qtbot.waitUntil(lambda: not w._imports.busy)
    assert not errors
    state, c = w.view_manager.get(0), w._view_templates
    a, b = state.attached_file_ids
    template = ViewTemplate("t", "增益", (TemplateChannel("sig"), TemplateChannel("gain")), CHANNELS_ONLY)
    assert c.commit([template], None) and c.apply("t")
    qapp.processEvents()
    missing, = c._projection(template, state).missing
    assert missing.group == b
    assert c.replace_missing(missing, "renamed")
    assert set(state.checked) == {(a, "sig"), (a, "gain"), (b, "sig"), (b, "renamed")}
    c.refresh()
    assert c.bar.status_button.text() == "✓ 一致"
