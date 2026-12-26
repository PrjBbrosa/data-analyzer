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
