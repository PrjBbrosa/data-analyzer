"""R3/R4: replay mixed overlay edits and reopen a multi-source project.

One isolated process per seed traverses all five sections in shuffled order.
Heatmaps have movable slices. FRF has no per-pane chart appearance role.
These tests use fixture results for the heatmaps and FRF.
"""
import json
import os
from pathlib import Path
import random
import subprocess
import sys

import pytest

from mf4_analyzer.ui.main_window import MainWindow
from mf4_analyzer.ui_kit.motion import POLICY_OFF
from tests._helpers.import_tasks import wait_for_imports
from tests.ui.test_project_session import _add_remark_on_first_axis
from tests.ui.test_section_page_transition import _seed_all_section_cache_homes
from tests.ui.test_view_appearance_isolation import _apply_chart_options
from tests.ui.test_view_switch_integration import _make_loaded_window

_ROOT = Path(__file__).resolve().parents[2]
_CHILD = "TRACELAB_ROUNDTRIP_CHILD"


@pytest.mark.parametrize("seed", [
    0, *(pytest.param(i, marks=pytest.mark.slow) for i in range(1, 40)),
])
def test_view_interaction_roundtrip(seed, request):
    if _CHILD in os.environ:
        _exercise(seed, **{k: request.getfixturevalue(k) for k in (
            "qapp", "qtbot", "tmp_path", "loaded_csv", "monkeypatch",
        )})
        return
    env = dict(os.environ, PYTHONPATH=str(_ROOT), QT_QPA_PLATFORM="offscreen",
               PYTHONFAULTHANDLER="1", PYTEST_ADDOPTS="", **{_CHILD: "1"})
    try:
        child = subprocess.run(
            [sys.executable, "-m", "pytest", "-o", "addopts=", "-q", "-s",
             "--tb=short", "-p", "no:cacheprovider", request.node.nodeid],
            cwd=_ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            timeout=60, text=True, errors="replace",
        )
    except subprocess.TimeoutExpired as exc:
        pytest.fail(f"roundtrip timeout seed={seed}\n{exc.stdout!r}", pytrace=False)
    if child.returncode:
        pytest.fail(f"roundtrip seed={seed} rc={child.returncode}\n{child.stdout}", pytrace=False)


def _edit_cursor(w, section, canvas, qapp, rng):
    stack = w.chart_stack
    if section in ("fft_time", "order"):
        canvas.set_slice_direction("x")
        canvas._select_slice_at(0.0, 0.0)
        first = canvas._slice_x_idx
        canvas._select_slice_at(rng.uniform(0.2, 0.4), 0.0)
        assert canvas._slice_x_idx > first
        return
    if section == "time":
        stack.set_cursor_mode("dual")
        canvas.restore_cursor_placement({"ax": 0.1, "bx": 0.2})
        canvas.restore_cursor_placement({"ax": 0.15, "bx": 0.35})
    else:
        w._analysis_page(section).focused_card().set_cursor_mode("dual")
        canvas.set_dual_cursor_frequencies(1, 10)
        canvas.set_dual_cursor_frequencies(10, 20)
    qapp.processEvents()
    placement = canvas.snapshot_cursor_placement()
    if section == "time":
        assert placement == pytest.approx({"ax": 0.15, "bx": 0.35})
    else:
        # The spectrum snaps to the closest FFT bin, FRF to the fixture grid.
        assert placement == pytest.approx({"ax": 10, "bx": 20}, abs=0.05)
    stack._pill._pin_btn.click()
    qapp.processEvents()
    records = stack.pinned_cursors_for_canvas(canvas).records
    assert len(records) == 1
    assert (records[0].ax, records[0].bx) == pytest.approx((placement["ax"], placement["bx"]))


def _edit_remarks(section, canvas, rng):
    canvas.set_remark_enabled(True)
    for i in range(2):
        if section == "time":
            _add_remark_on_first_axis(canvas, rng.uniform(0.15, 0.35), 0)
        elif section == "fft":
            canvas.add_remark_at("amp", rng.uniform(5, 40), 1)
        elif section == "frf":
            canvas.add_remark_at("magnitude", rng.choice([10, 20, 40]))
        else:
            canvas.add_remark_at(rng.uniform(0.1, 0.4), rng.uniform(1, 8))
        assert canvas.remark_count() == 1
        if i == 0:
            canvas.clear_remarks()
            assert not canvas.snapshot_remarks()
    canvas.set_remark_enabled(False)


def _edit_style(w, section, canvas, title, monkeypatch):
    if section == "time":
        _apply_chart_options(w, canvas, canvas.axes_list[0], monkeypatch,
                             title=title, curve_color="#ab4512")
        assert title in canvas.axes_list[0].get_title()
        return

    def edit(_parent, handle, **kwargs):
        handle.set_title(title)
        if section == "fft":
            handle.get_lines()[0].set_color("#ab4512")
        return True

    monkeypatch.setattr("mf4_analyzer.ui._axis_interaction.edit_chart_options_dialog", edit)
    assert canvas.open_chart_options_dialog()
    role = "spectrum" if section == "fft" else "heatmap"
    pane = w.analysis_managers[section].get(0).panes[0]
    assert pane.chart_appearances[role]["title"] == title
    if section == "fft":
        assert list(pane.chart_appearances[role]["line_colors"].values()) == ["#ab4512"]


