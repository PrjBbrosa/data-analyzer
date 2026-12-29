"""Detect chart overlays that are painted at one place and moved afterwards.

PYTHONPATH=. .venv/bin/python scripts/probe_overlay_sync.py --out sync.json
Add --layout split for side by side, --live for live readouts instead of
pinned cursors, --side-panel for the peeked Inspector. --assert-sync exits 1
when a pinned axis label is painted away from its line, and 2 when a page that
must show labels produced no sample. --scale sets QT_SCALE_FACTOR, which is
in-process scaling and does not stand for the system display scale.

Use --live --pages time --cursor-timing alone for interleaved A/B placements
and a held-button card drag. Each uses one warmup and three timed trajectories.

Steps are programmatic: 13 px horizontally, 9 px vertically, out and back.
Positions are read while Qt delivers the paint event. That is what Qt draws,
not what the display presents. Two sample sets are kept. ``frames`` reads every
label each time its chart viewport paints. ``label_paints`` reads a label when
the label itself paints.

Vertical errors are relative to the settled position before the run.

A step ends once no chart or label has painted for --quiet ms, so that a slow
frame is not split over two steps. Real pointer input is dropped meanwhile.
"""
import argparse
from collections import Counter, defaultdict
from functools import partial
import json
import os
from pathlib import Path
import sys
import tempfile
from time import perf_counter

if __package__ in (None, ""):
    # Appended, so PYTHONPATH still decides which checkout is measured.
    sys.path.append(str(Path(__file__).resolve().parents[1]))

from PyQt5 import QtCore, sip
from PyQt5.QtCore import QEvent, QObject, QPoint, QPointF
from PyQt5.QtGui import QWindow
from PyQt5.QtWidgets import QWidget

PAGES = ("time", "fft", "frf", "fft_time", "order")
PINNED_PAGES = ("time", "fft", "frf")
DIRECTIONS = ("width", "height", "splitter", "pan")
STEP_X, STEP_Y = 13, 9
SEQUENCE = (*range(1, 9), *range(7, -1, -1))
# Section 2 of the plan counts paints beyond this distance.
VISIBLE_PX = 1.5
# The canvases settle after 150 ms of silence. A paint later than that belongs
# to the settlement, even when a slow step has not ended yet.
SETTLE_MS = 150


# ---- detection, independent of the application ----

def jumps(rects, min_px=1.0):
    """Distances between consecutive paints of one object within one step."""
    out = []
    for before, after in zip(rects, rects[1:]):
        distance = max(abs(a - b) for a, b in zip(before, after))
        if distance >= min_px:
            out.append(distance)
    return out


class PaintLedger:
    """Every painted rectangle of one step, per object identity."""

    def __init__(self):
        self._rects = defaultdict(list)

    def paint(self, identity, name, rect):
        self._rects[identity, name].append(tuple(rect))

    def drain(self, min_px=1.0):
        """Return (name, distances, rects) of late movers, and start over."""
        found = []
        for (_identity, name), rects in self._rects.items():
            moved = jumps(rects, min_px)
            if moved:
                found.append((name, moved, rects))
        self._rects.clear()
        return found


class LateMoves:
    """Late movers accumulated over the steps of one run."""

    def __init__(self):
        self.rows = {}

    def add(self, step, found):
        for name, moved, rects in found:
            row = self.rows.setdefault(name, dict(
                count=0, steps=[], max_px=0.0, example=[]))
            row["count"] += len(moved)
            if step not in row["steps"]:
                row["steps"].append(step)
            if max(moved) > row["max_px"]:
                row["max_px"] = round(max(moved), 2)
                row["example"] = [list(r) for r in rects[:4]]

    def report(self):
        return dict(sorted(self.rows.items(), key=lambda kv: -kv[1]["max_px"]))


class SyncTally:
    """Label to line distances."""

    def __init__(self):
        self.samples = []

    def add(self, text, dx, dy):
        self.samples.append((text, dx, dy))

    def report(self):
        xs = [abs(dx) for _t, dx, _dy in self.samples]
        ys = [abs(dy) for _t, _dx, dy in self.samples]
        return dict(
            samples=len(xs),
            x_over=sum(x > VISIBLE_PX for x in xs), x_max=round(max(xs, default=0), 2),
            y_off=sum(y > 0.01 for y in ys), y_max=round(max(ys, default=0), 2),
        )


