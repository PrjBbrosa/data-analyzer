"""T8: saving a multi-output FRF project explains the format-9 impact first.

Spec S0 / S9 / A9: the first time a project is written as format 9 (it has a
pane with several FRF outputs) the user is told older TraceLab versions
cannot open it and may keep the old file by saving a copy instead.
Cancelling leaves the file and the dirty state untouched; a failed atomic
replace leaves the original intact.
"""
from __future__ import annotations

import json

import pytest

from mf4_analyzer.ui import project_io as pio
from mf4_analyzer.ui.main_window import MainWindow
from tests._helpers import multichannel_fixtures as fx

H_IN = ("hammer", "Hammer_Force")
H_2F = ("hammer", "resp_2f")
H_HALF = ("hammer", "resp_half")


def _schema(path) -> int:
    return int(json.loads(path.read_text(encoding="utf-8"))["schema_version"])


@pytest.fixture
def win(qtbot, tmp_path):
    window = MainWindow()
    qtbot.addWidget(window)
    window.files.clear()
    case = fx.frf_broadband_case()
    fx.register_series_file(window, "hammer", [case.input, *case.outputs.values()])
    window.toolbar._set_mode("frf")
    manager = window.analysis_managers["frf"]
    state = manager.get(manager.active)
    state.attached_file_ids = ["hammer"]
    window._refresh_analysis_candidates("frf")
    pane = state.panes[0]
    pane.input_source = H_IN
    pane.output_source = H_2F
    window._apply_frf_sources(state, pane_idx=0)
    return window, state


def _go_multi(window, state):
    window._on_frf_outputs_changed((H_2F, H_HALF))
    window._project_dirty.mark_user_mutation()


def _old_project(window, tmp_path):
    path = tmp_path / "bench.tlproj"
    assert window.save_project(path) is True     # programmatic: no prompt
    assert _schema(path) < pio.FRF_MULTI_OUTPUT_SCHEMA_VERSION
    return path


def _answer(monkeypatch, window, choice, seen):
    def confirm(path, existing):
        seen.append((path, existing))
        return choice

    monkeypatch.setattr(window, "_confirm_multi_output_project_save", confirm)


def test_cancel_keeps_the_old_file_and_the_dirty_state(win, tmp_path, monkeypatch):
    window, state = win
    path = _old_project(window, tmp_path)
    original = path.read_bytes()
    _go_multi(window, state)
    seen = []
    _answer(monkeypatch, window, "cancel", seen)
    revision = window._project_dirty.revision

    assert window._save_project_from_ui(path) is False

    assert seen == [(path, _schema(path))]
    assert path.read_bytes() == original
    assert window._project_dirty.is_dirty is True
    assert window._project_dirty.revision == revision
    assert window._project_path == path


def test_accept_writes_format_9_once_and_does_not_ask_again(win, tmp_path, monkeypatch):
    window, state = win
    path = _old_project(window, tmp_path)
    _go_multi(window, state)
    seen = []
    _answer(monkeypatch, window, "save", seen)

    assert window._save_project_from_ui(path) is True
    assert _schema(path) == pio.FRF_MULTI_OUTPUT_SCHEMA_VERSION
    assert window._project_dirty.is_dirty is False
    window._project_dirty.mark_user_mutation()
    assert window._save_project_from_ui(path) is True
    assert len(seen) == 1


def test_save_copy_keeps_the_old_file_for_older_versions(win, tmp_path, monkeypatch):
    window, state = win
    path = _old_project(window, tmp_path)
    original = path.read_bytes()
    _go_multi(window, state)
    copy = tmp_path / "bench-multi.tlproj"
    _answer(monkeypatch, window, "copy", [])
    monkeypatch.setattr(window, "_choose_project_copy_path", lambda current: copy)

    assert window._save_project_from_ui(path) is True

    assert path.read_bytes() == original
    assert _schema(copy) == pio.FRF_MULTI_OUTPUT_SCHEMA_VERSION
    assert window._project_path == copy
    assert window._project_dirty.is_dirty is False


def test_copy_dialog_cancel_saves_nothing(win, tmp_path, monkeypatch):
    window, state = win
    path = _old_project(window, tmp_path)
    original = path.read_bytes()
    _go_multi(window, state)
    _answer(monkeypatch, window, "copy", [])
    monkeypatch.setattr(window, "_choose_project_copy_path", lambda current: None)

    assert window._save_project_from_ui(path) is False
    assert path.read_bytes() == original
    assert window._project_dirty.is_dirty is True


def test_new_file_is_told_about_the_format_too(win, tmp_path, monkeypatch):
    window, state = win
    _go_multi(window, state)
    seen = []
    _answer(monkeypatch, window, "save", seen)
    path = tmp_path / "fresh.tlproj"
    assert window._save_project_from_ui(path) is True
    assert seen == [(path, None)]


def test_failed_atomic_replace_keeps_the_original(win, tmp_path, monkeypatch):
    window, state = win
    path = _old_project(window, tmp_path)
    original = path.read_bytes()
    _go_multi(window, state)
    _answer(monkeypatch, window, "save", [])
    warnings = []
    monkeypatch.setattr(
        "mf4_analyzer.ui.main_window._project_io_mixin.QMessageBox.warning",
        lambda *args, **kwargs: warnings.append(args),
    )

    def refuse(_src, _dst):
        raise OSError("disk full")

    monkeypatch.setattr(pio.os, "replace", refuse)

    assert window._save_project_from_ui(path) is False
    assert path.read_bytes() == original
    assert window._project_dirty.is_dirty is True
    assert warnings
    leftovers = [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]
    assert leftovers == []


def test_single_pair_and_programmatic_saves_never_ask(win, tmp_path, monkeypatch):
    window, state = win
    seen = []
    _answer(monkeypatch, window, "cancel", seen)
    path = tmp_path / "single.tlproj"
    assert window._save_project_from_ui(path) is True     # single pair
    _go_multi(window, state)
    assert window.save_project(path) is True              # programmatic
    assert seen == []
    assert _schema(path) == pio.FRF_MULTI_OUTPUT_SCHEMA_VERSION


@pytest.mark.parametrize("existing, expected", [
    (8, {"覆盖为新格式", "另存副本…", "取消"}),
    (None, {"按新格式保存", "取消"}),
])
def test_real_dialog_defaults_to_cancel_and_names_the_choices(win, monkeypatch, tmp_path, existing, expected):
    from PyQt5.QtWidgets import QMessageBox

    window, _state = win
    shown = []

    def fake_exec(box):
        shown.append(({b.text() for b in box.buttons()}, box.defaultButton().text(), box.text()))
        return 0

    monkeypatch.setattr(QMessageBox, "exec_", fake_exec)
    choice = window._confirm_multi_output_project_save(tmp_path / "a.tlproj", existing)
    assert choice == "cancel"
    buttons, default, text = shown[0]
    assert buttons == expected and default == "取消"
    assert "旧版本" in text and "9" in text
