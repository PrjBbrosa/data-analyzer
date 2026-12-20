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
