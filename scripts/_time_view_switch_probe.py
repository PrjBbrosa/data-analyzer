"""Real time-tab clicks for probe_view_switch_quality.py time-tabs.

Run in a fresh process. All _ms timestamps are relative to press_s on the
perf_counter clock. The measured paints are Qt events, not presented frames.
Use --light without --check-home for the least intrusive geometry comparison.
"""
from contextlib import ExitStack
from functools import partial
from math import isclose
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from types import SimpleNamespace

from PyQt5 import QtCore
from PyQt5.QtCore import QPoint, Qt, QTimer
from PyQt5.QtTest import QTest

from scripts._switch_probe_inputs import make_csv
from scripts._time_return_probe import TimeReturnTrace
from scripts.probe_analysis_stability import _app, wait


def _prepare(window, directory, scenario):
    import pandas as pd
    from tests._helpers.import_tasks import wait_for_imports

    path = directory / "wave.csv"
    make_csv(path, 20_000, 52 if scenario == "bulk" else 12, 1000, eps=True)
    frame = pd.read_csv(path)
    frame["ch3"] *= 1000
    frame.to_csv(path, index=False)
    window.load_file(str(path))
    wait_for_imports(window)
    fid, = window.files

    # File, mode, channels and time range are independent expectations.
    a = fid, "subplot", [0], (0, 2)
    b = fid, "overlay", [3, 4], (8, 12)
    targets = [a, b]
    if scenario == "single":
        targets[1] = fid, "subplot", [3], (8, 12)
    elif scenario == "rows":
        targets[1] = fid, "subplot", [3, 4, 5], (8, 12)
    elif scenario == "empty":
        targets[1] = fid, "subplot", [], None
    elif scenario in ("many", "bulk"):
        counts = (2, 8) if scenario == "many" else (48, 52)
        targets = [(fid, "subplot", range(n), limits)
                   for n, limits in zip(counts, [(0, 2), (8, 12)])]
    elif scenario == "dense":
        targets = [(fid, "subplot", [n], (0, 19.999)) for n in (0, 3)]
    elif scenario == "split":
        targets.append((fid, "subplot", [6, 7], (4, 6)))
    elif scenario == "abc":
        # Same label and range as A, different source and waveform.
        frame["ch0"] = frame["ch6"]
        second = directory / "other.csv"
        frame.to_csv(second, index=False)
        window.load_file(str(second))
        wait_for_imports(window)
        other, = set(window.files) - {fid}
        targets.append((other, "subplot", [0], (0, 2)))

    expected = []
    for index, (source, mode, channels, limits) in enumerate(targets):
        if index:
            window._on_view_new()
            wait(150)
        manager = window.view_manager
        if manager.active != index:
            raise RuntimeError(f"View {index} not activated")
        window._attach_files_to_focused_view([source])
        view = manager.get(index)
        if source not in view.attached_file_ids:
            raise RuntimeError(f"View {index} lacks its source")
        checked = [(source, f"ch{i}") for i in channels]
        window.chart_stack.set_plot_mode(mode)
        window.navigator.set_checked_channels(checked)
        window.plot_time()
        wait(350)
        if limits:
            window.canvas_time.restore_visible_xlim(limits)
            wait(300)
        window._capture_current_view()
        target = dict(index=index, view_object=id(view), mode=mode,
                      channels=checked, xlim=limits)
        if not _matches(_snapshot(window, window.canvas_time), target):
            raise RuntimeError(f"Invalid fixture for {target}")
        expected.append(target)
    if scenario == "split":
        window._switch_view(1)
        wait(300)
        manager.set_split(2)
        wait(400)
    # Let the inherited-file toast leave before collecting any samples.
    wait(2000)
    return expected


def _bounds(widget, window):
    p = widget.mapTo(window, QPoint())
    return p.x(), p.y(), widget.width(), widget.height()


