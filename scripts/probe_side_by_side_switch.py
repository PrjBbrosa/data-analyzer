"""W0/W1/W1B returns via real toolbar buttons and isolated settings.

python -m scripts.probe_side_by_side_switch --out run.json [--focus B1]
Use a fresh process per run. The probe installs the same instrumentation and
QSettings isolation as probe_switch_smoothness. GraphicsView paints and Qt
heartbeats are process observations, never compositor or input-to-screen times.
"""

from __future__ import annotations

import argparse
import gc
import json
import time
from collections import Counter, defaultdict
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from scripts import probe_switch_smoothness as p
from tests._helpers.import_tasks import wait_for_imports
from tools.side_switch_scene import SCENES, SECTIONS, generate, routes


def panes(win, mode):
    if mode == "time":
        return [win.canvas_time, win.chart_stack.secondary_canvas()]
    page = win._analysis_page(mode)
    return [page.pane_canvas(0), page.peer_cards()[0].canvas]


def click(win, mode):
    dict(win.toolbar._mode_button_pairs())[mode].click()
    if win.chart_stack.current_mode() != mode:
        raise RuntimeError(f"Failed to enter {mode}")


def seed(win, focus, scene):
    path = generate(Path(p._PROBE_DIR.name) / "projects")[scene]
    split = {dst for _, dst in routes(scene)}
    modals = []
    monitor = p.QTimer(win)

    def reject_unexpected_prompt():
        dialog = p.app.activeModalWidget()
        if dialog is not None and hasattr(dialog, "reject"):
            modals.append(dialog.windowTitle())
            dialog.reject()

    monitor.timeout.connect(reject_unexpected_prompt)
    monitor.start(500)
    try:
        win.open_project(path)
        wait_for_imports(win, timeout_ms=60000)
    finally:
        monitor.stop()
    if modals:
        raise RuntimeError(f"{scene} import prompted for confirmation: {modals}")
    p.pump(400)
    if not win.files or win.chart_stack.split_active() != ("time" in split):
        raise RuntimeError(f"{scene} import or time layout failed")
    stack = win.chart_stack
    if "time" in split:
        stack.set_focused_card(stack._secondary_card if focus == "B1" else stack._time_card)
    for mode in (("fft",) if scene.startswith("W0") else SECTIONS[1:]):
        click(win, mode)
        p.pump(400)
        mgr = win.analysis_managers[mode]
        if bool(win._analysis_page(mode).peer_cards()) != (mode in split):
            raise RuntimeError(f"{scene} unexpected {mode} comparison layout")
        order = [1, 0] if focus == "A1" else [0, 1]
        for i in order if mode in split else [0]:
            if mode in split and not win.focus_comparison(mode, mgr.get(i).view_id):
                raise RuntimeError(f"Cannot focus {mode} {i}")
            p.pump(100)
            button = {"fft": "btn_fft", "order": "btn_ot"}.get(mode, "btn_compute")
            getattr(win._analysis_ctx(mode), button).click()
            p._wait_jobs(win, mode)
            canvas = panes(win, mode)[i] if mode in split else win._analysis_page(mode).pane_canvas(0)
            if not canvas.has_result():
                raise RuntimeError(f"No result for {mode} {i}")
        print(f"Ready: {mode}", "A+B" if mode in split else "A", flush=True)
    click(win, "time")
    p.pump(600)


def identity(win, mode, canvas):
    if mode == "time":
        index = win._view_index_for_canvas(canvas)
        state = win.view_manager.get(index)
        return {
            "view_id": state.view_id,
            "active": win.chart_stack.focused_canvas() is canvas,
            "sources": list(state.checked),
        }
    comp = win._comparison()
    target = comp.target_for_canvas(canvas)
    if target is None or target.section != mode:
        raise RuntimeError(f"Missing {mode} canvas binding")
    state = win._analysis_state_by_id(mode, target.view_id)
    pane = state.panes[target.pane_index]
    return {
        "view_id": target.view_id,
        "active": comp.focused(mode) == (target.view_id, target.pane_index),
        "sources": list(pane.sources),
        "rpm": pane.rpm_source,
        "input": pane.input_source,
        "output": pane.output_source,
        "accepted": bool(pane.result_binding),
        "request_revision": pane.request_revision,
        "accepted_revision": pane.result_binding.request.revision if pane.result_binding else None,
        "stale": pane.result_binding.stale if pane.result_binding else None,
    }


