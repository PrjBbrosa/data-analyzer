"""R1/R2: replay analysis actions with one fault-contained process per seed."""
import faulthandler
import json
import os
from pathlib import Path
import random
import subprocess
import sys

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_CHILD = "TRACELAB_ANALYSIS_TEST_CHILD"
if _CHILD not in os.environ:
    pytestmark = pytest.mark.static_source  # Qt fixtures run in the child only.

_HEATMAPS = ("fft_time", "order")
_SECTIONS = ("fft", *_HEATMAPS, "frf")
_TORQUE = ("motor_torque", "rack_torque")


@pytest.mark.parametrize("section", _SECTIONS)
@pytest.mark.parametrize("seed", [
    *range(4), *(pytest.param(i, marks=pytest.mark.slow) for i in range(4, 40)),
])
def test_analysis_operations(section, seed, request):
    if _CHILD in os.environ:
        get = request.getfixturevalue
        # Capture all threads before the parent enforces the hard timeout.
        faulthandler.dump_traceback_later(25)
        try:
            _exercise(section, seed, get("qapp"), get("qtbot"), get("tmp_path"), get("monkeypatch"))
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
            timeout=40, text=True, errors="replace",
        )
    except subprocess.TimeoutExpired as exc:
        pytest.fail(f"{section} seed={seed} timeout\n{exc.stdout!r}", pytrace=False)
    if result.returncode:
        pytest.fail(f"{section} seed={seed} rc={result.returncode}\n{result.stdout}", pytrace=False)


def _window(section, qtbot, tmp_path, patch):
    import numpy as np
    import pandas as pd

    from mf4_analyzer.ui.main_window import MainWindow
    from tests._helpers.import_tasks import wait_for_imports

    t = np.arange(4096) / 1024
    torque = np.sin(2 * np.pi * 42 * t) + 0.2 * np.cos(2 * np.pi * 70 * t)
    path = tmp_path / "eps.csv"
    pd.DataFrame(dict(
        time=t, motor_speed=600 + 100 * t, motor_torque=torque,
        rack_torque=2 * np.roll(torque, 1), steering_angle=np.sin(2 * np.pi * 42 * t),
    )).to_csv(path, index=False)
    w = MainWindow()
    qtbot.addWidget(w)
    w.resize(1760, 1000)
    w.show()
    w._load_one(str(path))
    wait_for_imports(w)
    for name in ("_confirm_view_delete", "_confirm_close_other_views", "_confirm_close_all_views"):
        patch.setattr(w, name, lambda *args: True)
    w.toolbar._set_mode(section)
    w._attach_files_to_active_context(list(w.files))
    return w


def _source(w, section, channel):
    fid = next(iter(w.files))
    ctx = w._analysis_ctx(section)
    if section == "frf":
        assert ctx.set_input_source((fid, "steering_angle"))
        assert ctx.set_output_source((fid, channel))
    else:
        w.navigator.set_checked_channels([(fid, channel)])
        w.navigator.channels_changed.emit()
        if section == "order":
            w._echo_combo_signal(ctx.combo_rpm, (fid, "motor_speed"))
            assert ctx.current_rpm() == (fid, "motor_speed")


def _limits(canvas, section):
    assert canvas.has_result()
    if section == "frf":
        return (canvas.get_xlim(),)  # Hz, not log ViewBox coordinates
    return canvas.capture_xy_viewport()


def _drain(app):
    from PyQt5.QtCore import QEvent

    # processEvents alone leaves every retired comparison card and scene
    # alive across the entire replay. Deliver deleteLater between user turns.
    app.processEvents()
    app.sendPostedEvents(None, QEvent.DeferredDelete)


