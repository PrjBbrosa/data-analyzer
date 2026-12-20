"""Exercise all five pages through toolbar clicks in an isolated GUI process.

PYTHONPATH=. .venv/bin/python scripts/probe_analysis_stability.py --out events.json
Use --measure cpu for idle CPU without observers, --measure rail for Qt events.
Use --input FILE --signal NAME for the uncomputed case (one logical source),
or --results for a computed 200k-point synthetic run. --departures isolates
all four spectrogram exits, --pair only FFT round trips. Qt events alone cannot
certify what the display actually presented. Correlate native frames to the
monotonic start and use scripts._switch_paint_metrics.handoff_metrics for pixels.
Use --check-home in a separate run to click the destination Home button on
the turn after the first eligible paint. It can change the viewport.
Use --time-returns --results --points 20000 --fs 1000 for each analysis
page returning to Time. Observe at least 2 s including queue callbacks and
the deferred quality upgrade. Durations are inclusive. The callback delays
are event-loop observations only, independent of physical input.
"""
import argparse
from collections import Counter
from contextlib import ExitStack
import json
from math import isfinite
from pathlib import Path
import tempfile
from time import perf_counter, process_time

from PyQt5 import QtCore
from PyQt5.QtCore import QEvent, QEventLoop, QObject, QPoint, Qt, QTimer
from PyQt5.QtTest import QTest

from scripts._switch_probe_inputs import make_csv, section_circuit
from scripts._switch_paint_metrics import canvas_aa_state

SECTIONS = ("fft_time", "fft", "order", "frf", "time")


def _app(directory):
    # Isolate explicit org/app constructors too. On macOS setPath alone
    # does not redirect these away from the developer's actual preferences.
    class Settings(QtCore.QSettings):
        def __init__(self, *args):
            if not args or (len(args) == 2 and all(isinstance(a, str) for a in args)):
                super().__init__(str(directory / "prefs.ini"), self.IniFormat)
            else:
                super().__init__(*args)

    QtCore.QSettings = Settings
    from mf4_analyzer.app import _configure_high_dpi
    from mf4_analyzer.theme_choice import read_theme_preference, select_theme
    _configure_high_dpi()
    select_theme(read_theme_preference())
    from PyQt5.QtWidgets import QApplication
    from mf4_analyzer.ui_kit import setup_chinese_font, load_stylesheet, install_glass_tooltips
    from mf4_analyzer.ui.pg_canvas.fonts import apply_global_chart_font

    setup_chinese_font()
    app = QApplication(["analysis-stability"])
    apply_global_chart_font(app)
    app.setStyle("Fusion")
    load_stylesheet(app)
    install_glass_tooltips(app)
    return app


def wait(ms):
    # A busy processEvents() loop would invalidate idle CPU measurements.
    loop = QEventLoop()
    QTimer.singleShot(ms, Qt.PreciseTimer, loop.quit)
    loop.exec_()


def click(window, mode):
    button = dict(window.toolbar._mode_button_pairs())[mode]
    QTest.mouseClick(button, Qt.LeftButton)
    if window.chart_stack.current_mode() != mode:
        raise RuntimeError(f"Toolbar did not switch to {mode}")


def _prepare(window, args, directory):
    from tests._helpers.import_tasks import wait_for_imports
    path = args.input
    if args.results:
        path = directory / "probe.csv"
        make_csv(path, getattr(args, "points", 200_000), 6, getattr(args, "fs", 10_000), eps=True)
    if path is None:
        return
    window.load_file(str(path.resolve()))
    wait_for_imports(window)
    fid, = window.files
    if args.results:
        window.navigator.set_checked_channels([(fid, f"ch{i}") for i in range(3)])
        window._ch_changed()
        wait(500)
    for mode in ("fft", "order", "frf", "fft_time"):
        click(window, mode)
        wait(400)
        window._attach_files_to_active_context([fid])
        ctx = window._analysis_ctx(mode)
        if args.results:
            if mode == "fft":
                window.navigator.set_checked_channels([(fid, "motor_torque"), (fid, "ch0")])
                wait(200)
                window.do_fft()
            elif mode == "frf":
                ctx.set_input_source((fid, "ch0"))
                ctx.set_output_source((fid, "ch1"))
                window.do_frf()
            else:
                window.navigator.set_checked_channels([(fid, "motor_torque")])
                window.navigator.channels_changed.emit()
                if mode == "order":
                    window._echo_combo_signal(ctx.combo_rpm, (fid, "motor_speed"))
                    ctx.btn_ot.click()
                else:
                    ctx.btn_compute.click()
            deadline = perf_counter() + 60
            while window._analysis_jobs.is_running(mode):
                if perf_counter() > deadline:
                    raise TimeoutError(mode)
                wait(10)
        elif args.signal and mode == "fft_time":
            key = fid, args.signal
            window.navigator.set_checked_channels([key])
            window.navigator.channels_changed.emit()
            if key not in [tuple(item[:2]) for item in window.navigator.get_checked_channels()]:
                raise ValueError(f"Signal not found: {key}")
        wait(400)