def _snapshot(window, canvas):
    index = window._view_index_for_canvas(canvas)
    view = window.view_manager.get(index) if index is not None else None
    glw = canvas._glw
    curves = []
    for key, _, (_, line) in canvas._channel_lines.composite_items():
        pdi = line.plot_data_item
        if not pdi.isVisible():
            continue
        ref = canvas._appearance._identities[key]
        child = pdi.curve
        ink = canvas._line_ink_state.get(key)
        curves.append(dict(source=ref.fid, channel=ref.channel, item=id(child),
                           aa=bool(child.opts["antialias"]), cache=int(child.cacheMode()),
                           points=0 if child.xData is None else len(child.xData),
                           ink=ink[0] if ink else None,
                           raster=canvas._dense_raster.entry_for(key) is not None))
    # Map through the view transform so sub-row scrolling is observable.
    boxes = [glw.viewportTransform().mapRect(axis.view_box.sceneBoundingRect()).getCoords()
             for axis in canvas.axes_list]
    return dict(view_object=id(view) if view is not None else None, index=index,
                selected=window.view_tabbar.tabBar().currentIndex(),
                xlim=canvas.get_visible_xlim() if boxes else None,
                viewport=_bounds(glw.viewport(), window), boxes=boxes, lines=curves,
                mode=window.chart_stack.plot_mode_for_canvas(canvas),
                aa_on=canvas._quality.aa_on, backstop=canvas._quality.latch.reason)


def _matches(snapshot, target):
    if any(snapshot[k] != target[k] for k in ("view_object", "index", "mode")):
        return False
    if not target["channels"]:
        return not snapshot["boxes"] and not snapshot["lines"]
    lines = snapshot["lines"]
    return bool(snapshot["xlim"] is not None
                and sorted((c["source"], c["channel"]) for c in lines) == sorted(target["channels"])
                and all(c["points"] or c["raster"] for c in lines)
                and all(isclose(x, expected, abs_tol=1e-8)
                        for x, expected in zip(snapshot["xlim"], target["xlim"], strict=True)))


def _quality_present(paints, pane, lines):
    """A settle callback may have queued a repaint behind a slow peer."""
    def quality(items):
        return [(c["item"], c["aa"], c["points"], c["raster"]) for c in items]

    for frame in reversed(paints):
        if (frame["pane"] == pane and frame["kind"] == "screen"
                and frame["visible"] and frame["exposed"]):
            return quality(frame["lines"]) == quality(lines)
    return False


def _summary(paints, final):
    """Only count completed natural paints, never a preview or capture."""
    screen = [p for p in paints if p["kind"] == "screen" and p["visible"] and p["exposed"]]
    targets = [p for p in screen if p["target"]]
    if not targets:
        return dict(first_target_end_ms=None, first_aligned_end_ms=None, max_edge_drift=None)
    offsets = []
    aligned = None
    for frame in targets:
        if len(frame["boxes"]) != len(final["boxes"]):
            return dict(first_target_end_ms=targets[0]["end_ms"],
                        first_aligned_end_ms=None, max_edge_drift=None)
        edges = []
        for rect, stable in zip(frame["boxes"], final["boxes"]):
            edges.extend(abs(x + dx - y - dy) for x, dx, y, dy in
                         zip(rect, frame["viewport"][:2] * 2, stable, final["viewport"][:2] * 2))
        offsets.extend(edges)
        if aligned is None and max(edges, default=0.0) <= .5:
            aligned = frame["end_ms"]
    return dict(first_target_end_ms=targets[0]["end_ms"],
                first_aligned_end_ms=aligned,
                max_edge_drift=max(offsets, default=0.0),
                mismatches_after_target=sum(not p["target"] for p in screen
                                            if p["start_ms"] >= targets[0]["start_ms"]))


