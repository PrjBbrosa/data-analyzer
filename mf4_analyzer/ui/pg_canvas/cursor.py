"""Cursor interaction helpers for the pyqtgraph time-domain canvas."""

from __future__ import annotations

from mf4_analyzer.ui._color_utils import CURVE_FALLBACK_COLOR
import time as _time
from dataclasses import dataclass, replace
from math import ceil

import numpy as np
from PyQt5 import sip
from PyQt5.QtCore import QPoint, QPointF, QTimer, Qt

from . import _binding  # noqa: F401
from ._backref import _CanvasBackref
from .cursor_keyboard import next_sample_index
from .cursor_sampling import (
    NO_SAMPLE,
    CursorSampleRead,
    prepare_sample_axes,
    read_at_x,
)

import pyqtgraph as pg
from mf4_analyzer.ui.data_color import display_data_color

from mf4_analyzer.signal.custom_x_paths import (
    REASON_EMPTY,
    REASON_INCOMPATIBLE_SHAPE,
    REASON_MULTIPLE_PATHS,
    REASON_SAME_DIRECTION,
    REASON_SHORT_SEQUENCE,
    REASON_UNIDIRECTIONAL,
    CustomXCursorResult,
    analyze_custom_x_paths,
    clip_paths,
    sample_custom_x_cursor_from_paths,
    sample_custom_x_dual_delta_from_paths,
)
from mf4_analyzer.ui.cursor_display_model import (
    cursor_marker_color,
    CursorDisplayBranch,
    CursorDisplayChannel,
    CursorDisplayOptions,
    CursorExtremaFact,
    PinnedCursorSample,
    cursor_display_channel_from_dual_row,
)
from mf4_analyzer.ui.plot_helpers import (
    DualCursorBranch,
    DualCursorRow,
    apply_cursor_source_prefix_policy,
    _cursor_identity_parts,
    _format_dual_html,
    _format_single_cursor_channel_html,
    resolve_cursor_source_label,
)
from mf4_analyzer.ui.time_xaxis import (
    CHANNEL_MODE,
    CursorXAxisContext,
    NativeCursorReading,
    TIME_MODE,
    native_sample_statistics,
    query_native_cursor,
)

from mf4_analyzer.ui_kit.themes.active import PLOT_COLORS



@dataclass(frozen=True, slots=True)
class _NativeCursorSampleRead(CursorSampleRead):
    reading: NativeCursorReading


def _finite_float(value):
    """Return a Python float when ``value`` is a finite number, else None."""
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(number):
        return None
    return number


def _parse_placement_payload(payload):
    """Return ``(ax, bx)`` from a D3 dict, or None when the payload is invalid."""
    if not isinstance(payload, dict) or "ax" not in payload:
        return None
    ax = _finite_float(payload.get("ax"))
    if ax is None:
        return None
    if payload.get("bx") is None:
        return ax, None
    bx = _finite_float(payload.get("bx"))
    if bx is None:
        return None
    return ax, bx


_CURSOR_STEP_SIZES = (1, 10, 100, 1000)
_CURSOR_REFRESH_MS = 33
# Plan 2026-12-05 sample-snap-radius D1/D2: a hover snaps only when the
# nearest measured sample is this close horizontally (logical px). Zoomed in,
# the space between two samples stays reachable.
_SAMPLE_SNAP_RADIUS_PX = 8.0
# Pointer jitter tolerated after a keyboard takeover or a free (Option/Alt)
# placement before the hover resumes (step plan D7, snap-radius plan D5).
_POINTER_DRIFT_PX = 4.0


@dataclass
class _KeyboardCursorState:
    held_x: float | None = None
    reference_key: str | None = None
    anchor_viewport_pos: QPointF | None = None
    step_level: int = 0
    sample_index: int | None = None
    hover_x: float | None = None
    rendered_x: float | None = None


@dataclass(frozen=True)
class _FreeHoverState:
    """Unsnapped x held after an Option/Alt placement (snap-radius plan D5)."""

    x: float
    anchor_viewport_pos: QPointF


def _event_modifiers(event_or_pos):
    """Modifiers carried by a mouse event; a bare position carries none."""
    modifiers = getattr(event_or_pos, "modifiers", None)
    return modifiers() if callable(modifiers) else Qt.NoModifier


def _within_drift(viewport_pos, anchor):
    if anchor is None:
        return False
    drift = QPointF(viewport_pos) - anchor
    return drift.x() ** 2 + drift.y() ** 2 <= _POINTER_DRIFT_PX ** 2


