"""Replay time View operations in isolated Qt processes (C1, see the ownership spec)."""
import os
from pathlib import Path
import random
import subprocess
import sys

import pytest

from tests.ui.test_time_view_ownership import SECTIONS, window  # noqa: F401

_ROOT = Path(__file__).resolve().parents[2]
_CHILD = "TRACELAB_VIEW_TEST_CHILD"
if _CHILD not in os.environ:
    pytestmark = pytest.mark.static_source  # Qt fixtures belong to the child.


@pytest.mark.parametrize("seed", [
    *range(4), *(pytest.param(i, marks=pytest.mark.slow) for i in range(4, 19)),
    19,  # C1: repaint the secondary scene after hidden subplot badges shrink.
])
def test_time_view_operations(seed, request):
    if _CHILD in os.environ:
        w = request.getfixturevalue("window")
        patch = request.getfixturevalue("monkeypatch")
        for name in ("_confirm_view_delete", "_confirm_close_other_views"):
            patch.setattr(w, name, lambda *args: True)
        _exercise(w, request.getfixturevalue("qapp"), seed)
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
        pytest.fail(f"C1 timeout seed={seed}\n{exc.stdout!r}", pytrace=False)
    if result.returncode:
        reason = "assertion/test failure" if result.returncode == 1 else "C1 abnormal exit"
        pytest.fail(f"{reason} seed={seed} rc={result.returncode}\n{result.stdout}", pytrace=False)


def _content(view):
    return {
        "check": tuple(view.checked),
        "files": tuple(view.attached_file_ids),
        "zoom": view.xlim,
        "plot": view.plot_mode,
        "cursor": view.cursor_mode,
        "density": dict((view.axis_opts or {}).get("tick_density") or {}),
        "left": view.overlay_primary,
    }


def _exercise(w, app, seed):
    from mf4_analyzer.ui.view_template import CHANNELS_ONLY, TemplateChannel, ViewTemplate

    rng = random.Random(seed)
    coordinator = w._view_templates
    template = ViewTemplate("test", "随机", (TemplateChannel("rpm"),), CHANNELS_ONLY)
    assert coordinator.commit([template], None)
    m, stack = w.view_manager, w.chart_stack
    fid = next(iter(w.files))

    def owner():
        if stack.focused_canvas() is w.canvas_time:
            return m.get(m.active)
        assert m.split_with is not None
        return m.get(m.split_with)

    for step in range(30):
        n = len(m.views)
        target = owner()
        choices = ["mode", "density", "check"]
        if target.checked:
            choices += ["zoom", "left"]
        if n < 7:
            choices += ["new", "duplicate"]
        if n > 1:
            choices += ["switch", "reorder", "delete", "others", "split"]
        if m.split_with is not None:
            choices += ["focus", "unsplit"]
        op = rng.choice(choices)
        # Keep the original seed streams (including the known teardown case).
        # Interleave template commands against the current randomly chosen pane.
        if step == 12 + seed % 10 and target.checked:
            saved = {v.view_id: _content(v) for v in m.views}
            assert coordinator.apply(template.id)
            assert target.checked == [(fid, "rpm")]
            assert coordinator.undo()
            assert {v.view_id: _content(v) for v in m.views} == saved
            assert coordinator.apply(template.id)
            assert coordinator.restore()
            assert target.checked == [(fid, "rpm")]
            for v in m.views:
                if v is not target:
                    assert _content(v) == saved[v.view_id]
        i, j = rng.sample(range(n), 2) if n > 1 else (0, 0)
        print(f"seed={seed} step={step} {op} {i} {j} active={m.active} "
              f"peer={m.split_with} focus={w._focused_view_idx}", flush=True)
        before = {v.view_id: _content(v) for v in m.views}
        if op == "switch":
            w._switch_view(i if i != m.active else j)
        elif op == "reorder":
            w.view_tabbar.reorder_requested.emit(i, j)
        elif op == "delete":
            w._on_view_delete(i)
        elif op == "others":
            w._on_view_close_others(m.get(i).view_id)
        elif op == "new":
            w._on_view_new()
            w._attach_files_to_focused_view([fid])
        elif op == "duplicate":
            w._on_view_duplicate(i)
        elif op == "split":
            w.view_tabbar.split_requested.emit(i if i != m.active else j)
        elif op == "unsplit":
            w._on_view_clear_split(m.active)
        elif op == "focus":
            stack.set_focused_card(stack._secondary_card if target is m.get(m.active)
                                   else stack._time_card)
        elif op == "check":
            # Keep an existing left-axis pick checked. Unchecking it has its
            # own projection lifecycle, independent of ownership.
            options = [(fid, ch) for ch in ("sig", "rpm", "in", "out")]
            choice = rng.choice(options)
            change = tuple(key for key in options if key in (choice, target.overlay_primary))
            w.navigator.set_checked_channels(list(change))
            w.channel_list.channels_changed.emit()
        elif op == "zoom":
            lo = rng.uniform(0.05, 0.45)
            stack.focused_canvas().restore_visible_xlim((lo, lo + 0.4))
        else:
            w.toolbar._set_mode(rng.choice(SECTIONS))
            app.processEvents()
            assert stack.current_mode() in SECTIONS
            if op == "density":
                x, y = rng.randint(5, 20), rng.randint(4, 12)
                w.inspector.tick_density_changed.emit(x, y)
                change = {"x": x, "y": y}
            if op == "left":
                pick = rng.choice(target.checked)
                w.navigator.primary_channel_requested.emit(*pick)
                change = pick
            w.toolbar._set_mode("time")
        app.processEvents()
        assert stack.current_mode() == "time"
        w._capture_focused_view()
        if op == "zoom":
            change = pytest.approx((lo, lo + 0.4))
        if op == "reorder":
            assert owner() is target
        assert w._focused_view_idx is not None and m.get(w._focused_view_idx) is owner()
        assert {(f, c) for f, c, _ in w.navigator.get_checked_channels()} == set(owner().checked)
        for v in m.views:
            if v.view_id not in before:
                continue
            expected = before[v.view_id]
            if v is target and op in ("check", "zoom", "density", "left"):
                expected[op] = change
                if op == "check" and expected["zoom"] is None:
                    # First curve in an empty View spans this CSV's full axis.
                    expected["zoom"] = pytest.approx((0.0, 1.0))
            assert _content(v) == expected, (step, v.name)