def row_error(offset, base, pitch, rows=4):
    """Vertical error of a label whose layout may stack it on a higher row."""
    return min((offset - base + row * pitch for row in range(rows)), key=abs)


def assess(rows, tolerance_x=1.0):
    """Split a report into real misalignments and runs that prove nothing."""
    errors, invalid = [], []
    for row in rows:
        if not row["pins_expected"]:
            continue
        where = f"{row['layout']}/{row['page']}/{row['direction']}"
        if not row["frames"]["samples"] or not row["label_paints"]["samples"]:
            invalid.append(f"{where}: no label was painted")
        for stage in ("frames", "label_paints", "settle_frames"):
            tally = row[stage]
            if tally["x_max"] > tolerance_x:
                errors.append(f"{where}: {stage} x={tally['x_max']} px")
            if tally["y_off"]:
                errors.append(f"{where}: {stage} y={tally['y_max']} px")
    return errors, invalid


def widget_name(widget, root, depth=3):
    parts = []
    while widget is not None and widget is not root and len(parts) < depth:
        label = widget.objectName()
        parts.append(type(widget).__name__ + (f"#{label}" if label else ""))
        widget = widget.parentWidget()
    return " < ".join(parts)


class PaintTracer(QObject):
    """Application filter that records where each widget of ``root`` paints.

    Identity is the C++ address. Python id() is reused once a wrapper dies
    and would join two different widgets into one false late mover.
    """

    def __init__(self, root, on_paint=None):
        super().__init__()
        self.root = root
        self.on_paint = on_paint
        self.widgets = PaintLedger()
        self.enabled = False

    def eventFilter(self, watched, event):  # noqa: N802 - Qt override
        if (self.enabled and event.type() == QEvent.Paint
                and isinstance(watched, QWidget) and watched.window() is self.root):
            pos = watched.mapTo(self.root, QPoint())
            self.widgets.paint(
                sip.unwrapinstance(watched), widget_name(watched, self.root),
                (pos.x(), pos.y(), watched.width(), watched.height()))
            if self.on_paint is not None:
                self.on_paint(watched)
        return False


class PointerShield(QObject):
    """Drop the real pointer: hovering repaints charts and moves nothing.

    Only native windows are filtered. Synthetic clicks go to widgets.
    """

    EVENTS = frozenset({
        QEvent.MouseMove, QEvent.MouseButtonPress, QEvent.MouseButtonRelease,
        QEvent.MouseButtonDblClick, QEvent.Enter, QEvent.Leave, QEvent.Wheel,
        QEvent.NativeGesture, QEvent.TabletMove,
    })

    def eventFilter(self, watched, event):  # noqa: N802 - Qt override
        return event.type() in self.EVENTS and isinstance(watched, QWindow)


# ---- the application ----

def overlay_of(canvas):
    return getattr(canvas, "_pinned_overlay", None)


def viewboxes(canvas):
    """Data rows, top first. Stacked rows share their X range."""
    overlay = overlay_of(canvas)
    if overlay is not None and overlay._line_viewboxes():
        return overlay._line_viewboxes()
    return [canvas._split_top_plot().vb]


def main_viewbox(canvas):
    return viewboxes(canvas)[0]


def to_window(canvas, root, point):
    """Scene point in window pixels, without rounding the scene part."""
    view = canvas._glw
    inner = view.viewportTransform().map(point)
    origin = view.viewport().mapTo(root, QPoint())
    return origin.x() + inner.x(), origin.y() + inner.y()


