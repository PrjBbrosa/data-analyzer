"""Run the actual import workflow including the target-object handoff."""
from threading import Event

import pytest

from mf4_analyzer.ui.main_window.file_scope_follow import FollowPrefs
from mf4_analyzer.ui.view_template import CHANNELS_ONLY, TemplateChannel, ViewTemplate
from tests._helpers import wwt_factory as wwt
from tests._helpers.import_tasks import wait_for_imports
from tests.ui.test_import_coordinator import _csv_file, _csv_result, _main_window
from tests.ui.test_wwt_import_flow import _stub_wwt_ui


def _enable(w, names=("sig",)):
    c = w._view_templates
    template = ViewTemplate("t", "转向", tuple(TemplateChannel(name) for name in names), CHANNELS_ONLY)
    assert c.commit([template], "t")


def _broker(*args, **kwargs):
    return _csv_result()


def test_multiple_first_only_preserves_blank_identity_and_session(qtbot, monkeypatch, tmp_path):
    w, errors = _main_window(qtbot, monkeypatch, _broker)
    _enable(w, ("sig", "missing"))
    w.navigator.set_follow_prefs(FollowPrefs(False, False, False))
    manager = w.view_manager
    original = manager.get(0)
    renders = []
    render = w._render_view_to_canvas

    def count(idx, *args, **kwargs):
        renders.append(idx)
        return render(idx, *args, **kwargs)

    monkeypatch.setattr(w, "_render_view_to_canvas", count)
    w._start_import_paths([_csv_file(tmp_path / name) for name in ("a.csv", "b.csv", "c.csv")])
    wait_for_imports(w)
    assert not errors
    assert len(manager.views) == 3
    assert manager.get(0) is not original and manager.get(0).view_id == original.view_id
    assert manager.active == 0 and renders == [0]
    assert w._focused_time_view_state()[1] is manager.get(0)
    for view, fid in zip(manager.views, w.files):
        assert view.attached_file_ids == [fid] and view.checked == [(fid, "sig")]
        assert view.template_link == {"id": "t", "name": "转向"}
    assert w._view_templates.bar.status_button.text() == "缺 1 个"
    path = tmp_path / "saved.tlproj"
    assert w.save_project(path)
    w.open_project(path)
    wait_for_imports(w)
    assert len(manager.views) == 3
    assert all(v.template_link["id"] == "t" for v in manager.views)
    assert not w._project_dirty.is_dirty
    assert not errors


@pytest.mark.parametrize("reason", ["missing", "capacity", "danger", "replace", "disabled", "analysis"])
def test_ordinary_attachment_fallback(reason, qtbot, monkeypatch, tmp_path):
    w, errors = _main_window(qtbot, monkeypatch, _broker)
    c = w._view_templates
    if reason != "disabled":
        _enable(w, ("other",) if reason == "missing" else ("sig",))
    current = w.view_manager.get(0)
    if reason == "analysis":
        w._on_mode_changed("fft")
        current = w.analysis_managers["fft"].get(0)
    if reason == "capacity":
        current.name = "保留此空白页"
        w.view_manager.max_views = 1
    if reason == "danger":
        monkeypatch.setattr(c, "confirm_risk", lambda state, *, automatic: not automatic)
    options = {"replace_fids": ("old",)} if reason == "replace" else None
    w._start_import_paths([_csv_file(tmp_path / "a.csv")], load_kwargs=options)
    wait_for_imports(w)
    assert not errors
    assert len(w.view_manager.views) == 1 and w.view_manager.get(0).template_link is None
    fid, = w.files
    assert current.attached_file_ids == [fid]


@pytest.mark.parametrize("cancel", [False, True])
def test_mid_import_focus_change_or_cancel(qtbot, monkeypatch, tmp_path, cancel):
    started, release = Event(), Event()

    def broker(*a, **kw):
        started.set()
        assert release.wait(3)
        return _csv_result()

    w, errors = _main_window(qtbot, monkeypatch, broker)
    _enable(w)
    w._start_import_paths([_csv_file(tmp_path / "a.csv")])
    qtbot.waitUntil(started.is_set)
    try:
        w._on_view_new()
        if cancel:
            w._imports.cancel()
    finally:
        release.set()
    wait_for_imports(w)
    assert not errors
    assert w.view_manager.active == 1 and not w.view_manager.get(1).checked
    assert len(w.view_manager.views) == (2 if cancel else 3)
    if not cancel:
        assert w.view_manager.get(2).template_link["id"] == "t"


def test_single_failure_does_not_skip_following_file(qtbot, monkeypatch, tmp_path):
    def broker(method, path, **kwargs):
        if str(path).endswith("bad.csv"):
            raise ValueError("bad csv")
        return _csv_result()

    w, errors = _main_window(qtbot, monkeypatch, broker)
    _enable(w)
    w._start_import_paths([_csv_file(tmp_path / name) for name in ("bad.csv", "a.csv")])
    wait_for_imports(w)
    assert len(errors) == 1
    assert len(w.files) == 1 and w.view_manager.get(0).template_link["id"] == "t"


@pytest.mark.parametrize("accept", [False, True])
def test_wwt_layout_precedes_template(accept, qtbot, monkeypatch, tmp_path):
    from mf4_analyzer.ui.main_window import MainWindow

    w = MainWindow()
    qtbot.addWidget(w)
    path = wwt.multi_window_overlap_and_formula(tmp_path / "multi.wwt")
    _enable(w, (wwt.FORM_Y,))
    _stub_wwt_ui(w, monkeypatch, accept=accept)
    w._load_one(str(path))
    wait_for_imports(w)
    assert not w._imports.failures
    if accept:
        assert len(w.view_manager.views) == wwt.MULTI_WINDOW_COUNT
        assert not any(view.template_link for view in w.view_manager.views)
    else:
        assert len(w.view_manager.views) == 1
        assert w.view_manager.get(0).template_link["id"] == "t"


def test_auto_apply_and_project_reopen_fill_preview_without_dirtying(qtbot, monkeypatch, tmp_path):
    from mf4_analyzer.ui.view_template import KeepFlags, TemplateXAxis

    w, errors = _main_window(qtbot, monkeypatch, _broker)
    c = w._view_templates
    template = ViewTemplate("t", "转向", (TemplateChannel("sig"),), KeepFlags(True, False, False),
                            TemplateXAxis())
    assert c.commit([template], "t")
    w._start_import_paths([_csv_file(tmp_path / "a.csv")])
    wait_for_imports(w)
    qtbot.waitUntil(lambda: c.previews.get("t") is not None)
    assert w.save_project(tmp_path / "saved.tlproj")
    c.previews.remove("t")
    w.open_project(tmp_path / "saved.tlproj")
    wait_for_imports(w)
    qtbot.waitUntil(lambda: c.previews.get("t") is not None)
    assert not w._project_session_is_dirty() and not errors
