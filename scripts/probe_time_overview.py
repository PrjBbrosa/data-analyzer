"""Drive the overview strip in a real window and compare box, numbers and chart.

    python -m scripts.probe_time_overview --out DIR [--theme graphite]

Needs a native Qt platform: offscreen paints nothing worth timing (exit 2).
One process covers one theme in well under a minute. Exit 1 means a check
failed. Step times are "mouse move sent -> chart and strip repainted", not
input-to-screen latency.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PyQt5 import QtCore
from PyQt5.QtCore import QEvent, QPointF, Qt
from PyQt5.QtGui import QMouseEvent

PAGES = ("fft", "fft_time", "order", "frf")
COLUMNS = ("方向盘扭矩", "方向盘转角", "电机转速")
STEP_MEDIAN_MS, STEP_P95_MS, PAGE_EXTRA_MS = 16.0, 33.0, 10.0


def sample(seconds=120, rate=1000):
    import pandas as pd

    t = np.arange(seconds * rate) / rate
    noise = np.random.default_rng(3).standard_normal((2, t.size))
    gate = np.interp(t, [0, 12, 16, 40, 44, 52, 56, 92, 97, 120], [0, 0, 1, 1, .15, .15, .7, .7, 0, 0])
    angle = 180 * gate * np.sin(2 * np.pi * .35 * t)
    speed = np.gradient(angle, 1 / rate) * 3.4
    torque = 2.6 * np.tanh(speed / 200) + angle / 90 + .06 * noise[0]
    return pd.DataFrame(dict(zip(("Time",) + COLUMNS, (t, torque, angle, speed + 4 * noise[1]))))


class Probe:
    def __init__(self, app, win, out, theme):
        self.app, self.win, self.out, self.theme = app, win, out, theme
        self.top = win.inspector.top
        self.panel, self.strip = self.top.overview, self.top.overview.strip
        self.checks, self.report = [], {"theme": theme}

    def pump(self, seconds=0.0):
        stop = time.perf_counter() + seconds
        while True:
            self.app.processEvents()
            if time.perf_counter() >= stop:
                return
            time.sleep(.004)

    def check(self, name, ok, detail=""):
        self.checks.append({"name": name, "ok": bool(ok), "detail": str(detail)})
        if not ok:
            print("FAIL", self.theme, name, detail)

    def mouse(self, kind, t):
        x = self.strip._x(t)
        held = Qt.NoButton if kind == QEvent.MouseButtonRelease else Qt.LeftButton
        button = Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton
        self.app.sendEvent(self.strip, QMouseEvent(kind, QPointF(x, 20), button, held, Qt.NoModifier))

    def drag(self, start, stop, steps=30, each=None):
        self.mouse(QEvent.MouseButtonPress, start)
        for t in np.linspace(start, stop, steps + 1)[1:]:
            begun = time.perf_counter()
            self.mouse(QEvent.MouseMove, t)
            self.app.processEvents()
            if each:
                each((time.perf_counter() - begun) * 1000)
        self.mouse(QEvent.MouseButtonRelease, stop)
        self.pump(.05)

    def shown(self):
        return self.top.displayed_range()

    def agree(self, name, target=None):
        box, numbers = self.strip.window_range(), self.shown()
        same = np.allclose(box, numbers, atol=1e-9)
        if target is not None:
            same = same and np.allclose(box, target, atol=1e-6)
        self.check(name, same, (box, numbers, target))

    def shot(self, name):
        self.pump(.25)
        self.win.grab().save(str(self.out / f"{self.theme}-{name}.png"))
        self.win.inspector.grab().save(str(self.out / f"{self.theme}-{name}-panel.png"))

    def layout(self, page):
        bar = self.win.inspector._scroll.horizontalScrollBar()
        self.check(f"{page}: no horizontal scrolling", bar.maximum() == 0, bar.maximum())
        self.check(f"{page}: strip spans the group", self.strip.width() > 120, self.strip.width())
        label = self.panel.span
        self.check(f"{page}: length label not cut",
                   label.width() >= label.fontMetrics().horizontalAdvance(label.text()), label.text())

    def time_page(self):
        canvas = self.win.canvas_time
        self.agree("time: full recording", canvas.get_visible_xlim())
        self.layout("time")
        self.shot("time-full")
        self.drag(30, 50)
        self.agree("time: swept", canvas.get_visible_xlim())
        self.check("time: fields follow, read-only",
                   self.top.spin_start.isVisible() and self.top.spin_start.isReadOnly()
                   and self.top.range_values() == self.strip.window_range(),
                   (self.top.range_values(), self.strip.window_range()))
        self.layout("time (swept)")
        self.check("time: sweep lands", np.allclose(self.shown(), (30, 50), atol=.6), self.shown())
        steps, wrong = [], []

        def each(ms):
            steps.append(ms)
            if not np.allclose(self.strip.window_range(), canvas.get_visible_xlim(), atol=1e-9) \
                    or not np.allclose(self.shown(), canvas.get_visible_xlim(), atol=1e-9):
                wrong.append((self.strip.window_range(), canvas.get_visible_xlim()))

        for start, stop in ((40, 90), (90, 40), (40, 80)):
            self.drag(start, stop, 60, each)
        self.check("time: chart, numbers and box agree on every step", not wrong, wrong[:2])
        median, p95 = statistics.median(steps), float(np.percentile(steps, 95))
        self.report["time_drag_ms"] = {"n": len(steps), "median": median, "p95": p95, "max": max(steps)}
        self.check("time: step cost", median <= STEP_MEDIAN_MS and p95 <= STEP_P95_MS, (median, p95))
        self.shot("time-dragged")
        # a pan on the chart itself
        canvas.begin_x_drag()
        for lo in range(20, 40, 4):
            canvas._primary_xaxis_ax.set_xlim(lo, lo + 20)
            self.pump()
            self.agree(f"time: follows chart pan at {lo}", canvas.get_visible_xlim())
        canvas.end_x_drag()
        self.pump(.3)
        # crop, then pick a part that is not drawn
        self.top.choice_range.buttons()[1].click()
        self.win.plot_time()
        self.pump(.3)
        self.drag(sum(self.shown()) / 2, 100)
        self.agree("time: undrawn part picked", canvas.get_visible_xlim())
        self.check("time: undrawn part is announced", "未绘图" in self.panel.span.text(), self.panel.span.text())
        self.layout("time (undrawn)")
        self.shot("time-undrawn")
        self.win.plot_time()
        self.pump(.3)
        self.check("time: drawn after plotting", "未绘图" not in self.panel.span.text(), self.panel.span.text())
        self.agree("time: range kept by plotting", canvas.get_visible_xlim())
        self.top.choice_range.buttons()[0].click()
        self.win.plot_time()
        self.pump(.2)

    def enter(self, page):
        self.win.toolbar._set_mode(page)
        self.pump()

    def prepare(self, page, fid):
        win = self.win
        self.enter(page)
        win.chart_stack.ensure_analysis_page_ready(page)
        win._attach_files_to_active_analysis_view(page, [fid])
        manager = win.analysis_managers[page]
        state = manager.get(manager.active)
        pane = state.panes[0]
        if page == "frf":
            pane.input_source, pane.output_source = (fid, COLUMNS[0]), (fid, COLUMNS[1])
        else:
            pane.sources = [(fid, COLUMNS[0])]
        if page == "order":
            pane.rpm_source = (fid, COLUMNS[2])
        win._on_analysis_view_switched(page, manager.active)
        self.pump(.2)
        return pane

    def strip_top(self):
        return self.strip.mapToGlobal(QtCore.QPoint()).y()

    def canvas_of(self, page):
        state = self.win.analysis_managers[page].get(self.win.analysis_managers[page].active)
        return self.win._canvas_for_view_pane(page, state, 0)

    def compute(self, page):
        getattr(self.win, {"fft": "do_fft", "fft_time": "do_fft_time", "order": "do_order_time",
                           "frf": "do_frf"}[page])()
        stop = time.perf_counter() + 20
        while self.win._analysis_jobs.is_busy(page) and time.perf_counter() < stop:
            self.pump(.01)
        self.pump(.1)

    def looking_around(self, page, pane):
        """全时段 with a result: dragging moves the chart and nothing else."""
        canvas = self.canvas_of(page)
        seconds = canvas.visible_preview_seconds if page == "fft" else canvas.get_visible_xlim
        self.compute(page)
        binding = pane.result_binding
        self.check(f"{page}: computed", binding is not None and not binding.stale)
        self.drag(30, 50)
        self.agree(f"{page}: looked at", seconds())
        self.check(f"{page}: chart zoomed", np.allclose(seconds(), (30, 50), atol=.6), seconds())
        steps, wrong = [], []

        def each(ms):
            steps.append(ms)
            if not np.allclose(self.strip.window_range(), seconds(), atol=1e-6):
                wrong.append((self.strip.window_range(), seconds()))

        for start, stop in ((40, 90), (90, 40)):
            self.drag(start, stop, 60, each)
        self.check(f"{page}: chart and box agree on every step", not wrong, wrong[:2])
        median, p95 = statistics.median(steps), float(np.percentile(steps, 95))
        self.report[f"{page}_drag_ms"] = {"n": len(steps), "median": median, "p95": p95, "max": max(steps)}
        self.check(f"{page}: step cost", median <= STEP_MEDIAN_MS and p95 <= STEP_P95_MS, (median, p95))
        self.check(f"{page}: looking selects nothing",
                   pane.time_range is None and not self.top.range_enabled()
                   and pane.result_binding is binding and not self.strip.is_active())
        self.shot(f"{page}-looking")
        self.mouse(QEvent.MouseButtonDblClick, 50)
        self.pump(.1)
        lo, hi = seconds()
        self.check(f"{page}: double click shows all", lo < 20 and hi > 90, (lo, hi))

    def empty_pages(self):
        """No curve: same place, same height, a reason instead of a curve."""
        for page in ("time",) + PAGES:
            self.enter(page)
            self.pump(.1)
            self.check(f"{page}: empty strip shown", self.panel.isVisible() and self.strip.extent() is None)
            self.layout(f"{page} (empty)")
            self.shot(f"{page}-empty")
        self.enter("time")

    def analysis_page(self, page, fid):
        pane = self.prepare(page, fid)
        if page != "frf":
            self.looking_around(page, pane)
            self.top.choice_range.buttons()[1].click()
            self.pump(.1)
        chosen = pane.time_range
        top = self.strip_top()
        self.check(f"{page}: strip shown", self.panel.isVisible()
                   and self.strip.is_active() == (page != "frf"))
        self.layout(page)
        self.shot(f"{page}-full")
        early = []
        self.drag(30, 60, 30, lambda _ms: early.append(pane.time_range))
        self.check(f"{page}: nothing written while dragging", all(r == chosen for r in early))
        self.agree(f"{page}: committed", pane.time_range)
        self.check(f"{page}: active", self.strip.is_active() and self.top.range_enabled())
        self.check(f"{page}: fields editable below the strip",
                   self.strip_top() == top and not self.top.spin_start.isReadOnly(), (top, self.strip_top()))
        self.drag(45, 70)
        self.agree(f"{page}: moved", pane.time_range)
        self.check(f"{page}: moved to the right place", abs(sum(pane.time_range) / 2 - 70) < 1, pane.time_range)
        self.check(f"{page}: nothing computed", not self.win._analysis_jobs.is_busy(page))
        if page in ("fft_time", "order"):
            self.check(f"{page}: the map says it is out of date", self.canvas_of(page).is_result_stale())
        self.shot(f"{page}-selected")
        self.mouse(QEvent.MouseButtonDblClick, 70)
        self.pump(.1)
        self.check(f"{page}: double click clears", pane.time_range is None and not self.top.range_enabled())
        self.check(f"{page}: strip stays put", self.strip_top() == top, (top, self.strip_top()))

    def switching(self):
        """Same process, alternating rounds, strip refreshed against skipped."""
        overview = self.win._time_overview
        real, cost = type(overview).refresh, {True: [], False: []}

        def skipped(this, *, read_slow=False):
            this._refresh_timer.stop()

        for round_ in range(12):
            on = round_ % 2 == 0
            with patch.object(type(overview), "refresh", real if on else skipped):
                for page in ("time",) + PAGES:
                    begun = time.perf_counter()
                    self.win.toolbar._set_mode(page)
                    self.app.processEvents()
                    if round_ > 1:
                        cost[on].append((page, (time.perf_counter() - begun) * 1000))
                    self.pump(.03)
        rows = {}
        for page in ("time",) + PAGES:
            a, b = (statistics.median(ms for name, ms in cost[on] if name == page) for on in (True, False))
            rows[page] = {"with": a, "without": b, "extra": a - b}
            self.check(f"{page}: page switch cost", a - b <= PAGE_EXTRA_MS, rows[page])
        self.report["page_switch_ms"] = rows


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--theme", choices=("precision_light", "graphite"), default="precision_light")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="tracelab-overview-") as folder:
        class Settings(QtCore.QSettings):
            def __init__(self, *_args, **_kwargs):
                super().__init__(str(Path(folder) / "settings.ini"), self.IniFormat)

        with patch.object(QtCore, "QSettings", Settings):
            return run(args, folder)


def run(args, folder):
    from mf4_analyzer.theme_choice import select_theme

    select_theme(args.theme)
    import qtawesome  # noqa: F401 - registers its fonts first, as the app does
    from mf4_analyzer.qt_app_support import configure_high_dpi

    configure_high_dpi()
    from PyQt5.QtWidgets import QApplication

    from mf4_analyzer.ui_kit import load_stylesheet, setup_chinese_font

    setup_chinese_font()
    app = QApplication(sys.argv[:1])
    if app.platformName() == "offscreen":
        print("needs a native Qt platform")
        return 2
    from mf4_analyzer.ui.pg_canvas.fonts import apply_global_chart_font

    apply_global_chart_font(app)
    app.setStyle("Fusion")
    load_stylesheet(app)
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    win._prompt_unsaved_project = lambda: "discard"
    win.resize(1400, 860)
    win.show()
    probe = Probe(app, win, args.out, args.theme)
    path = Path(folder) / "sample.csv"
    path.write_text("placeholder", encoding="utf-8")
    frame = sample()
    win._register_file_data(str(path), frame, list(frame.columns), dict(zip(COLUMNS, ("Nm", "°", "rpm"))))
    fid = next(iter(win.files))
    win._on_source_load_finished([fid])
    probe.empty_pages()
    win.navigator.set_checked_channels([(fid, name) for name in COLUMNS])
    win.plot_time()
    probe.pump(.5)
    probe.time_page()
    for page in PAGES:
        probe.analysis_page(page, fid)
    probe.switching()
    failed = [row for row in probe.checks if not row["ok"]]
    probe.report.update(platform=app.platformName(), dpr=win.devicePixelRatioF(),
                        checks=probe.checks, failed=len(failed))
    (args.out / f"{args.theme}.json").write_text(
        json.dumps(probe.report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(args.theme, app.platformName(), f"{len(probe.checks) - len(failed)}/{len(probe.checks)} checks")
    for key in ("time_drag_ms", *(f"{page}_drag_ms" for page in PAGES if page != "frf"), "page_switch_ms"):
        print(key, json.dumps(probe.report[key], default=lambda v: round(v, 1)))
    win.close()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