def _exercise(seed, qapp, qtbot, tmp_path, loaded_csv, monkeypatch):
    rng = random.Random(seed)
    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    fid = _seed_all_section_cache_homes(qtbot, qapp, w)
    w.chart_stack.set_page_transition_motion_policy(POLICY_OFF)
    expected = {}
    for section in rng.sample(["time", "fft", "order", "fft_time", "frf"], 5):
        print(f"seed={seed} section={section}", flush=True)
        w.toolbar._set_mode(section)
        qapp.processEvents()
        canvas = w.canvas_time if section == "time" else w._analysis_page(section).pane_canvas(0)
        untouched = _intent(w)
        actions = ["cursor", "remarks"]
        if section != "frf":
            actions.append("style")
        rng.shuffle(actions)
        for step, action in enumerate(actions):
            print(f"seed={seed} section={section} step={step} {action}", flush=True)
            if action == "cursor":
                _edit_cursor(w, section, canvas, qapp, rng)
            elif action == "remarks":
                _edit_remarks(section, canvas, rng)
            else:
                _edit_style(w, section, canvas, f"{section}-{seed}", monkeypatch)
            qapp.processEvents()
            for key, actual in _intent(w).items():
                if key[0] != section:
                    assert actual == untouched[key], (key, section, step, action)
        expected[section] = canvas.snapshot_remarks()
        assert len(expected[section]) == 1
    # Leave the last edited canvas so even a last-step Time edit is committed.
    if w.chart_stack.current_mode() == "time":
        w.toolbar._set_mode("fft")
        qapp.processEvents()
    w.toolbar._set_mode("time")
    qapp.processEvents()
    for section, remarks in expected.items():
        owner = _owner(w, section)
        assert owner.remarks == remarks, section
        if section in ("time", "fft", "frf"):
            assert owner.cursor_mode == "dual"
            pin, = owner.pinned_cursors.records
            assert owner.cursor_placement == pytest.approx({"ax": pin.ax, "bx": pin.bx})

    second = tmp_path / "second.csv"
    second.write_bytes(Path(loaded_csv).read_bytes())
    w.load_file(str(second))
    wait_for_imports(w)
    other, = set(w.files) - {fid}
    _compare_sources(w, qapp, rng, fid, other)
    w.toolbar._set_mode("time")
    qapp.processEvents()
    path = tmp_path / "mixed.tlproj"
    before = _intent(w)
    assert w.save_project(path)
    assert _intent(w) == before
    print(f"seed={seed} reopen", flush=True)
    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.resize(1400, 820)
    restored.show()
    restored.chart_stack.set_page_transition_motion_policy(POLICY_OFF)
    restored.open_project(path)
    wait_for_imports(restored)
    qapp.processEvents()
    qtbot.waitUntil(lambda: restored._analysis_jobs.progress_token("restore") is None and not any(
        restored._analysis_jobs.is_busy(s) for s in ("fft_time", "order", "frf")
    ), timeout=10000)
    qapp.processEvents()
    after = _intent(restored)
    for key in before:
        assert after[key] == before[key], key
    assert before == after
    resaved = tmp_path / "resaved.tlproj"
    assert restored.save_project(resaved)
    # The live checks below focus on the edited fields. Additionally compare
    # every serialized View, including params, axis intent and link settings.
    assert _intent(restored, resaved) == _intent(w, path)
    for key, fields in _intent(restored).items():
        assert fields == before[key], key
    drop, = [f for f, data in restored.files.items() if data.filepath == second]
    monkeypatch.setattr(restored, "_confirm_global_file_close", lambda *a, **kw: True)
    restored._on_file_close_requested(drop)
    qapp.processEvents()
    for key, fields in _intent(restored).items():
        if key[0] != "time" and str(second) not in before[key]["files"]:
            assert fields == before[key], key
    assert len(restored.files) == 1 and drop not in restored.files
    remaining, = restored.files
    fft = restored.analysis_managers["fft"]
    assert [v.panes[0].sources for v in fft.views] == [
        [(remaining, "speed")], [(remaining, "speed")], [],
    ]
    assert restored.canvas_time.remark_count() == 1
    restored.canvas_time.clear_remarks()
    assert not restored.canvas_time.snapshot_remarks()
    assert restored.save_project(tmp_path / "continued.tlproj")
    assert not _owner(restored, "time").remarks
    for key, fields in _intent(restored).items():
        if key[0] != "time" and str(second) not in before[key]["files"]:
            assert fields == before[key], key


def _owner(w, section):
    if section == "time":
        return w.view_manager.get(0)
    return w.analysis_managers[section].get(0).panes[0]


