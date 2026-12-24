"""Feeds the overview strip and turns its gestures into range changes.

One strip serves every page that has 开始/结束. What differs is what a range
means there, and this is the only place that knows:

* 时域: the range is the visible X of the focused chart. Dragging moves the
  chart, which in turn writes the fields.
* 频谱 / 时频 / 阶次 / 频响: the range selects the data to compute. A drag is
  submitted once, on release, through the same path as typed values. Nothing
  here starts a computation.

The box itself is never set from here. It follows the numbers on display
(``PersistentTop.range_displayed``).
"""
from __future__ import annotations

from collections import OrderedDict
from functools import partial

import numpy as np
from PyQt5.QtCore import QObject, QTimer

from ...io.signal_access import channel_in_source, has_independent_time
from ...signal.envelope import build_envelope
from ...ui_kit.themes.active import SURFACE_COLORS
from ..time_xaxis import CHANNEL_MODE, channel_time_span
from .analysis_time_range import envelope_of_ranges, parse_span
from .heatmap_targets import heatmap_source_revision, independent_extent

#: Columns kept per curve: the panel is 272 px wide, drawn at up to 2x.
_COLUMNS = 512
#: Reduced curves kept for quick page and curve changes.
_CACHE_SIZE = 24


class TimeOverviewCoordinator(QObject):
    def __init__(self, window):
        super().__init__(window)
        self._window = window
        self._top = window.inspector.top
        self._panel = self._top.overview
        self._strip = self._panel.strip
        self._chosen = {}  # (section, view id, pane) -> channel key; this session only
        self._scope = None
        self._curves = OrderedDict()  # channel key -> (token, t, y)
        self._display_range = None
        self._pane_ranges = {}  # section -> (pane, range) last put on show
        self._dragged_canvas = None
        self._before_drag = None  # (view id, chart X, 开始/结束) for Esc
        self._wanted = None
        self._follow_for = None  # (chart, view id) the pending follow belongs to

        # However many mouse moves arrive in a frame, the chart moves once.
        self._push_timer = self._one_shot(self._push)
        self._follow_timer = self._one_shot(self._on_follow_due)
        self._refresh_timer = self._one_shot(self.refresh)
        self._curve_timer = self._one_shot(partial(self.refresh, read_slow=True))

        self._strip.dragged.connect(self._on_dragged)
        self._strip.committed.connect(self._on_committed)
        self._strip.drag_cancelled.connect(self._on_cancelled)
        self._strip.full_requested.connect(self._on_full_requested)
        self._panel.curve_chosen.connect(self._on_curve_chosen)
        self._top.range_displayed.connect(self._project_window)
        self._top.range_edited.connect(self._on_typed_range)
        self.watch(window.canvas_time)
        window.toolbar.mode_changed.connect(self._on_mode_changed)
        window.chart_stack.focus_changed.connect(self.schedule)
        window.view_manager.active_changed.connect(self.schedule)
        window.navigator.channels_changed.connect(self.schedule)
        window.navigator.visibility_changed.connect(self.schedule)
        self.refresh()

    def _one_shot(self, slot):
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(0)
        timer.timeout.connect(slot)
        return timer

    def watch(self, canvas):
        """Follow one time chart. The split's right chart is added when built."""
        canvas.xrange_moving.connect(self._on_chart_moving)
        canvas.chart_rebuilt.connect(self.schedule)
        canvas.presentation_content_invalidated.connect(self.schedule)
        canvas.channel_color_changed.connect(self.schedule)

    # ---- which curve ----
    def schedule(self, *_args):
        self._refresh_timer.start()

    def _on_mode_changed(self, _mode):
        # Same turn as the page change, so the page is laid out once.
        self.refresh()

    def note_intent(self, section, intent):
        """An analysis page just projected its range into the fields."""
        if section != self._mode():
            return
        span, valid = parse_span(intent.display_range)
        self._display_range = span if valid else None
        self.refresh()

    def note_pane_range(self, section, pane, span):
        """True when the pane already on show now has another range."""
        shown = self._pane_ranges.get(section)
        self._pane_ranges[section] = pane, span
        return shown is not None and shown[0] == pane and shown[1] != span

    def _mode(self):
        return self._window.chart_stack.current_mode()

    def _time_canvas(self):
        """The focused time chart while its X really is time and it has data."""
        w = self._window
        if self._mode() != "time" or w._custom_xaxis_spec.mode == CHANNEL_MODE:
            return None
        canvas = w.chart_stack.focused_canvas()
        if (canvas is None or not canvas.cursor_uses_time_axis()
                or canvas.get_data_x_union() is None):
            return None
        return canvas

    def _candidates(self):
        """(scope, [(channel key, role)]) of the curves behind this range."""
        w, mode = self._window, self._mode()
        if mode == "time":
            canvas = self._time_canvas()
            if canvas is None:
                return None, []
            rows = w.channel_list.get_visible_checked_channels()
            return (mode, self._focused_view_id(canvas), 0), [((row[0], row[1]), "") for row in rows]
        if mode not in w.analysis_managers or not w.analysis_managers[mode].views:
            return None, []
        state, idx = w._analysis_range_target(mode)
        pane, scope = state.panes[idx], (mode, state.view_id, idx)
        if mode == "frf":
            rows = [(pane.input_source, "输入")]
            rows += [(key, "输出") for key in pane.output_sources]
        elif mode == "fft":
            rows = [(key, "") for key in pane.sources]
        else:
            draft = w._heatmap_multi.selection.get(mode, state, idx)
            keys = draft.keys if draft else pane.sources[:1]
            rows = [(key, "") for key in keys]
            if mode == "order" and rows and state.params.get("rpm_mode") != "manual":
                rows.append((pane.rpm_source, "转速"))
        return scope, [((key[0], key[1]), role) for key, role in rows if key]

    def _available(self, key):
        fd = self._window.files.get(key[0])
        return (fd is not None and not getattr(fd, "source_closed", False)
                and channel_in_source(fd, key[1]))

    def _extent_of(self, key):
        fd = self._window.files[key[0]]
        if has_independent_time(fd, key[1]):
            return independent_extent(fd, key[1])
        return channel_time_span(fd, key[1])

    def refresh(self, *, read_slow=False):
        """Bring the strip in line with the page, View and pane in focus."""
        self._refresh_timer.stop()
        mode = self._mode()
        if mode != "time" and mode not in self._window.analysis_managers:
            return
        scope, rows = self._candidates()
        rows = [(key, role) for key, role in dict(reversed(rows)).items() if self._available(key)][::-1]
        extent = self._extent(mode, [key for key, _role in rows])
        if extent is None:
            rows = []
        if scope != self._scope:
            self._strip.cancel()
            self._scope = scope
        self._strip.set_mode(mode)
        if not rows:
            self._panel.set_choices((), None)
            self._panel.set_curve(None, None, None, None)
            self._show(False)
            return
        keys = [key for key, _role in rows]
        chosen = self._chosen.get(scope)
        if chosen not in keys:
            chosen = keys[0]
        self._panel.set_choices(self._labels(rows), chosen)
        t, y = self._curve(chosen, extent, read_slow=read_slow)
        color = self._window.navigator.get_channel_colors().get(
            chosen, SURFACE_COLORS["SURFACE_CAPTION_TEXT"])
        self._panel.set_curve(t, y, color, extent)
        self._panel.set_plotted(self._plotted(extent))
        if mode == "time" and not self._top.range_enabled() and not self._restoring():
            # A View that never saved a range leaves the last one's numbers in
            # the fields. Under 全时段 they only describe the chart.
            self._follow_chart()
        self._project_window(*self._top.displayed_range())
        self._show(True)

    def _show(self, visible):
        if self._panel.isHidden() == visible:
            self._panel.setVisible(visible)
            self._window.inspector._settle_page()

    def _extent(self, mode, keys):
        """Length of the strip: the same range 全时段 stands for on this page."""
        if mode != "time" and self._display_range is not None:
            return self._display_range
        spans = [span for span in map(self._extent_of, keys) if span is not None]
        span, valid = parse_span(envelope_of_ranges(spans)) if spans else (None, False)
        return span if valid else None

    def _plotted(self, extent):
        canvas = self._time_canvas()
        if canvas is None:
            return None
        lo, hi = canvas.get_data_x_union()
        slack = (extent[1] - extent[0]) * 1e-3
        cut = lo > extent[0] + slack or hi < extent[1] - slack
        return (float(lo), float(hi)) if cut else None

    def _labels(self, rows):
        w = self._window
        several_files = len({key[0] for key, _role in rows}) > 1
        out = []
        for key, role in rows:
            source = w._file_display_name(key[0])
            label = f"{source} · {key[1]}" if several_files else str(key[1])
            suffix = f"（{role}）" if role else ""
            out.append((key, label + suffix, f"{source} · {key[1]}{suffix}"))
        return out

    def _curve(self, key, extent, *, read_slow):
        fd = self._window.files[key[0]]
        slow = has_independent_time(fd, key[1])
        token = (heatmap_source_revision(fd, key[1]), extent,
                 None if slow else (id(fd.data), id(fd.time_array)))
        held = self._curves.get(key)
        if held is not None and held[0] == token:
            self._curves.move_to_end(key)
            return held[1], held[2]
        if slow and not read_slow:
            # Reading such a channel copies all of it. Show the page first.
            self._curve_timer.start()
            return None, None
        try:
            t, y = self._window._fft_trace_for_source(*key, time_range=None)
            if t is not None and len(t):
                t, y = build_envelope(t, y, xlim=extent, pixel_width=_COLUMNS)
                t, y = np.array(t, dtype=float), np.array(y, dtype=float)
        except (TypeError, ValueError):
            t = y = None  # text or otherwise undrawable: the box still works
        self._curves[key] = token, t, y
        self._curves.move_to_end(key)
        while len(self._curves) > _CACHE_SIZE:
            self._curves.popitem(last=False)
        return t, y

    def _on_curve_chosen(self, key):
        self._chosen[self._scope] = key
        self.refresh()

    # ---- fields and chart -> strip ----
    def _project_window(self, lo, hi):
        self._panel.set_window(
            lo, hi, active=self._mode() == "time" or self._top.range_enabled(),
        )

    def _on_chart_moving(self):
        # A View being restored owns its own range; the chart is not the source.
        if self._restoring():
            return
        canvas = self._time_canvas()
        if canvas is not None and self.sender() is canvas:
            self._follow_for = canvas, self._focused_view_id(canvas)
            self._follow_timer.start()

    def _on_follow_due(self):
        """Drop a follow whose View was left before it ran.

        The View now on show may hold a 指定范围 wider than its chart; the
        earlier View's movement must not write over it.
        """
        wanted, self._follow_for = self._follow_for, None
        canvas = self._time_canvas()
        if (canvas is not None and not self._restoring()
                and wanted == (canvas, self._focused_view_id(canvas))):
            self._follow_chart()

    def _focused_view_id(self, canvas):
        manager = self._window.view_manager
        idx = self._window._view_index_for_canvas(canvas)
        return manager.get(manager.active if idx is None else idx).view_id

    def _restoring(self):
        w = self._window
        return w._applying_view or w._opening_project or w._restoring_project

    def _follow_chart(self):
        canvas = self._time_canvas()
        if canvas is not None:
            self._window._sync_time_range_inputs_from_visible_xlim(canvas.get_visible_xlim())

    def _on_typed_range(self, lo, hi):
        """指定范围 on the time page: typed seconds move the chart there."""
        canvas = self._time_canvas()
        if canvas is not None and self._top.range_enabled():
            canvas.set_xlim(lo, hi)

    # ---- strip -> chart or range ----
    def _on_dragged(self, lo, hi, sweeping):
        canvas = None if sweeping else self._time_canvas()
        if canvas is None:
            self._top.show_dragged_span((lo, hi))
            return
        if self._dragged_canvas is None:
            if self._follow_timer.isActive():
                # The numbers still owe the chart an earlier move.
                self._follow_timer.stop()
                self._on_follow_due()
            self._before_drag = (self._focused_view_id(canvas), canvas.get_visible_xlim(),
                                 self._top.range_values())
            self._dragged_canvas = canvas
            canvas.begin_x_drag()
        self._wanted = (lo, hi)
        self._push_timer.start()

    def _push(self):
        self._push_timer.stop()
        if self._wanted is None or self._dragged_canvas is None:
            return
        span, self._wanted = self._wanted, None
        self._dragged_canvas.drag_x_to(*span)
        # Chart, numbers and box change in the same frame.
        self._follow_timer.stop()
        self._follow_chart()

    def _end_chart_drag(self):
        canvas, self._dragged_canvas = self._dragged_canvas, None
        self._wanted = self._before_drag = None
        if canvas is not None:
            canvas.end_x_drag()
        return canvas is not None

    def _on_committed(self, lo, hi):
        w = self._window
        if self._dragged_canvas is not None:
            self._push()
            self._end_chart_drag()
        elif self._mode() == "time":
            self._top.show_dragged_span(None)
            canvas = self._time_canvas()
            if canvas is not None:
                canvas.set_xlim(lo, hi)
        else:
            self._top.submit_dragged_span(lo, hi)
            if self._mode() == "fft":
                w._refresh_fft_time_preview(clear_spectrum=False)
            w._note_user_project_mutation()
        self._project_window(*self._top.displayed_range())

    def _on_cancelled(self, undo):
        canvas, before = self._dragged_canvas, self._before_drag
        if not self._end_chart_drag():
            self._top.show_dragged_span(None)
        elif undo:
            self._undo_chart_drag(canvas, *before)
        self._project_window(*self._top.displayed_range())

    def _undo_chart_drag(self, canvas, view_id, xlim, numbers):
        """Esc: the chart and the numbers go back to where the drag began."""
        if (self._restoring() or canvas is not self._time_canvas()
                or view_id != self._focused_view_id(canvas)):
            return
        # Settles in this call. A later settle would write the chart's range
        # over the numbers, and 指定范围 may be wider than the chart.
        canvas.set_xlim(*xlim)
        self._follow_timer.stop()
        self._follow_for = None
        self._top.set_range_values(*numbers)

    def _on_full_requested(self):
        canvas = self._time_canvas()
        if canvas is not None:
            canvas.reset_view_to_data_extents()
        elif self._mode() != "time" and self._top.range_enabled():
            self._top.set_range_enabled(False)
            self._window._note_user_project_mutation()
