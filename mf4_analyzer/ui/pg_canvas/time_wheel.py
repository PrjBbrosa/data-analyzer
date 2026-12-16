"""Plain-wheel hit testing shared by time-domain plots and FFT previews."""

from __future__ import annotations

import time

from PyQt5.QtCore import Qt


_Y_AXIS_INSET = 8  # Qt logical pixels on the plot side of the axis line.


def _y_axis_at(scene_pos, pairs):
    # AxisItem.sceneBoundingRect() can include the entire grid and extend
    # vertically into the next row. Only the laid-out column is a control.
    for index, (box, axis) in pairs:
        if axis is None or not axis.isVisible():
            continue
        rect = axis.mapRectToScene(axis.rect())
        if rect.isEmpty() or not rect.top() <= scene_pos.y() < rect.bottom():
            continue
        if axis.orientation == "left":
            rect.adjust(0, 0, _Y_AXIS_INSET, 0)
        else:
            rect.adjust(-_Y_AXIS_INSET, 0, 0, 0)
        if rect.contains(scene_pos):
            return index, box
    return None, None


class TimeWheelGesture:
    """Keep a touchpad stroke on its original row, even through inertia."""

    _WHEEL_GAP = 0.12

    def __init__(self):
        self.reset()

    def reset(self):
        self._active = False
        self._last_wheel = 0.0
        self._axis_index = None
        self._remainder = 0.0
        self._blocked = False

    def route(self, canvas, event, pairs, *, bar=None, on_rail=False, fixed=False):
        """Consume plain input before Qt turns it into a scene wheel event."""
        phase = event.phase()
        dy = event.pixelDelta().y()
        angle = event.angleDelta().y()
        now = time.monotonic()
        # Mouse notches re-test the pointer immediately. Only unphased
        # pixel streams need a timeout to distinguish momentum from a new hit.
        if (phase == Qt.ScrollBegin or
                (phase == Qt.NoScrollPhase and now - self._last_wheel > self._WHEEL_GAP)):
            self.reset()
        self._last_wheel = now
        if event.modifiers() or event.buttons():
            self.reset()
            return False
        box = None
        if not self._active or (phase == Qt.NoScrollPhase and not dy):
            self._blocked = fixed
            self._axis_index = None
            if not (on_rail or fixed):
                scene = canvas._glw.mapToScene(event.pos())
                self._axis_index, box = _y_axis_at(scene, pairs)
            if box is not None or fixed:
                self._remainder = 0.0
            self._active = True
        elif self._axis_index is not None:
            # Resolve the current widget, never cache a Qt wrapper across
            # events. Rebinding the row table resets the gesture.
            box = next((vb for i, (vb, _) in pairs if i == self._axis_index), None)

        event.accept()
        if not self._blocked and (dy or angle):
            if box is not None:
                # A pan needs only direction and the original channel.
                canvas._handle_wheel_dispatch(
                    delta=angle or dy, modifiers=Qt.NoModifier,
                    x_pos=0.0, y_pos=0.0, view_box=box, axis=1,
                )
            elif bar is not None and self._axis_index is None:
                step = dy or angle * bar.singleStep() / 120.0
                distance = self._remainder - step
                pixels = round(distance)
                self._remainder = distance - pixels
                bar.setValue(bar.value() + pixels)
        if phase == Qt.ScrollEnd:
            self.reset()
        return True