def _compare_sources(w, qapp, rng, fid, other):
    w.toolbar._set_mode("fft")
    qapp.processEvents()
    page = w._analysis_page("fft")
    bar = page.tabbar
    m = w.analysis_managers["fft"]
    bar.duplicate_requested.emit(0)
    qapp.processEvents()
    assert m.get(1).panes[0].sources == [(fid, "speed")]
    bar.new_requested.emit()
    qapp.processEvents()
    assert m.active == 2
    w._attach_files_to_active_context([other])
    w.navigator.set_checked_channels([(other, "speed")])
    w.navigator.channels_changed.emit()
    w.do_fft()
    qapp.processEvents()
    assert page.pane_canvas(0).has_result()
    bar.switch_requested.emit(0)
    qapp.processEvents()
    for peer in rng.sample([1, 2], 2):
        left, right = m.get(0).view_id, m.get(peer).view_id
        print(f"compare 0 -> {peer}", flush=True)
        bar.cross_view_compare_requested.emit(left, right, 0, 0)
        qapp.processEvents()
        assert w._comparison().is_open("fft")
        for view, source in ((right, fid if peer == 1 else other), (left, fid)):
            page.comparison_focus_requested.emit(view, 0)
            qapp.processEvents()
            assert [(f, c) for f, c, _ in w.navigator.get_checked_channels()] == [(source, "speed")]
        bar.end_view_comparison_requested.emit(left, 0)
        qapp.processEvents()
        assert not w._comparison().is_open("fft")


def _intent(w, saved_path=None):
    paths = {fid: str(fd.filepath) for fid, fd in w.files.items()}

    # This fixture has one logical source per path. The product uses both
    # composite tuples (live colors) and JSON-encoded keys (axis overrides).
    def canonical(v):
        if isinstance(v, (list, tuple)):
            return tuple(canonical(x) for x in v)
        if isinstance(v, dict):
            mapped = {}
            for key, value in v.items():
                if isinstance(key, str) and key.startswith("["):
                    key = json.loads(key)
                mapped[canonical(key)] = canonical(value)
            return mapped
        return paths.get(v, v)

    if saved_path is not None:
        doc = json.loads(saved_path.read_text(encoding="utf-8"))
        paths = {item["fid"]: item["path_abs"] for item in doc["files"]}
        return {key: canonical(doc[key]) for key in ("views", "view_manager", "analysis_views")}

    snapshot = {}
    for section, manager in {"time": w.view_manager, **w.analysis_managers}.items():
        for view in manager.views:
            panes = [view] if section == "time" else view.panes
            for i, pane in enumerate(panes):
                fields = {k: getattr(pane, k) for k in (
                    "checked", "sources", "rpm_source", "input_source", "output_sources",
                    "remarks", "cursor_mode", "cursor_placement", "chart_appearance",
                    "colors", "chart_appearances",
                ) if hasattr(pane, k)}
                fields["files"] = view.attached_file_ids
                fields["pins"] = [
                    (p.record_id, p.domain, p.ax, p.bx,
                     [(b.fid, b.channel, b.role) for b in p.bindings])
                    for p in pane.pinned_cursors.records
                ]
                snapshot[section, view.view_id, i] = canonical(fields)
    return snapshot


@pytest.mark.parametrize("action", ["cold_resave", "close_unrelated", "close_owner"])
def test_inactive_frequency_overlay_survives_save(
    action, qapp, qtbot, loaded_csv, tmp_path,
):
    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    fid = next(iter(w.files))
    w.chart_stack.set_page_transition_motion_policy(POLICY_OFF)
    if action != "cold_resave":
        other = tmp_path / "other.csv"
        other.write_bytes(Path(loaded_csv).read_bytes())
        w.load_file(str(other))
        wait_for_imports(w)
        drop, = set(w.files) - {fid}
    w.toolbar._set_mode("fft")
    w._attach_files_to_active_context([fid])
    w.navigator.set_checked_channels([(fid, "speed")])
    w.navigator.channels_changed.emit()
    w.do_fft()
    qapp.processEvents()
    page = w._analysis_page("fft")
    canvas = page.pane_canvas(0)
    assert canvas.has_result()
    page.focused_card().set_cursor_mode("dual")
    canvas.set_dual_cursor_frequencies(10, 20)
    canvas.set_remark_enabled(True)
    canvas.add_remark_at("amp", 10, 1)
    canvas.set_remark_enabled(False)
    assert canvas.remark_count() == 1
    position = canvas.snapshot_cursor_placement()
    w.toolbar._set_mode("time")
    qapp.processEvents()
    original = tmp_path / "before.tlproj"
    assert w.save_project(original)
    if action == "cold_resave":
        w = MainWindow()
        qtbot.addWidget(w)
        w.show()
        w.open_project(original)
        wait_for_imports(w)
    else:
        w._close(fid if action == "close_owner" else drop, force=True)
    qapp.processEvents()
    assert w.save_project(tmp_path / "after.tlproj")
    pane = _owner(w, "fft")
    if action == "close_owner":
        assert not pane.sources and not pane.remarks
        assert pane.cursor_placement is None
        return
    assert pane.cursor_mode == "dual"
    assert pane.cursor_placement == position
    assert len(pane.remarks) == 1
