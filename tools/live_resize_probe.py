"""Opt-in source timing in a dedicated TraceLab process.

Run `python -m tools.live_resize_probe --out trace.json` from the checkout
or call install(path) before importing QApplication. Start the application as
usual, resize, leave at least 1 s for the release tail, then close normally.
No screen reads. Driver timestamps can be aligned using perf_counter (ms).

For isolated prototypes use probe.mark(name, canvas) before/after the grab
(capture_begin, capture_end), after successful admission and before release
(freeze_begin, freeze_end), and after a completed analysis settle (settled).
Always pass the canvas, not its _glw. Use capture_end even on failure and
attach optional JSON-safe details such as success=False or dpr=1.5. Use one
probe per process. Time settle is measured automatically. Paint classes
exclude the release tail.

Each drags[] entry has messages, raw events and steps for observed changes
in logical client size. A row's step is one-based (0 precedes first size).
stages separates capture, frozen, drag (ordinary) and release dispatch.
capture_ms measures the marked interval including the pixmap allocation.
The settled mark means effective content commitment, not the first visible
paint. The latter requires a separate desktop observer.
outer_ms is the union of instrumented dispatch/work, not time in DWM or an
estimate of WM_NULL latency. Native work outside those intervals is unknown.
"""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
from functools import wraps
import json
from pathlib import Path
import sys
import time


_MESSAGES = {0x231: "WM_ENTERSIZEMOVE", 0x214: "WM_SIZING", 0x232: "WM_EXITSIZEMOVE",
             0x1F: "WM_CANCELMODE", 0x215: "WM_CAPTURECHANGED", 0x2E0: "WM_DPICHANGED",
             0x05: "WM_SIZE", 0x0F: "WM_PAINT", 0x46: "WM_WINDOWPOSCHANGING",
             0x47: "WM_WINDOWPOSCHANGED"}
_EXITS = {0x232, 0x1F, 0x215, 0x2E0}


def _ms():
    return time.perf_counter() * 1000


def _identity(canvas):
    return f"{type(canvas).__name__}:{id(canvas)}"


def _costs():
    return dict(outer_ms=0., canvas_ms=0., viewport_ms=0., unattributed_ms=0., counts={})


def _charge(group, row):
    kind = row["kind"]
    counts = group["counts"]
    counts[kind] = counts.get(kind, 0) + 1
    if row.get("early"):
        counts["resize_timer_rearmed"] = counts.get("resize_timer_rearmed", 0) + 1
    # Every interval is charged only for its exclusive part. The viewport
    # subtotal includes its descendants, including scene and curve painting.
    group["outer_ms"] += row["self_ms"]
    if row["canvas"]:
        group["canvas_ms"] += row["self_ms"]
    elif kind != "paint":
        # Residual inside observed dispatch only. Includes propagation
        # between paints and non-canvas resize/layout work.
        group["unattributed_ms"] += row["self_ms"]
    if row["in_viewport"]:
        group["viewport_ms"] += row["self_ms"]


def _summary(drag):
    steps = [dict(size=size, t=t, **_costs()) for t, size in drag["sizes"]]
    stages, paints, first = {}, {}, {}
    starts, captures = {}, {}
    before_first = _costs()
    for row in drag["events"]:
        kind, stage = row["kind"], row["stage"]
        _charge(stages.setdefault(stage, _costs()), row)
        if kind == "capture_begin":
            starts[row["canvas"]] = row["t"]
        elif kind == "capture_end" and row["canvas"] in starts:
            captures[row["canvas"]] = row["t"] - starts.pop(row["canvas"])
        if stage == "release":
            if kind == "scene" and row["canvas"]:
                first.setdefault(row["canvas"], row["t"] + row["ms"] - drag["release_ms"])
            continue
        if stage != "capture":
            _charge(steps[row["step"] - 1] if row["step"] else before_first, row)
        if kind in ("paint", "viewport") and stage != "capture":
            item = paints.setdefault(row["owner"], dict(count=0, self_ms=0.))
            item["count"] += 1
            item["self_ms"] += row["self_ms"]
    paints = dict(sorted(paints.items(), key=lambda pair: -pair[1]["self_ms"]))
    return dict(drag, steps=steps, stages=stages, paint_classes=paints,
                first_scene_after_release_ms=first, before_first=before_first,
                capture_ms=captures, incomplete_captures=list(starts))