class Recorder:
    def __init__(self, win, scope):
        self.win = win
        self.transitions = []
        win.chart_stack.page_transition().transition_started.connect(self.transitions.append)
        self.heartbeat = p.Heartbeat()
        self.start = None
        for cls, methods in (
            (p.TimeDomainCanvasPG, ("plot_channels", "clear", "full_reset", "settle_view_restore")),
            (p.PgLineCanvas, ("plot_spectra", "full_reset")),
            (p.PgHeatmapCanvas, ("plot_or_update_heatmap", "plot_result", "full_reset")),
            (p.PgFrfCanvas, ("set_result", "set_results", "clear", "full_reset")),
            (p.pg.GraphicsView, ("paintEvent",)),
            (type(win._analysis_jobs), ("submit_batch",)),
            (type(win._frf_coordinator), ("request",)),
        ):
            for name in methods:
                scope.enter_context(patch.object(cls, name, self.watch(getattr(cls, name), name)))

    def elapsed(self):
        return round(1000 * (time.perf_counter() - self.start), 2)

    def watch(self, original, name):
        def wrapped(obj, *args, **kw):
            if self.start is None:
                return original(obj, *args, **kw)
            if name in ("submit_batch", "request"):
                self.tasks[name] += 1
            elif name == "paintEvent" and not p._IN_GRAB[0]:
                canvas = obj
                while canvas and not isinstance(canvas, p._CANVAS_CLASSES):
                    canvas = canvas.parent()
                if canvas is not None:
                    t = self.elapsed()
                    result = original(obj, *args, **kw)
                    self.paints[id(canvas)].append(
                        (
                            t,
                            self.elapsed(),
                            p.canvas_aa_state(canvas),
                            bool(canvas.has_plotted_result()),
                        )
                    )
                    return result
            elif name != "paintEvent":
                self.counts[id(obj)][name] += 1
            return original(obj, *args, **kw)

        return wrapped

    def switch(self, src, dst, settle_ms):
        self.paints, self.counts, self.tasks = defaultdict(list), defaultdict(Counter), Counter()
        p.TIMES.clear()
        self.transitions.clear()
        self.heartbeat.start()
        self.start = time.perf_counter()
        click(self.win, dst)
        immediate = self.elapsed()
        p.pump(settle_ms)
        self.start = None
        gap = round(self.heartbeat.stop(), 2)
        result = {}
        for label, canvas in zip(("A1", "B1"), panes(self.win, dst)):
            records = self.paints[id(canvas)]
            result[label] = dict(
                **identity(self.win, dst, canvas),
                canvas_id=id(canvas),
                counts=self.counts[id(canvas)],
                paints=records,
                size=[canvas.width(), canvas.height()],
                first_paint_end_ms=next((r[1] for r in records if r[3]), None),
                plotted=canvas.has_plotted_result(),
                visible=canvas.isVisible(),
            )
        return {
            "source": src,
            "target": dst,
            "handler_ms": immediate,
            "heartbeat_gap_ms": gap,
            "tasks": self.tasks,
            "transition": bool(self.transitions),
            "panes": result,
            "inclusive_ms": {k: round(sum(v), 2) for k, v in p.TIMES.items()},
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--focus", choices=("A1", "B1"), default="A1")
    parser.add_argument("--scene", choices=SCENES, default="W1")
    parser.add_argument("--reps", type=int, default=1)
    parser.add_argument("--settle-ms", type=int, default=450)
    args = parser.parse_args()
    if args.reps < 1 or args.settle_ms < 1:
        parser.error("Use a positive repetition count and observation window")
    win = p.MainWindow()
    win.resize(1536, 824)
    win.show()
    p.pump(400)
    rows = []
    report = {
        "scene": args.scene,
        "platform": p.app.platformName(),
        "focus": args.focus,
        "dpr": win.devicePixelRatioF(),
        "evidence": "Qt source diagnostics, not Windows foreground acceptance",
        "paints": ["start_ms", "end_ms", "aa", "plotted"],
        "settle_ms": args.settle_ms,
        "rows": rows,
    }
    try:
        seed(win, args.focus, args.scene)
        with ExitStack() as scope:
            rec = Recorder(win, scope)
            for rep in range(args.reps):
                for src, dst in routes(args.scene):
                    if win.chart_stack.current_mode() != src:
                        click(win, src)
                        p.pump(args.settle_ms)
                    row = rec.switch(src, dst, args.settle_ms)
                    rows.append(dict(row, rep=rep))
                    print(
                        src,
                        dst,
                        row["handler_ms"],
                        [x["counts"] for x in row["panes"].values()],
                        flush=True,
                    )
    except Exception as error:
        report["error"] = repr(error)
        raise
    finally:
        # This window only ever opens our temporary generated fixture.
        # Exercise normal close/teardown without an interactive save dialog.
        # Match app.main's aboutToQuit ownership, including pyqtgraph cleanup.
        # Windows readers can veto the first close until imports have drained.
        from PyQt5 import sip

        def record_close():
            report["hidden"] = not win.isVisible()
            report["imports_drained"] = not win._imports.busy

        def timeout():
            p.app.exit(1)

        p.app.aboutToQuit.connect(record_close)
        p.app.aboutToQuit.connect(win.deleteLater)
        guard = p.QTimer(win)
        guard.setSingleShot(True)
        guard.timeout.connect(timeout)
        guard.start(15000)
        with patch.object(win, "_prompt_unsaved_project", return_value="discard"):
            p.QTimer.singleShot(0, win.close)
            exit_code = p.app.exec_()
        report["qt_exit"] = exit_code
        report["destroyed"] = sip.isdeleted(win)
        report["closed"] = bool(report.get("hidden") and report.get("imports_drained")
                                and not exit_code and report["destroyed"])
        args.out.write_text(json.dumps(report, indent=2), encoding="utf8")
        if not report["closed"]:
            raise RuntimeError("Window or import reader did not finish close")
        gc.collect()
        p.QCoreApplication.sendPostedEvents(None, p.QtCore.QEvent.DeferredDelete)


if __name__ == "__main__":
    main()
