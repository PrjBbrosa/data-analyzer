"""Source operations must leave every View that does not use that source alone.

Rules: docs/analyzer/specs/2026-12-22-stability-consolidation-spec.md, section 5.
Each step checks the View data, the visible controls, the plotted data and the
project file. One fault-contained process per seed, like the other replays.
"""
import copy
import faulthandler
import json
import os
from pathlib import Path
import random
import subprocess
import sys

import pytest

from tests._helpers.analysis_views import assert_controls_show_view

_ROOT = Path(__file__).resolve().parents[2]
_CHILD = "TRACELAB_MULTISOURCE_TEST_CHILD"
if _CHILD not in os.environ:
    pytestmark = pytest.mark.static_source  # Qt fixtures run in the child only.

_SECTIONS = ("time", "fft", "fft_time", "order", "frf")
_RATES = dict(A=1000, B=2000, C=4000, D=500, E=3000)
_TONES = dict(A=20, B=30, C=40, D=50, E=60)
_AMPLITUDES = dict(A=1.0, B=2.0, C=3.0, D=4.0, E=5.0)  # Tells drawn files apart.


@pytest.mark.parametrize("section", _SECTIONS)
@pytest.mark.parametrize("seed", [
    *range(4), *(pytest.param(i, marks=pytest.mark.slow) for i in range(4, 40)),
])
def test_multisource_operations(section, seed, request):
    if _CHILD in os.environ:
        get = request.getfixturevalue
        faulthandler.dump_traceback_later(50)
        try:
            _exercise(section, seed, get("qapp"), get("qtbot"), get("tmp_path"),
                      get("monkeypatch"))
        finally:
            faulthandler.cancel_dump_traceback_later()
        return

    env = dict(os.environ, PYTHONPATH=str(_ROOT), QT_QPA_PLATFORM="offscreen",
               PYTHONFAULTHANDLER="1", PYTEST_ADDOPTS="", **{_CHILD: "1"})
    try:
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-o", "addopts=", "-q", "-s",
             "--tb=short", "-p", "no:cacheprovider", request.node.nodeid],
            cwd=_ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            timeout=70, text=True, errors="replace",
        )
    except subprocess.TimeoutExpired as exc:
        pytest.fail(f"{section} seed={seed} timeout\n{exc.stdout!r}", pytrace=False)
    if result.returncode:
        pytest.fail(f"{section} seed={seed} rc={result.returncode}\n{result.stdout}", pytrace=False)


def _csv(tmp_path, name):
    import numpy as np
    import pandas as pd

    t = np.arange(3000) / _RATES[name]
    phase, amplitude = 2 * np.pi * _TONES[name] * t, _AMPLITUDES[name]
    path = tmp_path / f"{name}.csv"
    pd.DataFrame(dict(
        time=t, speed=amplitude * np.sin(phase), torque=np.cos(phase), rpm=1200.0,
    )).to_csv(path, index=False)
    return str(path)


def _name(w, fid):
    """File identity that survives a project reopen."""
    return Path(w.files[fid].filepath).stem