class Run:
    """One page, layout and direction."""

    def __init__(self, window, canvases, *, live, peek, wait, args):
        from mf4_analyzer.ui.pg_canvas.renderer import _AUTO_PREVIEW_GRAB
        self.window, self.canvases, self.live, self.peek = window, canvases, live, peek
        self.grabbing = _AUTO_PREVIEW_GRAB
        self.wait, self.args = wait, args
        self.unfinished = 0
        self.last_paint = perf_counter()
        self.by_viewport = {
            sip.unwrapinstance(c._glw.viewport()): i for i, c in enumerate(canvases)}
        self.tracer = PaintTracer(window, self._painted)
        self.items = PaintLedger()
        self.frames, self.label_paints = SyncTally(), SyncTally()
        self.skipped = Counter()
        self.paints, self.settle_paints, self.grabs = Counter(), Counter(), Counter()
        self.step_start = perf_counter()
        self.align = []
        self.pill_out, self.pill_paints = [], 0
        self.peek_error = []
        self.base_y = {i: self._row_zero(c) for i, c in enumerate(canvases)}

    def labels(self, canvas):
        # Per canvas: both panes own labels with the same captions.
        cursors = self.window.chart_stack._pinned_cursors
        return cursors._projector.axis_labels_for(id(canvas))

    def _line_x(self, canvas):
        overlay = overlay_of(canvas)
        vb = overlay._bottom_viewbox()
        out = {}
        for record in overlay._records:
            for end in record.endpoints:
                point = vb.mapViewToScene(QPointF(overlay._view_x(end.physical_x), 0))
                out[end.label] = to_window(canvas, self.window, point)[0]
        return out

    def _label_y(self, canvas, label):
        view = canvas._glw
        vb = overlay_of(canvas)._bottom_viewbox()
        corner = view.mapFromScene(vb.sceneBoundingRect().bottomRight())
        bottom = view.viewport().mapTo(self.window, corner).y()
        return label.mapTo(self.window, QPoint()).y() + label.height() - bottom

    def _row_zero(self, canvas):
        offsets = [self._label_y(canvas, lab) for lab in self.labels(canvas)
                   if lab.isVisible() and lab.geom() is not None]
        return max(offsets, default=0)

    def _sample(self, index, tally, only=None):
        canvas = self.canvases[index]
        overlay = overlay_of(canvas)
        if overlay is None or not overlay._records:
            return
        lines = None
        for label in self.labels(canvas):
            if (only is not None and label is not only) or not label.isVisible():
                continue
            geom = label.geom()
            if geom is None or geom.offscreen or geom.leader is not None:
                self.skipped["offscreen or offset with a leader"] += 1
                continue
            if lines is None:
                lines = self._line_x(canvas)
            # A merged caption is centered on the line of its first member.
            line = lines.get(geom.members[0][2])
            if line is None:
                self.skipped["no line"] += 1
                continue
            center = label.mapTo(self.window, QPoint()).x() + label.width() / 2
            tally.add(geom.text, round(center - line, 2), row_error(
                self._label_y(canvas, label), self.base_y[index], label.height() + 2))

    def _painted(self, widget):
        from mf4_analyzer.ui.chart_stack.cursor_pill import CursorPill
        from mf4_analyzer.ui.pg_canvas.pinned_cursor_overlay import PinnedAxisLabel
        index = self.by_viewport.get(sip.unwrapinstance(widget))
        if index is not None:
            if self.grabbing.get():
                self.grabs[index] += 1
                return
            self.last_paint = perf_counter()
            late = (perf_counter() - self.step_start) * 1000 >= SETTLE_MS
            (self.settle_paints if late else self.paints)[index] += 1
            self._scene_items(index)
            self._sample(index, self.frames)
            self.align.append(self._pane_geometry())
        elif isinstance(widget, PinnedAxisLabel):
            self.last_paint = perf_counter()
            for i, canvas in enumerate(self.canvases):
                if any(widget is label for label in self.labels(canvas)):
                    self._sample(i, self.label_paints, only=widget)
        elif isinstance(widget, CursorPill) and self.live:
            self._pill_overhang(widget)
        elif self.peek is not None and widget is self.peek._overlay:
            host, strip = self.peek._host, self.peek._strip.WIDTH_PX
            rect = widget.geometry()
            self.peek_error.append(max(
                abs(rect.x() + rect.width() + strip - host.width()),
                abs(rect.y()), abs(rect.height() - host.height())))

    def _scene_items(self, index):
        import pyqtgraph as pg
        view = self.canvases[index]._glw
        # GraphicsView.paintEvent does this first. Without it, an item that
        # follows the view transform is still read at its previous position.
        view.scene().prepareForPaint()
        for item in view.scene().items():
            if item.isVisible() and isinstance(
                    item, (pg.ViewBox, pg.AxisItem, pg.TextItem, pg.LabelItem)):
                rect = view.viewportTransform().mapRect(item.sceneBoundingRect())
                detail = getattr(item, "orientation", "")
                self.items.paint(
                    sip.unwrapinstance(item),
                    f"pane {index} {type(item).__name__} {detail}".rstrip(),
                    (rect.x(), rect.y(), rect.width(), rect.height()))

    def _pane_geometry(self):
        """Differences between the panes: left inset, top and bottom."""
        if len(self.canvases) < 2:
            return None
        rows = []
        for canvas in self.canvases:
            rect = main_viewbox(canvas).sceneBoundingRect()
            left, top = to_window(canvas, self.window, rect.topLeft())
            _right, bottom = to_window(canvas, self.window, rect.bottomRight())
            rows.append((left - canvas.mapTo(self.window, QPoint()).x(), top, bottom))
        return [round(abs(a - b), 2) for a, b in zip(*rows)]

    def _pill_overhang(self, pill):
        stack = self.window.chart_stack
        # Analysis panes share one readout. It belongs to the active card.
        active = getattr(stack._active_cursor_card, "canvas", None)
        for canvas in sorted(self.canvases, key=lambda c: c is not active):
            if stack._pill_for_canvas(canvas) is pill:
                self.pill_paints += 1
                own = pill.rect().translated(pill.mapTo(self.window, QPoint()))
                area = canvas.rect().translated(canvas.mapTo(self.window, QPoint()))
                self.pill_out.append(max(
                    0, area.left() - own.left(), own.right() - area.right(),
                    area.top() - own.top(), own.bottom() - area.bottom()))
                return

    def _finish_frames(self):
        limit = perf_counter() + self.args.limit / 1000
        while perf_counter() - self.last_paint < self.args.quiet / 1000:
            if perf_counter() > limit:
                self.unfinished += 1
                return
            self.wait(10)

    def _step(self, action, hold):
        for counter in (self.paints, self.settle_paints, self.grabs):
            counter.clear()
        self.step_start = perf_counter()
        self.tracer.enabled = True
        try:
            action()
            self.wait(hold)
            self._finish_frames()
        finally:
            self.tracer.enabled = False
        panes = range(len(self.canvases))
        return ([self.paints[i] for i in panes], [self.settle_paints[i] for i in panes],
                self.tracer.widgets.drain(), self.items.drain(), sum(self.grabs.values()))

    def drive(self, direction):
        app = QtCore.QCoreApplication.instance()
        width, height = self.window.width(), self.window.height()
        sizes = self.window.splitter.sizes()
        ranges = []

        def act(i):
            if direction == "width":
                self.window.resize(width - STEP_X * i, height)
            elif direction == "height":
                self.window.resize(width, height - STEP_Y * i)
            elif direction == "splitter":
                self.window.splitter.setSizes(
                    [sizes[0] + STEP_X * i, sizes[1] - STEP_X * i, *sizes[2:]])
            else:
                # Take the rows in turn: a user can drag any of them.
                for canvas in self.canvases:
                    rows = viewboxes(canvas)
                    vb = rows[len(ranges) % len(rows)]
                    low, high = vb.viewRange()[0]
                    move = STEP_X * (high - low) / vb.width() * (1 if i % 2 else -1)
                    vb.setXRange(low + move, high + move, padding=0)

        def state():
            if direction == "pan":
                return [main_viewbox(c).viewRange()[0][0] for c in self.canvases]
            return [(c.width(), c.height()) for c in self.canvases]

        widgets, items, paints, late_paints, grabs = LateMoves(), LateMoves(), [], [], 0
        before = self._pane_geometry()
        app.installEventFilter(self.tracer)
        try:
            ranges.append(state())
            for step, i in enumerate(SEQUENCE):
                n, late, moved, scene, grabbed = self._step(
                    partial(act, i), self.args.hold)
                paints.append(n)
                late_paints.append(late)
                grabs += grabbed
                widgets.add(step, moved)
                items.add(step, scene)
                ranges.append(state())
            drag = (self.frames, self.label_paints, self.align)
            self.frames, self.label_paints, self.align = SyncTally(), SyncTally(), []
            early, late, moved, scene, grabbed = self._step(lambda: None, self.args.settle)
            settle_widgets, settle_items = LateMoves(), LateMoves()
            settle_widgets.add("settle", moved)
            settle_items.add("settle", scene)
        finally:
            app.removeEventFilter(self.tracer)
        rows = widgets.report()
        label_rows = [v for k, v in rows.items() if k.startswith("PinnedAxisLabel")]
        out = dict(
            effective_steps=sum(a != b for a, b in zip(ranges, ranges[1:])),
            steps=len(SEQUENCE), unfinished_steps=self.unfinished,
            exposed=self.window.windowHandle().isExposed(),
            active=self.window.isActiveWindow(),
            frames=drag[0].report(), label_paints=drag[1].report(),
            settle_frames=self.frames.report(), skipped=dict(self.skipped),
            label_moves_after_paint=dict(
                count=sum(r["count"] for r in label_rows),
                max_px=max((r["max_px"] for r in label_rows), default=0)),
            viewport_paints=paints, viewport_paints_after_150ms=late_paints,
            # Whatever the last step had already settled is part of the total.
            settle_viewport_paints=[sum(n) for n in zip(early, late, late_paints[-1])],
            preview_grab_paints=grabs + grabbed,
            late_widgets=rows, late_items=items.report(),
            settle_late_widgets=settle_widgets.report(),
            settle_late_items=settle_items.report(),
        )
        if len(self.canvases) == 2:
            out["pane_alignment_px"] = {
                stage: dict(zip(("left_inset", "top", "bottom"), map(max, zip(*values))))
                for stage, values in (
                    ("before", [before]), ("drag", drag[2]),
                    ("after", [self._pane_geometry()]))}
        if self.live:
            out["live_readout"] = dict(
                paints=self.pill_paints, overhang_max_px=max(self.pill_out, default=0),
                late={k: v for k, v in rows.items() if k.startswith("CursorPill")},
                visible=[bool(self.window.chart_stack._pill_for_canvas(c).isVisible())
                         for c in self.canvases])
        if self.peek is not None:
            out["side_panel"] = dict(
                state=self.peek.state.name, paints=len(self.peek_error),
                geometry_error_max_px=max(self.peek_error, default=0),
                late={k: v for k, v in rows.items() if "PeekOverlay" in k})
        return out


