"""Exercise all five pages through toolbar clicks in an isolated GUI process.

PYTHONPATH=. .venv/bin/python scripts/probe_analysis_stability.py --out events.json
Use --measure cpu for idle CPU without observers, --measure rail for Qt events.
Use --input FILE --signal NAME for the uncomputed case (one logical source),
or --results for a computed 200k-point synthetic run. --departures isolates
all four spectrogram exits, --pair only FFT round trips. Qt events alone cannot
certify what the display actually presented.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import tempfile
from time import perf_counter, process_time

from PyQt5 import QtCore
from PyQt5.QtCore import QEvent, QEventLoop, QObject, QPoint, Qt, QTimer
from PyQt5.QtTest import QTest

from scripts._switch_probe_inputs import make_csv, section_circuit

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
        make_csv(path, 200_000, 6, 10_000, eps=True)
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
    def __init__(self, window):
        super().__init__(window)
        self.host = window
        self.counts = Counter()
        self.anchors = {}
        self.paints = []
        self.enabled = False

    def fit(self):
        if self.enabled:
            self.counts["fit"] += 1

    def eventFilter(self, widget, event):
        if self.enabled:
            if event.type() == QEvent.LayoutRequest:
                self.counts["layout"] += 1
            elif event.type() == QEvent.Paint:
                self.counts["paint"] += 1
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


def _switches(window, args):
    stack = window.chart_stack
    ctl = stack.page_transition()
    observer = Observe(window)
    ctx = window.inspector
    for button in (ctx.fft_ctx.btn_fft, ctx.fft_time_ctx.btn_compute,
                   ctx.frf_ctx.btn_compute, ctx.order_ctx.btn_ot):
        observer.anchors[button] = None
        button.installEventFilter(observer)
    capture = ctl.capture_local_endpoint
    captures = []
    cancelled = []
    ctl.transition_cancelled.connect(cancelled.append)

    def timed(*a, **kw):
        start = perf_counter()
        frame = capture(*a, **kw)
        captures.append(("target" if kw.get("exclude_overlay") else "source",
                         (perf_counter() - start) * 1000))
        return frame

    ctl.capture_local_endpoint = timed
    if args.departures:
        path = ["fft_time"]
        for mode in SECTIONS[1:]:
            path.extend((mode, "fft_time"))
    else:
        path = section_circuit(SECTIONS[:2] if args.pair else SECTIONS)
    ticks = []
    timer = QTimer(observer)
    timer.setTimerType(Qt.PreciseTimer)

    def tick():
        ticks.append(perf_counter())

    timer.timeout.connect(tick)
    if stack.current_mode() != path[0]:
        click(window, path[0])
    wait(600)
    for _ in range(args.reps):
        for source, target in zip(path, path[1:]):
            observer.paints.clear()
            for widget in observer.anchors:
                observer.anchors[widget] = None
            captures.clear()
            cancelled.clear()
            observer.enabled = True
            timer.start(5)
            start = perf_counter()
            ticks[:] = [start]
            click(window, target)
            sync = (perf_counter() - start) * 1000
            wait(500)
            timer.stop()
            tick()
            gap = max(b - a for a, b in zip(ticks, ticks[1:])) * 1000
            observer.enabled = False
            canvas = (window.canvas_time if target == "time"
                      else window._analysis_page(target).pane_canvas(0))
            plotted = canvas.has_plotted_result()
            preview = target == "fft" and bool(canvas._time_curves)
            if plotted != args.results or (preview and not args.results):
                raise RuntimeError(f"Unexpected content in {target}: {plotted=} {preview=}")
            yield dict(source=source, target=target, start=start, sync_ms=sync, max_gap_ms=gap,
                       foreground=window.isActiveWindow(), captures=list(captures),
                       cancelled=list(cancelled), held_bytes=ctl.image_bytes(),
                       paints=list(observer.paints), plotted=plotted, preview=preview)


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
    parser.add_argument("--reps", default=1, type=int)
    args = parser.parse_args()
    if (args.signal and not args.input) or args.reps < 1:
        parser.error("--signal requires --input and --reps must be positive")
    if args.input is not None and args.input.resolve() == args.out.resolve():
        parser.error("Output would overwrite the input data")
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        app = _app(directory)
        from mf4_analyzer.ui.main_window import MainWindow
        window = MainWindow()
        window.resize(1450, 850)
        try:
            window.show()
            wait(400)
            window.navigator.parentWidget().setSizes([345, 801, 288])
            _prepare(window, args, directory)
            rows = (_switches(window, args) if args.measure == "switch"
                    else _idle(window, args.measure == "rail"))
            report = dict(platform=app.platformName(), dpr=window.devicePixelRatioF(),
                          size=[window.width(), window.height()],
                          measure=args.measure, rows=list(rows))
        finally:
            window.hide()
            window._imports.shutdown()
            window.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")


if __name__ == "__main__":
    main()