def _named(w, value):
    """Replace runtime file ids by file names inside plain containers."""
    if isinstance(value, dict):
        return {k: _named(w, v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_named(w, v) for v in value]
    if isinstance(value, float):
        return round(value, 6)
    return _name(w, value) if isinstance(value, str) and value in w.files else value


def _views(w):
    from mf4_analyzer.ui.analysis_view_state import DERIVED_PARAMS

    out = {}
    for section, manager in w.analysis_managers.items():
        for view in manager.views:
            params = dict(view.params)
            assert not DERIVED_PARAMS & params.keys()
            if not any(p.sources for p in view.panes):
                params.pop("fs", None)  # An empty View has no signal to sample.
            out[section, view.view_id] = {
                "params": params,
                "compare": dict(view.compare),
                "panes": [{
                    "sources": list(p.sources), "rpm": p.rpm_source,
                    "input": p.input_source, "outputs": list(p.output_sources),
                    "range": p.time_range, "remarks": p.remarks,
                } for p in view.panes],
            }
    for view in w.view_manager.views:
        alignment = view.time_alignment
        out["time", view.view_id] = {
            "checked": list(view.checked), "xlim": view.xlim, "remarks": view.remarks,
            "reference": alignment.get("reference"),
            "shifts": {_name(w, fid): delta for fid, delta in alignment.get("shifts", {}).items()},
        }
    return _named(w, copy.deepcopy(out))


def _canvases(w, section):
    if section == "time":
        return [w.canvas_time, w.chart_stack.secondary_canvas()]
    page = w._analysis_page(section)
    return [page.pane_canvas(i) for i in range(page.pane_count())]


def _picture(canvas, *, reopened=False):
    """What is drawn: every visible curve and image, with the visible ranges.

    Reopening repaints at another moment, so a decimated time curve may keep
    other samples. It is then identified by its amplitude instead. A heatmap
    slice starts from its default position again, so only the map counts.
    """
    import hashlib

    import numpy as np
    import pyqtgraph as pg

    if not canvas.has_plotted_result():
        return None
    drawn, ranges = [], []
    for item in canvas._glw.scene().items():
        if isinstance(item, pg.ViewBox) and item.isVisible():
            ranges.append(tuple(np.round(item.viewRange(), 4).ravel()))
        if not item.isVisible():
            continue
        if isinstance(item, pg.PlotCurveItem):
            data = item.getData()
        elif isinstance(item, pg.ImageItem):
            data = (item.image,)
        else:
            continue
        name = type(item).__name__
        if data[0] is None or not len(data[0]):
            continue
        if reopened and name in ("TimePlotCurveItem", "PreviewPlotCurveItem"):
            drawn.append((name, 0, f"{np.nanmax(data[1]):.1f}"))
        else:
            digest = hashlib.sha1(b"".join(
                np.ascontiguousarray(np.round(np.asarray(d, float), 9)).tobytes() for d in data
            )).hexdigest()[:10]
            drawn.append((name, len(data[0]), digest))
    assert drawn, "a plotted canvas draws nothing"
    images = [entry for entry in drawn if entry[0] == "_SmoothImageItem"]
    if reopened and images:
        return images, canvas.capture_xy_viewport()
    return sorted(drawn), sorted(ranges)


def _pictures(w, section, **kwargs):
    return [_picture(canvas, **kwargs) for canvas in _canvases(w, section)]


def _settle(app, qtbot, w, section):
    from PyQt5.QtCore import QEvent

    app.processEvents()
    app.sendPostedEvents(None, QEvent.DeferredDelete)
    if section != "time":
        qtbot.waitUntil(lambda: not w._analysis_jobs.is_busy(section), timeout=10000)
    qtbot.waitUntil(lambda: all(
        c.capture_quality_settled() for c in _canvases(w, section) if c.has_plotted_result()
    ), timeout=5000)
    app.processEvents()


def _select(combo, target):
    combo.setCurrentIndex(next(i for i in range(combo.count()) if combo.itemData(i) == target))


def _compute(w, section, app, qtbot):
    if section == "time":
        return
    ctx = w._analysis_ctx(section)
    page = w._analysis_page(section)
    state = w.analysis_managers[section].get(0)
    focus = page.focused_index()
    button = getattr(ctx, {"fft": "btn_fft", "order": "btn_ot"}.get(section, "btn_compute"))
    # FRF computes the focused pane, the other sections compute the whole View
    # from any pane that has a source.
    ready = [i for i, p in enumerate(state.panes) if p.sources or p.input_source]
    for index in ready if section == "frf" else ready[:1]:
        page.set_focused_index(index)
        assert button.isEnabled()
        button.click()
        _settle(app, qtbot, w, section)
    page.set_focused_index(focus)
    _settle(app, qtbot, w, section)


def _setup(w, section, left, right, app, qtbot):
    """Build a two-pane layout through the same entry points the UI uses."""
    if section == "time":
        for index, fid in enumerate((left, right)):
            if index:
                w._on_view_new()
            w._attach_files_to_focused_view(list(w.files))
            w.navigator.set_checked_channels([(fid, "speed")])
            w.channel_list.channels_changed.emit()
            app.processEvents()
        w._switch_view(0)
        w.view_tabbar.split_requested.emit(1)
        for canvas, limits in zip(_canvases(w, section), ((0.1, 0.5), (0.2, 0.6))):
            canvas.restore_visible_xlim(limits)
        app.processEvents()
        w._capture_focused_view()
        return
    w.toolbar._set_mode(section)
    w._attach_files_to_active_context(list(w.files))
    page, ctx = w._analysis_page(section), w._analysis_ctx(section)
    page.tabbar.split_requested.emit(0)
    for index, fid in enumerate((left, right)):
        page.set_focused_index(index)
        if section == "fft":
            w.navigator.set_checked_channels([(fid, "speed")])
            w.navigator.channels_changed.emit()
        elif section == "frf":
            assert ctx.set_input_source((fid, "speed"))
            assert ctx.set_output_source((fid, "torque"))
            ctx.spin_t_win.setValue(0.25)
        else:
            if section == "order":
                _select(ctx.combo_rpm, (fid, "rpm"))
            else:
                ctx.combo_nfft.setCurrentText("512")
            _select(ctx.combo_sig, (fid, "speed"))
    page.set_focused_index(0)
    _compute(w, section, app, qtbot)


def _focus(w, section, index):
    if section == "time":
        stack = w.chart_stack
        stack.set_focused_card((stack._time_card, stack._secondary_card)[index])
    else:
        w._analysis_page(section).set_focused_index(index)


def _panes(w, section):
    """Displayed (sources, rpm, input, outputs) per pane, by file name."""
    if section == "time":
        manager = w.view_manager
        views = [manager.get(manager.active), manager.get(manager.split_with)]
        return [(_named(w, view.checked), None, None, []) for view in views]
    return [
        (_named(w, p.sources), _named(w, p.rpm_source), _named(w, p.input_source),
         _named(w, list(p.output_sources)))
        for p in w.analysis_managers[section].get(0).panes
    ]


def _check_controls(w, section, focus, used):
    """The Inspector shows the focused pane, never the last touched file."""
    sources, rpm, source, outputs = _panes(w, section)[focus]
    if section == "frf":
        ctx = w._analysis_ctx(section)
        assert _named(w, ctx.input_source()) == source
        assert _named(w, list(ctx.output_sources())) == outputs
        return
    checked = [[fid, ch] for fid, ch, _ in w.navigator.get_checked_channels()]
    assert _named(w, checked) == sources
    if section == "time":
        return
    ctx = w._analysis_ctx(section)
    if section == "order":
        assert _named(w, ctx.current_rpm()) == rpm
    if not sources:
        return
    if section in ("fft_time", "order") and None not in used:
        assert ctx.spin_fs.text() == "多采样率"
    else:
        assert ctx.fs() == pytest.approx(_RATES[used[focus]])


def _check_saved(w, path):
    """The file holds exactly the Views that were just verified."""
    data = json.loads(path.read_text(encoding="utf-8"))
    for view, row in zip(w.view_manager.views, data["views"], strict=True):
        assert row.get("time_alignment", {}) == view.time_alignment
        assert ("time_alignment" in row) == bool(view.time_alignment)
    for section, manager in w.analysis_managers.items():
        saved = data["analysis_views"][section]["views"]
        assert saved == json.loads(json.dumps([v.to_dict() for v in manager.views]))


def _exercise_alignment(w, seed, used, app, qtbot, path):
    """Try both panes across seeds, then return to the single-file close scenario."""
    import numpy as np

    focus = seed % 2
    _focus(w, "time", focus)
    pair = [fid for fid in w.files if _name(w, fid) in used]
    reference, moving = pair
    w.navigator.set_checked_channels([(fid, "speed") for fid in pair])
    w.navigator.channels_changed.emit()
    _settle(app, qtbot, w, "time")
    owner = w.view_manager.get(focus)
    key = ("time", owner.view_id)
    views = _views(w)
    both = _canvases(w, "time")
    other = _picture(both[1 - focus])
    samples = {fid: (w.files[fid].time_array.copy(), w.files[fid].data["speed"].to_numpy().copy())
               for fid in pair}
    shift = (-1 if seed % 4 < 2 else 1) * (seed + 1) / 1000
    for op, value in (("align", shift), ("clear_alignment", 0)):
        print("time", seed, op, "focus", focus, flush=True)
        if op == "align":
            w._time_align.start()
            w._time_align.set_shift(moving, value)
            w._time_align.finish()
        else:
            w._time_align.reset_file(moving)
        _settle(app, qtbot, w, "time")
        views[key]["reference"] = _name(w, reference) if value else None
        views[key]["shifts"] = {_name(w, moving): value} if value else {}
        assert _views(w) == views
        assert _picture(both[1 - focus]) == other
        _check_controls(w, "time", focus, used)
        for fid, (clock, y) in samples.items():
            np.testing.assert_array_equal(w.files[fid].time_array, clock)
            np.testing.assert_array_equal(w.files[fid].data["speed"], y)
            x, signal, *_ = both[focus].channel_data[w.files[fid].get_prefixed_channel("speed")]
            np.testing.assert_array_equal(x, clock + (value if fid == moving else 0))
            np.testing.assert_array_equal(signal, y)
        assert w.save_project(path)
        _check_saved(w, path)
    original = next(fid for fid in pair if _name(w, fid) == used[focus])
    w.navigator.set_checked_channels([(original, "speed")])
    w.navigator.channels_changed.emit()
    _focus(w, "time", 0)
    _settle(app, qtbot, w, "time")


def _settled(views, section, used):
    """A View Fs that was mixed becomes the rate of the one remaining source."""
    if None in used and section in ("fft_time", "order"):
        for key, view in views.items():
            if key[0] == section:
                view["params"]["fs"] = next(_RATES[name] for name in used if name)
    return views


def _exercise(section, seed, app, qtbot, tmp_path, patch):
    from mf4_analyzer.ui.main_window import MainWindow
    from tests._helpers.import_tasks import wait_for_imports

    rng = random.Random(seed)
    w = MainWindow()
    qtbot.addWidget(w)
    w.resize(1500, 900)
    w.show()
    qtbot.waitExposed(w)
    for name in "ABCD":
        w.load_file(_csv(tmp_path, name))
        wait_for_imports(w)
    patch.setattr(w, "_confirm_global_file_close", lambda *args, **kwargs: True)
    left, right = rng.sample("ABCD", 2)
    by_name = {_name(w, fid): fid for fid in w.files}
    _setup(w, section, by_name[left], by_name[right], app, qtbot)
    path = tmp_path / "walk.tlproj"
    assert w.save_project(path)  # Materialize defaults of untouched sections.
    _settle(app, qtbot, w, section)

    used = [left, right]  # File name per pane, None once its file is closed.
    if section == "time":
        _exercise_alignment(w, seed, used, app, qtbot, path)
    focus = 0
    views, pictures = _views(w), _pictures(w, section)
    assert None not in pictures and pictures[0] != pictures[1]

    ops = ["activate", "open", "close_unrelated", "close_unrelated", "focus",
           "section", "save", "reopen", "focus", "activate"]
    rng.shuffle(ops)
    # Closing a used file ends most invariants, so it runs in the second half.
    ops.insert(rng.randrange(len(ops) // 2, len(ops) + 1), "close_used")
    for step, op in enumerate([*ops, "save"]):
        print(section, seed, step, op, "used", used, "focus", focus, flush=True)
        by_name = {_name(w, fid): fid for fid in w.files}
        spare = sorted(set(by_name) - set(used))
        if op == "activate":
            w.navigator.set_active(rng.choice(list(w.files)))
        elif op == "open":
            w.load_file(_csv(tmp_path, "E"))
            wait_for_imports(w)
        elif op == "close_unrelated":
            w.navigator.file_group_close_requested.emit([by_name[rng.choice(spare)]])
        elif op == "focus":
            focus = 1 - focus
            _focus(w, section, focus)
        elif op == "section":
            w.toolbar._set_mode("fft" if section == "time" else "time")
            app.processEvents()
            w.toolbar._set_mode(section)
        elif op == "save":
            assert w.save_project(path)
            _check_saved(w, path)
        elif op == "reopen":
            # A fresh result on both sides: axes linked to a pane that is gone
            # keep its range until the next computation.
            _compute(w, section, app, qtbot)
            loose = _pictures(w, section, reopened=True)
            assert w.save_project(path)
            views = _settled(views, section, used)
            w.close_project(already_confirmed=True)
            w.open_project(path)
            wait_for_imports(w)
            _settle(app, qtbot, w, section)
            assert _views(w) == views
            focus = 0
            _focus(w, section, focus)
            _compute(w, section, app, qtbot)
            for index in range(2):
                again = _pictures(w, section, reopened=True)[index]
                assert again == loose[index], (step, op, index)
            pictures = _pictures(w, section)
        elif op == "close_used":
            index = rng.randrange(2)
            w.navigator.file_group_close_requested.emit([by_name[used[index]]])
            used[index] = None
            pictures[index] = None
            assert _panes(w, section)[index] == ([], None, None, [])
        _settle(app, qtbot, w, section)
        current = _views(w)
        if op == "close_used":
            # Only the pane that lost its file may change.
            for key, view in views.items():
                if key[0] != section:
                    continue
                if section == "time":
                    order = [v.view_id for v in w.view_manager.views]
                    if order.index(key[1]) == index:
                        views[key] = current[key]
                    continue
                view["panes"][index] = current[key]["panes"][index]
        views = _settled(views, section, used)
        assert current == views, (step, op)
        drawn = _pictures(w, section)
        for index in range(2):
            assert drawn[index] == pictures[index], (step, op, index)
        _check_controls(w, section, focus, used)
        for key in w.analysis_managers:
            assert_controls_show_view(w, key)