def _bindings(window, page, canvas, split):
    if page == "time":
        key = next(iter(canvas._channel_lines))
        key = key if isinstance(key, tuple) else (next(iter(window.files)), key)
        return [dict(fid=key[0], channel=key[1])]
    if split:
        view = window._comparison().target_for_canvas(canvas).view_id
        pane = window._analysis_state_by_id(page, view).panes[0]
    else:
        manager = window.analysis_managers[page]
        pane = manager.get(manager.active).panes[0]
    if page == "fft":
        (fid, channel, *_), *_rest = pane.sources
        return [dict(fid=fid, channel=channel)]
    return [dict(fid=source[0], channel=source[1], role=role) for source, role in (
        (pane.input_source, "input"), (pane.output_source, "output"))]


def _points(canvas, *fractions):
    overlay = overlay_of(canvas)
    low, high = overlay._view_range(overlay._bottom_viewbox())
    return [overlay._physical_x_for_view(low + f * (high - low)) for f in fractions]


def pin(window, page, canvas, split, expand, wait):
    from mf4_analyzer.ui.pinned_cursor_state import empty_collection, next_record
    collection = empty_collection()
    bindings = _bindings(window, page, canvas, split)
    pairs = ((.15, .5), (.65, .85)) if split else ((.1, .45), (.6, .85))
    for pair in pairs:
        a, b = _points(canvas, *pair)
        collection, _ = next_record(collection, dict(
            mode="dual", domain={"time": "time", "fft": "frequency", "frf": "frf"}[page],
            x_unit="s" if page == "time" else "Hz", bindings=bindings, ax=a, bx=b))
    stack = window.chart_stack
    stack.set_pinned_cursors_for_canvas(canvas, collection)
    wait(300)
    if expand:
        for record in stack.pinned_cursors_for_canvas(canvas).records:
            stack._pinned_cursors.toggle_record_panel(canvas, record.record_id)
        wait(400)