class Observe(QObject):
    def __init__(self, window, trace=None):
        super().__init__(window)
        self.host = window
        self.trace = trace
        self.counts = Counter()
        self.anchors = {}
        self.paints = []
        self.enabled = False
        self.viewports = {}
        self.chart_paints = []
        self.capturing = False
        self.target = None
        self.target_view = None
        self.home = []
        self.check_home = False

    def watch_canvas(self, mode, canvas):
        viewport = canvas._glw.viewport()
        self.viewports[viewport] = mode, canvas
        viewport.installEventFilter(self)

    def _watch_paint(self, viewport):
        from mf4_analyzer.ui.pg_canvas.renderer import _AUTO_PREVIEW_GRAB

        stack = self.host.chart_stack
        mode, canvas = self.viewports[viewport]
        display = stack.section_display
        kind = self.trace.kind if self.trace is not None else "screen"
        if self.capturing:
            kind = "transition"
        elif _AUTO_PREVIEW_GRAB.get():
            kind = "preview"
        captured = kind != "screen"
        plotted = canvas.has_plotted_result()
        manager = self.host.view_manager if mode == "time" else self.host.analysis_managers[mode]
        index = self.host._view_index_for_canvas(canvas) if mode == "time" else manager.active
        view = manager.get(index) if index is not None else None
        direct = (mode == self.target and mode == stack.current_mode() and not captured
                  and view is self.target_view
                  and (mode != "time" or not (self.host._time_render_busy() or self.host._applying_view))
                  and not display.pending and viewport.isVisible() and viewport.updatesEnabled()
                  and stack.page_transition().input_state() == "idle")
        self.chart_paints.append(dict(
            time=perf_counter(), section=mode, canvas_id=id(canvas), generation=display.generation,
            view_object=id(view) if view is not None else None,
            kind=kind, captured=captured, direct=direct, plotted=plotted, aa=canvas_aa_state(canvas),
            geometry=viewport.geometry().getRect(),
        ))
        if self.check_home and direct and plotted:
            self.check_home = False
            QTimer.singleShot(0, self._click_home)

    def _click_home(self):
        stack = self.host.chart_stack
        if not self.enabled or stack.current_mode() != self.target:
            return
        canvas = self.host.canvas_time if self.target == "time" else stack.peek_analysis_canvas(self.target)
        toolbar = stack._card_for_canvas(canvas).toolbar
        button = toolbar.widgetForAction(toolbar._actions_by_key["home"])
        if button is None or not button.isVisible() or not button.isEnabled():
            return

        def accepted():
            self.home.append(perf_counter())

        toolbar.home_triggered.connect(accepted)
        try:
            QTest.mouseClick(button, Qt.LeftButton)
        finally:
            toolbar.home_triggered.disconnect(accepted)

    def fit(self):
        if self.enabled:
            self.counts["fit"] += 1

    def eventFilter(self, widget, event):
        if self.enabled:
            if event.type() == QEvent.LayoutRequest:
                self.counts["layout"] += 1
            elif event.type() == QEvent.Paint:
                self.counts["paint"] += 1
                if widget in self.viewports:
                    self._watch_paint(widget)
                if widget in self.anchors:
                    pos = widget.mapTo(self.host, QPoint())
                    rect = pos.x(), pos.y(), widget.width(), widget.height()
                    if self.anchors[widget] != rect:
                        self.anchors[widget] = rect
                        self.paints.append((perf_counter(), widget.text(), rect))
        return False