class _TabTrace(TimeReturnTrace):
    """Reuse production-path capture classification and painter instrumentation."""

    def __init__(self, scope, args):
        super().__init__(scope)
        from mf4_analyzer.ui.main_window import MainWindow
        from mf4_analyzer.ui.pg_canvas.canvas import TimeDomainCanvasPG
        from mf4_analyzer.ui.pg_canvas.quality_backstop import AaFrameLatch

        self.args = args
        if not args.light:
            for owner, names in (
                (MainWindow, ("_apply_active_view", "_render_view_to_canvas", "_build_time_plot_data")),
                (TimeDomainCanvasPG, ("try_apply_selection_delta", "plot_channels",
                                      "restore_visible_xlim", "restore_visible_ylims",
                                      "settle_view_restore")),
            ):
                for name in names:
                    self._patch(owner, name, partial(self._stage, "stages", name))
            for name in ("memo_lookup", "_remember"):
                self._patch(AaFrameLatch, name, partial(self._memo, name))

    def attach_window(self, window, expected):
        self.window, self.expected = window, expected
        self.tabs = window.view_tabbar.tabBar()
        if self.args.light:
            self.canvas, self.stack = window.canvas_time, window.chart_stack
            self._patch(type(self.canvas._glw), "paintEvent", self._paint)
        else:
            self.attach(SimpleNamespace(host=window))
        self.panes = {"primary": self.canvas}
        secondary = self.stack.secondary_canvas()
        if secondary is not None:
            self.panes["secondary"] = secondary
        window.view_manager.active_changed.connect(self._activated)

    def _activated(self, index):
        if self.row is not None:
            self.row["activations"].append((self._ms(), index))

    def _memo(self, name, original, latch, key, *args):
        value = original(latch, key, *args)
        for pane, canvas in self.panes.items():
            if canvas._quality.latch is latch:
                self.row["memo"].append(dict(pane=pane, at_ms=self._ms(), name=name,
                                             key=key, ms=args[0] if args else value))
        return value

    def _paint(self, original, view, event):
        from mf4_analyzer.ui.pg_canvas.renderer import _AUTO_PREVIEW_GRAB, _TIME_CAPTURE

        pane = next((k for k, c in self.panes.items() if view is c._glw), None)
        if not pane:
            return original(view, event)
        canvas = self.panes[pane]
        kind = self.kind
        if _AUTO_PREVIEW_GRAB.get():
            kind = "preview"
        elif _TIME_CAPTURE.get() and kind == "screen":
            kind = "screenshot"
        record = _snapshot(self.window, canvas)
        index = self.row["expected"].get(pane)
        record.update(kind=kind, pane=pane, curves=[], start_ms=self._ms(),
                      exposed=self.window.windowHandle().isExposed(),
                      visible=view.viewport().isVisible() and view.viewport().updatesEnabled(),
                      dirty=event.rect().getRect(), dirty_count=event.region().rectCount(),
                      target=index is not None and record["selected"] == self.row["target"]
                      and _matches(record, self.expected[index]))
        self.row["paint_events"].append(record)
        previous, self.paint = self.paint, record
        try:
            result = original(view, event)
        finally:
            self.paint = previous
            record["end_ms"] = self._ms()
        if (self.args.check_home and kind == "screen" and record["visible"] and record["exposed"]
                and record["target"]
                and self.row["home"] is None):
            self.pending.discard(pane)
            if not self.pending:
                self.row["home"] = dict(queued_ms=self._ms(), signals=[])
                QTimer.singleShot(0, partial(self._home, self.row))
        return result

    def _home(self, row):
        if self.row is not row:
            return
        toolbar = self.stack._card_for_canvas(self.canvas).toolbar
        button = toolbar.widgetForAction(toolbar._actions_by_key["home"])
        if not button or not button.isEnabled() or not button.isVisible():
            return

        def accepted():
            row["home"]["signals"].append(self._ms())

        toolbar.home_triggered.connect(accepted)
        try:
            row["home"]["before"] = {p: _snapshot(self.window, self.panes[p])
                                     for p in row["expected"]}
            row["home"]["press_ms"] = self._ms()
            QTest.mouseClick(button, Qt.LeftButton)
        finally:
            toolbar.home_triggered.disconnect(accepted)

    def click(self, lap, target):
        manager = self.window.view_manager
        expected = {"primary": target}
        if manager.partner_for(target) is not None:
            expected["secondary"] = manager.partner_for(target)
        pos = self.tabs.tabRect(target).center()
        if self.tabs.tabAt(pos) != target or not self.tabs.isVisible():
            raise RuntimeError(f"Tab {target} not exposed")
        self.pending = set(expected)
        ticks = [0.]
        heartbeat = QTimer()
        heartbeat.setTimerType(Qt.PreciseTimer)
        def sample():
            ticks.append(self._ms())

        heartbeat.timeout.connect(sample)
        heartbeat.start(16)
        start = self.begin(lap, manager.active)
        row = self.row
        row.update(press_s=start, target=target, expected=expected, activations=[],
                   memo=[], home=None, tabs=_bounds(self.tabs, self.window))
        try:
            QTest.mousePress(self.tabs, Qt.LeftButton, pos=pos)
            row["release_ms"] = self._ms()
            QTest.mouseRelease(self.tabs, Qt.LeftButton, pos=pos)
            row["return_ms"] = self._ms()
            wait(420)
            deadline = perf_counter() + 3
            while not self._settled() and perf_counter() < deadline:
                wait(40)
            ticks.append(self._ms())
            row.update(quality_settled=self._settled(), max_gap_ms=max(b - a for a, b in zip(ticks, ticks[1:])),
                       exposed=self.window.windowHandle().isExposed(), active=self.window.isActiveWindow())
        finally:
            heartbeat.stop()
            self.row = None
        if manager.active != target or self.tabs.currentIndex() != target:
            raise RuntimeError(f"Tab {target} did not activate")
        row["panes"] = {}
        home = row["home"] or {}
        before_input = home.get("press_ms", float("inf"))
        row["valid"] = row["exposed"] and row["quality_settled"] and (
            not self.args.check_home or len(home.get("signals", [])) == 1)
        for pane, index in expected.items():
            canvas = self.panes[pane]
            final = home.get("before", {}).get(pane) or _snapshot(self.window, canvas)
            paints = [p for p in row["paint_events"]
                      if p["pane"] == pane and p["start_ms"] < before_input]
            summary = _summary(paints, final)
            valid = (canvas.isVisible() and summary["first_target_end_ms"] is not None
                     and _matches(final, self.expected[index]))
            summary.update(final=final, valid=valid,
                           delta=canvas._last_selection_delta, rebuild_reason=canvas._last_full_rebuild_reason)
            row["panes"][pane] = summary
            row["valid"] &= valid
        if self.args.check_home:
            # Home changes X/Y and is deliberately a separate input-only trial.
            self.canvas.restore_visible_xlim(self.expected[target]["xlim"])
            wait(350)
        return row

    def _settled(self):
        for pane in self.row["expected"]:
            canvas = self.panes[pane]
            if (not canvas.isVisible() or canvas.section_quality_pending()
                    or not canvas.capture_quality_settled()):
                return False
            if not _quality_present(self.row["paint_events"], pane,
                                    _snapshot(self.window, canvas)["lines"]):
                return False
        return True