class CursorController(_CanvasBackref):
    """Single/dual cursor and cursor HTML emission.

    Phase 4.2 moves cohesive cursor state here while still preserving canvas
    monkeypatch seams for moved methods.
    """

    _owned_names = frozenset({
        "_cursor_visible",
        "_dual",
        "_ax",
        "_bx",
        "_placing",
        "_last_t",
        "_pending_hover",
        "_hover_timer",
        "_cursor_line_items",
        "_cursor_a_items",
        "_cursor_b_items",
        "_cursor_item_owners",
        "_dual_cursor_extreme_markers",
        "_dual_cursor_extreme_points",
        "_cursor_display_options",
        "_source_label_resolver",
        "_custom_x_path_cache",
        "_cursor_data_revision",
        "_measured_sample_axes",
        "_native_step_axes",
        "_keyboard",
        "_keyboard_readout_timer",
        "_free_hover",
        "_x_axis_context",
        "_native_sample_markers",
        "_dual_sample_markers",
        "_sample_rings_visible",
        "_computed_curves", "_time_shifts",
        "_aligned_curves",
        "visible",
        "dual",
        "ax",
        "bx",
        "placing",
        "last_t",
    })

    _delegate_names = frozenset({
        "set_cursor_visible",
        "hide_live_cursor_items",
        "set_dual_cursor_mode",
        "reset_cursor_state",
        "draw_idle",
        "draw",
        "_hide_cursor_items",
        "_ensure_cursor_items",
        "_remove_cursor_items",
        "_set_cursor_items_pos",
        "_ensure_dual_cursor_extreme_markers",
        "_hide_dual_cursor_extreme_markers",
        "_update_dual_cursor_extreme_markers",
        "_cursor_data_x_from_viewport_pos",
        "data_x_from_viewport_pos",
        "evaluate_single_cursor",
        "evaluate_dual_cursor",
        "_handle_cursor_mouse_move",
        "_handle_cursor_mouse_press",
        "_scene_y_from_viewport_pos",
        "_select_overlay_channel_from_scene_pos",
        "_map_view_points_to_scene",
        "_emit_single_cursor_html",
        "_emit_dual_cursor_html",
        "_cursor_x_to_pixmap_x",
        "snapshot_placement",
        "restore_placement",
        "set_x_axis_context",
        "set_cursor_display_options",
        "cursor_display_options",
        "set_source_label_resolver",
        "invalidate_custom_x_path_cache",
    })

    def __init__(self, canvas):
        super().__init__(canvas)
        self._cursor_visible = False
        self._dual = False
        self._ax = None
        self._bx = None
        self._placing = "A"
        self._last_t = 0
        self._pending_hover = None
        self._hover_timer = QTimer(canvas)
        self._hover_timer.setSingleShot(True)
        self._hover_timer.setTimerType(Qt.PreciseTimer)
        self._hover_timer.timeout.connect(self._flush_pending_hover)
        self._cursor_line_items = []
        self._cursor_a_items = []
        self._cursor_b_items = []
        self._cursor_item_owners = {}
        self._dual_cursor_extreme_markers = []
        self._dual_cursor_extreme_points = ()
        self._cursor_display_options = None
        self._source_label_resolver = None
        self._custom_x_path_cache = {}
        self._cursor_data_revision = 0
        self._measured_sample_axes = {}
        self._native_step_axes = {}
        self._keyboard = _KeyboardCursorState()
        self._keyboard_readout_timer = QTimer(canvas)
        self._keyboard_readout_timer.setSingleShot(True)
        self._keyboard_readout_timer.timeout.connect(self.finish_keyboard_cursor_step)
        self._free_hover = None
        self._x_axis_context = None
        self._native_sample_markers = []
        self._dual_sample_markers = []
        self._sample_rings_visible = True
        self._computed_curves = set()
        self._time_shifts = {}
        self._aligned_curves = {}

    @property
    def visible(self):
        return self._cursor_visible

    @visible.setter
    def visible(self, value):
        self._cursor_visible = bool(value)

    @property
    def dual(self):
        return self._dual

    @dual.setter
    def dual(self, value):
        self._dual = bool(value)

    @property
    def ax(self):
        return self._ax

    @ax.setter
    def ax(self, value):
        self._ax = value

    @property
    def bx(self):
        return self._bx

    @bx.setter
    def bx(self, value):
        self._bx = value

    @property
    def placing(self):
        return self._placing

    @placing.setter
    def placing(self, value):
        self._placing = value

    @property
    def last_t(self):
        return self._last_t

    @last_t.setter
    def last_t(self, value):
        self._last_t = value

    @property
    def line_items(self):
        return self._cursor_line_items

    def capture_dual_geometry(self):
        """Armed dual A/B x only. Single-mode hover x is not a capture fact."""
        if not self.dual:
            return None
        ax = _finite_float(self.ax)
        bx = _finite_float(self.bx)
        if ax is None and bx is None:
            return None
        return ("dual", ax, bx)

    @property
    def a_items(self):
        return self._cursor_a_items

    @property
    def b_items(self):
        return self._cursor_b_items

    @property
    def extreme_markers(self):
        return self._dual_cursor_extreme_markers

    def clear_items(self):
        self.cancel_pending_hover()
        self._remove_cursor_items(self._cursor_line_items)
        self._remove_cursor_items(self._cursor_a_items)
        self._remove_cursor_items(self._cursor_b_items)
        self._cursor_item_owners.clear()
        # Scatter markers are transient cursor decoration.  They are not owned
        # by ``_cursor_item_owners``, so hide their data explicitly before
        # dropping the wrappers during a canvas rebuild.
        self._hide_dual_cursor_extreme_markers()
        self._retire_single_cursor_markers()
        self._dual_cursor_extreme_markers = []
        self._native_sample_markers = []
        self._dual_sample_markers = []
        self._dual_cursor_extreme_points = ()
        self.cursor_info.emit("")
        self.dual_cursor_info.emit("")
        self.single_cursor_rows.emit([])
        self.dual_cursor_rows.emit([])

    def reset_all_state(self):
        self.cancel_pending_hover()
        self._clear_keyboard_cursor()
        self._free_hover = None
        self._keyboard.step_level = 0
        self._ax = None
        self._bx = None
        self._placing = "A"
        self._cursor_visible = False
        self._dual = False
        self._last_t = 0
        self._x_axis_context = None
        self._dual_cursor_extreme_points = ()

    def set_x_axis_context(self, context):
        self.cancel_pending_hover()
        self._x_axis_context = context
        if self._is_custom_x_cursor():
            self._clear_keyboard_cursor()
            self._free_hover = None

    def set_source_label_resolver(self, resolver):
        self._source_label_resolver = resolver

    def invalidate_custom_x_path_cache(self, data_id=None, channel=None):
        """Drop memoized ``analyze_custom_x_paths`` results.

        No filters (the monotonicity / envelope full-clear shape) drop the
        whole memo. A ``data_id`` and/or ``channel`` filter drops matching
        keys only. ``channel`` is the composite identity used in
        ``channel_data``.
        """
        self.cancel_pending_hover()
        self._cursor_data_revision += 1
        self._measured_sample_axes.clear()
        self._native_step_axes.clear()
        self._keyboard.sample_index = None
        self._free_hover = None
        if data_id is None and channel is None:
            self._custom_x_path_cache.clear()
            return
        drop = []
        for key in self._custom_x_path_cache:
            key_data_id, key_channel = key
            if data_id is not None and key_data_id != data_id:
                continue
            if channel is not None and key_channel != channel:
                continue
            drop.append(key)
        for key in drop:
            self._custom_x_path_cache.pop(key, None)

    def _custom_x_path_data_id(self, channel_key):
        mapping = getattr(self, "_channel_data_id", None)
        if mapping is None:
            return None
        getter = getattr(mapping, "get", None)
        if not callable(getter):
            return None
        return getter(channel_key)

    @staticmethod
    def _custom_x_path_version(tf, sf):
        tf = np.asarray(tf)
        sf = np.asarray(sf)
        n = int(tf.size)
        if n == 0:
            return (0, 0.0, 0.0, 0.0, 0.0)
        y0 = float(sf[0]) if sf.size else 0.0
        y1 = float(sf[-1]) if sf.size else 0.0
        return (n, float(tf[0]), float(tf[-1]), y0, y1)

    def _custom_x_paths_for_channel(self, channel_key, tf, sf, x_range=None):
        """Return memoized full paths, then apply any cursor A/B clip."""
        try:
            tf_array = np.asarray(tf, dtype=float)
            sf_array = np.asarray(sf, dtype=float)
        except (TypeError, ValueError):
            return None
        if (
            tf_array.ndim != 1
            or sf_array.ndim != 1
            or tf_array.size != sf_array.size
        ):
            return None
        key = (self._custom_x_path_data_id(channel_key), channel_key)
        version = self._custom_x_path_version(tf_array, sf_array)
        cached = self._custom_x_path_cache.get(key)
        if cached is not None and cached[0] == version:
            paths = cached[1]
        else:
            paths = analyze_custom_x_paths(tf_array, sf_array)
            self._custom_x_path_cache[key] = (version, paths)
        return clip_paths(paths, x_range)

    def _sample_custom_x_cursor_cached(self, channel_key, tf, sf, x_value):
        paths = self._custom_x_paths_for_channel(channel_key, tf, sf)
        if paths is None:
            return CustomXCursorResult((), REASON_INCOMPATIBLE_SHAPE)
        return sample_custom_x_cursor_from_paths(paths, x_value)

    def set_cursor_display_options(self, options):
        if not isinstance(options, CursorDisplayOptions):
            raise TypeError("options must be CursorDisplayOptions")
        previous = self.cursor_display_options()
        self._cursor_display_options = options
        value_changed = (
            previous.show_max_value,
            previous.show_min_value,
            previous.show_avg_value,
            previous.show_delta_value,
        ) != (
            options.show_max_value,
            options.show_min_value,
            options.show_avg_value,
            options.show_delta_value,
        )
        point_changed = (
            previous.show_max_point,
            previous.show_min_point,
        ) != (
            options.show_max_point,
            options.show_min_point,
        )
        if self._dual and self._ax is not None and value_changed:
            self._emit_dual_cursor_html()
        elif self._dual and self._ax is not None and point_changed:
            self._update_dual_cursor_extreme_markers(
                self._dual_cursor_extreme_points
            )
            self.draw_idle()

    def cursor_display_options(self):
        if self._cursor_display_options is None:
            return CursorDisplayOptions()
        return self._cursor_display_options

    @property
    def x_axis_context(self):
        return self._x_axis_context

    @x_axis_context.setter
    def x_axis_context(self, value):
        self._x_axis_context = value

    def _is_custom_x_cursor(self):
        ctx = self._x_axis_context
        if ctx is None:
            return False
        mode = getattr(ctx, "mode", TIME_MODE)
        return mode in (CHANNEL_MODE, "physical", "mixed")

    def _uses_curve_x(self, channel_key):
        ctx = self._x_axis_context
        if getattr(ctx, "mode", None) == "mixed":
            return _cursor_identity_parts(channel_key) in ctx.physical_rows
        return self._is_custom_x_cursor()

    def set_cursor_visible(self, v, *, reset_step=True):
        """Toggle single-cursor visibility."""
        self._cursor_visible = bool(v)
        if not self._cursor_visible:
            self.cancel_pending_hover()
            if reset_step:
                self._keyboard.step_level = 0
            self._hide_cursor_items(self._cursor_line_items)
            self._hide_cursor_items(self._cursor_a_items)
            self._hide_cursor_items(self._cursor_b_items)
            self._hide_dual_cursor_extreme_markers()
            self._retire_single_cursor_markers()
            self._dual_cursor_extreme_points = ()
            self.single_cursor_rows.emit([])
            self.dual_cursor_rows.emit([])
            self.cursor_info.emit("")
            self.dual_cursor_info.emit("")
            self.draw_idle()

    def hide_live_cursor_items(self):
        """Hide live InfiniteLines without disabling cursor mode.

        Pin consume must not call ``set_cursor_visible(False)``: that flips
        ``_cursor_visible`` and makes ``_handle_cursor_mouse_move`` return
        early, so the next pen move cannot restore the live candidate.
        A/B placement and cursor_info stay so View restore and the next
        hover still work.
        """
        self.cancel_pending_hover()
        self._hide_cursor_items(self._cursor_line_items)
        self._hide_cursor_items(self._cursor_a_items)
        self._hide_cursor_items(self._cursor_b_items)
        self._hide_dual_cursor_extreme_markers()
        self._retire_single_cursor_markers()
        self.draw_idle()

    def set_dual_cursor_mode(self, en):
        """Toggle dual-cursor mode.

        Turning dual off hides A/B lines and clears the pill, but keeps
        the data-space placement. ``reset_cursor_state()`` is the explicit
        wipe; ``snapshot_placement()`` returns the stored A/B regardless of
        mode (D3 2026-08-16 revision).
        """
        self.cancel_pending_hover()
        self._dual = bool(en)
        # Either direction retires the hover marker: entering dual, the
        # single cursor is gone; leaving dual, the next hover redraws it.
        self._retire_single_cursor_markers()
        if not en:
            self._hide_cursor_items(self._cursor_a_items)
            self._hide_cursor_items(self._cursor_b_items)
            self._hide_dual_cursor_extreme_markers()
            self.dual_cursor_info.emit("")
            self.dual_cursor_rows.emit([])
            self.draw_idle()
            return
        if _finite_float(self._ax) is not None:
            self._redraw_dual_placement_items()
            self._emit_dual_cursor_html()
            self.draw_idle()
            return
        self._hide_cursor_items(self._cursor_a_items)
        self._hide_cursor_items(self._cursor_b_items)
        self._hide_dual_cursor_extreme_markers()
        self._emit_dual_cursor_html()
        self.draw_idle()

    def reset_cursor_state(self):
        """Drop dual-cursor placement and request a redraw."""
        self.cancel_pending_hover()
        self._ax = None
        self._bx = None
        self._placing = "A"
        self._hide_cursor_items(self._cursor_line_items)
        self._hide_cursor_items(self._cursor_a_items)
        self._hide_cursor_items(self._cursor_b_items)
        self._hide_dual_cursor_extreme_markers()
        self._retire_single_cursor_markers()
        self._dual_cursor_extreme_points = ()
        self.dual_cursor_info.emit("")
        self.dual_cursor_rows.emit([])
        self.single_cursor_rows.emit([])
        self.draw_idle()

    def snapshot_placement(self):
        """Return dual-cursor data-space placement, or None if A is unset.

        Mode is not a gate (D3 2026-08-16): off/single still persist A/B so
        turning dual back on restores the same points. ``bx`` may be None
        when only A has been placed.
        """
        ax = _finite_float(self._ax)
        if ax is None:
            return None
        return {"ax": ax, "bx": _finite_float(self._bx)}

    def restore_placement(self, payload):
        """Write dual-cursor placement, or clear it when the payload is empty.

        None / illegal payloads wipe ``_ax``/``_bx``, hide A/B items and
        extrema, and reset ``_placing`` to ``"A"``. Dual mode then emits
        once so the pill returns to ``Click A``. This is the View-transaction
        seam that prevents View A placement from leaking into View B.
        ``clear()`` still does not reset ``_ax``/``_bx``.
        """
        parsed = _parse_placement_payload(payload)
        # A View transaction invalidates the hover sample; the next hover
        # regenerates it on the restored geometry.
        self.cancel_pending_hover()
        self._retire_single_cursor_markers()
        if parsed is None:
            self._ax = None
            self._bx = None
            self._placing = "A"
            self._hide_cursor_items(self._cursor_a_items)
            self._hide_cursor_items(self._cursor_b_items)
            self._hide_dual_cursor_extreme_markers()
            if self._dual:
                self._emit_dual_cursor_html()
            self.draw_idle()
            return
        self._ax, self._bx = parsed
        self._placing = "A" if self._bx is not None else "B"
        if not self._dual:
            return
        self._redraw_dual_placement_items()
        self._emit_dual_cursor_html()
        self.draw_idle()

    def refresh_theme(self):
        from .theme_refresh import recolor_lines

        recolor_lines(self._cursor_a_items, "PLOT_CURSOR_A")
        recolor_lines(self._cursor_b_items, "PLOT_CURSOR_B")
        for line in self._cursor_line_items:
            role = "PLOT_CURSOR_HOVER" if line.pen.style() == Qt.DotLine else "PLOT_CURSOR_LINE"
            recolor_lines((line,), role)
        if self._dual:
            self._emit_dual_cursor_html()
        else:
            x = next((item.value() for item in self._cursor_line_items if item.isVisible()), None)
            if x is not None:
                self._emit_single_cursor_html(x)

    def _redraw_dual_placement_items(self):
        """Position A/B InfiniteLines from current ``_ax``/``_bx``."""
        if self._ax is not None:
            a_items = self._ensure_cursor_items(
                "_cursor_a_items", color=PLOT_COLORS["PLOT_CURSOR_A"], width=1.1
            )
            self._set_cursor_items_pos(a_items, self._ax)
        if self._bx is not None:
            b_items = self._ensure_cursor_items(
                "_cursor_b_items", color=PLOT_COLORS["PLOT_CURSOR_B"], width=1.1
            )
            self._set_cursor_items_pos(b_items, self._bx)
        else:
            self._hide_cursor_items(self._cursor_b_items)

    def draw_idle(self):
        """No-op equivalent of matplotlib FigureCanvas.draw_idle."""
        try:
            self._glw.update()
        except Exception:
            pass

    def draw(self):
        """Synchronous redraw alias."""
        self.draw_idle()

    def _hide_cursor_items(self, items):
        for item in items or []:
            try:
                item.setVisible(False)
            except Exception:
                pass

    def _cursor_line_handles(self):
        """ViewBox owners for vertical cursor/hover lines."""
        if self._overlay_mode and self._x_master_handle is not None:
            return [self._x_master_handle]
        return [
            handle for handle in self.axes_list
            if not getattr(handle, "placeholder", False)
        ]

    def _ensure_cursor_items(self, attr_name, *, color, width=1.0, style=Qt.SolidLine):
        handles = self._cursor_line_handles()
        owners = [handle.view_box for handle in handles if handle.view_box is not None]
        items = getattr(self, attr_name, [])
        item_owners = [self._cursor_item_owner(item) for item in items]
        if len(items) == len(owners) and all(
            owner is expected for owner, expected in zip(item_owners, owners)
        ):
            return items
        self._remove_cursor_items(items)
        pen = pg.mkPen(color=color, width=width, style=style)
        new_items = []
        for vb in owners:
            line = pg.InfiniteLine(pos=0.0, angle=90, movable=False, pen=pen)
            line.setZValue(1000)
            line.setVisible(False)
            try:
                vb.addItem(line, ignoreBounds=True)
                new_items.append(line)
                self._cursor_item_owners[id(line)] = vb
            except Exception:
                pass
        setattr(self, attr_name, new_items)
        return new_items

    def sync_single_cursor_line(self, x):
        """Move the live single-cursor line to ``x`` without re-sampling."""
        x_value = _finite_float(x)
        if x_value is None:
            return
        items = self._ensure_cursor_items(
            "_cursor_line_items", color=PLOT_COLORS["PLOT_CURSOR_LINE"], width=1.0,
        )
        self._set_cursor_items_pos(items, x_value)

    def refresh_single_after_selection(self):
        """Retain the live X across a change of rows, never across a Pin."""
        if not self._cursor_visible or self._dual:
            return
        self.cancel_pending_hover()
        # A removed row may now have a hidden parent. Check whether the
        # line itself was visible before the selection delta hid that row.
        for item in self._cursor_line_items:
            if item.isVisibleTo(item.parentItem()):
                x = item.value()
                self.sync_single_cursor_line(x)
                self._emit_single_cursor_html(x)
                return

    def _cursor_item_owner(self, item):
        owner = self._cursor_item_owners.get(id(item))
        if owner is not None:
            return owner
        try:
            owner = item.getViewBox()
        except Exception:
            owner = None
        if owner is not None:
            self._cursor_item_owners[id(item)] = owner
        return owner

    def _remove_cursor_items(self, items):
        for item in items or []:
            owner = self._cursor_item_owners.pop(id(item), None)
            try:
                item.setVisible(False)
            except Exception:
                pass
            removed = False
            try:
                if owner is None:
                    owner = item.getViewBox()
                if owner is not None:
                    owner.removeItem(item)
                    removed = True
            except Exception:
                pass
            if not removed:
                try:
                    scene = item.scene()
                    if scene is not None:
                        scene.removeItem(item)
                except Exception:
                    pass
        if items:
            items.clear()

    def _set_cursor_items_pos(self, items, x):
        for item in items or []:
            try:
                item.setValue(float(x))
                item.setVisible(True)
            except Exception:
                pass

    def _ensure_dual_cursor_extreme_markers(self):
        markers = getattr(self, "_dual_cursor_extreme_markers", [])
        handles = [
            handle for handle in self.axes_list
            if not getattr(handle, "placeholder", False)
        ]
        if len(markers) == len(handles):
            return markers
        for marker in markers or []:
            self._run_marker_cleanup(marker, lambda: marker.setVisible(False))
        new_markers = []
        for handle in handles:
            vb = handle.view_box
            if vb is None:
                continue
            marker = pg.ScatterPlotItem(size=10)
            marker.setZValue(1100)
            marker.setVisible(False)
            # Creation/binding failures are programming or collaborator
            # failures, not teardown.  Let them propagate rather than hiding
            # a missing marker behind an empty cursor result.
            vb.addItem(marker, ignoreBounds=True)
            new_markers.append(marker)
        self._dual_cursor_extreme_markers = new_markers
        return new_markers

    def _hide_dual_cursor_extreme_markers(self):
        """Hide every A/B decoration: interval extrema and the A/B rings.

        Every path that retires the A/B lines already calls this entry, so
        the A/B sample rings share its lifecycle instead of a second list of
        call sites.
        """
        for marker in getattr(self, "_dual_cursor_extreme_markers", []) or []:
            def hide_marker():
                marker.setData([], [])
                marker.setVisible(False)
            self._run_marker_cleanup(marker, hide_marker)
        self._hide_sample_ring_markers(getattr(self, "_dual_sample_markers", []))

    @staticmethod
    def _run_marker_cleanup(marker, operation):
        """Ignore only the expected race with Qt wrapper destruction.

        Cursor cleanup can run after a ViewBox has deleted its transient
        ScatterPlotItem. Any other marker error represents malformed data or
        wiring and must remain visible to the caller.
        """
        if marker is None or sip.isdeleted(marker):
            return
        try:
            operation()
        except RuntimeError as exc:
            message = str(exc)
            if sip.isdeleted(marker) or (
                "wrapped C/C++ object" in message
                and "has been deleted" in message
            ):
                return
            raise

    def _update_dual_cursor_extreme_markers(self, points_by_channel):
        markers = self._ensure_dual_cursor_extreme_markers()
        options = self.cursor_display_options()
        points_by_handle = {}
        for channel_key, min_x, min_y, max_x, max_y in points_by_channel:
            pair = self._channel_lines.get(channel_key)
            if pair is None:
                continue
            handle = pair[0]
            points = points_by_handle.setdefault(handle, [])
            if options.show_min_point:
                points.append((min_x, min_y, cursor_marker_color("min"), "o"))
            if options.show_max_point:
                points.append((max_x, max_y, cursor_marker_color("max"), "d"))
        for marker, handle in zip(markers, [
            h for h in self.axes_list if not getattr(h, "placeholder", False)
        ]):
            points = points_by_handle.get(handle, [])
            if not points:
                marker.setData([], [])
                marker.setVisible(False)
                continue
            marker.setData(
                [point[0] for point in points],
                [point[1] for point in points],
                symbol=[point[3] for point in points],
                size=10,
                pen=[pg.mkPen(PLOT_COLORS["PLOT_BG"], width=1.2) for _ in points],
                brush=[pg.mkBrush(point[2]) for point in points],
            )
            marker.setVisible(True)

    def _cursor_data_x_from_viewport_pos(self, viewport_pos):
        # The fixed axis is painted in front of other rows. Keyboard and
        # Pin queries can bypass the canvas mouse-event filter entirely.
        host = self.subplot_cursor_host_rect()
        if host is not None and not host.contains(viewport_pos):
            return None
        scene_pos = self._viewport_pos_to_scene(viewport_pos)
        handle = self._axis_handle_at_scene_pos(scene_pos)
        if handle is None or handle.view_box is None:
            return None
        try:
            data_pos = handle.view_box.mapSceneToView(scene_pos)
            x = float(data_pos.x())
        except Exception:
            return None
        if not np.isfinite(x):
            return None
        return x

    def data_x_from_viewport_pos(self, viewport_pos, *, native_only=False):
        x = self._cursor_data_x_from_viewport_pos(viewport_pos)
        if x is None or self._dual:
            return x
        if not native_only:
            # A live P after an Option/Alt placement pins the line the user
            # sees, not a re-snapped sample (snap-radius plan D6).
            free = self._free_hover
            if free is not None and _within_drift(viewport_pos, free.anchor_viewport_pos):
                return free.x
        return self._snap_cursor_x(viewport_pos, x, native_only=native_only)[0]

    def register_sample_kind(self, key, kind, time_shift=0.0):
        if time_shift:
            self._time_shifts[key] = time_shift
        else:
            self._time_shifts.pop(key, None)
        self._computed_curves.discard(key)
        self._aligned_curves.pop(key, None)
        if kind == "computed":
            self._computed_curves.add(key)
        elif kind in {"held", "aligned"}:
            self._aligned_curves[key] = kind

    def clear_sample_kinds(self):
        self._computed_curves.clear()
        self._time_shifts.clear()
        self._aligned_curves.clear()

    def _sample_axis(self, channel_key, times, values):
        """Cache finite and measured axes for the current data revision."""
        cached = self._measured_sample_axes.get(channel_key)
        mask = self._measured_rows_for(channel_key, values)
        if cached is not None and cached.matches(times, values, mask):
            return cached
        axes = prepare_sample_axes(times, values, mask)
        self._measured_sample_axes[channel_key] = axes
        return axes

    def _cursor_sample(
        self, channel_key, x, policy, *, data=None, display_read=False, bridge_gaps=True,
    ):
        computed = channel_key in self._computed_curves
        if computed and policy == "exact_measured":
            return NO_SAMPLE
        native = self._native_query_for(channel_key)
        if native is not None:
            if native.is_closed():
                return NO_SAMPLE
            # A derived signal still has record validity and clock breaks.
            # A range-limited binding also bounds its computed endpoint holds.
            series = native.series
            if computed:
                series = getattr(native, "selected_time_series", series)
                if series is None:
                    return NO_SAMPLE
            mode = "linear" if policy == "interpolated" else "nearest"
            reading = query_native_cursor(
                series, x, mode=mode, hold_endpoints=policy != "exact_measured",
            )
            if computed and reading.value is not None:
                return CursorSampleRead(float(x), reading.value, None, False, "computed")
            if policy == "exact_measured" and reading.sample_time != x:
                return NO_SAMPLE
            measured = reading.status == "sample"
            index = reading.record_indices[0] if measured else None
            return _NativeCursorSampleRead(
                reading.sample_time, reading.value, index, measured,
                reading.status if reading.value is not None else "none", reading,
            )
        if data is None:
            data = self.channel_data.get(channel_key)
        if data is None:
            return NO_SAMPLE
        times, values, _color, _unit = data
        axes = self._sample_axis(channel_key, times, values)
        aligned = self._aligned_curves.get(channel_key) if display_read or policy == "interpolated" else None
        return read_at_x(
            times, values, axes.mask, x, policy=policy, axes=axes,
            computed=computed, aligned=aligned, bridge_gaps=bridge_gaps,
        )

    def _single_cursor_sample(self, channel_key, x, data):
        """Single-cursor reading: the drawn line's value at x.

        On a sample it reads that sample; between two connected samples it
        reads the linear interpolation, marked ``interpolated``. Where the
        line is broken (invalid samples, native segment gaps) it falls back
        to the nearest measured sample.
        """
        sample = self._cursor_sample(
            channel_key, x, "interpolated", data=data, display_read=True,
            bridge_gaps=False,
        )
        if sample.mode == "none":
            sample = self._cursor_sample(
                channel_key, x, "nearest_measured", data=data, display_read=True,
            )
        return sample

    def _snap_cursor_x(self, viewport_pos, x, *, native_only=False, free=False):
        """Find the nearest measured sample on the curve under the pointer.

        The sample must lie within ``_SAMPLE_SNAP_RADIUS_PX`` of the pointer
        horizontally; otherwise the cursor follows the pointer. ``free``
        (Option/Alt held or a free placement latched) never snaps.
        """
        if free or self._is_custom_x_cursor():
            return x, None
        scene_pos = self._viewport_pos_to_scene(viewport_pos)
        x_range = self.get_visible_xlim()
        if scene_pos is None or x_range is None:
            return x, None
        lo, hi = x_range
        px, py = scene_pos.x(), scene_pos.y()
        overlay = self._overlay_mode
        row_handle = None if overlay else self._axis_handle_at_scene_pos(scene_pos)
        pick_radius = self._overlay_axes.pick_radius_px if overlay else float("inf")
        best_key, best_x = None, x
        for channel_key, _name, (handle, line) in self._channel_lines.composite_items():
            if not overlay and handle is not row_handle:
                continue
            vb = handle.view_box
            pdi = line.plot_data_item
            if vb is None or pdi is None or not pdi.isVisible():
                continue
            if channel_key in self._computed_curves:
                continue
            if native_only and self._native_query_for(channel_key) is None:
                continue
            sample = self._cursor_sample(channel_key, x, "nearest_measured")
            if not sample.measured or not lo <= sample.t <= hi:
                continue
            t, y = sample.t, sample.value
            sample_scene = vb.mapViewToScene(QPointF(t, y))
            if abs(sample_scene.x() - px) > _SAMPLE_SNAP_RADIUS_PX:
                continue
            distance = abs(sample_scene.y() - py)
            if distance <= pick_radius and (best_key is None or distance < pick_radius):
                pick_radius = distance
                best_x, best_key = float(t), channel_key
        return best_x, best_key

    def keyboard_cursor_enabled(self):
        return self._cursor_visible and not self._dual and not self._is_custom_x_cursor()

    def keyboard_cursor_x(self):
        return self._keyboard.held_x if self.keyboard_cursor_enabled() else None

    def _clear_keyboard_cursor(self):
        previous = self._keyboard
        self._keyboard = _KeyboardCursorState(step_level=previous.step_level)
        self._keyboard_readout_timer.stop()
        if previous.held_x is not None:
            self.cursor_step_text_changed.emit("")

    def _keyboard_sample_axis(self, channel_key, times, values):
        query = self._native_query_for(channel_key)
        if query is None:
            return self._sample_axis(channel_key, times, values).measured.times
        if query.is_closed():
            return ()
        cached = self._native_step_axes.get(channel_key)
        if cached is None or cached[0] is not query:
            # display_time/display_values already carry native validity and
            # segment breaks. Each finite pair represents an actual record.
            x = getattr(query, "display_x", query.display_time)
            y = getattr(query, "display_y", query.display_values)
            axis = x[np.isfinite(x) & np.isfinite(y)]
            if np.any(axis[1:] < axis[:-1]):
                axis.sort(kind="stable")
            cached = (query, axis)
            self._native_step_axes[channel_key] = cached
        return cached[1]

    def _keyboard_reference(self):
        preferred = self._keyboard.reference_key
        selected_key = self._overlay_axes.selected_channel if self._overlay_mode else None
        selected = self._channel_lines.get(selected_key)
        visible = list(self._visible_channel_items())
        visible.sort(key=lambda item: (
            item[0] != preferred,
            selected is None or self._channel_lines.get(item[0]) is not selected,
        ))
        for key, _name, (times, values, _color, _unit) in visible:
            if key in self._computed_curves:
                continue
            axis = self._keyboard_sample_axis(key, times, values)
            if len(axis):
                return key, axis
        return None

    def _keyboard_start_x(self, viewport_pos):
        state = self._keyboard
        if state.held_x is not None:
            return state.held_x
        if state.hover_x is not None:
            return state.hover_x
        if viewport_pos is not None:
            return self._cursor_data_x_from_viewport_pos(viewport_pos)
        return None

    def _hold_keyboard_cursor(self, x, viewport_pos):
        self.cancel_pending_hover()
        state = self._keyboard
        taking_over = state.held_x is None
        state.held_x = x
        self._free_hover = None
        if taking_over:
            state.anchor_viewport_pos = QPointF(viewport_pos) if viewport_pos is not None else None
            self.cursor_step_text_changed.emit(self._cursor_step_text())

    def step_single_cursor(self, direction, *, viewport_pos=None):
        if direction not in (-1, 1) or not self.keyboard_cursor_enabled():
            return False
        reference = self._keyboard_reference()
        if reference is None:
            return False
        key, axis = reference
        state = self._keyboard
        current = self._keyboard_start_x(viewport_pos)
        if current is None:
            current = float(axis[0] if direction > 0 else axis[-1])
        index = next_sample_index(
            axis, current, direction, _CURSOR_STEP_SIZES[state.step_level],
            current_index=state.sample_index if key == state.reference_key else None,
        )
        if index is None:
            return False
        x = float(axis[index])
        state.reference_key, state.sample_index = key, index
        self._hold_keyboard_cursor(x, viewport_pos)
        visible = self.get_visible_xlim()
        if visible is not None:
            lo, hi = visible
            width = hi - lo
            if not lo <= x <= hi:
                lo = x - width * (0.1 if x < lo else 0.9)
                # The primary axis range signal also relays to all subplot
                # axes and uses the regular interaction quiet window.
                self._primary_xaxis_ax.set_xlim(lo, lo + width)
                self.schedule_idle_quality()
        self.sync_single_cursor_line(x)
        remaining = _CURSOR_REFRESH_MS - (_time.monotonic() * 1000 - self._last_t)
        if remaining <= 0:
            self.finish_keyboard_cursor_step()
        elif not self._keyboard_readout_timer.isActive():
            self._keyboard_readout_timer.start(ceil(remaining))
        self.draw_idle()
        return True

    def finish_keyboard_cursor_step(self):
        self._keyboard_readout_timer.stop()
        x = self.keyboard_cursor_x()
        if x is not None and x != self._keyboard.rendered_x:
            self._keyboard.rendered_x = x
            self._last_t = _time.monotonic() * 1000
            self._emit_single_cursor_html(x)
            self.draw_idle()

    def pause_keyboard_readout(self):
        self._keyboard_readout_timer.stop()

    def resume_keyboard_readout(self):
        """Publish a step whose readout was still waiting when the plot hid."""
        x = self.keyboard_cursor_x()
        if x is not None and x != self._keyboard.rendered_x:
            self._keyboard_readout_timer.start(0)

    def _cursor_step_text(self):
        return f"步长 {_CURSOR_STEP_SIZES[self._keyboard.step_level]} 点"

    def change_cursor_step(self, delta, *, viewport_pos=None):
        if not delta or not self.keyboard_cursor_enabled():
            return self._cursor_step_text()
        state = self._keyboard
        previous = state.step_level
        state.step_level = max(0, min(len(_CURSOR_STEP_SIZES) - 1, previous + delta))
        x = self._keyboard_start_x(viewport_pos)
        if x is not None:
            if state.held_x is None:
                self._hold_keyboard_cursor(x, viewport_pos)
                self.sync_single_cursor_line(x)
                self.finish_keyboard_cursor_step()
            elif previous != state.step_level:
                self.cursor_step_text_changed.emit(self._cursor_step_text())
        return self._cursor_step_text()

    def _handle_cursor_mouse_move(self, event_or_pos):
        if not self._cursor_visible:
            return False
        try:
            if event_or_pos.buttons() & Qt.LeftButton:
                self.cancel_pending_hover()
                return False
            viewport_pos = event_or_pos.pos()
        except Exception:
            viewport_pos = event_or_pos
        free = bool(_event_modifiers(event_or_pos) & Qt.AltModifier)
        if self.keyboard_cursor_x() is not None:
            if _within_drift(viewport_pos, self._keyboard.anchor_viewport_pos):
                return True
            reference = self._keyboard.reference_key
            self._clear_keyboard_cursor()
            self._keyboard.reference_key = reference
            self._last_t = 0
        x = self._cursor_data_x_from_viewport_pos(viewport_pos)
        if x is None:
            self.cancel_pending_hover()
            return False
        pending = self._pending_hover
        if not free and pending is not None and pending[1]:
            if _within_drift(viewport_pos, pending[0]):
                return True
            self.cancel_pending_hover()
        latched = self._free_hover
        if latched is not None and not free:
            # Option/Alt released: the free line stays until the pointer
            # really moves (snap-radius plan D5).
            if _within_drift(viewport_pos, latched.anchor_viewport_pos):
                return True
            self._free_hover = None
            self._last_t = 0
        now = _time.monotonic() * 1000
        remaining = _CURSOR_REFRESH_MS - (now - self._last_t)
        if remaining > 0:
            self._pending_hover = (QPoint(viewport_pos), free)
            if not self._hover_timer.isActive():
                self._hover_timer.start(ceil(remaining))
            return True
        self.cancel_pending_hover()
        self._present_hover(viewport_pos, x, free, now)
        return True

    def cancel_pending_hover(self):
        self._hover_timer.stop()
        self._pending_hover = None

    def _flush_pending_hover(self):
        pending = self._pending_hover
        if pending is None:
            return
        self.cancel_pending_hover()
        if not self._cursor_visible or self.keyboard_cursor_x() is not None:
            return
        viewport_pos, free = pending
        x = self._cursor_data_x_from_viewport_pos(viewport_pos)
        if x is not None:
            self._present_hover(viewport_pos, x, free, _time.monotonic() * 1000)

    def _present_hover(self, viewport_pos, x, free, now):
        self._last_t = now
        if free:
            self._free_hover = _FreeHoverState(x, QPointF(viewport_pos))
        self._render_hover(viewport_pos, x, free=free)

    def suspend_cursor_snap(self, viewport_pos):
        """Option/Alt pressed over the plot: put the line at the pointer.

        Called by the key router because a modifier press with a still
        pointer delivers no mouse event. Release needs no call: the free
        line is latched until the pointer moves (snap-radius plan D5).
        """
        if (not self._cursor_visible or self._is_custom_x_cursor()
                or self.keyboard_cursor_x() is not None):
            return False
        x = self._cursor_data_x_from_viewport_pos(viewport_pos)
        if x is None:
            return False
        self.cancel_pending_hover()
        self._present_hover(viewport_pos, x, True, _time.monotonic() * 1000)
        return True

    def _render_hover(self, viewport_pos, x, *, free):
        if self._dual:
            # The dotted guide previews where a click will place A/B.
            x = self._snap_cursor_x(viewport_pos, x, free=free)[0]
            hover_items = self._ensure_cursor_items(
                "_cursor_line_items", color=PLOT_COLORS["PLOT_CURSOR_HOVER"], width=1.0, style=Qt.DotLine
            )
            self._set_cursor_items_pos(hover_items, x)
            # Preview the rings a click here would give A/B: same exact-hit
            # rule, so a ring means "snaps", none means "lands free" (plan
            # 2026-12-05 dual-cursor-hover-rings D1).
            self._sync_native_sample_markers(self._exact_sample_rings([x]))
        else:
            x, reference = self._snap_cursor_x(viewport_pos, x, free=free)
            self._keyboard.hover_x = x
            if reference is not None:
                self._keyboard.reference_key = reference
            items = self._ensure_cursor_items(
                "_cursor_line_items", color=PLOT_COLORS["PLOT_CURSOR_LINE"], width=1.0
            )
            self._set_cursor_items_pos(items, x)
            self._emit_single_cursor_html(x)
        self.draw_idle()

    def _handle_cursor_mouse_press(self, event):
        if not (self._cursor_visible and self._dual):
            return False
        try:
            if event.button() != Qt.LeftButton:
                return False
        except Exception:
            return False
        viewport_pos = event.pos()
        x = self._cursor_data_x_from_viewport_pos(viewport_pos)
        if x is None:
            return False
        # A/B land on the pointer channel's nearest measured sample, the
        # same rule as the single cursor (plan 2026-12-05 §2.1). Option/Alt,
        # or a free line latched by it, places A/B at the pointer instead.
        latched = self._free_hover
        if latched is not None and _within_drift(viewport_pos, latched.anchor_viewport_pos):
            x = latched.x
        else:
            free = bool(_event_modifiers(event) & Qt.AltModifier)
            x = self._snap_cursor_x(viewport_pos, x, free=free)[0]
        if self._placing == "A":
            self._ax = x
            self._placing = "B"
            a_items = self._ensure_cursor_items(
                "_cursor_a_items", color=PLOT_COLORS["PLOT_CURSOR_A"], width=1.1
            )
            self._set_cursor_items_pos(a_items, x)
        else:
            self._bx = x
            self._placing = "A"
            b_items = self._ensure_cursor_items(
                "_cursor_b_items", color=PLOT_COLORS["PLOT_CURSOR_B"], width=1.1
            )
            self._set_cursor_items_pos(b_items, x)
        self._emit_dual_cursor_html()
        self.draw_idle()
        return True

    def _scene_y_from_viewport_pos(self, viewport_pos):
        scene_pos = self._viewport_pos_to_scene(viewport_pos)
        if scene_pos is None:
            return None
        try:
            return float(scene_pos.y())
        except Exception:
            return None

    def _select_overlay_channel_from_scene_pos(self, scene_pos):
        if scene_pos is None:
            return None

        best_name = None
        best_dist = float("inf")
        try:
            px = float(scene_pos.x())
            py = float(scene_pos.y())
        except Exception:
            return None
        for name, (handle, line) in self._channel_lines.items():
            vb = handle.view_box
            if vb is None:
                continue
            pdi = line.plot_data_item
            # Skip hidden curves: 显示原始/显示滤波后 off makes the line
            # invisible, but its data is still present — it must NOT be a
            # selectable/draggable target (排除另外一个).
            try:
                if not pdi.isVisible():
                    continue
            except Exception:
                pass
            try:
                xdata, ydata = pdi.getData()
            except Exception:
                xdata = ydata = None
            if xdata is None or ydata is None:
                continue
            xdata = np.asarray(xdata, dtype=float)
            ydata = np.asarray(ydata, dtype=float)
            n = min(xdata.size, ydata.size)
            if n == 0:
                continue
            xdata = xdata[:n]
            ydata = ydata[:n]
            finite = np.isfinite(xdata) & np.isfinite(ydata)
            if not finite.any():
                continue
            xdata = xdata[finite]
            ydata = ydata[finite]
            if n > 3000:
                step = max(1, xdata.size // 3000)
                xdata = xdata[::step]
                ydata = ydata[::step]
            try:
                scene_pts = self._map_view_points_to_scene(vb, xdata, ydata)
            except Exception:
                continue
            if scene_pts is None or scene_pts.size == 0:
                continue
            dist = float(np.min(np.hypot(scene_pts[:, 0] - px, scene_pts[:, 1] - py)))
            if dist < best_dist:
                best_dist = dist
                best_name = name
        if best_name is not None and best_dist <= self._overlay_axes.pick_radius_px:
            return best_name
        return None

    def _map_view_points_to_scene(self, view_box, xdata, ydata):
        try:
            from PyQt5.QtCore import QPointF
        except Exception:
            return None
        pts = np.empty((xdata.size, 2), dtype=float)
        ok = 0
        for i in range(xdata.size):
            try:
                sp = view_box.mapViewToScene(QPointF(float(xdata[i]), float(ydata[i])))
                pts[ok, 0] = float(sp.x())
                pts[ok, 1] = float(sp.y())
                ok += 1
            except Exception:
                continue
        if ok == 0:
            return None
        return pts[:ok]

    def _hidden_channel_names(self):
        """Return the set of COMPOSITE keys whose curve is currently hidden
        (显示原始/显示滤波后 off). The cursor reads samples from
        ``channel_data`` (which always carries the full series, hidden or
        not), so the readout must drop a channel whose ``PlotDataItem`` is not
        visible — otherwise a hidden original/companion still shows up in the
        cursor pill and the dual-cursor stats (and its extreme markers paint).
        Keyed by composite (fid, name) so a same-named channel from another
        file is not falsely hidden."""
        hidden = set()
        lines = getattr(self, "_channel_lines", None)
        if lines is None:
            return hidden
        try:
            items = lines.composite_items()
        except Exception:
            return hidden
        for channel_key, _name, value in items:
            try:
                pdi = value[1].plot_data_item
                if pdi is not None and not pdi.isVisible():
                    hidden.add(channel_key)
            except Exception:
                pass
        return hidden

    def _native_query_for(self, channel_key):
        queries = getattr(self, "_native_queries", None) or {}
        return queries.get(channel_key)

    def _time_single_cursor_row(
        self, sample, x, channel_key, source_label, channel_label, color, unit_s,
        native,
    ):
        sample_time = sample_delta = None
        read_mode = ""
        record_indices = ()
        diagnostic = ""
        held = sample.mode == "endpoint_hold"
        if sample.measured or held:
            sample_time = sample.t
            if native is None and sample.index is not None:
                origin = self._sample_origins.get(channel_key)
                offset = origin.offset_at(sample.index) if origin is not None else 0.0
                if offset:
                    sample_time += offset
                    read_mode = "shared-sample"
            elif sample.measured:
                read_mode = "nearest"
                record_indices = sample.reading.record_indices
            if held:
                read_mode = "endpoint-hold"
            sample_delta = sample_time - x if sample_time is not None else None
            # The distance to the cursor is in plot coordinates. Only the
            # explicitly labelled original timestamp uses the file clock.
            if sample_time is not None:
                sample_time -= self._time_shifts.get(channel_key, 0.0)
            if native is None and not sample_delta and not read_mode:
                sample_delta = None
        elif sample.mode in {"computed", "interpolated", "zero_order_hold"}:
            read_mode = sample.mode.replace("_", "-")
        elif isinstance(sample, _NativeCursorSampleRead):
            read_mode = "nearest"
            record_indices = sample.reading.record_indices
            diagnostic = sample.reading.text or "无数据"
        else:
            diagnostic = "无数据"
        return CursorDisplayChannel(
            identity=channel_key,
            source_label=source_label,
            channel_label=channel_label,
            color=color,
            unit_suffix=unit_s,
            current_value=sample.value,
            diagnostic=diagnostic,
            sample_time=sample_time,
            sample_delta_s=sample_delta,
            record_indices=record_indices,
            read_mode=read_mode,
            content_revision=str(native.revision or "") if native is not None else "",
        )

    def _dual_endpoint_delta(self, channel_key, ax, bx):
        left = self._cursor_sample(channel_key, ax, "interpolated")
        right = self._cursor_sample(channel_key, bx, "interpolated")
        if left.value is None or right.value is None:
            return None, ""
        modes = {left.mode, right.mode}
        read_mode = ""
        if "endpoint_hold" in modes:
            read_mode = ("interpolated-and-endpoint-hold" if "interpolated" in modes
                         else "endpoint-hold")
        elif "computed" in modes:
            read_mode = "computed"
        elif "zero_order_hold" in modes:
            read_mode = "zero-order-hold"
        elif "interpolated" in modes:
            read_mode = "interpolated"
        return right.value - left.value, read_mode

    def _native_dual_cursor_row(
        self, query, channel_key, ch, color, unit_suffix, xlo, xhi, ax, bx,
    ):
        if query.is_closed():
            return None, []
        series = query.series
        stats = native_sample_statistics(series, (xlo, xhi))
        delta, read_mode = self._dual_endpoint_delta(channel_key, ax, bx)
        valid = int(stats.get("valid_count") or 0)
        row = DualCursorRow(
            channel_name=ch,
            min_value=stats["min"] if valid else None,
            max_value=stats["max"] if valid else None,
            avg=stats["mean"] if valid else None,
            delta=delta,
            unit_suffix=unit_suffix,
            color=color,
            identity=channel_key,
            label=ch,
            mode=TIME_MODE,
            status="" if valid or delta is not None else "无数据",
            read_mode=read_mode,
        )
        extrema = []
        if valid and stats["coverage"] is not None:
            time = np.asarray(series.time, dtype=float)
            values = np.asarray(series.values, dtype=float)
            validity = getattr(series, "validity", None)
            mask = (time >= xlo) & (time <= xhi) & np.isfinite(time) & np.isfinite(values)
            if validity is not None:
                mask = mask & ~np.asarray(validity, dtype=bool)
            if np.any(mask):
                idx = np.flatnonzero(mask)
                samples = values[mask]
                min_i = int(idx[int(np.argmin(samples))])
                max_i = int(idx[int(np.argmax(samples))])
                extrema.append((
                    channel_key,
                    float(time[min_i]),
                    float(values[min_i]),
                    float(time[max_i]),
                    float(values[max_i]),
                ))
        return row, extrema

    def _retire_single_cursor_markers(self):
        """Single entry for every path that invalidates the hover cursor.

        Spec 2026-12-04 §6: dual on/off, hide, reset, placement restore and
        Pin consume all retire the raw-sample markers here. A/B placement is
        not touched.
        """
        self._hide_native_sample_markers()
        self._clear_keyboard_cursor()
        self._free_hover = None

    def _hide_native_sample_markers(self):
        self._hide_sample_ring_markers(getattr(self, "_native_sample_markers", []))

    def _hide_sample_ring_markers(self, markers):
        for marker in markers or []:
            def hide_marker(item=marker):
                item.setData([], [])
                item.setVisible(False)
            self._run_marker_cleanup(marker, hide_marker)

    def _ensure_native_sample_markers(self):
        return self._ensure_sample_ring_markers("_native_sample_markers")

    def set_sample_rings_visible(self, visible):
        visible = bool(visible)
        if self._sample_rings_visible == visible:
            return
        self._sample_rings_visible = visible

        def update_marker(marker):
            # Keep the latest positions while hidden so revealing the rings
            # needs neither a new pointer event nor another cursor read.
            xs, _ = marker.getData()
            marker.setVisible(visible and xs is not None and xs.size > 0)

        for marker in (*self._native_sample_markers, *self._dual_sample_markers):
            self._run_marker_cleanup(marker, lambda item=marker: update_marker(item))

    def _ensure_sample_ring_markers(self, attr_name):
        """One ring ScatterPlotItem per real ViewBox, stored on ``attr_name``."""
        markers = getattr(self, attr_name, [])
        handles = [
            handle for handle in self.axes_list
            if not getattr(handle, "placeholder", False)
        ]
        if len(markers) == len(handles) and markers:
            return markers
        self._hide_sample_ring_markers(markers)
        created = []
        for handle in handles:
            vb = handle.view_box
            if vb is None:
                continue
            marker = pg.ScatterPlotItem(size=9)
            marker.setZValue(1200)
            marker.setVisible(False)
            vb.addItem(marker, ignoreBounds=True)
            created.append(marker)
        setattr(self, attr_name, created)
        return created

    def _sync_native_sample_markers(self, rings):
        self._draw_sample_rings(self._ensure_native_sample_markers(), rings)

    def _draw_sample_rings(self, markers, rings):
        """Draw ``(identity, t, y, color)`` rings on their channel's ViewBox."""
        if not markers:
            return
        handles = [
            handle for handle in self.axes_list
            if not getattr(handle, "placeholder", False)
            and getattr(handle, "view_box", None) is not None
        ]
        marker_for_handle = {
            id(handle): marker for handle, marker in zip(handles, markers)
        }
        points = {id(marker): [] for marker in markers}
        colors = {id(marker): [] for marker in markers}
        lines = getattr(self, "_channel_lines", None)
        for identity, sample_time, value, color in rings:
            pair = lines.get(identity) if lines is not None and identity is not None else None
            if pair is None:
                continue
            marker = marker_for_handle.get(id(pair[0]))
            if marker is None:
                continue
            points[id(marker)].append((float(sample_time), float(value)))
            colors[id(marker)].append(display_data_color(color or CURVE_FALLBACK_COLOR))
        # Spec 2026-12-04 §5.3: hollow ring in the channel colour (white
        # fill, 2 px channel-coloured outline), one per channel reading.
        fill = pg.mkBrush(PLOT_COLORS["PLOT_BG"])
        for marker in markers:
            owned = points[id(marker)]
            if not owned:
                marker.setData([], [])
                marker.setVisible(False)
                continue
            marker.setData(
                [point[0] for point in owned],
                [point[1] for point in owned],
                symbol="o",
                size=9,
                pen=[pg.mkPen(color, width=2) for color in colors[id(marker)]],
                brush=fill,
            )
            marker.setVisible(self._sample_rings_visible)

    def _collect_single_cursor_payload(self, x):
        """Return ``(html_parts, rows)`` for one X without emitting or drawing."""
        parts, rows, _points = self._collect_single_cursor(x)
        return parts, rows

    def _collect_single_cursor(self, x):
        """Return HTML, structured rows, and plotted sample rings at one X."""
        parts = []
        rows = []
        rings = []
        for channel_key, ch, (tf, sf, color, u) in self._visible_channel_items():
            source_label, channel_label = resolve_cursor_source_label(
                ch, channel_key, self._source_label_resolver
            )
            unit_s = f" {u}" if u else ""
            if self._uses_curve_x(channel_key):
                result = self._sample_custom_x_cursor_cached(
                    channel_key, tf, sf, x,
                )
                branches = tuple(
                    CursorDisplayBranch(
                        self._custom_x_branch_face(value.direction),
                        current_value=value.value,
                    )
                    for value in result.values
                )
                rows.append(CursorDisplayChannel(
                    identity=channel_key,
                    source_label=source_label,
                    channel_label=channel_label,
                    color=color,
                    unit_suffix=unit_s,
                    branches=branches,
                    diagnostic=self._custom_x_single_status(
                        result.reason, bool(branches)
                    ),
                ))
                for branch in branches:
                    parts.append(_format_single_cursor_channel_html(
                        f"{ch} {branch.label}",
                        branch.current_value,
                        unit_s,
                        color,
                    ))
                continue
            sample = self._single_cursor_sample(channel_key, x, (tf, sf, color, u))
            native = self._native_query_for(channel_key)
            row = self._time_single_cursor_row(
                sample, x, channel_key, source_label, channel_label, color, unit_s, native,
            )
            rows.append(row)
            if sample.value is not None:
                parts.append(_format_single_cursor_channel_html(
                    ch, sample.value, unit_s, color,
                    approximate=row.single_value_approximate,
                ))
            if sample.measured:
                rings.append((channel_key, sample.t, sample.value, color))
        return parts, apply_cursor_source_prefix_policy(rows), rings

    def evaluate_single_cursor(self, x):
        x_value = _finite_float(x)
        if x_value is None:
            return ()
        _parts, rows = self._collect_single_cursor_payload(x_value)
        return tuple(rows)

    def _binding_x_unit(self):
        ctx = self._x_axis_context
        return ctx.unit if getattr(ctx, "mode", None) in {"physical", "mixed"} else None

    def evaluate_single_cursor_sample(self, x):
        x_value = _finite_float(x)
        if x_value is None:
            return None
        channels = self.evaluate_single_cursor(x_value)
        diagnostic = ""
        if len(channels) == 1:
            diagnostic = str(channels[0].diagnostic or "")
        return PinnedCursorSample(
            data_revision=int(self._cursor_data_revision),
            binding_x_unit=self._binding_x_unit(),
            domain="custom" if self._is_custom_x_cursor() else "time",
            mode="single",
            x=x_value,
            channels=channels,
            diagnostic=diagnostic,
        )

    def _cursor_display_channel_from_dual_row(self, row):
        """Same field mapping as ChartStack._cursor_display_channel_from_dual."""
        return cursor_display_channel_from_dual_row(
            row, source_label_resolver=self._source_label_resolver,
        )

    @staticmethod
    def _extrema_facts(points):
        facts = []
        for item in points or ():
            if item is None or len(item) < 5:
                continue
            min_x = _finite_float(item[1])
            min_y = _finite_float(item[2])
            max_x = _finite_float(item[3])
            max_y = _finite_float(item[4])
            if None in (min_x, min_y, max_x, max_y):
                continue
            facts.append(CursorExtremaFact(
                identity=item[0],
                min_x=min_x,
                min_y=min_y,
                max_x=max_x,
                max_y=max_y,
            ))
        return tuple(facts)

    def _collect_dual_cursor_rows(self, ax, bx):
        """Return ``(DualCursorRow list, extrema tuples)`` without emit/draw."""
        dual = []
        extreme_points = []
        xlo, xhi = min(ax, bx), max(ax, bx)
        for channel_key, ch, (tf, sf, color, u) in self._visible_channel_items():
            if not len(tf):
                continue
            y_suffix = f" {u}" if u else ""
            if self._uses_curve_x(channel_key):
                row, extrema = self._build_custom_x_dual_row(
                    channel_key, ch, tf, sf, color, y_suffix, xlo, xhi, ax, bx,
                )
                dual.append(row)
                extreme_points.extend(extrema)
                continue
            native = None if channel_key in self._computed_curves else self._native_query_for(channel_key)
            if native is not None:
                row, extrema = self._native_dual_cursor_row(
                    native, channel_key, ch, color, y_suffix, xlo, xhi, ax, bx,
                )
                if row is not None:
                    dual.append(row)
                extreme_points.extend(extrema)
                continue
            m = (tf >= xlo) & (tf <= xhi)
            seg = sf[m]
            delta, read_mode = self._dual_endpoint_delta(channel_key, ax, bx)
            if not len(seg) and delta is None:
                continue
            measured = self._measured_rows_for(channel_key, sf)
            if measured is not None:
                row, extrema = self._measured_dual_cursor_row(
                    channel_key, ch, tf, sf, m, measured, color, y_suffix, delta, read_mode,
                )
                dual.append(row)
                extreme_points.extend(extrema)
                continue
            segment_indices = np.flatnonzero(m)
            finite = np.isfinite(seg)
            finite_segment = seg[finite]
            if finite_segment.size:
                finite_indices = segment_indices[finite]
                min_idx = int(finite_indices[int(np.argmin(finite_segment))])
                max_idx = int(finite_indices[int(np.argmax(finite_segment))])
                extreme_points.append((
                    channel_key,
                    float(tf[min_idx]),
                    float(sf[min_idx]),
                    float(tf[max_idx]),
                    float(sf[max_idx]),
                ))
            dual.append(DualCursorRow(
                channel_name=ch,
                min_value=float(np.min(finite_segment)) if finite_segment.size else None,
                max_value=float(np.max(finite_segment)) if finite_segment.size else None,
                avg=float(np.mean(finite_segment)) if finite_segment.size else None,
                status="无有效样本" if seg.size and not finite_segment.size else "",
                delta=delta,
                read_mode=read_mode,
                unit_suffix=y_suffix,
                color=color,
                identity=channel_key,
                label=ch,
                mode=TIME_MODE,
            ))
        return dual, extreme_points

    def _measured_rows_for(self, channel_key, values):
        """Measured-row mask of a v2 MF4 shared-axis curve, or ``None``."""
        rows = getattr(self, "_measured_rows", None) or {}
        mask = rows.get(channel_key)
        if mask is None or len(mask) != len(values):
            return None
        return mask

    def _measured_dual_cursor_row(
        self, channel_key, ch, tf, sf, in_range, measured, color, y_suffix, delta, read_mode,
    ):
        """Interval min/max/avg over measured points only (spec 2026-12-04 §6).

        Interpolated / endpoint-hold rows never count. With no measured point
        in [A, B] the row says so instead of showing curve values.
        """
        from mf4_analyzer.ui.measured_points import NO_MEASURED_POINTS

        selected = in_range & measured & np.isfinite(sf)
        extrema = []
        if not np.any(selected):
            row = DualCursorRow(
                channel_name=ch,
                min_value=None,
                max_value=None,
                avg=None,
                delta=delta,
                unit_suffix=y_suffix,
                color=color,
                identity=channel_key,
                label=ch,
                mode=TIME_MODE,
                status=NO_MEASURED_POINTS,
                read_mode=read_mode,
            )
            return row, extrema
        idx = np.flatnonzero(selected)
        samples = sf[idx]
        min_i = int(idx[int(np.argmin(samples))])
        max_i = int(idx[int(np.argmax(samples))])
        extrema.append((
            channel_key, float(tf[min_i]), float(sf[min_i]),
            float(tf[max_i]), float(sf[max_i]),
        ))
        row = DualCursorRow(
            channel_name=ch,
            min_value=float(sf[min_i]),
            max_value=float(sf[max_i]),
            avg=float(np.mean(samples)),
            delta=delta,
            unit_suffix=y_suffix,
            color=color,
            identity=channel_key,
            label=ch,
            mode=TIME_MODE,
            read_mode=read_mode,
        )
        return row, extrema

    def evaluate_dual_cursor_sample(self, ax, bx):
        ax_value = _finite_float(ax)
        bx_value = _finite_float(bx)
        if ax_value is None or bx_value is None:
            return None
        dual, extrema = self._collect_dual_cursor_rows(ax_value, bx_value)
        channels = tuple(apply_cursor_source_prefix_policy(
            tuple(self._cursor_display_channel_from_dual_row(row) for row in dual)
        ))
        diagnostic = ""
        if len(channels) == 1:
            diagnostic = str(channels[0].diagnostic or "")
        return PinnedCursorSample(
            data_revision=int(self._cursor_data_revision),
            binding_x_unit=self._binding_x_unit(),
            domain="custom" if self._is_custom_x_cursor() else "time",
            mode="dual",
            ax=ax_value,
            bx=bx_value,
            channels=channels,
            extrema=self._extrema_facts(extrema),
            diagnostic=diagnostic,
        )

    def evaluate_dual_cursor(self, ax, bx):
        sample = self.evaluate_dual_cursor_sample(ax, bx)
        return () if sample is None else sample.channels

    def _emit_single_cursor_html(self, x):
        sep = (f'<span style="color:{PLOT_COLORS["PLOT_READOUT_SEPARATOR"]};">  &nbsp;│&nbsp;  </span>')
        custom_x = self._is_custom_x_cursor()
        if custom_x:
            parts = [
                f'<span style="color:{PLOT_COLORS["PLOT_READOUT_TEXT"]};">'
                f'X={self._format_cursor_axis_number(x)}'
                f'{self._cursor_x_unit_suffix()}</span>'
            ]
        else:
            parts = [f'<span style="color:{PLOT_COLORS["PLOT_READOUT_TEXT"]};">t={x:.4f}s</span>']
        channel_parts, rows, rings = self._collect_single_cursor(x)
        parts.extend(channel_parts)
        self._sync_native_sample_markers(rings)
        self.cursor_info.emit(sep.join(parts))
        self.single_cursor_rows.emit(rows)

    def _cursor_x_unit_suffix(self):
        ctx = self._x_axis_context
        unit = str(getattr(ctx, "unit", "") or "").strip()
        return f" {unit}" if unit else ""

    def _format_cursor_axis_number(self, x):
        """Format a custom-X coordinate for the primary pill line.

        Shared by single-cursor ``X=`` and dual-cursor ``A=`` / ``B=`` / ``ΔX=``
        so both faces use the same axis-context precision instead of a
        hardcoded ``:.1f``.
        """
        try:
            value = float(x)
        except (TypeError, ValueError):
            return str(x)
        if not np.isfinite(value):
            return "—"
        return f"{value:.4g}"

    @staticmethod
    def _custom_x_branch_face(direction):
        if direction > 0:
            return "X↑"
        if direction < 0:
            return "X↓"
        return "全程"

    def _hidden_display_names(self):
        """Display-name projection of :meth:`_hidden_channel_names`.

        Hidden identities are composite keys (JSON ``[fid, name]``). Plain-dict
        ``channel_data`` iterates by display name, so the fallback path must
        stay in that domain instead of mixing the two.
        """
        names = set()
        for key in self._hidden_channel_names():
            _source, channel = _cursor_identity_parts(key)
            if channel:
                names.add(channel)
            else:
                names.add(key)
        return names

    def _visible_channel_items(self):
        if hasattr(self.channel_data, "composite_items"):
            hidden = self._hidden_channel_names()
            channel_items = self.channel_data.composite_items()
            for channel_key, ch, values in channel_items:
                if channel_key in hidden:
                    continue
                yield channel_key, ch, values
            return
        hidden_names = self._hidden_display_names()
        for ch, values in self.channel_data.items():
            if ch in hidden_names:
                continue
            yield ch, ch, values

    def _finite_stats(self, y):
        y = np.asarray(y, dtype=float)
        finite = y[np.isfinite(y)]
        if not finite.size:
            return None
        return float(np.min(finite)), float(np.max(finite)), float(np.mean(finite))

    def _extrema_from_contribution(self, channel_key, x, y):
        finite = np.isfinite(x) & np.isfinite(y)
        if not np.any(finite):
            return None
        xf = x[finite]
        yf = y[finite]
        min_i = int(np.argmin(yf))
        max_i = int(np.argmax(yf))
        return (
            channel_key,
            float(xf[min_i]),
            float(yf[min_i]),
            float(xf[max_i]),
            float(yf[max_i]),
        )

    def _custom_x_status(self, reason):
        if reason == REASON_EMPTY:
            return "区间内无数据"
        if reason == REASON_INCOMPATIBLE_SHAPE:
            return "X/Y 形状不兼容"
        if reason in (REASON_UNIDIRECTIONAL, REASON_SHORT_SEQUENCE):
            return "全程"
        if reason == REASON_SAME_DIRECTION:
            return "两次同向访问，无法确定升程/回程"
        if reason == REASON_MULTIPLE_PATHS:
            return "无法可靠区分升程/回程"
        return ""

    def _custom_x_single_status(self, reason, has_values):
        if has_values:
            return ""
        if reason == REASON_SHORT_SEQUENCE:
            return "有效数据不足"
        if reason == REASON_EMPTY:
            return "当前 X 不在有效路径内"
        return self._custom_x_status(reason)

    def _build_custom_x_dual_row(
        self, channel_key, ch, tf, sf, color, unit_suffix, xlo, xhi, ax, bx,
    ):
        ctx = self._x_axis_context
        x_unit = str(getattr(ctx, "unit", "") or "").strip()
        tf_array = np.asarray(tf)
        sf_array = np.asarray(sf)
        if (
            tf_array.ndim != 1
            or sf_array.ndim != 1
            or tf_array.size != sf_array.size
        ):
            return DualCursorRow(
                channel_name=ch,
                min_value=None,
                max_value=None,
                avg=None,
                delta=None,
                unit_suffix=unit_suffix,
                color=color,
                identity=channel_key,
                label=ch,
                mode=CHANNEL_MODE,
                branch="",
                status=self._custom_x_status(REASON_INCOMPATIBLE_SHAPE),
                x_unit=x_unit,
                branches=(),
            ), []
        full_paths = self._custom_x_paths_for_channel(channel_key, tf_array, sf_array)
        result = clip_paths(full_paths, (xlo, xhi))
        status = self._custom_x_status(result.reason)
        delta_by_dir = {}
        # Statistics use only in-range samples. Endpoint interpolation needs
        # the original physical leg, including neighbors outside A/B. Match
        # acquisition indices, not direction alone (cycles can repeat).
        sampling_legs = tuple(
            full for selected in result.accepted
            for full in full_paths.contributions
            if full.direction == selected.direction
            and full.indices[0] <= selected.indices[0]
            and full.indices[-1] >= selected.indices[-1]
        )
        for direction, delta in sample_custom_x_dual_delta_from_paths(
            replace(result, accepted=sampling_legs), ax, bx,
        ):
            delta_by_dir[int(direction)] = delta
        # Apply the row mask only after path classification and interpolation.
        # The same measured records feed the statistics and extrema markers.
        measured = self._measured_rows_for(channel_key, sf_array)
        if measured is not None:
            measured = np.asarray(measured, dtype=bool)
        extrema = []
        if result.unique_pair:
            sources = result.accepted
        elif result.reason in (REASON_UNIDIRECTIONAL, REASON_SHORT_SEQUENCE):
            sources = result.accepted or result.contributions
        else:
            sources = ()
        samples = []
        previous_end = None
        for contrib in sources:
            x, y = contrib.x, contrib.y
            if measured is not None:
                keep = measured[contrib.indices]
                x, y = x[keep], y[keep]
            point = self._extrema_from_contribution(channel_key, x, y)
            if point is not None:
                extrema.append(point)
            if result.reason == REASON_SHORT_SEQUENCE:
                # Adjacent legs share only their turning record. Count it
                # once in the merged statistics, keeping each leg's extrema.
                first = contrib.indices[0]
                if first == previous_end and (measured is None or measured[first]):
                    y = y[1:]
                previous_end = contrib.indices[-1]
            samples.append((int(contrib.direction), y))
        if result.unique_pair:
            samples.sort(key=lambda item: -item[0])
        elif result.reason == REASON_SHORT_SEQUENCE:
            samples = [(0, np.concatenate([y for _, y in samples]))]
        branch_rows = []
        for direction, y in samples:
            stats = self._finite_stats(y)
            if stats is None and measured is None:
                status = "区间内无数据"
                continue
            minimum, maximum, average = stats or (None, None, None)
            branch_rows.append(DualCursorBranch(
                direction=direction, min_value=minimum, max_value=maximum, avg=average,
                delta=delta_by_dir.get(direction),
            ))
            if direction:
                status = ""
        branches = tuple(branch_rows)
        missing = [item.branch_label for item in branches if item.min_value is None]
        if missing:
            from mf4_analyzer.ui.measured_points import NO_MEASURED_POINTS

            status = NO_MEASURED_POINTS
            if len(missing) < len(branches):
                status = f"{missing[0]} {status}"
        row = DualCursorRow(
            channel_name=ch,
            min_value=None if not branches else branches[0].min_value,
            max_value=None if not branches else branches[0].max_value,
            avg=None if not branches else branches[0].avg,
            delta=None,
            unit_suffix=unit_suffix,
            color=color,
            identity=channel_key,
            label=ch,
            mode=CHANNEL_MODE,
            branch="",
            status=status,
            x_unit=x_unit,
            branches=branches,
        )
        return row, extrema

    def _emit_dual_cursor_html(self):
        info, dual = [], []
        extreme_points = []
        custom_x = self._is_custom_x_cursor()
        unit_suffix = self._cursor_x_unit_suffix() if custom_x else "s"
        if self._ax is not None:
            if custom_x:
                info.append(
                    f"A={self._format_cursor_axis_number(self._ax)}{unit_suffix}"
                )
            else:
                info.append(f"A={self._ax:.4f}s")
        if self._bx is not None:
            if custom_x:
                info.append(
                    f"B={self._format_cursor_axis_number(self._bx)}{unit_suffix}"
                )
            else:
                info.append(f"B={self._bx:.4f}s")
        if self._ax is not None and self._bx is not None:
            dx = self._bx - self._ax
            if custom_x:
                if self._x_axis_context.mode != "mixed":
                    info.append(
                        f"ΔX={self._format_cursor_axis_number(abs(dx))}{unit_suffix}"
                    )
            else:
                info.append(f"ΔT={dx:.4f}s")
                if abs(dx) > 1e-12:
                    info.append(f"1/ΔT={1 / abs(dx):.2f}Hz")
            dual, extreme_points = self._collect_dual_cursor_rows(
                self._ax, self._bx,
            )
        if info:
            primary_html = (f'<span style="color:{PLOT_COLORS["PLOT_READOUT_SEPARATOR"]};">  &nbsp;│&nbsp;  </span>'
                            .join(f'<span style="color:{PLOT_COLORS["PLOT_READOUT_TEXT"]};">{p}</span>' for p in info))
        else:
            primary_html = "Click A"
        self.cursor_info.emit(primary_html)
        options = self.cursor_display_options()
        formatter_options = None if (
            options.show_max_value
            and options.show_min_value
            and options.show_avg_value
            and options.show_delta_value
        ) else options
        self.dual_cursor_info.emit(
            _format_dual_html(dual, formatter_options) if dual else ""
        )
        self.dual_cursor_rows.emit(dual if dual else [])
        self._dual_cursor_extreme_points = tuple(extreme_points)
        if self._ax is not None and self._bx is not None:
            self._update_dual_cursor_extreme_markers(extreme_points)
        else:
            self._hide_dual_cursor_extreme_markers()
        self._sync_dual_sample_markers()

    def _sync_dual_sample_markers(self):
        """Ring each channel where placed A / B reads a measured sample.

        Same look as the single-cursor ring (spec 2026-12-04 §5.3). Custom-X
        readings are branch values on the X channel, not samples on the time
        axis, so they get no ring.
        """
        rings = self._exact_sample_rings((self._ax, self._bx)) if self._dual else []
        if not rings:
            self._hide_sample_ring_markers(self._dual_sample_markers)
            return
        self._draw_sample_rings(
            self._ensure_sample_ring_markers("_dual_sample_markers"), rings,
        )

    def _exact_sample_rings(self, xs):
        """``(key, t, y, color)`` for each visible channel sampled exactly at x.

        The one ring rule of the dual cursor, shared by placed A/B and the
        hover preview. Custom-X readings are branch values on the X channel,
        not samples on the time axis, so they get no ring.
        """
        placed = [float(x) for x in xs if _finite_float(x) is not None]
        if not placed or self._is_custom_x_cursor():
            return []
        rings = []
        for channel_key, _ch, data in self._visible_channel_items():
            color = data[2]
            for x in placed:
                sample = self._cursor_sample(
                    channel_key, x, "exact_measured", data=data,
                )
                if sample.measured:
                    rings.append((channel_key, sample.t, sample.value, color))
        return rings

    def _cursor_x_to_pixmap_x(self, data_x, pixmap_width):
        primary = self._primary_xaxis_ax
        if primary is None:
            return 0.0
        try:
            lo, hi = primary.get_xlim()
        except Exception:
            return 0.0
        if hi <= lo:
            return 0.0
        frac = (float(data_x) - lo) / (hi - lo)
        frac = max(0.0, min(1.0, frac))
        return frac * float(pixmap_width)


__all__ = ["CursorController", "CursorXAxisContext"]