def place_live(window, page, canvas, wait):
    window.chart_stack.set_cursor_mode_for_canvas(canvas, "dual")
    a, b = _points(canvas, .3, .7)
    if page == "time":
        canvas.restore_cursor_placement(dict(ax=a, bx=b))
    else:
        canvas.set_dual_cursor_frequencies(a, b)
    wait(300)
    if not window.chart_stack._pill_for_canvas(canvas).isVisible():
        raise RuntimeError(f"No live readout on {page}")


def _compute_pair(window, page, wait):
    manager = window.analysis_managers[page]
    button = {"fft": "btn_fft", "order": "btn_ot"}.get(page, "btn_compute")
    for index in (0, 1):
        window.focus_comparison(page, manager.get(index).view_id)
        wait(150)
        getattr(window._analysis_ctx(page), button).click()
        for _ in range(600):
            wait(20)
            if not window._analysis_jobs.is_running(page):
                break
        wait(300)
    section = window._analysis_page(page)
    canvases = [section.pane_canvas(0), section.peer_cards()[0].canvas]
    if not all(c.has_result() for c in canvases):
        raise RuntimeError(f"{page} comparison has no result")
    wait(600)
    return canvases


def measure(layout, args, directory):
    from mf4_analyzer.ui.main_window import MainWindow
    from scripts.probe_analysis_stability import _prepare, click, wait
    window = MainWindow()
    window.resize(1450, 850)
    window.show()
    wait(400)
    window.splitter.setSizes([345, 801, 288])
    split = layout == "split"
    try:
        if split:
            from tests._helpers.import_tasks import wait_for_imports
            from tools.side_switch_scene import generate
            window.open_project(generate(directory / "projects")["W1"])
            wait_for_imports(window, timeout_ms=60000)
            wait(800)
        else:
            _prepare(window, argparse.Namespace(
                input=None, results=True, signal=None, points=20000, fs=1000), directory)
        for page in args.pages:
            click(window, page)
            wait(900)
            stack = window.chart_stack
            if page == "time":
                canvases = [stack.canvas_time, *([stack.secondary_canvas()] if split else [])]
            elif split:
                canvases = _compute_pair(window, page, wait)
            else:
                canvases = [window._analysis_page(page).pane_canvas(0)]
            readable = page in PINNED_PAGES
            pins = readable and not (args.live or args.no_pins or args.side_panel)
            for canvas in canvases if readable else ():
                if pins:
                    pin(window, page, canvas, split, args.expand, wait)
                elif args.live:
                    place_live(window, page, canvas, wait)
            # A fading toast repaints the charts below it.
            for _ in range(200):
                if not window._toast.isVisible():
                    break
                wait(50)
            else:
                raise RuntimeError("The toast did not close")
            if args.cursor_timing:
                from scripts.probe_cursor_timing import time_live_cursor
                canvas, = canvases
                yield dict(layout=layout, page=page, window=[window.width(), window.height()],
                           dpr=window.devicePixelRatioF(), **time_live_cursor(
                               window, canvas, main_viewbox(canvas)))
                continue
            for direction in args.directions:
                peek = _peek(window, wait) if args.side_panel else None
                run = Run(window, canvases, live=args.live and readable, peek=peek,
                          wait=wait, args=args)
                row = dict(layout=layout, page=page, direction=direction,
                           pins_expected=pins, window=[window.width(), window.height()],
                           dpr=window.devicePixelRatioF())
                row.update(run.drive(direction))
                yield row
                if peek is not None:
                    peek._force_pinned()
                    wait(300)
    finally:
        window.hide()
        window._imports.shutdown()
        window.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def _peek(window, wait):
    from mf4_analyzer.ui.side_panels import Ev, PanelState
    control = window._panel_ctrl_right
    control._force_hidden()
    wait(200)
    control._dispatch(Ev.HOVER)
    # The real pointer is elsewhere, so drop the watch that would collapse it.
    control._clear_peek_tracking()
    wait(300)
    if control.state is not PanelState.PEEK:
        raise RuntimeError("The side panel did not peek")
    return control


