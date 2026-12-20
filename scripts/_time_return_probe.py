"""Instrumentation for probe_analysis_stability --time-returns.

All timestamps ending in _ms are relative to the toolbar click. Durations are
inclusive. Curve and painter timings are children of the viewport paint and
must not be added to it. This standalone process restores its hooks on exit.
"""
from functools import partial, wraps
import os
from time import perf_counter, process_time, thread_time
from unittest.mock import patch


def _target(event, canvas_id, view_object, generation):
    return (event["kind"] == "screen" and event["direct"] and event["plotted"]
            and event["canvas_id"] == canvas_id and event["view_object"] == view_object
            and event["generation"] == generation)


def return_metrics(paints, ticks, *, canvas_id, view_object, generation):
    target = [p for p in paints if _target(p, canvas_id, view_object, generation)]
    # Cache blits and multiple rows in one viewport paint must not inflate
    # counts. The AA state of the quality manager alone cannot establish this.
    rebuilt = [p for p in target if any(c["aa"] and (c["paths"] or c["lines"])
                                        for c in p["curves"])]
    a, b = max(zip(ticks, ticks[1:]), key=lambda ab: ab[1] - ab[0])
    return dict(first_target_paint_end_ms=target[0]["end_ms"] if target else None,
                aa_rebuilds=len(rebuilt), max_gap_start_ms=a, max_gap_end_ms=b)