def _idle(window, rail):
    observer = Observe(window)
    for mode in SECTIONS:
        if window.chart_stack.current_mode() != mode:
            click(window, mode)
        if rail:
            bar = window.view_tabbar
            if mode != "time":
                page = window._analysis_page(mode)
                page._compare_row.installEventFilter(observer)
                page._compare_rail_timer.timeout.connect(observer.fit)
                bar = page.tabbar
            bar._tabs.installEventFilter(observer)
        wait(500)
        for second in range(3):
            observer.counts.clear()
            observer.enabled = rail
            start, cpu = perf_counter(), process_time()
            wait(1000)
            use = (process_time() - cpu) * 100 / (perf_counter() - start)
            observer.enabled = False
            yield dict(mode=mode, second=second, foreground=window.isActiveWindow(),
                       cpu_percent=use, events=dict(observer.counts) if rail else None)


def _identity(window, mode):
    manager = window.view_manager if mode == "time" else window.analysis_managers[mode]
    state = manager.get(manager.active)
    identity = dict(view_id=state.view_id, view_object=id(state), pane=0)
    if mode == "time":
        return dict(identity, sources=list(state.checked))
    pane = state.panes[0]
    binding = pane.result_binding
    # The public get changes LRU order. Observe residency without warming it.
    store = window.analysis_caches[mode]._store
    return dict(identity, sources=list(pane.sources), rpm=pane.rpm_source,
                input=pane.input_source, outputs=pane.output_sources,
                revision=pane.request_revision, stale=binding.stale if binding else None,
                cached=[key in store for key in binding.keys] if binding else [])


def _switch_pairs(args):
    if getattr(args, "time_returns", False):
        return [(mode, "time") for mode in SECTIONS if mode != "time"]
    if args.departures:
        path = ["fft_time"]
        for mode in SECTIONS[1:]:
            path.extend((mode, "fft_time"))
    else:
        path = section_circuit(SECTIONS[:2] if args.pair else SECTIONS)
    return list(zip(path, path[1:]))


