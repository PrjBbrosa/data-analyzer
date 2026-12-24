"""Colors 「绘图」 only while pressing it would change the time chart.

Ticking a channel replots by itself, and zooming moves the chart. What waits
for 「绘图」 is the filter and the time range. Each chart is compared with the
settings it was really drawn with, so putting a value back also settles it.
"""
from __future__ import annotations

from PyQt5.QtCore import QObject

from ...ui_kit.page_accent import set_page_accent_role
from ..time_xaxis import CHANNEL_MODE


def filter_state(config):
    """The part of a View's filter settings that needs a new plot."""
    if not config.get("enabled"):
        return (False,)
    return True, tuple(sorted((config.get("spec") or {}).items()))


class PlotPrompt(QObject):
    def __init__(self, window):
        super().__init__(window)
        self._window = window
        self._top = window.inspector.top
        self._button = window.inspector.time_ctx.btn_plot
        self._typed = {}  # id(chart) -> the plot on it when 开始/结束 were typed

        self._top.range_edited.connect(self._on_range_typed)
        for signal in (
            self._top.range_displayed, self._top.chk_range.toggled,
            window.inspector.filter_panel.filter_changed,
            window.toolbar.mode_changed, window.chart_stack.focus_changed,
            window.view_manager.active_changed,
        ):
            signal.connect(self.refresh)
        self.refresh()

    def _on_range_typed(self, *_range):
        if self._window.chart_stack.current_mode() == "time":
            canvas = self._window.chart_stack.focused_canvas()
            self._typed[id(canvas)] = self._drawn(canvas)
        self.refresh()

    def _drawn(self, canvas):
        return self._window._last_time_render_context_by_canvas.get(id(canvas))

    def refresh(self, *_args):
        w = self._window
        # The fields belong to another page, or to a View still being restored.
        if w.chart_stack.current_mode() != "time" or w._applying_view:
            return
        canvas = w.chart_stack.focused_canvas()
        drawn = self._drawn(canvas)
        waiting = (
            drawn is None
            or drawn[3] != filter_state(w._time_filter_config_for_canvas(canvas))
            or self._range_waits(canvas, drawn)
        )
        set_page_accent_role(self._button, "primary" if waiting else "quiet")

    def _range_waits(self, canvas, drawn):
        cropped, *span = drawn[2]
        if self._top.range_enabled() != cropped:
            return True
        if not cropped:
            return False
        (lo, hi), (drawn_lo, drawn_hi) = self._top.range_values(), span
        slack = (drawn_hi - drawn_lo) * 1e-3
        if (self._typed.get(id(canvas)) is drawn
                or self._window._custom_xaxis_spec.mode == CHANNEL_MODE):
            return abs(lo - drawn_lo) > slack or abs(hi - drawn_hi) > slack
        # Zooming in rewrites the fields too, but everything shown is drawn.
        return lo < drawn_lo - slack or hi > drawn_hi + slack
