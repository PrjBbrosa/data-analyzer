from tests._helpers.import_tasks import wait_for_imports
# tests/ui/test_open_and_save_entry.py
import csv
import json

import pytest
from PyQt5.QtCore import QEvent, Qt
from PyQt5.QtGui import QKeyEvent
from PyQt5.QtWidgets import QFileDialog, QLineEdit, QMenuBar, QMessageBox, QWidget


def _csv(path, n=30):
    with open(path, "w", newline="") as f:
        w = csv.writer(f); w.writerow(["time", "rpm"])
        for i in range(n):
            w.writerow([i / 100.0, float(i)])


def test_main_window_does_not_create_a_top_menu_bar(qapp, qtbot):
    from mf4_analyzer.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    window.resize(1200, 760)
    window.show()
    qtbot.waitExposed(window)
    qapp.processEvents()

    assert window.findChildren(QMenuBar) == []
    assert window.centralWidget().geometry().top() == 0


def test_open_data_files_appends(qtbot, qapp, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow
    a = tmp_path / "a.csv"; _csv(a)
    b = tmp_path / "b.csv"; _csv(b)
    mw = MainWindow()
    qtbot.addWidget(mw)
    monkeypatch.setattr(QFileDialog, "getOpenFileNames",
                        lambda *a_, **k: ([str(a), str(b)], ""))
    mw.open_files_or_project()
    wait_for_imports(mw)
    assert [fd.filename for fd in mw.files.values()] == ["a.csv", "b.csv"]


def test_open_single_project_replaces(qtbot, qapp, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow
    a = tmp_path / "a.csv"; _csv(a)
    proj = tmp_path / "s.tlproj"
    mw = MainWindow(); mw._load_one(str(a)); wait_for_imports(mw); mw.save_project(proj)
    qtbot.addWidget(mw)

    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    monkeypatch.setattr(QFileDialog, "getOpenFileNames",
                        lambda *a_, **k: ([str(proj)], ""))
    mw2.open_files_or_project()
    wait_for_imports(mw2)
    assert [fd.filename for fd in mw2.files.values()] == ["a.csv"]


def test_open_replace_confirm_cancel_aborts(qtbot, qapp, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow
    a = tmp_path / "a.csv"; _csv(a)
    b = tmp_path / "b.csv"; _csv(b)
    proj = tmp_path / "s.tlproj"
    mw = MainWindow(); mw._load_one(str(a)); wait_for_imports(mw); mw.save_project(proj)
    qtbot.addWidget(mw)

    mw._load_one(str(b))
    wait_for_imports(mw)
    monkeypatch.setattr(QFileDialog, "getOpenFileNames",
                        lambda *a_, **k: ([str(proj)], ""))
    monkeypatch.setattr(mw, "_prompt_unsaved_project", lambda: "cancel")
    before = [fd.filename for fd in mw.files.values()]
    mw.open_files_or_project()
    wait_for_imports(mw)
    assert [fd.filename for fd in mw.files.values()] == before  # unchanged


def test_open_project_plus_files_adds_on_top(qtbot, qapp, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow
    a = tmp_path / "a.csv"; _csv(a)
    extra = tmp_path / "extra.csv"; _csv(extra)
    proj = tmp_path / "s.tlproj"
    mw = MainWindow(); mw._load_one(str(a)); wait_for_imports(mw); mw.save_project(proj)
    qtbot.addWidget(mw)

    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    monkeypatch.setattr(QFileDialog, "getOpenFileNames",
                        lambda *a_, **k: ([str(proj), str(extra)], ""))
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *a_, **k: QMessageBox.Yes)
    mw2.open_files_or_project()
    wait_for_imports(mw2)
    assert sorted(fd.filename for fd in mw2.files.values()) == ["a.csv", "extra.csv"]


def test_open_multiple_projects_rejected(qtbot, qapp, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow
    p1 = tmp_path / "x.tlproj"; p1.write_text("{}", encoding="utf-8")
    p2 = tmp_path / "y.tlproj"; p2.write_text("{}", encoding="utf-8")
    mw = MainWindow()
    qtbot.addWidget(mw)
    monkeypatch.setattr(QFileDialog, "getOpenFileNames",
                        lambda *a_, **k: ([str(p1), str(p2)], ""))
    warned = {}
    monkeypatch.setattr(QMessageBox, "warning",
                        lambda *a_, **k: warned.setdefault("hit", True))
    mw.open_files_or_project()
    wait_for_imports(mw)
    assert warned.get("hit") is True
    assert len(mw.files) == 0


def test_save_disabled_on_empty_session_and_enabled_after_load(qtbot, qapp, tmp_path):
    from mf4_analyzer.ui.main_window import MainWindow

    a = tmp_path / "a.csv"
    _csv(a)
    mw = MainWindow()
    qtbot.addWidget(mw)
    assert not mw.toolbar.btn_save_project.isEnabled()
    assert not mw.toolbar.btn_save_caret.isEnabled()
    assert not hasattr(mw.toolbar, "btn_new_project")
    assert not mw.toolbar.btn_close_project.isEnabled()
    assert mw.toolbar.lbl_project_session.isHidden()
    mw._load_one(str(a))
    wait_for_imports(mw)
    assert mw.toolbar.btn_save_project.isEnabled()
    assert mw.toolbar.btn_save_caret.isEnabled()
    assert mw.toolbar.btn_close_project.isEnabled()
    assert mw.toolbar.lbl_project_session.isHidden()
    mw.close_project(already_confirmed=True)
    assert not mw.toolbar.btn_save_project.isEnabled()
    assert not mw.toolbar.btn_save_caret.isEnabled()
    assert not mw.toolbar.btn_close_project.isEnabled()
    assert mw.toolbar.lbl_project_session.isHidden()


def test_save_via_dialog_first_time_prompts(qtbot, qapp, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow
    from PyQt5.QtWidgets import QFileDialog
    a = tmp_path / "a.csv"; _csv(a)
    proj = tmp_path / "new.tlproj"
    mw = MainWindow(); mw._load_one(str(a)); wait_for_imports(mw)
    qtbot.addWidget(mw)
    assert mw._project_path is None
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        lambda *a_, **k: (str(proj), ""))
    mw.save_project_via_dialog()
    assert proj.exists()
    assert str(mw._project_path) == str(proj)


def test_save_via_dialog_overwrites_known_path(qtbot, qapp, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow
    from PyQt5.QtWidgets import QFileDialog
    a = tmp_path / "a.csv"; _csv(a)
    proj = tmp_path / "p.tlproj"
    mw = MainWindow(); mw._load_one(str(a)); wait_for_imports(mw); mw.save_project(proj)   # sets _project_path
    qtbot.addWidget(mw)
    called = {"n": 0}
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        lambda *a_, **k: called.__setitem__("n", called["n"] + 1) or ("", ""))
    mw.save_project_via_dialog()
    assert called["n"] == 0          # no Save-As prompt; overwrote known path
    assert proj.exists()


def test_holding_save_writes_once_per_press(qtbot, qapp, tmp_path, monkeypatch):
    from unittest.mock import Mock
    from mf4_analyzer.ui.main_window import MainWindow

    source = tmp_path / "a.csv"
    _csv(source)
    project = tmp_path / "bound.tlproj"
    window = MainWindow()
    qtbot.addWidget(window)
    window._load_one(str(source))
    wait_for_imports(window)
    window.save_project(project)
    window.show()
    qtbot.waitExposed(window)
    window.activateWindow()
    qapp.processEvents()
    save = Mock(wraps=window.save_project)
    monkeypatch.setattr(window, "save_project", save)

    for repeat in (False, True, True):
        qapp.sendEvent(window, QKeyEvent(
            QEvent.KeyPress, Qt.Key_S, Qt.ControlModifier, "s", repeat,
        ))
    qapp.sendEvent(window, QKeyEvent(QEvent.KeyRelease, Qt.Key_S, Qt.ControlModifier))
    save.assert_called_once_with(project)
    qtbot.keyClick(window, Qt.Key_S, Qt.ControlModifier)
    assert save.call_count == 2


def test_open_project_sets_project_path(qtbot, qapp, tmp_path):
    from mf4_analyzer.ui.main_window import MainWindow
    a = tmp_path / "a.csv"; _csv(a)
    proj = tmp_path / "p.tlproj"
    mw = MainWindow(); mw._load_one(str(a)); wait_for_imports(mw); mw.save_project(proj)
    qtbot.addWidget(mw)
    mw2 = MainWindow(); mw2.open_project(proj); wait_for_imports(mw2)
    qtbot.addWidget(mw2)
    assert str(mw2._project_path) == str(proj)


def test_open_project_sets_path_even_if_render_fails(qtbot, qapp, tmp_path, monkeypatch):
    # The document is "open" once files/views load; a view-render hiccup must
    # not leave _project_path None (which would make 保存项目 prompt Save-As
    # for an already-open project).
    from mf4_analyzer.ui.main_window import MainWindow
    a = tmp_path / "a.csv"; _csv(a)
    proj = tmp_path / "p.tlproj"
    mw = MainWindow(); mw._load_one(str(a)); wait_for_imports(mw); mw.save_project(proj)
    qtbot.addWidget(mw)
    mw2 = MainWindow()
    qtbot.addWidget(mw2)

    def _boom(*_a, **_k):
        raise RuntimeError("render failed")
    monkeypatch.setattr(mw2, "_apply_active_view", _boom)
    mw2.open_project(proj)
    wait_for_imports(mw2)
    assert str(mw2._project_path) == str(proj)


def test_open_two_files_records_recent_in_newest_first_order(qtbot, qapp, tmp_path):
    from pathlib import Path
    from mf4_analyzer.ui.main_window import MainWindow

    a = tmp_path / "a.csv"; _csv(a)
    b = tmp_path / "b.csv"; _csv(b)
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._open_paths([str(a), str(b)])
    wait_for_imports(mw)
    names = [Path(entry.path).name for entry in mw._recent_files.entries("file")]
    assert names == ["b.csv", "a.csv"]


def test_save_project_records_recent_project_on_top(qtbot, qapp, tmp_path):
    from pathlib import Path
    from mf4_analyzer.ui.main_window import MainWindow

    a = tmp_path / "a.csv"; _csv(a)
    proj = tmp_path / "p.tlproj"
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(a))
    wait_for_imports(mw)
    mw.save_project(proj)
    entries = mw._recent_files.entries("project")
    assert Path(entries[0].path) == proj.resolve()


def test_populate_recent_menu_matches_store(qtbot, qapp, tmp_path):
    from mf4_analyzer.ui.main_window import MainWindow

    a = tmp_path / "a.csv"; _csv(a)
    proj = tmp_path / "p.tlproj"
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._open_paths([str(a)])
    wait_for_imports(mw)
    mw.save_project(proj)
    mw._populate_recent_menu()
    names = [match.filename for match in mw.toolbar._recent_popup._matches]
    assert proj.name in names
    assert a.name in names
    assert names[0] == proj.name


def test_recent_open_requested_reaches_open_paths(qtbot, qapp, tmp_path, monkeypatch):
    from pathlib import Path
    from mf4_analyzer.ui.main_window import MainWindow

    mw = MainWindow()
    qtbot.addWidget(mw)
    seen = []
    monkeypatch.setattr(mw, "_open_paths", lambda paths: seen.append(list(paths)))
    target = tmp_path / "x.csv"
    target.write_text("time,rpm\n0,1\n", encoding="utf-8")
    mw.toolbar.recent_open_requested.emit(str(target))
    assert seen == [[str(target)]]


def test_clear_recent_files_projects_empty_popup(qtbot, qapp, tmp_path):
    from mf4_analyzer.ui.main_window import MainWindow

    a = tmp_path / "a.csv"; _csv(a)
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._open_paths([str(a)])
    wait_for_imports(mw)
    mw._populate_recent_menu()
    assert mw.toolbar._recent_popup._entries
    mw._clear_recent_files()
    assert mw._recent_files.all_entries() == ()
    assert mw.toolbar._recent_popup._entries == ()
    title = mw.toolbar._recent_popup.findChild(QWidget, "recentOpenEmptyTitle")
    assert title.text() == "暂无最近记录"


def test_missing_recent_path_is_removed_after_open(qtbot, qapp, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    missing = tmp_path / "gone.csv"
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._recent_files.record_file(str(missing))
    called = []
    monkeypatch.setattr(mw, "_open_paths", lambda paths: called.append(list(paths)))
    mw._open_recent_path(str(missing))
    assert called == [[str(missing)]]
    assert mw._recent_files.entries("file") == ()


def test_keep_empty_project_save_and_reopen(qapp, qtbot, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    a = tmp_path / "a.csv"
    _csv(a)
    project = tmp_path / "empty-keep.tlproj"
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(a))
    wait_for_imports(mw)
    assert mw.save_project(project) is True
    monkeypatch.setattr(mw, "_confirm_last_source_removal", lambda *a, **k: "keep")
    mw._close_files(list(mw.files))
    assert not mw.files
    assert str(mw._project_path) == str(project)
    assert mw.toolbar.btn_save_project.isEnabled()
    assert not mw.toolbar.lbl_project_session.isHidden()
    assert mw.toolbar.lbl_project_session.toolTip() == str(project)
    assert mw.toolbar.lbl_project_session.text()
    assert "*" in mw.toolbar.lbl_project_session.text()
    assert mw.save_project(project) is True

    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.open_project(project)
    wait_for_imports(restored)
    assert not restored.files
    assert str(restored._project_path) == str(project)
    assert restored.toolbar.btn_close_project.isEnabled()
    assert restored.close_project(already_confirmed=True) is True
    assert restored._project_path is None
    assert not restored.toolbar.btn_save_project.isEnabled()


def test_bound_project_close_available_when_sources_missing(
    qapp, qtbot, tmp_path, monkeypatch,
):
    from PyQt5.QtWidgets import QMessageBox
    from mf4_analyzer.ui.main_window import MainWindow

    a = tmp_path / "a.csv"
    _csv(a)
    project = tmp_path / "missing-src.tlproj"
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(a))
    wait_for_imports(mw)
    assert mw.save_project(project) is True
    a.unlink()
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.open_project(project)
    wait_for_imports(restored)
    assert restored._project_is_bound()
    assert restored.toolbar.btn_close_project.isEnabled()
    assert restored.close_project(already_confirmed=True) is True
    assert restored._project_path is None


def _window_with_plot(qtbot, tmp_path):
    from mf4_analyzer.ui.main_window import MainWindow

    source = tmp_path / "a.csv"
    _csv(source, n=200)
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw.resize(1500, 900)
    mw.show()
    mw.activateWindow()
    qtbot.waitExposed(mw)
    mw._load_one(str(source))
    wait_for_imports(mw)
    mw.navigator.set_checked_channels([(next(iter(mw.files)), "rpm")])
    mw.plot_time()
    mw._project_path = tmp_path / "bound.tlproj"
    return mw


def _type_without_return(qapp, editor, line_edit, text):
    from PyQt5.QtTest import QTest

    widget = editor
    while not widget.isWindow():
        widget.setVisible(True)
        widget = widget.parentWidget()
    qapp.processEvents()
    editor.setFocus(Qt.MouseFocusReason)
    assert qapp.focusWidget() is editor
    line_edit.selectAll()
    QTest.keyClicks(line_edit, text)


@pytest.mark.parametrize("entry", ["button", "shortcut"])
@pytest.mark.parametrize("field", ["range", "view_name"])
def test_save_commits_the_editor_still_being_typed_in(qtbot, qapp, tmp_path, entry, field):
    """The toolbar button takes no focus, so saving must commit the text itself."""
    from mf4_analyzer.ui.view_tabbar import ViewTabBar

    mw = _window_with_plot(qtbot, tmp_path)
    if field == "range":
        top = mw.inspector.top
        top.chk_range.setChecked(True)
        _type_without_return(qapp, top.spin_end, top.spin_end.lineEdit(), "1.5")
    else:
        bar = next(b for b in mw.findChildren(ViewTabBar) if b.isVisible())
        bar._begin_inline_rename(0)
        editor = bar.findChild(QLineEdit, "viewTabRenameEditor")
        _type_without_return(qapp, editor, editor, "Left turn")
    if entry == "button":
        qtbot.mouseClick(mw.toolbar.btn_save_project, Qt.LeftButton)
    else:
        mw._command_coordinator._on_save()

    view = json.loads(mw._project_path.read_text(encoding="utf-8"))["views"][0]
    if field == "range":
        assert view["xlim"] == pytest.approx([0.0, 1.5])
    else:
        assert view["name"] == "Left turn"


def test_save_keeps_focus_outside_text_editors(qtbot, qapp, tmp_path):
    mw = _window_with_plot(qtbot, tmp_path)
    mw.toolbar.btn_batch.setFocus(Qt.TabFocusReason)
    assert mw.save_project_via_dialog()
    assert qapp.focusWidget() is mw.toolbar.btn_batch


def test_batch_handoff_reads_the_editor_still_being_typed_in(qtbot, qapp, tmp_path, monkeypatch):
    from mf4_analyzer.ui.drawers import batch

    mw = _window_with_plot(qtbot, tmp_path)
    mw.toolbar._set_mode("fft")
    qapp.processEvents()
    seen = []

    class Sheet:
        def __init__(self, *_args, **_kwargs):
            seen.append(mw.inspector.fft_ctx.current_params())

    monkeypatch.setattr(batch, "BatchSheet", Sheet)
    monkeypatch.setattr(mw, "_present_tool_dialog", lambda *_args, **_kwargs: None)
    build = mw._build_current_batch_preset
    monkeypatch.setattr(mw, "_build_current_batch_preset", lambda: (
        seen.append(mw.inspector.fft_ctx.current_params()), build())[1])
    editor = mw.inspector.fft_ctx.spin_db_ref
    _type_without_return(qapp, editor, editor.lineEdit(), "0.5")
    qtbot.mouseClick(mw.toolbar.btn_batch, Qt.LeftButton)
    assert seen and seen[0]["db_reference"] == 0.5
    assert seen[0]["db_reference_mode"] == "manual"