def _switches(window, args, trace=None):
    stack = window.chart_stack
    ctl = stack.page_transition()
    observer = Observe(window, trace)
    ctx = window.inspector
    observer.watch_canvas("time", window.canvas_time)

    def watch_page(section, page):
        observer.watch_canvas(section, page.pane_canvas(0))

    stack.register_analysis_page_ready_hook(watch_page)
    for button in (ctx.time_ctx.btn_plot, ctx.fft_ctx.btn_fft, ctx.fft_time_ctx.btn_compute,
                   ctx.frf_ctx.btn_compute, ctx.order_ctx.btn_ot):
        observer.anchors[button] = None
        button.installEventFilter(observer)
    capture = ctl.capture_local_endpoint
    captures = []
    cancelled = []
    started = []
    ctl.transition_started.connect(started.append)
    ctl.transition_cancelled.connect(cancelled.append)

    def timed(*a, **kw):
        start = perf_counter()
        observer.capturing = True
        try:
            frame = capture(*a, **kw)
        finally:
            observer.capturing = False
        captures.append(("target" if kw.get("exclude_overlay") else "source",
                         (perf_counter() - start) * 1000))
        return frame

    ctl.capture_local_endpoint = timed
    if trace is not None:
        trace.attach(observer)
    pairs = _switch_pairs(args)
    ticks = []
    timer = QTimer(observer)
    timer.setTimerType(Qt.PreciseTimer)

    def tick():
        ticks.append(perf_counter())

    timer.timeout.connect(tick)
    if stack.current_mode() != pairs[0][0]:
        click(window, pairs[0][0])
    wait(600)
    for lap in range(args.reps):
        for source, target in pairs:
            if trace is not None and stack.current_mode() != source:
                click(window, source)
                wait(600)
            observer.paints.clear()
            observer.chart_paints.clear()
            observer.home.clear()
            observer.target = target
            manager = window.view_manager if target == "time" else window.analysis_managers[target]
            observer.target_view = manager.get(manager.active)
            observer.check_home = getattr(args, "check_home", False)
            requested = _identity(window, target)
            for widget in observer.anchors:
                observer.anchors[widget] = None
            captures.clear()
            cancelled.clear()
            started.clear()
            observer.enabled = True
            timer.start(5)
            start = trace.begin(lap, _identity(window, source)) if trace is not None else perf_counter()
            ticks[:] = [start]
            click(window, target)
            sync = (perf_counter() - start) * 1000
            if trace is None:
                wait(500)
            else:
                wait(2000)
                while not trace.settled() and perf_counter() - start < 8:
                    wait(50)
            timer.stop()
            tick()
            gap = max(b - a for a, b in zip(ticks, ticks[1:])) * 1000
            observer.enabled = False
            generation = stack.section_display.generation
            details = trace.finish(ticks, generation) if trace is not None else {}
            canvas = (window.canvas_time if target == "time"
                      else window._analysis_page(target).pane_canvas(0))
            plotted = canvas.has_plotted_result()
            preview = target == "fft" and bool(canvas._time_curves)
            if plotted != args.results or (preview and not args.results):
                raise RuntimeError(f"Unexpected content in {target}: {plotted=} {preview=}")
            target_paints = [p for p in observer.chart_paints if p["direct"]
                             and p["plotted"] and p["generation"] == generation
                             and p["canvas_id"] == id(canvas)]
            first = (target_paints[0]["time"] - start) * 1000 if target_paints else None
            yield dict(source=source, target=target, start=start, sync_ms=sync, max_gap_ms=gap,
                       foreground=window.isActiveWindow(), captures=list(captures),
                       transition_started=bool(started), requested=requested,
                       cancelled=list(cancelled), held_bytes=ctl.image_bytes(),
                       generation=generation, identity=_identity(window, target),
                       canvas_id=id(canvas), exposed=window.windowHandle().isExposed(),
                       first_target_paint_start_ms=first, chart_paints=list(observer.chart_paints),
                       home_triggered_ms=[(t - start) * 1000 for t in observer.home],
                       paints=list(observer.paints), plotted=plotted, preview=preview, **details)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--measure", choices=("cpu", "rail", "switch"), default="switch")
    data = parser.add_mutually_exclusive_group()
    data.add_argument("--input", type=Path)
    data.add_argument("--results", action="store_true")
    parser.add_argument("--signal")
    routes = parser.add_mutually_exclusive_group()
    routes.add_argument("--pair", action="store_true")
    routes.add_argument("--departures", action="store_true")
    routes.add_argument("--time-returns", action="store_true")
    parser.add_argument("--reps", default=1, type=int)
    parser.add_argument("--motion", choices=("light", "off", "reduced"), default="light")
    parser.add_argument("--check-home", action="store_true")
    parser.add_argument("--points", type=int, default=200_000)
    parser.add_argument("--fs", type=float, default=10_000)
    args = parser.parse_args()
    if (args.signal and not args.input) or args.reps < 1:
        parser.error("--signal requires --input and --reps must be positive")
    if args.points <= 0 or not isfinite(args.fs) or args.fs <= 0:
        parser.error("--points and --fs must be positive and finite")
    if args.check_home and (args.measure != "switch" or not args.results):
        parser.error("--check-home requires --results and --measure switch")
    if args.time_returns and (args.measure != "switch" or not args.results):
        parser.error("--time-returns requires --results and --measure switch")
    if args.input is not None and args.input.resolve() == args.out.resolve():
        parser.error("Output would overwrite the input data")
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as scope:
        directory = Path(tmp)
        app = _app(directory)
        from mf4_analyzer.ui.main_window import MainWindow
        from mf4_analyzer.ui_kit.motion import POLICY_LIGHT, POLICY_OFF, POLICY_REDUCED
        trace = None
        if args.time_returns:
            from scripts._time_return_probe import TimeReturnTrace
            trace = TimeReturnTrace(scope)
        window = MainWindow()
        window.chart_stack.set_page_transition_motion_policy(
            {"light": POLICY_LIGHT, "off": POLICY_OFF, "reduced": POLICY_REDUCED}[args.motion])
        window.resize(1450, 850)
        try:
            window.show()
            wait(400)
            window.navigator.parentWidget().setSizes([345, 801, 288])
            _prepare(window, args, directory)
            rows = (_switches(window, args, trace) if args.measure == "switch"
                    else _idle(window, args.measure == "rail"))
            report = dict(platform=app.platformName(), dpr=window.devicePixelRatioF(),
                          size=[window.width(), window.height()],
                          measure=args.measure, motion=args.motion, check_home=args.check_home,
                          time_returns=args.time_returns,
                          synthetic=dict(points=args.points, fs=args.fs) if args.results else None,
                          rows=list(rows))
        finally:
            window.hide()
            window._imports.shutdown()
            window.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")


if __name__ == "__main__":
    main()