def _windows_cpu_times():
    if os.name != "nt":
        return None
    import ctypes
    idle, kernel, user = (ctypes.c_uint64() for _ in range(3))
    if ctypes.windll.kernel32.GetSystemTimes(
            ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
        return idle.value, kernel.value + user.value
    return None


def _quality(q):
    latch = q.latch
    return dict(aa=q.aa_on, epoch=latch.epoch, frames=latch.frames,
                armed=latch.session_open, backstop=latch.reason, held=q._discrete_quality_hold is not None,
                discrete=q.discrete_timer.isActive(), idle=q.timer.isActive())


class TimeReturnTrace:
    """One isolated five-page process, one active return at a time."""

    def __init__(self, scope):
        from mf4_analyzer.ui.pg_canvas.canvas import TimeDomainCanvasPG
        from mf4_analyzer.ui.pg_canvas.quality import QualityManager
        from mf4_analyzer.ui.main_window.ultraview_capture_coordinator import UltraViewCaptureCoordinator
        from mf4_analyzer.ui.main_window import MainWindow
        from mf4_analyzer.ui.chart_stack.stack import ChartStack
        self.scope = scope
        self.row = self.paint = self.curve = None
        self.kind = "screen"
        # Install before QTimer connects the resize/quality slots.
        for cls, group, methods in (
            (TimeDomainCanvasPG, "resizes", ("resizeEvent", "_on_resize_settled")),
            (QualityManager, "quality_events", (
                "hold_discrete_quality", "release_discrete_quality", "settle_after_discrete_render",
                "try_enable_idle_quality", "_set_curves_antialias", "_trip_aa_backstop",
                "_on_aa_backstop_timeout")),
            (UltraViewCaptureCoordinator, "previews", (
                "capture_before_section_hidden", "_has_current_preview", "_capture_digest",
                "_try_publish_now", "_publish_grab", "_grab_image")),
            (ChartStack, "previews", ("grab_presentation_pixmap",)),
            (TimeDomainCanvasPG, "previews", ("grab_pixmap",)),
            (MainWindow, "stages", ("_capture_active_analysis_view", "_restore_time_section",
                                    "plot_time", "_begin_compute_progress", "_finish_compute_progress")),
        ):
            for name in methods:
                self._patch(cls, name, partial(self._stage, group, name))

    def _patch(self, cls, name, record):
        original = getattr(cls, name)

        @wraps(original)
        def wrapper(obj, *args, **kw):
            if self.row is None:
                return original(obj, *args, **kw)
            return record(original, obj, *args, **kw)

        self.scope.enter_context(patch.object(cls, name, wrapper))

    def attach(self, observer):
        import pyqtgraph as pg
        from PyQt5.QtGui import QPainter
        self.observer = observer
        self.stack = observer.host.chart_stack
        self.canvas = observer.host.canvas_time
        self._patch(type(self.canvas._glw), "paintEvent", self._paint)
        # The time renderer may own a PlotCurveItem subclass. Wrap its actual
        # implementation and ignore a nested call to super().paint().
        owners = {pg.PlotCurveItem}
        for item in self.canvas._quality._collect_curve_items():
            owners.add(next(cls for cls in type(item).__mro__ if "paint" in vars(cls)))
        for cls in owners:
            self._patch(cls, "paint", self._curve)
        for method in ("drawPath", "drawLines"):
            self._patch(QPainter, method, partial(self._draw, method))

    def _ms(self):
        return round((perf_counter() - self.start) * 1000, 3)

    def _stage(self, group, name, original, obj, *args, **kw):
        if ((group == "resizes" and obj is not self.canvas)
                or (group == "quality_events" and obj is not self.canvas._quality)):
            return original(obj, *args, **kw)
        previous = self.kind
        if name in ("_publish_grab", "_grab_image") or kw.get("auto_preview"):
            self.kind = "preview"
        elif name in ("grab_presentation_pixmap", "grab_pixmap") and previous == "screen":
            self.kind = "screenshot"
        event = dict(name=name, start_ms=self._ms(), kind=self.kind,
                     generation=self.stack.section_display.generation)
        self.row[group].append(event)
        if group == "previews" and args and hasattr(args[0], "view_id"):
            event.update(section=args[0].section, view_id=args[0].view_id)
        if name == "resizeEvent":
            event["old"], event["new"] = [(s.width(), s.height()) for s in
                                         (args[0].oldSize(), args[0].size())]
        if group == "quality_events":
            event["before"] = _quality(obj)
            if name == "_set_curves_antialias":
                event["enabled"] = args[0] if args else kw["on"]
        try:
            result = original(obj, *args, **kw)
            if group == "previews" and isinstance(result, bool):
                event["result"] = result
            return result
        finally:
            event["end_ms"] = self._ms()
            if group == "quality_events":
                event["after"] = _quality(obj)
            self.kind = previous

    def _paint(self, original, view, event):
        if view is not self.canvas._glw or not self.observer.chart_paints:
            return original(view, event)
        # The viewport event filter has already captured binding/commit facts.
        facts = self.observer.chart_paints[-1]
        previous = self.paint
        record = self.paint = dict(facts, rect=event.rect().getRect(), curves=[],
                                   before=_quality(self.canvas._quality))
        self.row["paint_events"].append(record)
        record["start_ms"] = self._ms()
        cpu = thread_time()
        try:
            result = original(view, event)
        finally:
            self.paint = previous
        record.update(end_ms=self._ms(), cpu_ms=round((thread_time() - cpu) * 1000, 3),
                      after=_quality(self.canvas._quality))
        if (not self.row["callbacks"] and
                _target(record, id(self.canvas), id(self.observer.target_view),
                        self.stack.section_display.generation)):
            from PyQt5.QtCore import Qt, QTimer
            for delay in (0, 50, 150, 300):
                sample = dict(delay_ms=delay, due_ms=record["end_ms"] + delay,
                              at_ms=None, late_ms=None)
                self.row["callbacks"].append(sample)
                QTimer.singleShot(delay, Qt.PreciseTimer,
                                  partial(self._receipt, self.row, record["generation"], sample))
        return result

    def _receipt(self, row, generation, sample):
        if row is not self.row:
            return
        at = self._ms()
        index = self.observer.host._view_index_for_canvas(self.canvas)
        if (self.stack.section_display.generation == generation and self.stack.current_mode() == "time"
                and index is not None
                and self.observer.host.view_manager.get(index) is self.observer.target_view):
            sample.update(at_ms=at, late_ms=round(at - sample["due_ms"], 3))

    def _curve(self, original, item, *args, **kw):
        if self.paint is None or self.curve is not None:
            return original(item, *args, **kw)
        pen = item.opts.get("pen")
        connect = item.opts.get("connect")
        record = self.curve = dict(item=id(item), renderer=type(item).__name__,
                                   connect=connect if isinstance(connect, str) else "mask",
                                   points=0 if item.xData is None else len(item.xData),
                                   cache=int(item.cacheMode()), requested_aa=bool(item.opts["antialias"]),
                                   aa=None, paths=0, lines=0, draw_ms=0.0)
        if hasattr(pen, "widthF"):
            record.update(pen_width=pen.widthF(), cosmetic=pen.isCosmetic())
        self.paint["curves"].append(record)
        record["start_ms"] = self._ms()
        try:
            return original(item, *args, **kw)
        finally:
            record.update(end_ms=self._ms(), draw_ms=round(record["draw_ms"], 3))
            self.curve = None

    def _draw(self, name, original, painter, *args, **kw):
        if self.curve is None:
            return original(painter, *args, **kw)
        self.curve["paths" if name == "drawPath" else "lines"] += 1
        self.curve["aa"] = painter.testRenderHint(painter.Antialiasing)
        start = perf_counter()
        result = original(painter, *args, **kw)
        self.curve["draw_ms"] += (perf_counter() - start) * 1000
        return result

    def begin(self, lap, source_identity):
        self.cpu_times = _windows_cpu_times()
        self.process_start = process_time()
        self.row = dict(lap=lap, first_return=lap == 0, source_identity=source_identity,
                        paint_events=[], callbacks=[], quality_events=[], resizes=[], previews=[],
                        stages=[], initial_viewport=self.canvas._glw.viewport().geometry().getRect())
        self.start = perf_counter()
        return self.start

    def settled(self):
        return (len(self.row["callbacks"]) == 4
                and not self.canvas._resize_settle_timer.isActive()
                and not self.canvas.section_quality_pending()
                and self.canvas.capture_quality_settled()
                and all(c["at_ms"] is not None for c in self.row["callbacks"]))

    def finish(self, ticks, generation):
        elapsed = [round((t - self.start) * 1000, 3) for t in ticks]
        row = self.row
        row.update(return_metrics(row["paint_events"], elapsed, canvas_id=id(self.canvas),
                                  view_object=id(self.observer.target_view), generation=generation))
        system = _windows_cpu_times()
        system_busy = None
        if system and self.cpu_times and system[1] > self.cpu_times[1]:
            system_busy = 100 * (1 - (system[0] - self.cpu_times[0]) / (system[1] - self.cpu_times[1]))
        row.update(ticks_ms=elapsed, tick_markers=["click"] + ["timer"] * (len(ticks) - 2) + ["end"],
                   system_cpu_percent=system_busy, process_cpu_ms=(process_time() - self.process_start) * 1000,
                   quality_settled=self.settled(), final_quality=_quality(self.canvas._quality),
                   ink=self.canvas._quality._frame_native_ink_total(),
                   signature=self.canvas._quality._view_signature(),
                   viewport=self.canvas._glw.viewport().geometry().getRect())
        self.row = None
        return row