def print_rows(rows):
    for row in rows:
        frames, labels = row["frames"], row["label_moves_after_paint"]
        steps = [sum(n) for n in row["viewport_paints"]]
        late = [(k.split(" < ")[0], v["max_px"]) for k, v in row["late_widgets"].items()]
        print(f"{row['layout']:6} {row['page']:8} {row['direction']:8} "
              f"X>{VISIBLE_PX}: {frames['x_over']}/{frames['samples']} max {frames['x_max']}  "
              f"Y: {frames['y_off']} max {frames['y_max']}  "
              f"late labels {labels['count']}  paints/step {min(steps)}-{max(steps)} "
              f"settle {sum(row['settle_viewport_paints'])}  "
              f"unfinished {row['unfinished_steps']}  {late[:4]}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--layout", choices=("single", "split", "both"), default="single")
    parser.add_argument("--pages", nargs="+", choices=PAGES, default=PAGES)
    parser.add_argument("--directions", nargs="+", choices=DIRECTIONS, default=DIRECTIONS)
    what = parser.add_mutually_exclusive_group()
    what.add_argument("--live", action="store_true", help="live dual readouts, no pins")
    what.add_argument("--side-panel", action="store_true", help="peek the Inspector, no pins")
    what.add_argument("--no-pins", action="store_true")
    what.add_argument("--expand", action="store_true", help="open the pinned readout cards")
    parser.add_argument("--hold", type=int, default=45, help="shortest step in ms")
    parser.add_argument("--quiet", type=int, default=30,
                        help="ms without a chart paint that end a step")
    parser.add_argument("--limit", type=int, default=1000, help="longest wait for quiet in ms")
    parser.add_argument("--settle", type=int, default=900, help="ms observed after the last step")
    parser.add_argument("--scale", type=float, help="QT_SCALE_FACTOR for this process")
    parser.add_argument("--cursor-timing", action="store_true",
                        help="Measure A/B placement and card drag through completed Qt paints")
    parser.add_argument("--assert-sync", action="store_true")
    parser.add_argument("--tolerance-x", type=float, default=1.0)
    args = parser.parse_args(argv)
    if args.cursor_timing and not (args.live and args.pages == ["time"] and args.layout == "single"):
        parser.error("--cursor-timing requires --live --pages time --layout single")
    if args.assert_sync and (args.live or args.side_panel or args.no_pins
                             or not set(args.pages) & set(PINNED_PAGES)):
        parser.error("--assert-sync needs pinned labels on time, fft or frf")
    if args.scale is not None:
        os.environ["QT_SCALE_FACTOR"] = str(args.scale)
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        from scripts.probe_analysis_stability import _app
        app = _app(directory)  # replaces QSettings before the GUI is imported
        shield = PointerShield()
        app.installEventFilter(shield)
        import mf4_analyzer
        settings = QtCore.QSettings("MF4Analyzer", "DataAnalyzer").fileName()
        if not Path(settings).is_relative_to(directory):
            raise RuntimeError(f"Preferences are not isolated: {settings}")
        layouts = ("single", "split") if args.layout == "both" else (args.layout,)
        screen = app.primaryScreen()
        report = dict(
            mf4_analyzer=str(Path(mf4_analyzer.__file__).resolve()),
            script=str(Path(__file__).resolve()), settings=settings,
            platform=app.platformName(), scale=args.scale,
            screen_dpr=screen.devicePixelRatio(), screen=list(screen.geometry().getRect()),
            mode=("live" if args.live else "side-panel" if args.side_panel
                  else "no-pins" if args.no_pins else "expanded" if args.expand else "pins"),
            hold_ms=args.hold, quiet_ms=args.quiet, rows=[])
        for layout in layouts:
            report["rows"].extend(measure(layout, args, directory))
    if args.cursor_timing:
        report.update(mode="cursor-timing", points=20000, fs=1000, channels=3)
    else:
        errors, invalid = assess(report["rows"], args.tolerance_x)
        report.update(tolerance_x=args.tolerance_x, errors=errors, invalid=invalid)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf8")
    print("measured", report["mf4_analyzer"], report["platform"], report["mode"])
    if args.cursor_timing:
        for name in ("placement", "card_drag"):
            print(name, "median p95 ms", report["rows"][0][name]["median_p95_ms"])
        return 0
    print_rows(report["rows"])
    if args.assert_sync:
        for line in (*invalid, *errors):
            print("FAIL", line)
        return 2 if invalid else int(bool(errors))
    return 0


if __name__ == "__main__":
    sys.exit(main())