def _exercise(section, seed, app, qtbot, tmp_path, patch):
    from PyQt5.QtCore import QPoint, QPointF, Qt
    from PyQt5.QtGui import QWheelEvent

    w = _window(section, qtbot, tmp_path, patch)
    rng = random.Random(seed)
    m = w.analysis_managers[section]
    page = w._analysis_page(section)
    bar = page.tabbar
    ctx = w._analysis_ctx(section)
    primary, secondary = rng.sample(_TORQUE, 2)
    for index, channel in enumerate((primary, secondary)):
        if index:
            bar.new_requested.emit()
            w._attach_files_to_active_context(list(w.files))
        _source(w, section, channel)
        if section == "frf":
            ctx.spin_t_win.setValue(0.5)
        _drain(app)
        compute = getattr(ctx, {"fft": "btn_fft", "order": "btn_ot"}.get(section, "btn_compute"))
        print(section, seed, "compute", index, channel, flush=True)
        assert compute.isEnabled()
        compute.click()
        print(section, seed, "dispatched", index, flush=True)
        qtbot.waitUntil(lambda: not w._analysis_jobs.is_running(section), timeout=5000)
        _drain(app)
        print(section, seed, "settled", index, flush=True)
        assert page.pane_canvas(0).has_result(), w.statusBar.currentMessage()
        pane = m.get(index).panes[0]
        key = (next(iter(w.files)), channel)
        if section == "frf":
            assert pane.output_sources == (key,)
        else:
            assert pane.sources == [key]
        _check_projection(w, section, m.get(index), 0, {})

    bar.new_requested.emit()
    bar.switch_requested.emit(0)
    host, peer, _ = m.views
    before = [_snapshot(view) for view in m.views]
    bar.cross_view_compare_requested.emit(host.view_id, peer.view_id, 0, 0)
    _drain(app)
    assert w._comparison().displayed(section) == (host.view_id, peer.view_id)
    if section in _HEATMAPS:
        page.btn_view_levels.setChecked(False)
        page.btn_view_levels.setChecked(True)
        assert w._comparison().levels_locked(section)
    page.btn_view_link.setChecked(True)
    assert w._comparison().axis_linked(section)
    _drain(app)
    roll_peer = bool(seed % 2)
    if roll_peer:
        page.comparison_focus_requested.emit(peer.view_id, 0)
    cv = page.peer_cards()[0].canvas if roll_peer else page.pane_canvas(0)
    initial = _limits(cv, section)
    viewport = cv._glw.viewport()
    plot = getattr(cv, {"frf": "_plot_magnitude", "fft": "_plot_amp"}.get(section, "_plot"))
    pos = cv._glw.mapFromScene(plot.vb.sceneBoundingRect().center())
    modifiers = [Qt.ControlModifier]
    if section in _HEATMAPS and seed % 3:
        modifiers.append(Qt.ShiftModifier)
    for modifier in modifiers:
        app.sendEvent(viewport, QWheelEvent(
            QPointF(pos), QPointF(viewport.mapToGlobal(pos)), QPoint(), QPoint(0, 120),
            Qt.NoButton, modifier, Qt.ScrollUpdate, False,
        ))
        _drain(app)
    expected = _limits(cv, section)
    assert expected[0] != pytest.approx(initial[0])
    if len(modifiers) == 2:
        assert expected[1] != pytest.approx(initial[1])
    bar.switch_requested.emit(2)
    _drain(app)
    bar.switch_requested.emit(0)
    _drain(app)
    assert len(page.all_cards()) == 2
    for card in page.all_cards():
        actual = _limits(card.canvas, section)
        assert actual[0] == pytest.approx(expected[0])
        if section in _HEATMAPS:
            assert actual[1] == pytest.approx(expected[1])
            assert card.canvas._img.getLevels() == pytest.approx(
                page.pane_canvas(0)._img.getLevels()
            )
    # Only the linked physical axes of the computed Views may move.
    for view, original in zip(m.views[:2], before):
        current = _snapshot(view)
        assert current.pop("panes")[0][:2] == original.pop("panes")[0][:2]
        assert current == original
    if roll_peer:
        # Split is a command on the host tab even with the peer focused.
        page.comparison_focus_requested.emit(peer.view_id, 0)
        bar.split_requested.emit(0)
        assert len(host.panes) == 2 and len(peer.panes) == 1
        _check_projection(w, section, peer, 0, {})
        bar.clear_split_requested.emit(0)
        assert len(host.panes) == len(peer.panes) == 1

    bar.end_view_comparison_requested.emit(host.view_id, 0)
    _drain(app)
    assert page.pane_count() == 1
    assert not w._comparison().is_open(section)
    _operations(w, section, seed, rng, app, tmp_path)