class ResizeProbe:
    def __init__(self, output):
        self.output = output
        self.drags = []
        self.stack = []
        self.active = None
        self.phases = {}
        self.enter_ms = None
        self.timer = None

    def begin(self, window_id, size):
        self.active = dict(window_id=window_id, start_ms=_ms(), initial_size=size,
                           release_ms=None, messages=[], sizes=[], events=[])
        self.drags.append(self.active)
        self.phases.clear()
        if self.timer is not None:
            self.timer.stop()

    def resize(self, size):
        drag = self.active
        sizes = drag["sizes"]
        if size != (sizes[-1][1] if sizes else drag["initial_size"]):
            sizes.append((_ms(), size))

    def release(self):
        if self.active is not None and self.active["release_ms"] is None:
            self.active["release_ms"] = _ms()
            self.phases.clear()
            if self.timer is not None:
                self.timer.start(1000)

    def finish(self):
        self.active = None

    def enter(self, kind, owner, canvas=None):
        parent = self.stack[-1] if self.stack else None
        if canvas is None and parent:
            canvas = parent["canvas"]
        stage = ("release" if self.active["release_ms"] is not None
                 else self.phases.get(canvas, "drag"))
        row = dict(t=_ms(), kind=kind, owner=owner, canvas=canvas, stage=stage,
                   step=len(self.active["sizes"]), depth=len(self.stack),
                   in_viewport=kind == "viewport" or bool(parent and parent["in_viewport"]),
                   self_ms=0., ms=0.)
        self.active["events"].append(row)
        self.stack.append(row)
        return row

    def leave(self):
        row = self.stack.pop()
        row["ms"] = _ms() - row["t"]
        row["self_ms"] += row["ms"]
        if self.stack:
            self.stack[-1]["self_ms"] -= row["ms"]

    def mark(self, name, canvas, **details):
        if self.active is None:
            return
        key = _identity(canvas)
        if name == "capture_begin":
            self.phases[key] = "capture"
        elif name == "freeze_begin":
            self.phases[key] = "frozen"
        row = self.enter(name, type(canvas).__name__, key)
        row["details"] = details
        self.leave()
        if name in ("capture_end", "freeze_end"):
            self.phases.pop(key, None)

    def report(self):
        return dict(clock="perf_counter_ms", drags=[_summary(d) for d in self.drags])

    def save(self):
        self.finish()
        self.output.write_text(json.dumps(self.report()), encoding="utf-8")

    def message(self, window, code, value):
        now = _ms()
        if code == 0x231:
            self.enter_ms = now
            return
        if code == 0x214 and (not self.active or self.active["release_ms"] is not None):
            self.begin(id(window), (window.width(), window.height()))
            self.active["dpr"] = window.devicePixelRatioF()
            self.active["enter_ms"] = self.enter_ms
            self.enter_ms = None
        if self.active and id(window) == self.active["window_id"]:
            self.active["messages"].append((now, _MESSAGES[code], value))
            if code in _EXITS:
                self.release()


def _instrument(probe):
    """Install after theme selection, before MainWindow binds any slots."""
    import pyqtgraph as pg
    from mf4_analyzer.ui.main_window.window import MainWindow
    from mf4_analyzer.ui.analysis_section_page import AnalysisSectionPage
    from mf4_analyzer.ui.pg_canvas.canvas import TimeDomainCanvasPG
    from mf4_analyzer.ui.pg_canvas.line_canvas import PgLineCanvas
    from mf4_analyzer.ui.pg_canvas.heatmap_canvas import PgHeatmapCanvas
    from mf4_analyzer.ui.pg_canvas.frf_canvas import PgFrfCanvas
    from mf4_analyzer.ui.pg_canvas.frf_plot_host import FrfStackedPlotHost
    from mf4_analyzer.ui.pg_canvas.quality import QualityManager
    from mf4_analyzer.ui.pg_canvas.subplot_viewport import SubplotViewport
    from mf4_analyzer.ui.pg_canvas.tick_density import TickDensityController
    from mf4_analyzer.ui.pg_canvas.time_tiled_aa import (
        AnalysisPlotCurveItem, PreviewPlotCurveItem, TimePlotCurveItem,
    )
    from mf4_analyzer.ui.pg_canvas.viewbox import _WheelDeltaGraphicsLayoutWidget

    native = MainWindow.nativeEvent

    @wraps(native)
    def native_event(window, event_type, message):
        if event_type == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message in _MESSAGES:
                probe.message(window, msg.message, int(msg.wParam))
        return native(window, event_type, message)

    MainWindow.nativeEvent = native_event

    def observe(cls, method, kind, owner=None):
        original = getattr(cls, method)

        @wraps(original)
        def timed(obj, *args, **kwargs):
            if probe.active is None:
                return original(obj, *args, **kwargs)
            if kind == "curve" and probe.stack and probe.stack[-1]["kind"] == "curve":
                # Specialized strokes may fall back to PlotCurveItem.paint().
                return original(obj, *args, **kwargs)
            canvas = owner(obj) if owner else None
            row = probe.enter(kind, cls.__name__ + "." + method,
                              _identity(canvas) if canvas is not None else None)
            try:
                result = original(obj, *args, **kwargs)
                if (kind == "settle_attempt" and result is True
                        and any(frame["kind"] == "resize_timer"
                                and frame["canvas"] == row["canvas"] for frame in probe.stack)):
                    probe.mark("settled", obj)
                if kind == "resize_timer":
                    row["early"] = obj._resize_settle_timer.isActive()
                return result
            finally:
                probe.leave()

        setattr(cls, method, timed)

    def self(obj):
        return obj

    def host(obj):
        return obj._c

    observe(pg.GraphicsView, "paintEvent", "scene", lambda view: getattr(view, "_owner_canvas", None))
    for curve in (TimePlotCurveItem, PreviewPlotCurveItem, AnalysisPlotCurveItem, pg.PlotCurveItem):
        observe(curve, "paint", "curve")
    observe(pg.ImageItem, "paint", "image")
    observe(pg.PlotDataItem, "setData", "set_data")
    observe(TimeDomainCanvasPG, "_on_resize_settled", "resize_timer", self)
    observe(TimeDomainCanvasPG, "_settle_visible_data", "settle_attempt", self)
    observe(TimeDomainCanvasPG, "_refresh_visible_data", "refresh", self)
    observe(SubplotViewport, "layout", "subplot_layout", host)
    observe(TickDensityController, "_apply_target_x_ticks_to_all_axes", "ticks", host)
    observe(QualityManager, "try_enable_idle_quality", "quality", host)
    observe(PgLineCanvas, "_run_spectrum_display_transaction", "fft_transaction", self)
    observe(PgLineCanvas, "_spectrum_plot_arrays", "fft_arrays", self)
    observe(PgLineCanvas, "_fit_active_spectrum_y", "fft_fit_y", self)
    observe(PgLineCanvas, "_project_time_y_grid", "fft_grid", self)
    observe(PgLineCanvas, "_on_spectrum_refresh_timeout", "fft_timer", self)
    observe(PgLineCanvas, "_refresh_bottom_x_ticks", "ticks", self)
    observe(PgLineCanvas, "_enable_idle_quality", "quality", self)
    observe(PgHeatmapCanvas, "_refresh_bottom_x_ticks", "ticks", self)
    observe(PgHeatmapCanvas, "_position_slice_panel", "slice", self)
    observe(PgHeatmapCanvas, "try_enable_idle_quality", "quality", self)
    observe(PgFrfCanvas, "_enable_idle_quality", "quality", self)
    observe(FrfStackedPlotHost, "reset_alignment", "alignment", lambda obj: obj._owner)
    observe(AnalysisSectionPage, "sync_heatmap_layouts", "page_alignment")
    return (_WheelDeltaGraphicsLayoutWidget,
            (TimeDomainCanvasPG, PgLineCanvas, PgHeatmapCanvas, PgFrfCanvas))