def run(args, wait_exposed, environment, close):
    if args.reps < 1:
        raise ValueError("--reps must be positive")
    if args.check_home and args.scenario == "empty":
        raise ValueError("Home requires a nonempty target")
    with TemporaryDirectory(prefix="time-tabs-") as tmp, ExitStack() as scope:
        directory = Path(tmp)
        app = _app(directory)
        if any(Path(store.fileName()).resolve() != directory.resolve() / "prefs.ini"
               for store in (QtCore.QSettings(), QtCore.QSettings("MF4Analyzer", "DataAnalyzer"))):
            raise RuntimeError("Probe settings are not isolated")
        from mf4_analyzer.app_meta import APP_VERSION
        from mf4_analyzer.ui.main_window import MainWindow

        trace = _TabTrace(scope, args)
        window = MainWindow()
        try:
            if app.platformName() == "cocoa":
                window.setWindowFlag(Qt.WindowStaysOnTopHint)
            window.resize(1450, 850)
            window.show()
            window.raise_()
            window.activateWindow()
            if not wait_exposed(app, window):
                raise RuntimeError("Window not exposed")
            wait(400)
            window.navigator.parentWidget().setSizes([345, 801, 288])
            expected = _prepare(window, directory, args.scenario)
            trace.attach_window(window, expected)
            route = [0, 1, 2] if args.scenario == "abc" else [0, 1]
            rows = [trace.click(lap, target) for lap in range(args.reps) for target in route]
            report = dict(command="time-tabs", scenario=args.scenario, light=args.light,
                          valid=all(row["valid"] for row in rows),
                          check_home=args.check_home, expected=expected, runs=rows,
                          environment=environment(app, window.canvas_time, version=APP_VERSION,
                                                  settings_isolated=True, exposed=True,
                                                  size=[window.width(), window.height()]))
        finally:
            cleanup = close(app, window)
        report["cleanup"] = cleanup
        return report