def _roles(pane):
    return tuple(pane.sources), pane.rpm_source, pane.input_source, tuple(pane.output_sources)


def _params(view):
    params = dict(view.params)
    # FRF compute edits can precede the first capture of display defaults.
    if "estimator" in params:
        params = dict({"magnitude_scale": "db", "frequency_scale": "log",
                       "phase_mode": "unwrapped", "coherence_threshold": 0.8,
                       "fade_low_coherence": True}, **params)
    # Heatmap sources/RPM live on each pane, not in a View-wide combo echo.
    # Auto-NFFT preview and auto-reference are effective facts, not requests.
    for name in ("signal", "rpm"):
        params.pop(name, None)
    if params.get("nfft_mode") == "auto":
        params.pop("nfft_preview", None)
    if params.get("db_reference_mode") == "auto":
        params.pop("db_reference", None)
    return params


def _snapshot(view):
    return {
        "params": _params(view),
        "files": tuple(view.attached_file_ids),
        "compare": dict(view.compare),
        "panes": [
            (_roles(p), p.time_range, tuple(
                (axis, tuple(round(x, 6) for x in getattr(p, axis + "lim")))
                for axis in ("x", "y") if p.viewport_origin[axis] == "user"
            )) for p in view.panes
        ],
    }


def _operations(w, section, seed, rng, app, tmp_path):
    m = w.analysis_managers[section]
    fid = next(iter(w.files))
    page = w._analysis_page(section)
    bar = page.tabbar
    ctx = w._analysis_ctx(section)
    windows = ctx.combo_window if section == "frf" else ctx.combo_win
    path = tmp_path / "random.tlproj"
    assert w.save_project(path)  # Materialize defaults of untouched sections.
    other = {
        key: [_snapshot(v) for v in mgr.views]
        for key, mgr in w.analysis_managers.items() if key != section
    }
    time = [(v.view_id, tuple(v.attached_file_ids), tuple(v.checked), v.xlim)
            for v in w.view_manager.views]
    drafts = {}  # Heatmap tree picks are drafts, committed only by Compute.
    active, focus = 0, 0
    # A1 is mandatory even when a seed would never visit a split pane.
    prefix = ["section", "split", "focus", "save", "focus", "unsplit"]
    for step in range(30):
        views = list(m.views)
        before = {v.view_id: _snapshot(v) for v in views}
        owner = views[active]
        prior = before[owner.view_id]
        count = len(views)
        choices = ["section", "save", "param", "source", "split"]
        if len(owner.panes) == 2:
            choices.remove("split")
            choices.extend(["focus", "unsplit", "link"])
            if section in _HEATMAPS:
                choices.append("levels")
        if count < 6:
            choices += ["new", "duplicate"]
        if count > 1:
            choices += ["switch", "reorder", "delete", "others", "all", "compare"]
        op = prefix[step] if step < len(prefix) else rng.choice(choices)
        i, j = rng.sample(range(count), 2) if count > 1 else (0, 0)
        print(section, seed, step, op, i, j, "owner", active, focus, flush=True)

        if op == "section":
            w.toolbar._set_mode("time")
            _drain(app)
            w.toolbar._set_mode(section)
        elif op == "save":
            assert w.save_project(path)
            data = json.loads(path.read_text(encoding="utf-8"))
            saved = data["analysis_views"][section]["views"]
            assert [s["view_id"] for s in saved] == [v.view_id for v in views]
            for item, view in zip(saved, views):
                assert [p["sources"] for p in item["panes"]] == [
                    [list(src) for src in pane.sources] for pane in view.panes
                ]
        elif op == "source":
            if not owner.attached_file_ids:
                w._attach_files_to_active_context([fid])
                prior["files"] = (fid,)
            channel = rng.choice(_TORQUE)
            key = (fid, channel)
            _source(w, section, channel)
            pane = owner.panes[focus]
            if section in _HEATMAPS:
                drafts[owner.view_id, focus] = {key}
                assert tuple(pane.sources) == prior["panes"][focus][0][0]
                if section == "order":
                    assert pane.rpm_source == (fid, "motor_speed")
            elif section == "frf":
                assert pane.input_source == (fid, "steering_angle")
                assert pane.output_sources == (key,)
            else:
                assert pane.sources == [key]
            prior["panes"][focus] = (_roles(pane), *prior["panes"][focus][1:])
        elif op == "param":
            index = (windows.currentIndex() + 1) % windows.count()
            value = windows.itemText(index)
            windows.setCurrentIndex(index)
            assert owner.params["window"] == value
            if prior["params"]:
                prior["params"]["window"] = value
        elif op == "split":
            bar.split_requested.emit(active)
            assert len(owner.panes) == 2
            prior["panes"].append((((), None, None, ()), None, ()))
        elif op == "unsplit":
            bar.clear_split_requested.emit(active)
            drafts.pop((owner.view_id, 1), None)
            prior["panes"].pop()
            focus = 0
        elif op == "focus":
            focus = 1 - focus
            page.set_focused_index(focus)
        elif op in ("link", "levels"):
            name = "x_linked" if op == "link" else "levels_locked"
            button = page.btn_link if op == "link" else page.btn_lock_levels
            prior["compare"][name] = not prior["compare"][name]
            button.click()
        elif op == "new":
            bar.new_requested.emit()
            active = count
            views.append(m.get(active))
        elif op == "duplicate":
            bar.duplicate_requested.emit(i)
            active = i + 1
            copy = m.get(active)
            assert _snapshot(copy) == _snapshot(views[i])
            views.insert(active, copy)
        elif op == "switch":
            active = i if active != i else j
            bar.switch_requested.emit(active)
        elif op == "reorder":
            bar.reorder_requested.emit(i, j)
            views.insert(j, views.pop(i))
            active = next(k for k, item in enumerate(views) if item is owner)
        elif op == "delete":
            bar.delete_requested.emit(i)
            views.pop(i)
            active = min(active - int(active > i), len(views) - 1)
        elif op == "others":
            bar.close_others_requested.emit(views[i].view_id)
            views, active = [views[i]], 0
        elif op == "all":
            bar.close_all_requested.emit()
            views, active = [m.get(0)], 0
            assert views[0].view_id not in before
            assert _roles(views[0].panes[0]) == ((), None, None, ())
        elif op == "compare":
            peer = views[i if i != active else j]
            bar.cross_view_compare_requested.emit(owner.view_id, peer.view_id, 0, 0)
            page.comparison_focus_requested.emit(peer.view_id, 0)
            assert w._comparison().focused(section) == (peer.view_id, 0)
            _check_projection(w, section, peer, 0, drafts)
            bar.end_view_comparison_requested.emit(owner.view_id, 0)
            focus = 0  # compare request explicitly names host pane zero
        _drain(app)
        assert m.active == active
        assert [id(v) for v in m.views] == [id(v) for v in views]
        target = views[active]
        focus = min(focus, len(target.panes) - 1)
        assert page.focused_index() == focus
        assert page.pane_count() == len(target.panes)
        _check_projection(w, section, target, focus, drafts)
        for view in views:
            if view.view_id in before:
                expected = before[view.view_id]
                actual = _snapshot(view)
                if not expected["params"]:
                    # First capture materializes defaults of an empty View.
                    actual["params"] = {}
                assert actual == expected, (step, op, view.name)
        for key, snapshots in other.items():
            assert [_snapshot(v) for v in w.analysis_managers[key].views] == snapshots
        assert [(v.view_id, tuple(v.attached_file_ids), tuple(v.checked), v.xlim)
                for v in w.view_manager.views] == time


def _check_projection(w, section, view, focus, drafts):
    ctx = w._analysis_ctx(section)
    pane = view.panes[focus]
    if section == "frf":
        assert ctx.input_source() == pane.input_source
        assert ctx.output_sources() == pane.output_sources
    else:
        checked = {(f, c) for f, c, _ in w.navigator.get_checked_channels()}
        assert checked == drafts.get((view.view_id, focus), set(pane.sources))
        if section == "order":
            assert ctx.current_rpm() == pane.rpm_source
        if section == "fft" and not checked:
            assert ctx.current_signal() is None
    if view.params:
        assert ctx.current_params()["window"] == view.params["window"]