def install(path):
    """Instrument one source process. Call before importing QApplication."""
    from PyQt5 import QtWidgets
    from PyQt5.QtCore import QEvent, QTimer

    application = QtWidgets.QApplication
    if application.instance() is not None:
        raise RuntimeError("install before creating QApplication")
    output = Path(path).resolve()
    output.parent.mkdir(exist_ok=True, parents=True)
    probe = ResizeProbe(output)
    kinds = {QEvent.Resize: "resize", QEvent.Paint: "paint",
             QEvent.UpdateRequest: "update", QEvent.LayoutRequest: "layout"}

    class ProbeApplication(application):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            probe.timer = QTimer(self)
            probe.timer.setSingleShot(True)
            probe.timer.timeout.connect(probe.finish)
            self.aboutToQuit.connect(self._detach_probe)
            self.graphics_view, self.canvas_types = _instrument(probe)

        def _detach_probe(self):
            # Even a no-op notify override creates temporary SIP wrappers
            # while orphan menus are destroyed. Remove the virtual override
            # before shutdown, not just the timing logic inside it.
            probe.timer.stop()
            QtWidgets.QApplication = application
            self.__class__ = application
            probe.save()

        def notify(self, obj, event):
            drag = probe.active
            if drag is None or event.type() not in kinds or not isinstance(obj, QtWidgets.QWidget):
                return super().notify(obj, event)
            if id(obj.window()) != drag["window_id"]:
                return super().notify(obj, event)
            kind = kinds[event.type()]
            if kind == "resize" and id(obj) == drag["window_id"] and drag["release_ms"] is None:
                probe.resize((event.size().width(), event.size().height()))
            parent = obj.parentWidget()
            canvas = None
            if isinstance(parent, self.graphics_view) and parent.viewport() is obj:
                canvas = parent._owner_canvas
                if kind == "paint":
                    kind = "viewport"
            elif isinstance(obj, self.canvas_types):
                canvas = obj
            elif isinstance(obj, self.graphics_view):
                canvas = obj._owner_canvas
            probe.enter(kind, type(obj).__name__, _identity(canvas) if canvas else None)
            try:
                return super().notify(obj, event)
            finally:
                probe.leave()

    QtWidgets.QApplication = ProbeApplication
    return probe


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    install(parser.parse_args().out)
    sys.argv = [str(Path(__file__).resolve().parents[1] / "MF4 Data Analyzer V1.py")]
    from mf4_analyzer.app import main
    main()
