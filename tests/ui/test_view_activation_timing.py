"""Frozen-Windows View creation must leave the pointer event before rendering."""
import pytest
from PyQt5.QtCore import Qt

from tests._helpers.import_tasks import wait_for_imports

from mf4_analyzer.ui.main_window import MainWindow
from mf4_analyzer.ui.main_window import view_activation
from mf4_analyzer.ui.main_window.file_scope_follow import FollowPrefs


def _window(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    return window


def test_frozen_windows_time_view_activation_is_queued(qapp, qtbot, monkeypatch):
    window = _window(qtbot)
    monkeypatch.setattr(
        view_activation,
        "defer_new_view_activation_after_pointer_release",
        lambda: True,
    )
    active_events = []
    window.view_manager.active_changed.connect(active_events.append)

    window._on_view_new()

    assert len(window.view_manager.views) == 2
    assert window.view_manager.active == 0
    assert active_events == []

    qapp.processEvents()

    assert window.view_manager.active == 1
    assert active_events == [1]


def test_deferred_time_view_inherits_files_only_after_it_becomes_active(
    qapp, qtbot, monkeypatch, loaded_csv,
):
    window = _window(qtbot)
    window._load_one(loaded_csv)
    wait_for_imports(window)
    qapp.processEvents()
    fid = next(iter(window.files))
    window.navigator.set_follow_prefs(FollowPrefs(True, True, False))
    monkeypatch.setattr(
        view_activation,
        "defer_new_view_activation_after_pointer_release",
        lambda: True,
    )

    window._on_view_new()

    assert window.view_manager.active == 0
    assert window.view_manager.get(1).attached_file_ids == []

    qapp.processEvents()

    assert window.view_manager.active == 1
    assert window.view_manager.get(0).attached_file_ids == [fid]
    assert window.view_manager.get(1).attached_file_ids == [fid]


@pytest.mark.parametrize("next_action", ["new", "switch", "select_new"])
@pytest.mark.parametrize("inherit", [True, False])
def test_superseding_activation_preserves_new_time_view_in_project(
    qapp, qtbot, monkeypatch, loaded_csv, tmp_path, next_action, inherit,
):
    window = _window(qtbot)
    window._load_one(loaded_csv)
    wait_for_imports(window)
    qapp.processEvents()
    window.navigator.set_follow_prefs(FollowPrefs(inherit_on_new_view=inherit))
    monkeypatch.setattr(
        view_activation,
        "defer_new_view_activation_after_pointer_release",
        lambda: True,
    )
    manager = window.view_manager
    if next_action == "switch":
        manager.new_view(activate=False)  # Alt+2 targets an existing empty View.
    switches = []
    messages = []
    manager.active_changed.connect(switches.append)
    monkeypatch.setattr(window, "toast", lambda message, *_: messages.append(message))
    plus = window.view_tabbar._plus
    qtbot.keyClick(plus, Qt.Key_Space)
    if next_action == "new":
        qtbot.keyClick(plus, Qt.Key_Space)
        assert not switches
    else:
        window._view_shortcuts[1].activated.emit()
    qapp.processEvents()

    active = 2 if next_action == "new" else 1
    assert switches == [active]
    assert manager.active == active
    notices = [msg for msg in messages if "已继承" in msg]
    assert len(notices) == (1 if inherit and next_action != "switch" else 0)

    def check_attachments(host):
        fid, = host.files
        expected = [fid] if inherit else []
        attachments = [[fid], expected]
        if next_action == "new":
            attachments.append(expected)
        elif next_action == "switch":
            attachments.insert(1, [])
        assert [v.attached_file_ids for v in host.view_manager.views] == attachments

    check_attachments(window)
    assert window.navigator.get_attached_file_ids() == manager.get(active).attached_file_ids
    project = tmp_path / "inheritance.tlproj"
    assert window.save_project(project)
    restored = _window(qtbot)
    restored.open_project(project)
    wait_for_imports(restored)
    check_attachments(restored)


def test_frozen_windows_analysis_view_activation_is_queued(qapp, qtbot, monkeypatch):
    window = _window(qtbot)
    monkeypatch.setattr(
        view_activation,
        "defer_new_view_activation_after_pointer_release",
        lambda: True,
    )
    manager = window.analysis_managers["fft"]
    active_events = []
    manager.active_changed.connect(active_events.append)

    window._on_analysis_new("fft")

    assert len(manager.views) == 2
    assert manager.active == 0
    assert active_events == []

    qapp.processEvents()

    assert manager.active == 1
    assert active_events == [1]


def test_deferred_analysis_view_inherits_files_only_after_it_becomes_active(
    qapp, qtbot, monkeypatch, loaded_csv,
):
    window = _window(qtbot)
    window._load_one(loaded_csv)
    wait_for_imports(window)
    qapp.processEvents()
    fid = next(iter(window.files))
    window.navigator.set_follow_prefs(FollowPrefs(True, True, False))
    monkeypatch.setattr(
        view_activation,
        "defer_new_view_activation_after_pointer_release",
        lambda: True,
    )
    manager = window.analysis_managers["fft"]

    window._on_analysis_new("fft")

    assert manager.active == 0
    assert manager.get(1).attached_file_ids == []

    qapp.processEvents()

    assert manager.active == 1
    assert manager.get(1).attached_file_ids == [fid]


def test_activation_deferral_requires_frozen_windows(monkeypatch):
    monkeypatch.setattr(view_activation.sys, "platform", "win32")
    monkeypatch.setattr(view_activation.sys, "frozen", True, raising=False)
    assert view_activation.defer_new_view_activation_after_pointer_release()

    monkeypatch.setattr(view_activation.sys, "frozen", False)
    assert not view_activation.defer_new_view_activation_after_pointer_release()


ANALYSIS_SECTIONS = ("fft", "fft_time", "order", "frf")


def _deferred_window(qtbot, monkeypatch, loaded_csv, section, inherit=True):
    window = _window(qtbot)
    window.show()
    qtbot.waitExposed(window)
    window._load_one(loaded_csv)
    wait_for_imports(window)
    window.navigator.set_follow_prefs(FollowPrefs(inherit_on_new_view=inherit))
    monkeypatch.setattr(
        view_activation, "defer_new_view_activation_after_pointer_release",
        lambda: True,
    )
    if section != "time":
        window.toolbar._set_mode(section)
        window.chart_stack.ensure_analysis_page_ready(section)
    return window


def _record_computes(window, monkeypatch):
    calls = []

    def record(*args, **kwargs):
        calls.append((args, kwargs))

    monkeypatch.setattr(window._analysis_jobs, "submit_batch", record)
    monkeypatch.setattr(window._frf_coordinator, "request", record)
    monkeypatch.setattr(window, "_fft_compute_arrays", record)
    return calls


@pytest.mark.parametrize("section", ("time", *ANALYSIS_SECTIONS))
def test_space_then_alt_2_keeps_last_selection(
    qapp, qtbot, monkeypatch, loaded_csv, section,
):
    window = _deferred_window(qtbot, monkeypatch, loaded_csv, section)
    _, tab, manager = window._active_view_surface()
    manager.new_view(activate=False)
    qapp.processEvents()
    events = []
    manager.active_changed.connect(events.append)
    notices = []
    monkeypatch.setattr(window, "toast", lambda msg, *_: notices.append(msg))
    computes = _record_computes(window, monkeypatch)
    tab._plus.setFocus()
    qtbot.keyClick(tab._plus, Qt.Key_Space)
    assert len(manager.views) == 3
    created = manager.get(2)
    assert not created.attached_file_ids
    assert not events
    qtbot.keyClick(window, Qt.Key_2, Qt.AltModifier)
    immediate = 0 if section == "time" else 1
    assert manager.active == tab._tabs.currentIndex() == immediate
    assert events == ([] if section == "time" else [1])
    qapp.processEvents()
    assert events == [1]
    assert manager.active == tab._tabs.currentIndex() == 1
    assert window.navigator.get_attached_file_ids() == []
    assert created.attached_file_ids == list(window.files)
    if section != "time":
        title, _ = window.inspector._analysis_target_titles[section]
        assert title.toolTip().startswith(manager.get(1).name)
    assert not any("已继承" in msg for msg in notices)
    assert not computes
    window._project_dirty.mark_saved()


@pytest.mark.parametrize("action", ("twice", "select_new", "stay"))
@pytest.mark.parametrize("inherit", (True, False))
def test_deferred_analysis_inheritance_survives_reopen(
    qapp, qtbot, monkeypatch, loaded_csv, tmp_path, action, inherit,
):
    window = _deferred_window(qtbot, monkeypatch, loaded_csv, "fft", inherit)
    _, tab, manager = window._active_view_surface()
    events = []
    manager.active_changed.connect(events.append)
    notices = []
    monkeypatch.setattr(window, "toast", lambda msg, *_: notices.append(msg))
    qtbot.keyClick(tab._plus, Qt.Key_Space)
    if action == "twice":
        qtbot.keyClick(tab._plus, Qt.Key_Space)
        assert not events
    else:
        window._on_analysis_switch("fft", 1 if action == "select_new" else 0)
    qapp.processEvents()
    final = {"twice": 2, "select_new": 1, "stay": 0}[action]
    assert events == ([final] if final else [])
    assert manager.active == tab._tabs.currentIndex() == final
    assert window.navigator.get_attached_file_ids() == manager.get(final).attached_file_ids
    assert sum("已继承" in msg for msg in notices) == int(inherit and final != 0)

    def check(host):
        mgr = host.analysis_managers["fft"]
        assert mgr.active == final
        expected = list(host.files) if inherit else []
        assert len(mgr.views) == (3 if action == "twice" else 2)
        for view in mgr.views[1:]:
            assert view.attached_file_ids == expected

    check(window)
    path = tmp_path / "analysis.tlproj"
    assert window.save_project(path)
    restored = _window(qtbot)
    restored.open_project(path)
    wait_for_imports(restored)
    check(restored)


@pytest.mark.parametrize("action", ("delete", "replace", "reorder", "close_all", "close"))
def test_deferred_analysis_respects_view_and_window_lifetime(
    qapp, qtbot, monkeypatch, loaded_csv, action,
):
    window = _deferred_window(qtbot, monkeypatch, loaded_csv, "order")
    manager = window.analysis_managers["order"]
    window._on_analysis_new("order")
    created = manager.get(1)
    if action == "delete":
        window._on_analysis_delete("order", 1)
    elif action == "replace":
        manager.reset_view_to_default(1, preserve_view_id=True)
        assert manager.get(1).view_id == created.view_id
    elif action == "reorder":
        manager.reorder(1, 0)
        window._on_analysis_switch("order", -1)  # an invalid request is ignored
    elif action == "close_all":
        window.close_all(force=True)
    else:
        window._project_dirty.mark_saved()
        assert window.close()
    qapp.processEvents()
    assert manager.active == 0
    if action == "reorder":
        assert manager.get(0) is created
        assert created.attached_file_ids == list(window.files)
    else:
        assert not created.attached_file_ids
        if action == "replace":
            assert not manager.get(1).attached_file_ids
    window._project_dirty.mark_saved()


def test_deferred_analysis_inherits_only_surviving_sources(
    qapp, qtbot, monkeypatch, loaded_csv, tmp_path,
):
    from shutil import copyfile

    window = _deferred_window(qtbot, monkeypatch, loaded_csv, "fft_time")
    path = copyfile(loaded_csv, tmp_path / "another.csv")
    window._load_one(str(path))
    wait_for_imports(window)
    closed, live = window.files
    window._attach_files_to_active_analysis_view("fft_time", [closed, live])
    manager = window.analysis_managers["fft_time"]
    manager.new_view(activate=False)
    window._on_analysis_new("fft_time")
    window._on_analysis_switch("fft_time", 1)
    window._close(closed, force=True)
    qapp.processEvents()
    assert manager.active == 1
    assert manager.get(2).attached_file_ids == [live]
    assert window.navigator.get_attached_file_ids() == []
    window._project_dirty.mark_saved()


def test_deferred_analysis_sections_are_independent_when_hidden(
    qapp, qtbot, monkeypatch, loaded_csv,
):
    window = _deferred_window(qtbot, monkeypatch, loaded_csv, "fft")
    fft = window.analysis_managers["fft"]
    fft.new_view(activate=False)
    window._on_analysis_new("fft")
    window._on_analysis_switch("fft", 1)
    window.toolbar._set_mode("order")
    window._on_analysis_new("order")
    window.toolbar._set_mode("time")
    qapp.processEvents()
    assert window.chart_stack.current_mode() == "time"
    assert window.view_manager.active == 0
    assert window.navigator.get_attached_file_ids() == list(window.files)
    assert fft.active == 1
    assert fft.get(2).attached_file_ids == list(window.files)
    assert window.analysis_managers["order"].active == 1
    window.toolbar._set_mode("fft")
    qapp.processEvents()
    assert window._analysis_page("fft").tabbar._tabs.currentIndex() == 1
    assert window.navigator.get_attached_file_ids() == []
    window._project_dirty.mark_saved()


def test_deferred_switch_keeps_uncommitted_reference_with_comparison_peer(
    qapp, qtbot, monkeypatch, loaded_csv,
):
    window = _deferred_window(qtbot, monkeypatch, loaded_csv, "fft")
    manager = window.analysis_managers["fft"]
    manager.new_view(activate=False)
    a, b = manager.views
    a.params.update(db_reference_mode="manual", db_reference=1.0)
    b.params.update(db_reference_mode="manual", db_reference=2.0)
    assert window.open_comparison("fft", a.view_id, b.view_id)
    window.focus_comparison("fft", b.view_id, 0)
    qapp.processEvents()
    editor = window.inspector.fft_ctx.spin_db_ref
    editor.setFocus()
    editor.lineEdit().selectAll()
    qtbot.keyClicks(editor.lineEdit(), "4.5")
    assert editor.value() == 2.0
    computes = _record_computes(window, monkeypatch)
    window._on_analysis_new("fft")
    window._on_analysis_switch("fft", 1)
    qapp.processEvents()
    assert manager.active == 1
    assert window._analysis_state_for_dispatch("fft") is b
    assert a.params["db_reference"] == 1.0
    assert b.params["db_reference"] == editor.value() == 4.5
    assert manager.get(2).params.get("db_reference") != 4.5
    assert not computes
    window._project_dirty.mark_saved()


def test_open_project_retires_deferred_analysis_activation(
    qapp, qtbot, monkeypatch, loaded_csv, tmp_path,
):
    window = _deferred_window(qtbot, monkeypatch, loaded_csv, "fft")
    manager = window.analysis_managers["fft"]
    path = tmp_path / "before.tlproj"
    assert window.save_project(path)
    window._on_analysis_new("fft")
    old = manager.get(1)
    window.open_project(path)
    wait_for_imports(window)
    qapp.processEvents()
    assert not old.attached_file_ids
    assert len(manager.views) == 1
    assert manager.active == 0


def test_non_frozen_analysis_activation_is_immediate(qtbot, monkeypatch):
    window = _window(qtbot)
    monkeypatch.setattr(
        view_activation, "defer_new_view_activation_after_pointer_release",
        lambda: False,
    )
    manager = window.analysis_managers["fft"]
    events = []
    manager.active_changed.connect(events.append)
    window._on_analysis_new("fft")
    assert events == [1]
    assert manager.active == 1
