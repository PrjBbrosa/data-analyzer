"""Measure completed Qt repaints for live time readout input. No GPU fences."""
from math import cos, sin, tau
from statistics import median
from time import perf_counter

import numpy as np
from PyQt5.QtCore import QEvent, QObject, QPoint, QPointF, Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtWidgets import QApplication


class FrameClock(QObject):
    """Only time frames for which both the chart and readout actually painted."""

    def __init__(self, viewport, detail):
        super().__init__()
        self.targets = viewport, detail
        self.pending = set()

    def __enter__(self):
        for widget in self.targets:
            widget.installEventFilter(self)
        return self

    def __exit__(self, *_exc):
        for widget in self.targets:
            widget.removeEventFilter(self)

    def eventFilter(self, widget, event):
        if event.type() == QEvent.Paint:
            self.pending.discard(widget)
        return False

    def measure(self, action, timeout=1.0):
        self.pending = set(self.targets)
        start = perf_counter()
        action()
        while self.pending:
            if perf_counter() - start > timeout:
                missing = [type(w).__name__ for w in self.pending]
                raise TimeoutError(f"No completed cursor paint: {missing}")
            # Paint filters run before the handler. Returning from processEvents
            # ensures that the paint handlers (including siblings) have returned.
            QApplication.processEvents()
        return (perf_counter() - start) * 1000


def measure_rounds(run):
    run()  # warm the exact path, including its layout and paint caches
    samples = [run() for _ in range(3)]
    p95 = [float(np.percentile(row, 95)) for row in samples]
    return dict(samples_ms=samples, p95_ms=p95, median_p95_ms=median(p95))


def _mouse(widget, pos, kind, held):
    button = Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton
    event = QMouseEvent(kind, QPointF(pos), QPointF(widget.mapToGlobal(pos)),
                        button, Qt.LeftButton if held else Qt.NoButton, Qt.NoModifier)
    QApplication.sendEvent(widget, event)


def _place(viewport, pos):
    # A and B are non-movable lines. Moving alone previews the next placement.
    _mouse(viewport, pos, QEvent.MouseMove, False)
    _mouse(viewport, pos, QEvent.MouseButtonPress, True)
    _mouse(viewport, pos, QEvent.MouseButtonRelease, False)


def time_live_cursor(window, canvas, viewbox):
    stack = window.chart_stack
    pill = stack._pill_for_canvas(canvas)
    view = canvas._glw
    viewport = view.viewport()
    rect = view.viewportTransform().mapRect(viewbox.sceneBoundingRect())
    points = [QPoint(round(rect.left() + (base + .1 * sin(tau * i / 32)) * rect.width()),
                     round(rect.top() + .75 * rect.height()))
              for i in range(1, 33) for base in (.3, .7)]
    if not all(viewport.rect().contains(p) for p in points):
        raise RuntimeError("The cursor path leaves the viewport")
    positions = []

    def placements():
        samples = []
        trace = []
        for i, point in enumerate(points):
            previous = canvas.snapshot_cursor_placement()
            old = pill.detail_text()
            samples.append(clock.measure(lambda: _place(viewport, point)))
            current = canvas.snapshot_cursor_placement()
            key = "ax" if i % 2 == 0 else "bx"
            if current[key] == previous[key] or pill.detail_text() == old:
                raise RuntimeError(f"Stale dual readout at {i}: {previous} -> {current}")
            trace.append(current[key])
        if positions and positions != trace:
            raise RuntimeError("A/B placement changed across identical trajectories")
        positions[:] = trace
        return samples

    with FrameClock(viewport, pill._detail) as clock:
        ab = measure_rounds(placements)
        ab.update(trace=positions, viewport_xy=[[p.x(), p.y()] for p in points])
        safe = pill.safe_rect()
        center = safe.center() - pill.rect().center()
        if safe.width() - pill.width() < 180 or safe.height() - pill.height() < 100:
            raise RuntimeError("Insufficient room to exercise the card drag")
        offsets = [QPoint(round(80 * cos(tau * i / 64)), round(40 * sin(tau * i / 64)))
                   for i in range(1, 65)]
        anchor = QPoint(8, 8)

        def drag():
            samples = []
            _mouse(pill, anchor, QEvent.MouseButtonPress, True)
            try:
                for delta in offsets:
                    target = center + delta
                    pos = anchor + target - pill.pos()
                    samples.append(clock.measure(
                        lambda: _mouse(pill, pos, QEvent.MouseMove, True)))
                    if pill.pos() != target:
                        raise RuntimeError(f"Drag did not reach {target}: {pill.pos()}")
            finally:
                _mouse(pill, anchor, QEvent.MouseButtonRelease, False)
                QApplication.processEvents()
            return samples

        card = measure_rounds(drag)
        card.update(parent_xy=[[(center + p).x(), (center + p).y()] for p in offsets])
    return dict(placement=ab, card_drag=card, card_size=[pill.width(), pill.height()],
                viewport_size=[viewport.width(), viewport.height()])
