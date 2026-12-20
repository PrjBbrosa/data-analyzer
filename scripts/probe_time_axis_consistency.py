"""T8. Observe the applied X decision at the two reads and at real Qt paints.

Run in a fresh process with PYTHONPATH pointing to the tree under test.
Exit 0 means complete evidence, including possible historical defects. Inspect
each frame's violations separately from before/after equality. A queued .click()
is a programmatic signal, not a mouse click. The deferred-new-view scenario
exercises the frozen Windows policy on the current Qt platform.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager, ExitStack
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

import numpy as np
import pandas as pd
from PyQt5 import QtCore
from PyQt5.QtCore import QTimer
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

from scripts.probe_view_switch_quality import _close_time_window
from tests._helpers.import_tasks import wait_for_imports


INDEX = np.arange(200, dtype=np.float64)
UNITS = {"Torque": "Nm", "Angle": "deg"}
CASES = (
    "ordinary", "apply_button", "queued_spec", "queued_apply", "replace_source",
    "replace_source_custom", "add_binding", "pending_section", "section_return", "project_restore",
    "deferred_new_view",
)


@contextmanager
def _window():
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui_kit.motion import POLICY_OFF

    w = MainWindow()
    w._prompt_unsaved_project = lambda: "discard"
    try:
        w.resize(1300, 800)
        w.chart_stack.set_page_transition_motion_policy(POLICY_OFF)
        w.show()
        QTest.qWait(40)
        yield w
    finally:
        wait_for_imports(w)
        # Cocoa may postpone the close until its prewarmed reader stops.
        _close_time_window(QApplication.instance(), w)


def _seed(w, path):
    frame = pd.DataFrame({"Time": INDEX * .01, "Angle": INDEX + 100, "Torque": INDEX * .5})
    frame.to_csv(path, index=False)
    w._register_file_data(str(path), frame, list(frame.columns), UNITS.copy())
    fid, = w.files
    w._on_source_load_finished([fid])
    w.navigator.set_checked_channels([(fid, "Torque")])
    w.plot_time()
    QTest.qWait(80)
    w._capture_current_view()
    return fid


def _select_angle(w):
    top = w.inspector.top
    top.set_xaxis_mode("channel")
    w._on_xaxis_mode_changed("channel")
    combo = top._combo_xaxis_ch
    combo.setCurrentIndex(next(
        j for j in range(combo.count())
        if combo.itemData(j) == ("per_source_name", None, "Angle")
    ))


def _snapshot(w):
    c = w.canvas_time
    axis = c._cursor._x_axis_context
    key = w._last_time_render_context_by_canvas.get(id(c))
    state = {
        "active": w.view_manager.active,
        "checked": [(f, ch) for f, ch, _ in w.navigator.get_checked_channels()],
        "spec": asdict(w._custom_xaxis_spec),
        "cursor": asdict(axis) if axis else None,
        "window_key": key,
        "canvas_key": c._selection_context_key,
        "curves": [],
        "violations": [],
    }
    errors = state["violations"]
    for ck, _, (handle, line) in c._channel_lines.composite_items():
        item = line.plot_data_item
        if not item.isVisible():
            continue
        x, y = item.getData()
        if x is None or len(x) == 0:
            errors.append("empty-line")
            continue
        title = handle.get_xlabel()
        state["curves"].append({
            "source_key": ck, "title": title, "n": len(x),
            "x": x[:3].tolist(), "y": y[:3].tolist(),
            "xy_sha256": hashlib.sha256(x.tobytes() + y.tobytes()).hexdigest(),
        })
        if not state["checked"]:
            errors.append("unchecked-line")
        # Classify the visible line against real source columns, independently
        # of the labels and the cursor/cache identities being checked.
        fd, = w.files.values()
        is_angle = np.array_equal(x, fd.data["Angle"].to_numpy(copy=False))
        if not is_angle and not np.array_equal(x, fd.time_array):
            errors.append("x-source")
        if not np.array_equal(y, fd.data["Torque"].to_numpy(copy=False)):
            errors.append("y-source")
        expected = ("channel", "per_source_name", None, "Angle") if is_angle else (
            "time", None, None, None,
        )
        unit = "deg" if is_angle else "s"
        identity = (None, "Angle") if is_angle else None
        if title != ("Angle (deg)" if is_angle else "Time (s)"):
            errors.append("title")
        if not axis or (axis.mode, axis.identity, axis.unit) != (expected[0], identity, unit):
            errors.append("cursor")
        if not key or key[0] != expected or key != c._selection_context_key:
            errors.append("render-context")
        if w._custom_xaxis_spec.mode != expected[0]:
            errors.append("applied-axis")
    if not state["curves"] and state["checked"]:
        errors.append("blank")
    return state


def _change(w, case, fid):
    from mf4_analyzer.ui.time_curve_bindings import TimeCurveBinding, TimeDataRef
    from mf4_analyzer.ui.time_xaxis import CustomXAxisSpec

    if case == "queued_spec":
        w._custom_xaxis_spec = CustomXAxisSpec(
            mode="channel", resolver="per_source_name", channel="Angle", label="Angle",
        )
    elif case == "queued_apply":
        w.inspector.top.btn_apply_xaxis.click()
    elif case in ("replace_source", "replace_source_custom"):
        # Deliberately split the two registries. This is a timing diagnostic,
        # not a supported source replacement or a claim about a normal import.
        df = pd.DataFrame({"Time": 10 + INDEX * .01, "Angle": INDEX + 400,
                           "Torque": 1000 + INDEX * .5})
        w.files[fid] = w._prepare_file_data("replacement.csv", df, list(df), UNITS.copy())
    elif case == "add_binding":
        w.view_manager.get(0).curve_bindings = [TimeCurveBinding(
            binding_id="t8", display_name="Torque", color="#336699", unit="Nm",
            axis_id="Torque", y_range=(0., 100.),
            y_ref=TimeDataRef(kind="channel", fid=fid, channel="Torque"),
            x_ref=TimeDataRef(kind="channel", fid=fid, channel="Angle"),
        )]


def _observe(w, case, fid, project):
    c = w.canvas_time
    trace, deltas, frames = [], [], {}
    plot_returned = False
    prop = type(w)._custom_xaxis_spec
    original = w.files.get(fid)
    plot = w._plot_time_on_canvas
    begin = w._begin_compute_progress
    delta = c.try_apply_selection_delta
    paint = c._glw.paintEvent

    def record(event, **extra):
        trace.append({
            "event": event, "axis": prop.fget(w).mode, "active": w.view_manager.active,
            "files": {f: ("initial" if fd is original else "new") for f, fd in w.files.items()},
            "navigator_matches_files": all(
                w.channel_list.get_file_data(f) is fd for f, fd in w.files.items()
            ),
            "bindings": [b.binding_id for b in w._active_time_curve_bindings()],
            **extra,
        })

    def read(obj):
        caller = sys._getframe(1).f_code.co_name
        if caller in ("_plot_time_on_canvas", "_build_time_plot_data"):
            record(caller)
        return prop.fget(obj)

    def callback():
        record("timer-in")
        _change(w, case, fid)
        record("timer-out")

    def enter(*a, **kw):
        nonlocal plot_returned
        if not plot_returned and case in ("section_return", "project_restore"):
            # Sentinel only. Observe whether this render yields to the timer.
            QTimer.singleShot(0, callback)
        record("plot", section=kw.get("section_entry", False),
               restore=kw.get("defer_axis_finalize", False))
        result = plot(*a, **kw)
        plot_returned = True
        return result

    def progress(*a, **kw):
        if a and a[0] == "时间域绘制中":
            record("progress", pump=kw.get("process_events", True))
        return begin(*a, **kw)

    def attempt(rows, **kw):
        outcome = delta(rows, **kw)
        deltas.append({"rows": len(rows), "applied": outcome["applied"],
                       "input": [{"fid": row[6], "x": row[2][:3].tolist(),
                                  "y": row[3][:3].tolist()} for row in rows],
                       "reason": outcome.get("reason")})
        return outcome

    def painted(event):
        paint(event)
        if (deltas or plot_returned) and "first_paint" not in frames and c.isVisible():
            frames["first_paint"] = _snapshot(w)

    def watch(method):
        fn = getattr(w, method)

        def observed(*a, **kw):
            record(method, busy=w._time_render_busy())
            return fn(*a, **kw)
        return observed

    with ExitStack() as stack:
        stack.enter_context(patch.object(type(w), "_custom_xaxis_spec", prop.getter(read)))
        stack.enter_context(patch.object(w, "_begin_compute_progress", progress))
        stack.enter_context(patch.object(w, "_plot_time_on_canvas", enter))
        stack.enter_context(patch.object(c, "try_apply_selection_delta", attempt))
        stack.enter_context(patch.object(c._glw, "paintEvent", painted))
        for name in ("_activate_new_time_view_after_pointer_release", "_render_time_section_entry"):
            stack.enter_context(patch.object(w, name, watch(name)))

        if case == "project_restore":
            w.open_project(project)
            wait_for_imports(w)
        elif case == "apply_button":
            w.inspector.top.btn_apply_xaxis.click()
        else:
            if case in ("queued_spec", "queued_apply", "replace_source",
                        "replace_source_custom", "add_binding"):
                QTimer.singleShot(0, callback)
            if case == "deferred_new_view":
                from mf4_analyzer.ui.main_window import view_activation
                with patch.object(view_activation, "defer_new_view_activation_after_pointer_release",
                                  return_value=True):
                    w._on_view_new()
            if case in ("section_return", "pending_section"):
                dict(w.toolbar._mode_button_pairs())["time"].click()
            if case != "section_return":
                w.inspector.plot_time_requested.emit()
        QTest.qWait(300)
        if not plot_returned or not c.isVisible():
            raise RuntimeError(f"{case}: no visible plot: {trace}")
        if not frames and deltas:
            raise RuntimeError(f"{case}: no paint after canvas delivery")
        # A cancelled render or unchanged picture can skip both the delta
        # call and the repaint. Do not invent a first paint for that path.
        frames.setdefault("first_paint", None)
        frames["settled"] = _snapshot(w)
        if not frames["settled"]["curves"] and case != "deferred_new_view":
            raise RuntimeError(f"{case}: empty result")
        count = len(deltas)
        events = [item["event"] for item in trace]
        between = None
        if "_build_time_plot_data" in events and "_plot_time_on_canvas" in events:
            start = events.index("_plot_time_on_canvas") + 1
            between = events[start:events.index("_build_time_plot_data")]
        elif case != "deferred_new_view" and deltas:
            raise RuntimeError(f"{case}: missing X read: {trace}")
        if case not in ("ordinary", "apply_button", "deferred_new_view", "pending_section"):
            if "timer-out" not in events:
                raise RuntimeError(f"{case}: callback missing")
        if case == "deferred_new_view" and "_activate_new_time_view_after_pointer_release" not in events:
            raise RuntimeError("Deferred activation did not execute")
        if case == "pending_section" and "_render_time_section_entry" not in events:
            raise RuntimeError("Pending section callback did not execute")
        if case in ("apply_button", "queued_apply", "queued_spec") and w._custom_xaxis_spec.channel != "Angle":
            raise RuntimeError(f"{case}: Angle was not applied")
        w.plot_time()
        QTest.qWait(80)
        frames["repeat"] = _snapshot(w)
        w.plot_time()
        QTest.qWait(80)
        frames["repeat_again"] = _snapshot(w)
        return {"trace": trace, "between_reads": between, "frames": frames,
                "initial_deltas": deltas[:count], "repeat_deltas": deltas[count:]}


def _run(case, root):
    project = root / "t8.tlproj"
    with _window() as w:
        fid = _seed(w, root / "t8.csv")
        if case == "project_restore":
            w.save_project(project)
        else:
            if case in ("apply_button", "queued_apply", "deferred_new_view", "replace_source_custom"):
                _select_angle(w)
            if case in ("deferred_new_view", "replace_source_custom"):
                w.inspector.top.btn_apply_xaxis.click()
                QTest.qWait(80)
            if case in ("section_return", "pending_section"):
                dict(w.toolbar._mode_button_pairs())["fft"].click()
                QTest.qWait(100)
            return _observe(w, case, fid, project)
    with _window() as restored:
        return _observe(restored, case, fid, project)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json-out", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="t8-") as temp:
        root = Path(temp)

        class Settings(QtCore.QSettings):
            # Even the two-string native constructor must never hit user prefs.
            def __init__(self, *args, **kwargs):
                super().__init__(str(root / "settings.ini"), self.IniFormat)

        with patch.object(QtCore, "QSettings", Settings):
            import mf4_analyzer

            app = QApplication([])
            app.setQuitOnLastWindowClosed(False)
            result = {"metadata": {"platform": app.platformName(),
                                   "module": mf4_analyzer.__file__,
                                   "python": sys.executable}, "scenarios": {}}
            for case in CASES:
                print(case, flush=True)
                Settings().clear()
                result["scenarios"][case] = _run(case, root)
            args.json_out.parent.mkdir(exist_ok=True, parents=True)
            args.json_out.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
