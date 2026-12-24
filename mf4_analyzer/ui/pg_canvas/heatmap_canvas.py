"""PgHeatmapCanvas: pyqtgraph heatmap canvas for the Order and
FFT-vs-Time sections.

Replaces ``PlotCanvas.plot_or_update_heatmap`` (canvases.py:2178) and —
with ``with_slice=True`` — ``SpectrogramCanvas`` (canvases.py:1602).
API names/kwargs mirror the matplotlib originals so MainWindow render
paths keep their call sites.

dB conversion is done in the CALLER (plot_result / _render_order_on),
not inside plot_or_update_heatmap. The internal amplitude_db branch was
removed; pass amplitude_mode='amplitude' with pre-converted data and
explicit vmin/vmax so the colour scale is purely display-only.
NO OpenGL anywhere here: OpenGL breaks grab_pixmap exports (all-white,
verified on the time-domain canvas history).
"""
from __future__ import annotations

from mf4_analyzer.ui._color_utils import FFT_CURVE_FALLBACK_COLOR, REMARK_FALLBACK_COLOR
from PyQt5.QtGui import QColor
from mf4_analyzer.ui.data_color import display_data_color
from mf4_analyzer.ui_kit.themes.active import PLOT_COLORS
from .theme_refresh import recolor_axis_frame, recolor_curve, recolor_lines
import logging
import math
from collections.abc import Mapping
from itertools import count

import numpy as np
import pyqtgraph as pg
from PyQt5.QtCore import QEvent, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QPainter, QPixmap
from PyQt5.QtWidgets import (
    QApplication,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from mf4_analyzer.ui._axis_handle import PgAxisHandle
from mf4_analyzer.ui_kit.ticks_math import _nice_per_div, finite_non_degenerate_range
from mf4_analyzer.ui.pg_canvas._shared import (
    notify_content_replacement,
    notify_history_reset,
)

# The shared analysis axis/tick/dB layer used to live in this file. It now
# lives in analysis_axes.py, but every name is re-exported here so the old
# ``heatmap_canvas.<name>`` paths keep resolving — for external importers
# (ui/main_window/_order_mixin.py, several tests) and for
# ``monkeypatch.setattr(heatmap_canvas, ...)``, which still reaches this
# module's own call sites because they resolve the bare names through these
# globals. Do NOT rewrite the internal call sites to qualify the module.
from mf4_analyzer.ui.pg_canvas.analysis_axes import (  # noqa: F401
    _AUTO_CEILING_HEADROOM_DB,
    _AUTO_CEILING_PCT,
    _AUTO_SPAN_DB,
    _BOUNDARY_GRID_EPS_PX,
    _BoundaryGridAxisItem,
    _FittedLabelAxisItem,
    _COLORBAR_DEAD_VISIBLE_FRAC,
    _SLICE_MAX_SPAN_DB,
    _SmoothImageItem,
    _TARGET_BOTTOM_TICK_EDGE_PAD_PX,
    _TARGET_BOTTOM_TICK_MIN_COUNT,
    _TARGET_BOTTOM_TICK_MIN_GAP_PX,
    _TARGET_BOTTOM_TICK_MIN_NARROW_GAP_PX,
    _TARGET_BOTTOM_TICK_NICE_FACTORS,
    _apply_axis_tick_density,
    _apply_neutral_axis_frame,
    _apply_target_bottom_ticks,
    _auto_db_window,
    _bottom_y_division_capacity,
    _colorbar_is_dead,
    _finite_data_bounds,
    _finite_float,
    _hide_plot_title,
    _make_analysis_plot,
    _robust_db_ceiling,
    _slice_amp_bounds,
    _tick_counts_to_density,
    _visual_padded_bounds,
    time_axis_display_extent,
)
from mf4_analyzer.ui.pg_canvas.context_menu import redesign_pg_context_menu
from mf4_analyzer.ui.pg_canvas.empty_hint import (
    STALE_TEXT, EmptyHintOverlay, StaleBanner,
)
from mf4_analyzer.ui.pg_canvas.slice_panel import _SliceDirToggle, _SliceStrip
from mf4_analyzer.ui.pg_canvas._shared import (
    show_major_grid_left_bottom_only,
)
from .plot_title import align_title_rows, install_plot_title
from mf4_analyzer.ui.pg_canvas._split_mixin import (
    _BOTTOM_SPLIT_DEFAULT,
    _CollapsedRail,
    _SPLIT_COLLAPSE_AT,
    _SPLIT_MIN_BOTTOM,
    _SPLIT_MIN_TOP,
    _SPLIT_ROW_SPACING,
    _SplitDivider,
    _StackedSplitMixin,
)
from mf4_analyzer.ui.pg_canvas.fonts import _apply_pg_axis_font
from mf4_analyzer.ui.pg_canvas.remarks import (
    RemarkArtist,
    RemarkInteraction,
    RemarkPoint,
    remark_at_viewport_pos,
    remark_label_offset,
    viewport_pos_to_scene,
)
from mf4_analyzer.ui.pg_canvas.overlay_intent import AnalysisRemarkStore
from mf4_analyzer.ui.ultraview_capture_facts import (
    analysis_idle_timer_is_busy,
    build_capture_facts,
    iter_axes_rubberband_items,
    widget_visible_and_sized,
)
from mf4_analyzer.ui.pg_canvas.quality import (
    analysis_resize_quality, install_frame_paint_timer,
)
from mf4_analyzer.ui.pg_canvas.time_tiled_aa import bind_analysis_curve
from mf4_analyzer.ui.pg_canvas.viewbox import (
    _ModifierWheelViewBox,
    _WheelDeltaGraphicsLayoutWidget,
)
from mf4_analyzer.ui_kit.axis_metrics import (
    activate_item_layouts,
    left_axis_width_for_ticks,
    pin_value_axis_to_tick_need,
)


# 色图整族的真源在 qt_analysis_shared：批处理渲染器要用同一份解析结果，
# 而它不能 import mf4_analyzer.ui。这里保留同名再导出，既有 import 路径
# （含 tests/ui/test_colormap_parity.py）不受影响。
from mf4_analyzer.qt_analysis_shared import (  # noqa: F401
    DEFAULT_HEATMAP_CMAP,
    DEFAULT_HEATMAP_INTERP,
    HEATMAP_SMOOTH_INTERP_MODES,
    SUPPORTED_HEATMAP_COLORMAPS,
    _GNUPLOT2_COLORMAP,
    _gnuplot2_lut,
    amplitude_mode_is_db,
    _normalise_colormap_name,
    _resolve_colormap,
)

logger = logging.getLogger(__name__)

# Results travel from peer to host canvases. Their stamped identity must be
# unique across every canvas, not merely within the first one that drew them.
_RESULT_DB_EPOCHS = count(1)


class _AxisShim:
    """Minimal axis handle exposing ``view_box`` for ``PgNavigationToolbar``.

    The toolbar's ``_view_boxes`` walks ``canvas.axes_list`` and reads
    ``ax.view_box`` to apply pan/box-zoom modes (``_set_all_mouse_modes``)
    and to resolve the primary ViewBox (``_primary_view_box``). The heatmap
    has one fixed PlotItem ViewBox, so one static shim is enough — it never
    rebuilds, so no replot re-binding is needed.

    Same-source as ``line_canvas._AxisShim`` (M11): kept a private copy here
    rather than cross-importing, since ``line_canvas`` already imports
    ``_tick_counts_to_density`` from this module and a reverse import would
    cycle. Future cleanup may hoist both to a shared ``_shared`` helper.
    """

    __slots__ = ("view_box",)

    def __init__(self, view_box):
        self.view_box = view_box


class _NamedColorMap:
    __slots__ = ("name",)

    def __init__(self, name: str):
        # This facade reports user intent, including unavailable catalog IDs.
        # The resolver alone chooses a temporary rendering fallback.
        self.name = str(name or DEFAULT_HEATMAP_CMAP).strip() or DEFAULT_HEATMAP_CMAP


class _HeatmapMappable:
    """Matplotlib-like color mappable facade for ChartOptionsDialog."""

    def __init__(self, canvas):
        self._canvas = canvas

    def get_cmap(self):
        return _NamedColorMap(
            getattr(self._canvas, "_cmap_name", DEFAULT_HEATMAP_CMAP))

    def set_cmap(self, name):
        canvas = self._canvas
        canvas._note_presentation_content_invalidated()
        canvas._cancel_presentation_paint_ack()
        name = _NamedColorMap(name).name
        cm = _resolve_colormap(name)
        canvas._cmap_name = name
        canvas._img.setColorMap(cm)
        if canvas._cbar is not None:
            canvas._cbar.setColorMap(cm)
        canvas.layout_geometry_changed.emit()

    def get_clim(self):
        canvas = self._canvas
        if canvas._cbar is not None:
            lo, hi = canvas._cbar.levels()
            return float(lo), float(hi)
        levels = canvas._img.getLevels()
        if levels is not None:
            lo, hi = levels
            return float(lo), float(hi)
        bounds = _finite_data_bounds(canvas._matrix_disp)
        if bounds is None:
            # No finite cells and no installed levels: display empty-state
            # placeholder only (B5 — shared helper no longer invents 0..1).
            return 0.0, 1.0
        return bounds

    def set_clim(self, vmin, vmax):
        """Legacy manual levels. User colorbar drags do not come through here.

        An illegal pair (non-finite or ``lo >= hi``) is ignored so the colorbar
        cannot collapse it to a midpoint such as ``(5, 5)``.
        """
        legal = _legal_color_levels(vmin, vmax)
        if legal is None:
            return
        lo, hi = legal
        canvas = self._canvas
        if not canvas._install_color_levels(lo, hi):
            return
        canvas._mark_color_levels_manual(lo, hi)
        canvas.levels_changed.emit(lo, hi)

    def is_color_auto(self) -> bool:
        """Real Z auto intent, not a guess from the current numeric window."""
        return bool(self._canvas._z_color_auto)

    def apply_color_policy(self, auto: bool, lo: float, hi: float) -> None:
        """Commit a color policy without pretending the user dragged the bar."""
        self._canvas.apply_color_policy(bool(auto), lo, hi)

    def get_array(self):
        return self._canvas._matrix_disp


def _legal_color_levels(lo, hi):
    """Finite strictly increasing colour window, or None when it must be kept."""
    try:
        lo_f = float(lo)
        hi_f = float(hi)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(lo_f) or not math.isfinite(hi_f) or not lo_f < hi_f:
        return None
    return lo_f, hi_f


def _collapse_plot_title(plot) -> None:
    """Hide the title row and drop leftover text so a later dialog cannot read it."""
    label = getattr(plot, "titleLabel", None)
    if label is not None and hasattr(label, "setText"):
        label.setText("")
    _hide_plot_title(plot)


class _HeatmapAxisHandle(PgAxisHandle):
    def __init__(self, canvas):
        super().__init__(canvas._plot, owner_canvas=canvas)
        self._canvas = canvas
        self._mappable = _HeatmapMappable(canvas)

    def get_mappables(self):
        if self._canvas._matrix_disp is None:
            return []
        return [self._mappable]

    def supports_log_scale(self, axis) -> bool:
        """X and Y stay linear. ImageItem has no log mapping in this release."""
        return False

    def supports_legend_rebuild(self) -> bool:
        """A heatmap has no line legend to rebuild."""
        return False

    def set_xscale(self, scale: str) -> None:
        if str(scale) == "log":
            return
        super().set_xscale(scale)

    def set_yscale(self, scale: str) -> None:
        if str(scale) == "log":
            return
        super().set_yscale(scale)


def colorbar_interaction_active(cbar) -> bool:
    """True while the user is dragging a ColorBarItem handle or the band.

    ``ColorBarItem.setLevels`` writes ``lo_prv`` / ``hi_prv``. Doing that
    while the region handles are still offset from the snap-back positions
    (63, 191) makes the next mouse-move compound the delta and run the
    colour window to the inspector spin limits.
    """
    if cbar is None:
        return False
    region = getattr(cbar, 'region', None)
    if region is None:
        return False
    if bool(getattr(region, 'moving', False)):
        return True
    for line in getattr(region, 'lines', ()) or ():
        if bool(getattr(line, 'moving', False)):
            return True
    return False


# Empty-state axis range for the main heatmap (no result loaded / after
# file-close). Time, frequency, and order are all non-negative quantities, so
# the empty map must NOT inherit pyqtgraph's default [-0.5, 0.5] symmetric
# range (which puts the origin in the middle and shows negative tick labels on
# an axis that can never hold negative values). A fixed, simple, non-negative
# default reads as a sensible "blank chart" until real extents arrive. The
# numbers are deliberately NOT derived from loaded-channel extents (product
# decision: keep it simple). Applied identically in __init__ and full_reset via
# _apply_empty_state_range so the two paths can never drift.
_EMPTY_X_RANGE = (0.0, 30.0)
_EMPTY_Y_RANGE = (0.0, 1000.0)


def _heatmap_xy_from_viewbox(view_box):
    """Finite non-degenerate ``((x0, x1), (y0, y1))`` from a ViewBox, else None."""
    try:
        (x0, x1), (y0, y1) = view_box.viewRange()
    except Exception:
        return None
    xr = finite_non_degenerate_range(x0, x1)
    yr = finite_non_degenerate_range(y0, y1)
    if xr is None or yr is None:
        return None
    return xr, yr


class _SliceAmplitudeAxisItem(_FittedLabelAxisItem):
    """Coarsen the whole slice grid before edge labels can crowd their neighbours."""

    def tickSpacing(self, minVal, maxVal, size):
        levels = super().tickSpacing(minVal, maxVal, size)
        if not levels or self.logMode or self.height() <= 0:
            return levels
        span = abs(maxVal - minVal)
        capacity = _bottom_y_division_capacity(self, self.height())
        if capacity <= 1:
            # Only use a single midpoint if the two endpoints would collide.
            return [(span, minVal if capacity else minVal + span / 2)]
        step = _nice_per_div(span / capacity)
        if step is None or levels[0][0] >= step:
            return levels
        return [(step, 0)]

    def tickValues(self, minVal, maxVal, size):
        levels = super().tickValues(minVal, maxVal, size)
        if not levels or self.logMode:
            return levels
        lo, hi = sorted((minVal, maxVal))
        step, values = levels[0]
        if len(values) < 2 and _bottom_y_division_capacity(self, self.height()) >= 1:
            # A zero-anchored nice step can leave one mark on a short, offset range.
            return [(hi - lo, [lo, hi])]
        # A floating-point sum just outside the frame would lose its label.
        if values and math.isclose(values[-1], hi, rel_tol=0, abs_tol=step * 1e-9):
            values[-1] = hi
        return levels


class PgHeatmapCanvas(_StackedSplitMixin, QWidget):
    cursor_info = pyqtSignal(str)
    context_menu_requested = pyqtSignal()
    # Emitted when the user drags the interactive colorbar (lo, hi).
    levels_changed = pyqtSignal(float, float)
    # Chart-options color policy (z_auto, lo, hi). Distinct from
    # ``levels_changed``, which MainWindow still treats as a colorbar drag.
    color_policy_committed = pyqtSignal(bool, float, float)
    manual_zoom_changed = pyqtSignal(bool)
    #: The visible time range moved, for whatever reason.
    x_view_changed = pyqtSignal()
    # User pan/box/modifier-wheel/View-All on the heatmap (not the slice).
    # plot_or_update_heatmap / empty View-All / full_reset must not emit this.
    viewport_intent_committed = pyqtSignal()
    viewport_action_committed = pyqtSignal(str, object)
    # Emitted after labels/ticks/title/colorbar changes that can resize the
    # pyqtgraph layout. Analysis split pages coalesce this and align panes.
    layout_geometry_changed = pyqtSignal()
    # Wake pending UltraView captures even when settling didn't change layout.
    quality_status_changed = pyqtSignal(object)
    # A presentation transition may retire its cover only after this canvas'
    # GraphicsView has naturally painted the requested final content.
    # layout_geometry_changed / levels_changed are not ready.
    presentation_paint_acknowledged = pyqtSignal(object)
    # Semantic replacement of the admitted heatmap (plot_result /
    # plot_or_update_heatmap, clear, cmap/levels, slice, collapse).
    # Ordinary expose, quality, and layout_geometry_changed must not emit this.
    presentation_content_invalidated = pyqtSignal()
    # Emitted after a render path programmatically resets image/colorbar levels.
    levels_rebased = pyqtSignal()
    # Double-click restore of the last render window. Distinct from
    # ``levels_changed`` (live drag) so locked-level linkage and inspector
    # echo can treat restore as a finished window, not an in-progress drag.
    colorbar_restored = pyqtSignal(float, float)
    # Hidden-gesture discovery signals. The chart card connects these to the
    # hint system (mark_discovered / flash) so the matching rotating-pool tip
    # retires once the user has performed the gesture for the first time.
    slice_picked = pyqtSignal()       # user clicked the map to position a slice
    slice_hint_requested = pyqtSignal(str)  # user clicked where no slice can apply
    divider_adjusted = pyqtSignal()   # user dragged / reset the map↔slice divider
    markup_revision_changed = pyqtSignal()

    def __init__(self, parent=None, with_slice: bool = False):
        super().__init__(parent)
        self._with_slice = bool(with_slice)
        self._aa_backstop_armed = False
        self._last_frame_paint_ms = None
        self._presentation_paint_ack_generation = 0
        self._presentation_paint_ack_pending = False
        self._presentation_paint_ack_request_id = None
        self._presentation_paint_ack_geometry = None
        self._glw = _WheelDeltaGraphicsLayoutWidget(self, owner_canvas=self)
        # White chart surface to match the package baseline
        # (TimeDomainCanvasPG, canvas.py:198) and the matplotlib
        # CHART_FACE; full style parity is arbitrated in the P1 visual
        # acceptance task.
        self._glw.setBackground(PLOT_COLORS["PLOT_BG"])
        self._glw.ci.setContentsMargins(2, 2, 2, 2)
        self._glw.ci.setSpacing(2)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._glw)

        self._plot = _make_analysis_plot(
            self._glw, 0, 0, _ModifierWheelViewBox(owner_canvas=self))
        install_plot_title(self._plot, self.layout_geometry_changed)
        _apply_neutral_axis_frame(self._plot)
        self._axis_bottom = self._plot.getAxis('bottom')
        self._axis_left = self._plot.getAxis('left')
        show_major_grid_left_bottom_only(self._plot, alpha=0.25)
        for _ax in ('left', 'bottom', 'top', 'right'):
            try:
                self._plot.getAxis(_ax).setStyle(maxTickLevel=0)
            except Exception:
                pass
        self._img = _SmoothImageItem()
        # row-major: matrix[row, col] -> row = Y (origin at rect bottom,
        # matching imshow origin='lower'), col = X.
        self._img.setOpts(axisOrder='row-major')
        self._plot.addItem(self._img)

        # Toolbar contract (PgNavigationToolbar._view_boxes walks axes_list →
        # ax.view_box to apply pan/box-zoom mode; _primary_view_box reads
        # axes_list[0].view_box; home() prefers reset_view_to_data_extents).
        # Without this the order/FFT-vs-Time toolbar's pan/zoom mode buttons
        # go silently inert on the pg canvas — mouseMode stays PanMode and
        # box-zoom is dead (lesson:
        # 2026-05-28-mpl-event-coupled-tests-survive-renderer-swap M6/M11).
        # The FFT-vs-Time slice row (with_slice=True) is deliberately NOT in
        # axes_list: it is a click-driven auxiliary readout with an
        # INDEPENDENT X axis (Frequency Hz, not XLinked to the heatmap's Time
        # axis — verified at runtime), so a box-zoom rectangle dragged on the
        # main map is meaningless against the slice's freq×amplitude axes, and
        # folding it into the toolbar's view-history would conflate two
        # unrelated coordinate systems. Pan/zoom act on the main heatmap only.
        self.axes_list = [_AxisShim(self._plot.vb)]

        self._cbar = None
        # Levels (vmin, vmax) the last render applied. Double-click-on-colorbar
        # resets to these (the colour window is display-only — the matrix is
        # never clipped to it). None until the first render.
        self._rendered_levels = None
        self._has_result = False
        self._matrix_disp = None  # display-space matrix
        self._matrix_amp_valid = None
        self.analysis_range_adapter = None
        self._observed_main_viewport = None
        self._pending_manual_axes = set()
        self._manual_axes_clear_timer = QTimer(self)
        self._manual_axes_clear_timer.setSingleShot(True)
        self._manual_axes_clear_timer.timeout.connect(self._clear_pending_manual_axes)
        self._extents = None      # (x0, x1, y0, y1)
        self._raw_title = ''
        # None = system default (hidden title). "" = user cleared the title.
        # A non-empty string is the user title. Never infer this from leftover
        # titleLabel text: plot hides that row and leaves the old string behind.
        self._title_override = None
        # Explicit Z-auto intent. plot_result / plot_or_update_heatmap write it
        # from their z_auto argument. Levels matching the matrix min/max is
        # not a proxy: the dB auto window is a percentile span, not nanmin/max.
        self._z_color_auto = True
        # True from the first colorbar drag sample until sigLevelsChangeFinished.
        # Commits wait for release; the drag itself only projects levels.
        self._cbar_drag_open = False
        # "db" reuses _auto_db_window; "bounds" reuses _finite_data_bounds.
        self._color_window_policy = "bounds"
        self._split_title_width = None
        self._remarks = []
        self._remark_intent = AnalysisRemarkStore()
        self._overlay_source = None
        self._remark_enabled = False
        self.markup_revision = 0
        self._remark_artist = RemarkArtist(on_moved=self._bump_markup_revision, heatmap=True)
        self._remark_interaction = RemarkInteraction(
            add_at_viewport_pos=lambda pos: self._add_remark_at_viewport_pos(pos),
            remove_at_viewport_pos=lambda pos: self._remove_remark_at_viewport_pos(pos),
            remark_at_viewport_pos=lambda pos: self._remark_item_at_viewport_pos(pos),
            view=self._glw,
        )
        self._empty_hint_text = ''
        self._empty_hint_item = None
        # The overlay owns the behaviour; the two attributes above stay the
        # public read surface (main_window and several tests read them).
        self._empty_hint = EmptyHintOverlay(
            viewbox_getter=lambda: self._plot.vb,
            reposition_slot=self._reposition_empty_hint,
            on_state=self._store_empty_hint_state,
        )
        self._stale_banner = StaleBanner(
            viewbox_getter=lambda: self._plot.vb,
            reposition_slot=self._reposition_stale_banner,
        )
        self._x_before_drag = None
        self._mouse_mode_controller = None
        self._copy_image_handler = None
        self._replot_callbacks = []
        self._bottom_tick_target = None
        self._bottom_tick_density = None
        self._aligning_bottom_ticks = False
        # Slice AA starts off. A rebuild arms the strip's 0 ms discrete timer;
        # this 150 ms timer is only the interaction quiet window.
        self._slice_aa_on = False
        self._slice_aa_idle_timer = QTimer(self)
        self._slice_aa_idle_timer.setSingleShot(True)
        self._slice_aa_idle_timer.setInterval(150)
        self._slice_aa_idle_timer.timeout.connect(self.try_enable_idle_quality)
        # remarks: card contract is set_remark_enabled / clear_remarks
        # (chart_stack.py:1314, 1330-1332).
        self._plot.scene().sigMouseClicked.connect(self._on_scene_click)
        self._plot.scene().sigMouseMoved.connect(self._on_scene_hover)
        try:
            viewport = self._glw.viewport()
            if viewport is not None:
                viewport.setMouseTracking(True)
                viewport.installEventFilter(self)
        except Exception:
            pass
        self._plot.vb.sigYRangeChanged.connect(self._check_main_axis_room)
        self._plot.vb.sigXRangeChanged.connect(self._refresh_bottom_x_ticks)
        self._plot.vb.sigXRangeChanged.connect(self.x_view_changed)
        self._plot.vb.sigResized.connect(self._refresh_bottom_x_ticks)
        self._plot.vb.sigRangeChangedManually.connect(
            self._on_interactive_range_changed)
        self._plot.vb.sigRangeChangedManually.connect(self._on_main_manual_zoom)
        self._plot.vb.sigRangeChanged.connect(self._observe_main_range_change)
        # Wheel / Home / inspector setRange are programmatic and do not emit
        # sigRangeChangedManually. The slice still has to follow the live map
        # when the inspector axis is auto.
        self._plot.vb.sigRangeChanged.connect(self._sync_slice_to_heatmap_view)

        # Slice row (with_slice=True). Every consumer guards on
        # ``self._slice_curve is not None``.
        #
        # The behaviour lives on _SliceStrip; the fields below stay canvas
        # attributes because tests and ui/main_window read them directly, and
        # the strip forwards to them through _CanvasBackref. Every public
        # slice method on this class is a thin delegate to self._slice.
        self._slice = _SliceStrip(self)
        self._slice_curve = None
        self._slice_plot = None
        self._slice_marker = None
        self._slice_toggle = None
        self._slice_hint = None
        self._slice_panel = None
        # Slice direction: 'x' fixes a time (curve = amp vs Y axis); 'y' fixes a
        # Y position — frequency / order — (curve = amp vs time). Indices index
        # into _matrix_disp (shape: rows=Y, cols=X).
        self._slice_dir = 'x'
        self._slice_x_idx = 0
        self._slice_y_idx = 0
        # Last slice positions kept in COORDINATE space (time value / frequency
        # value) so a re-render can map the cursor back to the nearest index
        # instead of jumping to the matrix centre. None until the first seed.
        self._slice_x_val: float | None = None
        self._slice_y_val: float | None = None
        self._slice_marker_updating = False
        # Axis coordinate arrays + labels for the slice. Set by plot_result /
        # plot_or_update_heatmap; the slice reads these instead of the result
        # object so Order (no SpectrogramResult) slices the same way.
        self._x_coords = None
        self._y_coords = None
        self._x_label = ''
        self._y_label = ''
        self._default_x_label = 'Time (s)'
        self._default_y_label = 'Frequency (Hz)'
        # Button labels for the X/Y toggle, e.g. ('时间', '频率'). The '按'
        # prefix is dropped — the toggle's role is self-evident, every char
        # counts in the narrow colorbar column.
        self._slice_x_btn_label = '时间'
        self._slice_y_btn_label = '频率'
        # Shared centred width for the toggle + readout inside the panel. The
        # toggle is pinned ~5% wider than a typical readout so it reads as the
        # primary control; _position_slice_panel clamps it on a narrow column.
        self._slice_toggle_w = 86
        self._result = None     # SpectrogramResult-like payload
        self._cmap_name = DEFAULT_HEATMAP_CMAP
        # Amplitude mode of the last plot_result render (slice mode only).
        # Parity with SpectrogramCanvas._amplitude_mode (canvases.py:1622):
        # annotation/slice labels values 'dB' in dB mode and the
        # channel unit otherwise, and the slice y-label switches with it.
        self._amplitude_mode = 'amplitude_db'
        # dB conversion memo. Keyed on a STABLE per-result epoch token (see
        # _result_db_token) + db_ref, NOT id(result): once
        # AnalysisResultCache (V4) LRU-evicts a result, CPython can reuse its
        # id() for a freshly computed result, and an id()-keyed memo would then
        # return the OLD dB matrix for the NEW result (silent stale-image bug).
        # The epoch token is stamped onto each distinct result the first time
        # it is rendered, so it travels with the object and never collides.
        self._db_cache = None   # (token, db_ref) -> ndarray
        # dB-reference-defaults Task 7 (spec §8.3.1): the dB reference the
        # last db-mode render on THIS canvas actually used (None until the
        # first db-mode render). reference_delta_since_last_render() diffs
        # a NEW reference against this so a caller can shift an
        # already-tuned MANUAL colour window by the same delta as the
        # (unclipped) shifted matrix instead of leaving it black/blank.
        self._last_db_reference: float | None = None
        # The (vmin, vmax) plot_result actually applied AFTER shifting a
        # manual window for a reference change this render, or None when no
        # shift happened. _render_fft_time_on reads this to write the
        # shifted numbers back into the inspector spins. Auto windows are
        # re-derived from the current matrix, not stored on the canvas.
        self._last_manual_levels_shifted: tuple[float, float] | None = None
        # Latest explicit label context (spec §15 C2/C3): set by
        # plot_result / plot_or_update_heatmap from the caller-supplied
        # amplitude_label / z_unit_suffix kwargs. None means "no override" --
        # the slice axis / readout / remark consumers fall back to the
        # historical 'Amplitude (dB)' / 'dB' literal so legacy callers that
        # never pass the new kwargs see unchanged output.
        self._amplitude_axis_label: str | None = None
        self._z_unit_suffix: str | None = None
        # Panel-driven axis ranges for the FFT-vs-Time slice (display-only).
        # Set by plot_result from the inspector knobs; the slice consults them
        # instead of the live viewbox range so a manual panel min/max governs
        # the slice axes regardless of pan/zoom. None == "auto" → the slice
        # falls back to the live view range (heatmap pan/zoom) for that axis.
        #   _panel_time_range: (lo, hi) for the X/time axis, or None (auto)
        #   _panel_freq_range: (lo, hi) for the Y/frequency-order axis, or None
        #   _panel_amp_range:  (z_floor, z_ceiling) for the amplitude axis, or
        #                      None when z_auto (auto-fit the visible data)
        # These stay None on the Order path (plot_or_update_heatmap clears them),
        # preserving its existing live-view-range slice behaviour.
        self._panel_time_range: tuple[float, float] | None = None
        self._panel_freq_range: tuple[float, float] | None = None
        self._panel_amp_range: tuple[float, float] | None = None
        self._heatmap_range_updating = False
        self._slice_view_syncing = False
        if self._with_slice:
            # Second GraphicsLayout row: 1D frequency slice at the
            # selected frame (parity with SpectrogramCanvas._ax_slice,
            # canvases.py:1775). Capped height keeps the 2D map dominant.
            self._slice_plot = _make_analysis_plot(
                self._glw, 1, 0, _ModifierWheelViewBox(owner_canvas=self),
                left_axis=_SliceAmplitudeAxisItem(orientation='left'))
            _apply_neutral_axis_frame(self._slice_plot)
            self._slice_plot.vb.sigXRangeChanged.connect(
                self._refresh_bottom_x_ticks)
            self._slice_plot.vb.sigResized.connect(self._refresh_bottom_x_ticks)
            self._slice_plot.vb.sigRangeChangedManually.connect(
                self._on_interactive_range_changed)
            # Open the gap between map + slice so the divider line reads clearly.
            try:
                self._glw.ci.layout.setVerticalSpacing(_SPLIT_ROW_SPACING)
            except Exception:
                pass
            # Dragging adjusts this canvas only. Expand/reset restore the shared default.
            self._bottom_split_default = _BOTTOM_SPLIT_DEFAULT
            self._bottom_split_h = self._bottom_split_default
            self._drag_start_bottom_h = self._bottom_split_h
            # True while the page (AnalysisSectionPage) is driving split-pane
            # alignment; the divider handlers then skip single-pane self-align.
            self._split_aligned = False
            self._slice_plot.setMaximumHeight(int(self._bottom_split_h))
            show_major_grid_left_bottom_only(self._slice_plot, alpha=0.25)
            for _ax in ('left', 'bottom', 'top', 'right'):
                try:
                    self._slice_plot.getAxis(_ax).setStyle(maxTickLevel=0)
                except Exception:
                    pass
            self._slice_plot.setLabel('bottom', 'Frequency (Hz)')
            # Left (amplitude) axis label. dB vs linear is switched per
            # render in select_time_index, mirroring the mpl original's
            # _plot_slice ylabel (canvases.py:1878-1880); seed the default
            # here so the axis is never unlabeled before the first render.
            self._slice_plot.setLabel('left', 'Amplitude (dB)')
            self._slice_curve = self._slice_plot.plot(
                pen=pg.mkPen(display_data_color(FFT_CURVE_FALLBACK_COLOR), width=1.2))
            bind_analysis_curve(self._slice_curve.curve)
            # Marker on the 2D map at the slice position. Draggable (live
            # re-slice) AND click-positioned. angle flips with direction:
            # 90 (vertical) for an X slice, 0 (horizontal) for a Y slice.
            self._slice_marker = pg.InfiniteLine(
                angle=90,
                movable=True,
                pen=pg.mkPen(PLOT_COLORS["PLOT_SLICE_MARKER"], width=1),
                hoverPen=pg.mkPen(PLOT_COLORS["PLOT_SLICE_MARKER_HOVER"], width=3),
            )
            self._plot.addItem(self._slice_marker)
            self._slice_marker.setVisible(False)
            self._slice_marker.sigPositionChanged.connect(
                self._on_slice_marker_dragged)
            # Right-side info panel (sits in the colorbar column, below the
            # colorbar, beside the slice). Holds the X/Y direction switch +
            # the current fixed value / meaning. The slice plot's right edge is
            # pulled in (via _align_slice_to_main) so its time axis lines up
            # with the heatmap above, freeing this column.
            self._slice_panel = QWidget(self)
            self._slice_panel.setObjectName("slicePanel")
            self._slice_panel.setAttribute(Qt.WA_StyledBackground, True)
            pl = QVBoxLayout(self._slice_panel)
            pl.setContentsMargins(6, 3, 6, 3)
            pl.setSpacing(4)
            # No title row: the toggle already says what this is. The toggle and
            # readout are centred at a shared narrow width (panel fills the whole
            # colorbar column, far wider than the content needs).
            self._slice_toggle = _SliceDirToggle(
                self._slice_x_btn_label, self._slice_y_btn_label,
                self._slice_panel)
            self._slice_toggle.direction_changed.connect(self.set_slice_direction)
            self._slice_toggle.setFixedWidth(self._slice_toggle_w)
            pl.addWidget(self._slice_toggle, 0, Qt.AlignHCenter)
            self._slice_hint = QLabel('点击图中选择切片', self._slice_panel)
            self._slice_hint.setObjectName("sliceHint")
            self._slice_hint.setWordWrap(False)
            self._slice_hint.setTextFormat(Qt.RichText)
            self._slice_hint.setAlignment(Qt.AlignHCenter | Qt.AlignVCenter)
            pl.addWidget(self._slice_hint, 0, Qt.AlignHCenter)
            pl.addStretch(1)
            self._slice_panel.show()
            # Draggable split divider (resize) + drawer-style collapsed rail
            # between the 2D map (top) and the slice (bottom). Drag the divider
            # near the bottom to collapse the slice; click the rail's ▴ to bring
            # it back. (Replaces the old gutter triangle.)
            self._bottom_collapsed = False
            self._split_divider = _SplitDivider(self)
            self._split_divider.drag_started.connect(self._on_split_drag_started)
            self._split_divider.drag_delta.connect(self._on_split_drag_delta)
            self._split_divider.drag_finished.connect(self._on_split_drag_finished)
            self._split_divider.reset_requested.connect(self._on_split_reset)
            # Surface the divider gesture to the hint system (retires the
            # "drag the divider" tip once the user has actually used it).
            self._split_divider.drag_started.connect(self.divider_adjusted)
            self._split_divider.reset_requested.connect(self.divider_adjusted)
            self._collapsed_rail = _CollapsedRail(self)
            self._collapsed_rail.setVisible(False)
            self.layout().addWidget(self._collapsed_rail)
            self._collapsed_rail.expand_requested.connect(
                lambda: self._set_bottom_collapsed(False))
            self._plot.vb.sigResized.connect(self._position_collapse_ctrl)
            self._ensure_colorbar(
                _resolve_colormap(self._cmap_name), 'Amplitude (dB)')
        else:
            self._collapsed_rail = None
            self._split_divider = None
            self._bottom_collapsed = False
            self._bottom_split_default = _BOTTOM_SPLIT_DEFAULT
            self._bottom_split_h = self._bottom_split_default
            self._drag_start_bottom_h = self._bottom_split_h
            self._split_aligned = False
        self._apply_default_axis_labels()
        # Empty state on construction: pin a fixed non-negative range so the
        # blank map never inherits pyqtgraph's default symmetric [-0.5, 0.5]
        # (negative time/freq/order ticks). Real extents from the first
        # plot_or_update_heatmap override this via setXRange/setYRange.
        self._apply_empty_state_range()
        self.destroyed.connect(self._on_presentation_paint_destroyed)
        if not install_frame_paint_timer(self):
            logger.warning(
                "Heatmap canvas frame-paint timer not installed; "
                "presentation paint acknowledgement is inactive for this canvas",
            )

    # ------------------------------------------------------------------
    # Natural-paint acknowledgement for local chart transitions.
    # Same fence as PgLineCanvas / PgFrfCanvas: one GraphicsView paint, not
    # layout_geometry_changed or levels_changed.  Map, in-scene colorbar, and
    # the visible slice share ``_glw``; a collapsed slice is not an extra
    # waiter.
    # ------------------------------------------------------------------

    # Same structural cap as the line canvas. Not shared: this request
    # still aligns an expanded slice and flushes autorange first, and the
    # geometry key appends a colorbar after the map/slice plots.
    _PAINT_ACK_MAX_REARMS = 2

    def _cancel_presentation_paint_ack(self) -> None:
        """Invalidate a pending presentation-paint acknowledgement."""
        self._presentation_paint_ack_generation += 1
        self._presentation_paint_ack_pending = False
        self._presentation_paint_ack_request_id = None
        self._presentation_paint_ack_geometry = None
        self._presentation_paint_ack_rearms = 0
        self._presentation_paint_ack_rearm_warned = False

    def _prepare_presentation_paint_ack_scene(self) -> None:
        """Settle delayed ViewBox autorange before the geometry snapshot.

        Slice alignment and ``updateAutoRange`` stay in the request. This
        only runs ``prepareForPaint`` so the snapshot matches the following
        paint. RuntimeError during teardown fails the request closed.
        """
        try:
            self._glw.scene().prepareForPaint()
        except (AttributeError, RuntimeError):
            return

    def _presentation_paint_ack_geometry_delta(self, previous, current) -> str:
        """Name which snapshot component moved. Plots are map, then slice.

        Index 6 is the colorbar key, which the line/FRF snapshots do not have.
        """
        if not isinstance(previous, tuple) or not isinstance(current, tuple):
            return f"geometry {previous!r} -> {current!r}"
        parts = []
        for index, name in (
            (0, "host-width"),
            (1, "host-height"),
            (2, "viewport-width"),
            (3, "viewport-height"),
            (4, "dpr"),
        ):
            if index >= len(previous) or index >= len(current):
                parts.append(f"{name} missing")
                continue
            if previous[index] != current[index]:
                parts.append(f"{name} {previous[index]!r} -> {current[index]!r}")
        prev_plots = previous[5] if len(previous) > 5 else ()
        curr_plots = current[5] if len(current) > 5 else ()
        names = ("map", "slice")
        for index in range(max(len(prev_plots), len(curr_plots))):
            label = names[index] if index < len(names) else f"plot-{index}"
            if index >= len(prev_plots) or index >= len(curr_plots):
                parts.append(f"{label} plot membership changed")
                continue
            prev_item = prev_plots[index]
            curr_item = curr_plots[index]
            if prev_item == curr_item:
                continue
            if prev_item[0] != curr_item[0]:
                parts.append(
                    f"{label} sceneRect {prev_item[0]!r} -> {curr_item[0]!r}"
                )
            prev_range = (prev_item[1], prev_item[2])
            curr_range = (curr_item[1], curr_item[2])
            if prev_range != curr_range:
                parts.append(
                    f"{label} viewRange x {prev_item[1]!r} -> {curr_item[1]!r}, "
                    f"y {prev_item[2]!r} -> {curr_item[2]!r}"
                )
        prev_cbar = previous[6] if len(previous) > 6 else None
        curr_cbar = current[6] if len(current) > 6 else None
        if prev_cbar != curr_cbar:
            parts.append(f"colorbar {prev_cbar!r} -> {curr_cbar!r}")
        return "; ".join(parts) if parts else f"geometry {previous!r} -> {current!r}"

    def _warn_presentation_paint_ack_geometry(self, previous, current) -> None:
        """Log one geometry-give-up warning for this request."""
        if getattr(self, "_presentation_paint_ack_rearm_warned", False):
            return
        self._presentation_paint_ack_rearm_warned = True
        import logging

        from mf4_analyzer.diagnostics import throttled

        throttled(
            logger,
            "presentation-paint-ack-geometry",
            logging.WARNING,
            "presentation paint ack cancelled after %s rearms; geometry changed: %s",
            self._PAINT_ACK_MAX_REARMS,
            self._presentation_paint_ack_geometry_delta(previous, current),
        )

    def _rearm_presentation_paint_ack(self, previous, current) -> None:
        """Snapshot ``current`` and schedule one more paint, or cancel."""
        if (
            not self._presentation_paint_ack_pending
            or not self._presentation_paint_ack_visible()
            or current is None
        ):
            self._cancel_presentation_paint_ack()
            return
        rearms = int(getattr(self, "_presentation_paint_ack_rearms", 0))
        if rearms >= self._PAINT_ACK_MAX_REARMS:
            self._warn_presentation_paint_ack_geometry(previous, current)
            self._cancel_presentation_paint_ack()
            return
        self._presentation_paint_ack_rearms = rearms + 1
        self._presentation_paint_ack_geometry = current
        try:
            self._glw.viewport().update()
        except RuntimeError:
            self._cancel_presentation_paint_ack()

    def _note_presentation_content_invalidated(self) -> None:
        """Tell a covering page transition that this chart is no longer B.

        Emit at semantic mutation start, before freeze / the next paint.
        Ordinary expose/paint and quality/AA convergence must not call this.
        """
        self.presentation_content_invalidated.emit()

    def _on_presentation_paint_destroyed(self, *_args) -> None:
        """Destroyed is a lifecycle boundary, never a paint acknowledgement."""
        self._cancel_presentation_paint_ack()

    def _presentation_paint_ack_plots(self):
        """Visible heatmap rows that must be consistent on the ready paint."""
        plots = [self._plot]
        if (
            self._with_slice
            and self._slice_plot is not None
            and not bool(getattr(self, "_bottom_collapsed", False))
        ):
            plots.append(self._slice_plot)
        return tuple(plots)

    def page_transition_input_widgets(self):
        """Chart hit surfaces the overlay must freeze/filter.

        Colorbar lives in the GraphicsView scene (covered by ``_glw``).
        ``_slice_panel`` is a sibling QWidget, so parent ``updatesEnabled``
        does not fence its clicks.
        """
        widgets = [self]
        panel = getattr(self, "_slice_panel", None)
        if isinstance(panel, QWidget):
            widgets.append(panel)
        rail = getattr(self, "_collapsed_rail", None)
        if isinstance(rail, QWidget) and rail.isVisible():
            widgets.append(rail)
        divider = getattr(self, "_split_divider", None)
        if isinstance(divider, QWidget) and divider.isVisible():
            widgets.append(divider)
        return tuple(widgets)

    def _presentation_paint_ack_visible(self) -> bool:
        """Whether the real GraphicsView viewport can naturally paint."""
        try:
            viewport = self._glw.viewport()
            return bool(
                viewport is not None
                and self.isVisible()
                and self._glw.isVisible()
                and viewport.isVisible()
            )
        except RuntimeError:
            return False

    def _presentation_paint_ack_geometry_key(self):
        """Geometry/DPR facts that must survive through one viewport paint."""
        try:
            viewport = self._glw.viewport()
            if viewport is None or viewport.width() <= 0 or viewport.height() <= 0:
                return None
            dpr = (
                float(self.devicePixelRatioF()),
                float(self._glw.devicePixelRatioF()),
                float(viewport.devicePixelRatioF()),
            )
            plots = []
            for plot in self._presentation_paint_ack_plots():
                rect = plot.vb.sceneBoundingRect()
                x_range, y_range = plot.vb.viewRange()
                plots.append((
                    tuple(float(value) for value in rect.getRect()),
                    tuple(float(value) for value in x_range),
                    tuple(float(value) for value in y_range),
                ))
            cbar_key = None
            if self._cbar is not None:
                cbar_rect = self._cbar.sceneBoundingRect()
                levels = self._cbar.levels()
                cbar_key = (
                    tuple(float(value) for value in cbar_rect.getRect()),
                    float(levels[0]),
                    float(levels[1]),
                )
        except (AttributeError, RuntimeError, TypeError, ValueError):
            return None
        return (
            self.width(), self.height(),
            viewport.width(), viewport.height(),
            dpr,
            tuple(plots),
            cbar_key,
        )

    def request_presentation_paint_ack(self, request_id) -> bool:
        """Request one acknowledgement after the next natural viewport paint.

        Does not flush data, settle quality, run an event loop, or call
        ``repaint()``.  ``update()`` only schedules the ordinary QWidget paint
        whose completion is reported from the resident GraphicsView hook.
        ``layout_geometry_changed`` and ``levels_changed`` are not ready.
        """
        self._cancel_presentation_paint_ack()
        if self._slice_plot is not None and not bool(
            getattr(self, "_bottom_collapsed", False)
        ):
            try:
                self._align_slice_to_main()
                self._position_slice_panel()
            except (AttributeError, RuntimeError, TypeError):
                pass
        for plot in self._presentation_paint_ack_plots():
            try:
                plot.vb.updateAutoRange()
            except (AttributeError, RuntimeError, TypeError):
                pass
        if not self._presentation_paint_ack_visible():
            return False
        # Slice alignment and updateAutoRange above are heatmap-specific.
        # prepareForPaint still runs before the snapshot.
        self._prepare_presentation_paint_ack_scene()
        geometry = self._presentation_paint_ack_geometry_key()
        if geometry is None:
            return False
        self._presentation_paint_ack_pending = True
        self._presentation_paint_ack_request_id = request_id
        self._presentation_paint_ack_geometry = geometry
        try:
            self._glw.viewport().update()
        except RuntimeError:
            self._cancel_presentation_paint_ack()
            return False
        return True

    def _presentation_paint_ack_token(self):
        """Token sampled immediately before an actual GraphicsView paint."""
        if not self._presentation_paint_ack_pending:
            return None
        if not self._presentation_paint_ack_visible():
            self._cancel_presentation_paint_ack()
            return None
        geometry = self._presentation_paint_ack_geometry_key()
        if geometry != self._presentation_paint_ack_geometry:
            self._rearm_presentation_paint_ack(
                self._presentation_paint_ack_geometry, geometry,
            )
            return None
        return (
            self._presentation_paint_ack_generation,
            self._presentation_paint_ack_request_id,
            geometry,
        )

    def _presentation_paint_acked(self, token) -> None:
        """Emit exactly once, after the sampled natural viewport paint."""
        if token is None or not self._presentation_paint_ack_pending:
            return
        generation, request_id, geometry = token
        if (
            generation != self._presentation_paint_ack_generation
            or not self._presentation_paint_ack_visible()
        ):
            self._cancel_presentation_paint_ack()
            return
        current = self._presentation_paint_ack_geometry_key()
        if (
            geometry != current
            or geometry != self._presentation_paint_ack_geometry
        ):
            self._rearm_presentation_paint_ack(geometry, current)
            return
        self._presentation_paint_ack_rearms = 0
        self._presentation_paint_ack_rearm_warned = False
        self._presentation_paint_ack_pending = False
        self._presentation_paint_ack_request_id = None
        self._presentation_paint_ack_geometry = None
        self.presentation_paint_acknowledged.emit(request_id)

    @staticmethod
    def _set_curve_aa(curve, on: bool) -> None:
        on = bool(on)
        try:
            curve.opts["antialias"] = on
        except Exception:
            pass
        child = getattr(curve, "curve", None)
        if child is not None:
            try:
                child.opts["antialias"] = on
                child.update()
            except Exception:
                pass

    def _apply_slice_curve_aa_state(self) -> None:
        return self._slice._apply_slice_curve_aa_state()

    def _reset_slice_quality_for_rebuild(self) -> None:
        return self._slice._reset_slice_quality_for_rebuild()

    def disable_interactive_quality(self) -> None:
        """Drop slice-curve AA while the user is actively moving the view."""
        return self._slice.disable_interactive_quality()

    def schedule_idle_quality(self) -> None:
        """Restore slice-curve AA after the interaction has settled."""
        return self._slice.schedule_idle_quality()

    def try_enable_idle_quality(self) -> None:
        self._slice.try_enable_idle_quality()
        if (self._slice._slice_canvas_alive() and self._slice_curve is not None
                and not self.section_quality_pending()):
            self.quality_status_changed.emit(self._slice.slice_quality_status())

    def section_quality_pending(self) -> bool:
        """Whether this canvas still has a deferred or scheduled AA decision."""
        return self._slice._slice_settle_pending()

    def hold_discrete_quality(self, token) -> None:
        """Defer the slice curve's discrete AA upgrade for ``token``."""
        self._slice.hold_discrete_quality(token)

    def release_discrete_quality(self, token) -> None:
        """Settle one deferred slice AA upgrade for ``token``."""
        self._slice.release_discrete_quality(token)

    def _note_aa_frame(self, frame_ms) -> None:
        """Paint-timer hook. Slice AA frames are the heatmap's only AA session."""
        self._slice._note_slice_aa_frame(frame_ms)

    def _on_interactive_range_changed(self, *_args) -> None:
        self.disable_interactive_quality()
        self.schedule_idle_quality()

    def _clear_pending_manual_axes(self):
        self._pending_manual_axes.clear()

    def _observe_main_range_change(self, *_args):
        current = tuple(tuple(r) for r in self._plot.vb.viewRange())
        previous = self._observed_main_viewport
        self._observed_main_viewport = current
        if previous is not None:
            self._pending_manual_axes.update(
                axis for axis, before, after in zip(('x', 'y'), previous, current)
                if before != after)
        # A ViewBox emits its manual signal synchronously after range changes.
        # Programmatic changes expire before the next user event.
        self._manual_axes_clear_timer.start(0)

    def _on_main_manual_zoom(self, axes=None) -> None:
        enabled = axes if axes is not None else (True, True)
        affected = tuple(axis for axis, on in zip(('x', 'y'), enabled)
                         if on and axis in self._pending_manual_axes)
        self._clear_pending_manual_axes()
        if affected:
            self.manual_zoom_changed.emit(True)
            self._emit_viewport_intent(axes=affected)

    def _emit_viewport_intent(self, action='user', axes=('x', 'y')) -> None:
        if not self._has_result:
            return
        self.viewport_action_committed.emit(action, tuple(axes))
        self.viewport_intent_committed.emit()

    def capture_xy_viewport(self):
        """Return the heatmap's finite X/Y window, else ``None``.

        Slice subplot and Z/colorbar levels are not part of this viewport.
        """
        if not self._has_result:
            return None
        return _heatmap_xy_from_viewbox(self._plot.vb)

    def get_visible_xlim(self):
        viewport = self.capture_xy_viewport()
        return viewport and viewport[0]

    # A control outside the chart moves the visible time. It ends as one user
    # pan, or as nothing when the chart is back where it started.
    def begin_x_drag(self) -> None:
        self._x_before_drag = self.get_visible_xlim()
        self.disable_interactive_quality()

    def drag_x_to(self, lo, hi) -> None:
        if self._has_result:
            self._plot.setXRange(float(lo), float(hi), padding=0)

    def end_x_drag(self) -> None:
        before, self._x_before_drag = self._x_before_drag, None
        self.schedule_idle_quality()
        if before is not None and before != self.get_visible_xlim():
            self.manual_zoom_changed.emit(True)
            self._emit_viewport_intent(axes=('x',))

    def show_all_x(self) -> None:
        extent = self.get_data_x_union()
        if extent is not None:
            self.drag_x_to(*extent)
            self._emit_viewport_intent(action='home', axes=('x',))

    def data_xy_extents(self):
        """Raw image extents (flush-edge), independent of the live zoom."""
        if self._extents is None:
            return None
        x0, x1, y0, y1 = self._extents
        xr = finite_non_degenerate_range(x0, x1)
        yr = finite_non_degenerate_range(y0, y1)
        if xr is None or yr is None:
            return None
        return xr, yr

    def restore_xy_viewport(self, xlim, ylim) -> bool:
        """Apply a saved heatmap X/Y window and resync the 1D slice."""
        if not self._has_result:
            return False
        try:
            xr = finite_non_degenerate_range(xlim[0], xlim[1])
            yr = finite_non_degenerate_range(ylim[0], ylim[1])
        except (TypeError, ValueError, IndexError):
            return False
        if xr is None or yr is None:
            return False
        self._heatmap_range_updating = True
        try:
            self._plot.setXRange(xr[0], xr[1], padding=0)
            self._plot.setYRange(yr[0], yr[1], padding=0)
        finally:
            self._heatmap_range_updating = False
        self._sync_slice_to_heatmap_view()
        return True

    def _sync_slice_to_heatmap_view(self, *_args) -> None:
        """Re-clip the 1D slice to the heatmap's current view.

        Inspector ranges are applied to the map before the slice follows it.
        Skips chrome/layout so pan, wheel and Home can call this every tick.
        """
        if self._heatmap_range_updating or self._slice_view_syncing:
            return
        if self._slice_curve is None or self._matrix_disp is None:
            return
        self._slice_view_syncing = True
        try:
            self._slice._apply_slice(refresh_chrome=False)
        finally:
            self._slice_view_syncing = False

    def _apply_empty_state_range(self) -> None:
        """Pin the empty-map view to fixed non-negative defaults.

        Time / frequency / order are never negative, so the no-result map must
        not show pyqtgraph's default centred [-0.5, 0.5] range. Applied at
        construction and again on full_reset (file-close) from the SAME module
        constants so the two empty-state paths cannot drift. The slice plot's
        own empty state already defaults non-negative ([0,1]×[0,1]); only the
        main map needs the explicit override."""
        x0, x1 = _EMPTY_X_RANGE
        y0, y1 = _EMPTY_Y_RANGE
        self._plot.setXRange(float(x0), float(x1), padding=0)
        self._plot.setYRange(float(y0), float(y1), padding=0)

    # ------------------------------------------------------------------
    # empty hint (source/params selected, result cache not ready)
    # ------------------------------------------------------------------
    def refresh_theme(self):
        self._glw.setBackground(PLOT_COLORS["PLOT_BG"])
        recolor_axis_frame(self._plot)
        if getattr(self, "_slice_plot", None) is not None:
            recolor_axis_frame(self._slice_plot)
        if self._slice_curve is not None:
            recolor_curve(self._slice_curve, stored=FFT_CURVE_FALLBACK_COLOR)
            recolor_lines((self._slice_marker,), "PLOT_SLICE_MARKER")
            self._slice_marker.setHoverPen(
                pg.mkPen(PLOT_COLORS["PLOT_SLICE_MARKER_HOVER"], width=3),
            )
            if self._slice_marker.isVisible():
                slice_axis = self._y_label if self._slice_dir == "y" else self._x_label
                self._update_slice_hint(slice_axis, self._slice_marker.value())
        self._empty_hint.refresh_theme()
        self._stale_banner.refresh_theme()
        self._project_remarks()
        self._glw.update()

    def _store_empty_hint_state(self, item, text: str) -> None:
        self._empty_hint_item = item
        self._empty_hint_text = text

    def show_empty_hint(self, text: str) -> None:
        self._note_presentation_content_invalidated()
        self._cancel_presentation_paint_ack()
        self._empty_hint.show(text)

    def set_result_stale(self, stale: bool) -> None:
        """Say that the picture is from an earlier request. Colors stay exact."""
        if not (stale and self._has_result):
            self._stale_banner.clear()
        elif not self._stale_banner.text:
            self._stale_banner.show(STALE_TEXT)

    def is_result_stale(self) -> bool:
        return bool(self._stale_banner.text)

    def _reposition_stale_banner(self, *_args) -> None:
        self._stale_banner.reposition()

    def _reposition_empty_hint(self, *_args) -> None:
        self._empty_hint.reposition()

    def clear_empty_hint(self) -> None:
        self._empty_hint.clear()

    def reference_delta_since_last_render(self, new_reference: float) -> float | None:
        """Spec §8.3.1: dB-reference-change × manual colour levels.

        Returns ``20*log10(old/new)`` if this canvas's dB reference changed
        since ITS OWN last db-mode render, else ``None`` (no prior render on
        this canvas, or the reference did not actually change). Always
        stamps ``new_reference`` as the new tracked value, so a second call
        in the same render (or the next render with the same source) reports
        no further change.

        Callers use the returned delta to shift an already-tuned MANUAL
        z-window (``[floor, ceiling] -> [floor+delta, ceiling+delta]``) so it
        keeps tracking the shifted dB matrix instead of appearing to go
        black/blank; this method itself never touches any matrix or widget --
        it is a pure delta calculator (2026-06-21 clip red line: colour-scale
        state must stay display-only).
        """
        try:
            new_reference = float(new_reference)
        except (TypeError, ValueError):
            return None
        old_reference = self._last_db_reference
        self._last_db_reference = new_reference
        if old_reference is None or old_reference <= 0 or new_reference <= 0:
            return None
        if old_reference == new_reference:
            return None
        delta = 20.0 * math.log10(old_reference / new_reference)
        return delta if np.isfinite(delta) and delta != 0.0 else None

    # ------------------------------------------------------------------
    # main API (signature mirrors canvases.PlotCanvas.plot_or_update_heatmap)
    # ------------------------------------------------------------------
    def register_replot_callback(self, callback) -> None:
        """Register toolbar rebind / mouse-mode reapply after a heatmap plot."""
        if callable(callback) and callback not in self._replot_callbacks:
            self._replot_callbacks.append(callback)

    def _run_replot_callbacks(self) -> None:
        for callback in list(self._replot_callbacks):
            callback()

    def plot_or_update_heatmap(
        self, matrix, x_extent, y_extent, *,
        x_label='', y_label='', title='', cmap=DEFAULT_HEATMAP_CMAP, interp=None,
        cbar_label='Amplitude', amplitude_mode='amplitude',
        z_auto=True, z_floor=-30.0, z_ceiling=0.0,
        x_auto=True, x_min=0.0, x_max=0.0,
        y_auto=True, y_min=0.0, y_max=0.0,
        vmin=None, vmax=None,
        x_coords=None, y_coords=None,
        amplitude_label=None, z_unit_suffix=None,
        amplitude_valid_mask=None,
    ):
        notify_content_replacement(self)
        self._note_presentation_content_invalidated()
        self._cancel_presentation_paint_ack()
        self.clear_empty_hint()
        self._stale_banner.clear()
        # Reset any panel-driven slice ranges. plot_result re-sets them AFTER
        # this call from the FFT-vs-Time inspector knobs; direct callers (the
        # Order path) leave them None so the slice keeps following the live
        # heatmap view range.
        self._panel_time_range = None
        self._panel_freq_range = None
        self._panel_amp_range = None if z_auto else (float(z_floor), float(z_ceiling))
        # dB-reference-defaults Task 7 (spec §15 C2/C3): explicit label
        # context from the caller (FFT-time / Order mixins), stored so the
        # slice axis (_apply_slice / _apply_default_axis_labels) and the
        # readout/remark consumers (_readout_unit / _z_unit) can share the
        # SAME formatted string as the colorbar (cbar_label above). None
        # preserves the historical 'Amplitude (dB)' / 'dB' literal for
        # legacy direct callers that never pass these kwargs.
        self._amplitude_axis_label = amplitude_label
        self._z_unit_suffix = z_unit_suffix
        # Remember the axis labels + coordinate arrays so the slice can read
        # them (the slice plots amplitude against the OTHER axis). When coords
        # are not supplied they are derived from the extents + matrix shape in
        # _slice_coords (regular display grid).
        self._x_label = x_label or self._default_x_label
        self._y_label = y_label or self._default_y_label
        self._x_coords = (
            np.asarray(x_coords, dtype=float) if x_coords is not None else None)
        self._y_coords = (
            np.asarray(y_coords, dtype=float) if y_coords is not None else None)
        interp_mode = (
            DEFAULT_HEATMAP_INTERP if interp is None else str(interp).lower()
        )
        smooth = interp_mode in HEATMAP_SMOOTH_INTERP_MODES
        self._img.set_smooth_transform(smooth)
        if amplitude_mode_is_db(amplitude_mode):
            raise ValueError(
                "amplitude_db is not accepted by plot_or_update_heatmap. "
                "Convert to dB in the caller (plot_result / _render_order_on) "
                "and pass amplitude_mode='amplitude' with explicit vmin/vmax."
            )

        m = np.asarray(matrix, dtype=float)
        if m.ndim != 2:
            raise ValueError('heatmap matrix must have 2D shape')
        valid = np.isfinite(m)
        if amplitude_valid_mask is not None:
            mask = np.asarray(amplitude_valid_mask, dtype=bool)
            if mask.shape != m.shape:
                raise ValueError('amplitude_valid_mask must match matrix shape')
            valid &= mask
        self._matrix_amp_valid = valid

        # FFT-vs-Time already resolved its limits, including the all-invalid
        # placeholder. Avoid scanning and copying the same matrix again.
        if z_auto and (vmin is None or vmax is None):
            auto_vmin, auto_vmax = _finite_data_bounds(m) or (0.0, 1.0)
        if vmin is None:
            vmin = float(z_floor) if not z_auto else auto_vmin
        if vmax is None:
            vmax = float(z_ceiling) if not z_auto else auto_vmax

        x0, x1 = float(x_extent[0]), float(x_extent[1])
        y0, y1 = float(y_extent[0]), float(y_extent[1])

        self._cmap_name = _NamedColorMap(cmap).name
        cm = _resolve_colormap(self._cmap_name)
        self._img.setImage(m, autoLevels=False)
        self._img.setRect(QRectF(x0, y0, x1 - x0, y1 - y0))
        self._img.setColorMap(cm)

        self._ensure_colorbar(cm, cbar_label)

        # Never rewrite ColorBarItem.lo_prv/hi_prv (or the restore snapshot)
        # while a handle is down — that compounds the next mouse-move.
        applied_levels = False
        if not colorbar_interaction_active(self._cbar):
            self._img.setLevels((vmin, vmax))
            # Adaptive drag granularity: the default rounding=1 snaps
            # interactive level drags to whole units and enforces a minimum
            # 1-unit span — unusable for linear amplitudes < 1.
            self._cbar.rounding = max((float(vmax) - float(vmin)) / 1000.0, 1e-9)
            # ColorBarItem.setLevels in pg 0.14.0 does not emit
            # sigLevelsChanged (only user drags via _regionChanging do), but
            # block defensively so programmatic updates can never masquerade
            # as user drags if a future pg version changes that.
            self._cbar.blockSignals(True)
            self._cbar.setLevels((vmin, vmax))
            self._cbar.blockSignals(False)
            # Remember the render window so double-click-on-colorbar can restore it.
            self._rendered_levels = (float(vmin), float(vmax))
            applied_levels = True
        self._size_colorbar_value_axis()

        self._plot.setLabel('bottom', self._x_label)
        self._plot.setLabel('left', self._y_label)
        # Default projection: drop the previous view's title, grid and the
        # color-auto flag. User appearance is applied afterwards.
        self._title_override = None
        self._raw_title = title or ''
        self._apply_title_text()
        show_major_grid_left_bottom_only(self._plot, alpha=0.25)
        self._remember_color_policy(bool(z_auto))

        self._heatmap_range_updating = True
        try:
            if x_auto:
                self._plot.setXRange(x0, x1, padding=0)
            elif x_max > x_min:
                self._plot.setXRange(float(x_min), float(x_max), padding=0)
            if y_auto:
                self._plot.setYRange(y0, y1, padding=0)
            elif y_max > y_min:
                self._plot.setYRange(float(y_min), float(y_max), padding=0)
        finally:
            self._heatmap_range_updating = False

        # Remark labels embed the z value, so a replot must re-snap to the
        # new matrix. Intent stays; Qt items are a projection.
        self._drop_remark_projection()
        self._matrix_disp = m
        self._extents = (x0, x1, y0, y1)
        self._has_result = True
        self._reset_slice_quality_for_rebuild()
        # Emit after has_result / _matrix_disp so locked-split re-lock
        # (``_on_canvas_levels_rebased``) can merge both panes.
        if applied_levels:
            self.levels_rebased.emit()
        self.layout_geometry_changed.emit()
        self.manual_zoom_changed.emit(False)
        self._project_remarks()
        self._run_replot_callbacks()

    def has_result(self) -> bool:
        return self._has_result

    def has_plotted_result(self) -> bool:
        return self.has_result()

    def capture_quality_settled(self) -> bool:
        return not self.section_quality_pending()

    def capture_interaction_idle(self) -> bool:
        return not analysis_idle_timer_is_busy(self._slice_aa_idle_timer)

    def capture_cursor_facts(self):
        return False, None

    def capture_markup_revision(self) -> int:
        return int(self.markup_revision or 0)

    def iter_transient_overlay_items(self, *, section: str = "unknown"):
        yield from iter_axes_rubberband_items(self)

    def presentation_capture_facts(self):
        dual, geometry = self.capture_cursor_facts()
        return build_capture_facts(
            host_kind="fft_time" if self._with_slice else "order",
            visible_and_sized=widget_visible_and_sized(self),
            has_real_result=self.has_plotted_result(),
            quality_settled=self.capture_quality_settled(),
            interaction_idle=self.capture_interaction_idle(),
            cursor_dual=dual,
            cursor_geometry=geometry,
            markup_revision=self.capture_markup_revision(),
        )

    def full_reset(self, *, preserve_range: bool = False) -> None:
        """Clear the heatmap, colorbar, remarks and result state.

        File-close contract:         ``ChartStack.full_reset_all``
        (chart_stack.py:2336) calls ``full_reset()`` on every canvas —
        mirrors ``PlotCanvas.full_reset`` (canvases.py:655), which wiped
        the whole matplotlib figure. The colorbar is detached (not just
        hidden) so a stale color scale never outlives its data; the next
        ``plot_or_update_heatmap`` recreates it.
        """
        notify_history_reset(self)
        self._note_presentation_content_invalidated()
        self._cancel_presentation_paint_ack()
        self._manual_axes_clear_timer.stop()
        self._clear_pending_manual_axes()
        self._observed_main_viewport = None
        self.clear_empty_hint()
        self._stale_banner.clear()
        self.clear_remarks()
        self._overlay_source = None
        self._img.clear()
        if self._cbar is not None:
            # setImageItem(insert_in=...) nested the bar in the host
            # PlotItem's QGraphicsGridLayout; detach from layout AND
            # scene so no orphaned column remains.
            try:
                self._plot.layout.removeItem(self._cbar)
            except Exception:
                pass
            scene = self._cbar.scene()
            if scene is not None:
                scene.removeItem(self._cbar)
            self._cbar = None
        self._title_override = None
        self._raw_title = ''
        self._apply_title_text()
        self._z_color_auto = True
        self._cbar_drag_open = False
        self._rendered_levels = None
        self._color_window_policy = "bounds"
        self._matrix_disp = None
        self._matrix_amp_valid = None
        self._panel_time_range = None
        self._panel_freq_range = None
        self._panel_amp_range = None
        self._extents = None
        self._has_result = False
        # FFT-vs-Time slice state. Keep the persistent slice row / curve /
        # marker widgets (built once in __init__) so the GraphicsLayout
        # row is not orphaned; just blank them and drop the result + dB
        # cache so a stale slice never outlives its data.
        self._result = None
        self._db_cache = None
        self._last_db_reference = None
        self._last_manual_levels_shifted = None
        self._amplitude_axis_label = None
        self._z_unit_suffix = None
        self._x_coords = None
        self._y_coords = None
        self._slice.release_slice_quality_state()
        if self._slice_curve is not None:
            self._slice_curve.clear()
            self._apply_slice_amp_range(())
            _hide_plot_title(self._slice_plot)
            self._slice_marker.setVisible(False)
            if self._slice_panel is not None:
                self._slice_panel.show()
        if self._with_slice:
            self._ensure_colorbar(
                _resolve_colormap(self._cmap_name), 'Amplitude (dB)')
        if self.isVisible():
            self._apply_default_axis_labels()
        else:
            self._x_label = self._default_x_label
            self._y_label = self._default_y_label
        self.reset_split_layout_alignment()
        # File-close empty state: restore the fixed non-negative default range
        # (same constants as __init__) so the blank map never shows negative
        # time/freq/order ticks after the data is cleared.
        # A linked pane shares its ViewBox ranges with the surviving map.
        # Writing the empty defaults here would zoom that result as well.
        if not preserve_range:
            self._apply_empty_state_range()
        self.layout_geometry_changed.emit()

    def set_default_axis_labels(self, *, x_label: str | None = None,
                                y_label: str | None = None) -> None:
        """Configure labels used before the first render and after reset."""
        if x_label is not None:
            self._default_x_label = x_label
        if y_label is not None:
            self._default_y_label = y_label
        if not self._has_result and self.isVisible():
            self._apply_default_axis_labels()
        elif not self._has_result:
            self._x_label = self._default_x_label
            self._y_label = self._default_y_label

    def _current_amplitude_axis_label(self) -> str:
        """The slice's amplitude (left) axis text: the caller-supplied
        ``amplitude_label`` (spec §15 C2/C3 label context) when set, else the
        historical 'Amplitude (dB)' / 'Amplitude' literal so legacy callers
        that never pass the new kwarg see unchanged output."""
        if self._amplitude_axis_label is not None:
            return self._amplitude_axis_label
        return (
            'Amplitude (dB)'
            if amplitude_mode_is_db(self._amplitude_mode)
            else 'Amplitude'
        )
    def _apply_default_axis_labels(self) -> None:
        self._x_label = self._default_x_label
        self._y_label = self._default_y_label
        self._plot.setLabel('bottom', self._default_x_label)
        self._plot.setLabel('left', self._default_y_label)
        if self._slice_plot is not None:
            bottom = (self._default_x_label if self._slice_dir == 'y'
                      else self._default_y_label)
            self._slice_plot.setLabel('bottom', bottom)
            self._slice_plot.setLabel('left', self._current_amplitude_axis_label())

    def register_mouse_mode_controller(self, controller) -> None:
        self._mouse_mode_controller = controller

    def register_copy_image_handler(self, handler) -> None:
        self._copy_image_handler = handler

    def _plot_item_for_view_box(self, view_box):
        for plot in (self._plot, self._slice_plot):
            if plot is not None and plot.vb is view_box:
                return plot
        return self._plot

    def _redesign_context_menu_for_viewbox(self, view_box, menu) -> None:
        slice_vb = self._slice_plot.vb if self._slice_plot is not None else None
        y_fit = self._fit_slice_y_to_visible_x if view_box is slice_vb else None
        redesign_pg_context_menu(
            menu,
            self._plot_item_for_view_box(view_box),
            self._mouse_mode_controller,
            view_all_handler=self.reset_view_to_data_extents,
            y_autofit_handler=y_fit,
            copy_image_handler=self._copy_image_handler,
            allow_y_grid=True,
            # Plot Options hidden for now in the fft_time / order sections
            # (per request). Default is already False; set explicitly so the
            # intentional "off for now" reads clearly and is easy to flip back.
            keep_plot_options=False,
            view_box=view_box,
        )

    def _handle_wheel_dispatch(self, *, delta, modifiers, x_pos, y_pos,
                               view_box=None, scene_pos=None, axis=None):
        """Lock the wheel to one axis on the spectrogram, matching the line
        canvases and the footer hint (``Ctrl + 滚轮`` → X, ``Shift + 滚轮`` → Y).

        Without this the spectrogram fell back to pyqtgraph's default wheel
        (both axes at once, no Ctrl/Shift lock), so the chart-card footer's
        "Ctrl 缩放 X / Shift 缩放 Y" guidance was literally wrong on Order /
        FFT-vs-Time. Mirrors ``PgLineCanvas._handle_wheel_dispatch``: only the
        modifier-held wheel is consumed; a plain wheel returns False so the
        ViewBox keeps its native both-axis zoom. Applies to whichever viewbox
        was scrolled (the 2D map or, with_slice, the 1D slice subplot)."""
        step = 1 if delta > 0 else -1 if delta < 0 else 0
        if step == 0 or view_box is None:
            return False
        ctrl = bool(modifiers & Qt.ControlModifier)
        shift = bool(modifiers & Qt.ShiftModifier)
        if not (ctrl or shift):
            return False

        factor = 0.85 if step > 0 else 1.0 / 0.85
        try:
            x_range, y_range = view_box.viewRange()
            if ctrl:
                lo, hi = x_range
                center = float(x_pos) if np.isfinite(x_pos) else (lo + hi) / 2.0
                view_box.setXRange(
                    center - (center - lo) * factor,
                    center + (hi - center) * factor,
                    padding=0,
                )
            elif shift:
                lo, hi = y_range
                center = float(y_pos) if np.isfinite(y_pos) else (lo + hi) / 2.0
                view_box.setYRange(
                    center - (center - lo) * factor,
                    center + (hi - center) * factor,
                    padding=0,
                )
        except Exception:
            return False
        self.disable_interactive_quality()
        self.schedule_idle_quality()
        if view_box is self._plot.vb:
            self.manual_zoom_changed.emit(True)
            self._emit_viewport_intent(axes=('x',) if ctrl else ('y',))
        self.layout_geometry_changed.emit()
        return True

    def set_tick_density(self, x, y) -> None:
        """Apply inspector tick density.

        ``x``/``y`` are approximate tick COUNTS from
        ``inspector.top.tick_density()`` (spinboxes: x 3-30 default 10,
        y 3-20 default 10) — the same integers the mpl canvases fed into
        ``MaxNLocator(nbins=...)`` — NOT pg density factors. They are
        converted to native ``AxisItem.setTickDensity`` factors here,
        the same mechanism TimeDomainCanvasPG uses (tick_density.py).
        """
        try:
            x_n = max(3, int(x))
            y_n = max(3, int(y))
        except (TypeError, ValueError):
            return
        x_d, y_d = _tick_counts_to_density(x_n, y_n)
        self._bottom_tick_target = x_n
        self._bottom_tick_density = x_d
        self._refresh_bottom_x_ticks()
        left_axes = [self._axis_left]
        # The FFT-vs-Time frequency/amplitude slice subplot (with_slice=True)
        # carries its own bottom/left axes that the main-plot pair above never
        # touched, so the tick control must reach the slice too. Bottom X axes
        # use target-count ticks when the widget has realized geometry; left/Y
        # axes keep pyqtgraph density behavior.
        if self._with_slice and self._slice_plot is not None:
            left_axes.append(self._slice_plot.getAxis('left'))
        for axis in left_axes:
            _apply_axis_tick_density(axis, y_d)
        self.layout_geometry_changed.emit()

    def _chart_options_target_label(self) -> str:
        """Product name of this heatmap, from labels the canvas already owns.

        Order sets the Y label/button to 阶次; FFT vs Time keeps 频率.
        There is no section-name lookup here.
        """
        y_button = str(getattr(self, "_slice_y_btn_label", "") or "")
        y_default = str(getattr(self, "_default_y_label", "") or "")
        y_live = str(getattr(self, "_y_label", "") or "")
        pieces = (y_button, y_default, y_live)
        if any("阶次" in item or item.strip().lower() == "order" for item in pieces):
            return "阶次热图"
        joined = " ".join(pieces).lower()
        if "频率" in y_button or "frequency" in joined:
            return "FFT vs Time 热图"
        return "热图"

    def open_chart_options_dialog(self, parent=None, *, color_policy_restore_callback=None):
        """Open coordinate/color-scale options for the main heatmap."""
        from mf4_analyzer.ui import _axis_interaction

        handle = _HeatmapAxisHandle(self)
        target = self._chart_options_target_label()
        handle._chart_options_target = target
        self._chart_options_target = target
        target_parent = parent if parent is not None else self.window()
        kwargs = {}
        if color_policy_restore_callback is not None:
            kwargs['color_policy_restore_callback'] = color_policy_restore_callback
        return bool(_axis_interaction.edit_chart_options_dialog(
            target_parent, handle, **kwargs))

    def _refresh_bottom_x_ticks(self, *_args) -> None:
        if self._aligning_bottom_ticks:
            return
        if self._bottom_tick_target is None or self._bottom_tick_density is None:
            return
        bottom_pairs = [(self._axis_bottom, self._plot.vb)]
        if self._with_slice and self._slice_plot is not None:
            bottom_pairs.append((
                self._slice_plot.getAxis('bottom'),
                self._slice_plot.vb,
            ))
        for axis, view_box in bottom_pairs:
            if not _apply_target_bottom_ticks(
                axis, view_box, self._bottom_tick_target, self
            ):
                _apply_axis_tick_density(axis, self._bottom_tick_density)

    def get_data_x_union(self):
        """Return ``(lo, hi)`` spanning plotted X data, or None when empty.

        Same contract as ``PgTimedomainCanvas.get_data_x_union``: the raw
        extent of what is currently drawn (heatmap ``_extents`` X), with no
        view padding. Used by「全部」/ Home framing helpers.
        """
        if self._extents is None:
            return None
        x0, x1 = float(self._extents[0]), float(self._extents[1])
        if not (np.isfinite(x0) and np.isfinite(x1)) or x1 <= x0:
            return None
        return x0, x1

    def reset_view_to_data_extents(self) -> None:
        """Toolbar Home helper: restore the view to the full data extents.

        ``PgNavigationToolbar.home`` (chart_stack.py:719) prefers a canvas
        ``reset_view_to_data_extents`` and otherwise falls back to a
        ``axes_list``/``_channel_lines`` walk that the heatmap canvas has
        no surface for — so without this method the Home button is inert on
        the order map (measured: a zoomed view was unchanged by home()).
        Native pg pan/wheel-zoom and the ViewBox "View All" still work; this
        wires the most discoverable reset affordance (the toolbar Home
        button) to the same full-extent restore. Falls back to pg's
        ``autoRange`` when no result has been plotted yet.

        The image ``setRect`` (plot_or_update_heatmap) spans EXACTLY
        ``[x0,x1]x[y0,y1]``, and the initial render fills the ViewBox with
        ``setXRange(x0,x1,padding=0)`` / ``setYRange(y0,y1,padding=0)`` so
        the image meets the frame flush. Home must reproduce that flush
        edge: the shared ``_visual_padded_bounds`` 1.5%/side breathing room
        (which line-plot resets on a white background need to avoid pressing
        the frame) would over-expand the ViewBox past the image rect and
        expose the white ViewBox background as a margin band on a heatmap.
        So reset to the raw extents here, mirroring the initial render.
        """
        if self._extents is None:
            # No result yet: pg's autoRange() with no image item recenters on
            # the origin → negative range (X=[-15,15], Y=[-500,500]), which both
            # the toolbar Home and the right-click "查看全部" would then show as
            # negative time/freq/order ticks. Restore the SAME non-negative
            # empty default used by __init__/full_reset so the blank map stays
            # consistent on reset.
            self._apply_empty_state_range()
            self.manual_zoom_changed.emit(False)
            return
        x0, x1, y0, y1 = self._extents
        self._heatmap_range_updating = True
        try:
            self._plot.setXRange(x0, x1, padding=0)
            self._plot.setYRange(y0, y1, padding=0)
        finally:
            self._heatmap_range_updating = False
        self._sync_slice_to_heatmap_view()
        self.manual_zoom_changed.emit(False)
        self._emit_viewport_intent(action='home')

    # ------------------------------------------------------------------
    # FFT-vs-Time: spectrogram render + frequency slice (with_slice=True)
    # ------------------------------------------------------------------
    def _result_db_token(self, result):
        """Return a stable hashable token identifying ``result`` for the dB
        memo. Stamps a process-wide monotonic ``_pg_db_epoch`` on first sight so
        the token travels across canvases and AnalysisResultCache eviction
        and never collides via id() reuse. Falls back to id() for exotic
        results that reject attribute assignment (never in practice)."""
        token = getattr(result, '_pg_db_epoch', None)
        if token is None:
            token = next(_RESULT_DB_EPOCHS)
            try:
                result._pg_db_epoch = token
            except (AttributeError, TypeError):
                return ('id', id(result))
        return ('epoch', token)

    def has_spectrogram_db_cache(self, result, reference):
        return (self._db_cache is not None
                and self._db_cache[0] == (self._result_db_token(result), float(reference)))

    def discard_unused_spectrogram_db_cache(self) -> bool:
        if self._db_cache is None or self._db_cache[1] is self._matrix_disp:
            return False
        self._db_cache = None
        return True

    def plot_result(
        self, result, *, amplitude_mode='amplitude_db', cmap=DEFAULT_HEATMAP_CMAP,
        z_auto=False, z_floor=-80.0, z_ceiling=0.0, freq_range=None,
        x_auto=True, x_min=0.0, x_max=0.0,
        y_auto=True, y_min=0.0, y_max=0.0,
        interp=DEFAULT_HEATMAP_INTERP, db_reference=1.0,
        amplitude_label=None, colorbar_label=None, z_unit_suffix=None,
        levels_are_resolved=False,
    ):
        """Render a ``SpectrogramResult`` as a 2D heatmap + frequency slice.

        Signature mirrors ``SpectrogramCanvas.plot_result``
        (canvases.py:1722) and the ``MainWindow._render_fft_time`` call
        site (main_window.py:2825). ``result.amplitude`` is shape
        ``(freq_bins, frames)`` → rows are frequency (Y), columns are
        time (X).

        ``levels_are_resolved=True`` applies the supplied manual window exactly;
        the owner has already resolved its reference basis. The default retains
        standalone canvas reference-change behavior.

        ``db_reference`` is a DISPLAY-only kwarg (NOT a field on
        ``result.params``): it is the dB normalisation reference the caller
        reads from the inspector at render time, so changing it re-renders
        without a recompute. dB conversion is done HERE (memoized via
        ``self._db_cache``, keyed ``(self._result_db_token(result),
        db_reference)`` — a monotonic epoch token stamped on each result,
        NOT ``id(result)``, so the memo never returns a stale matrix after an
        ``AnalysisResultCache`` eviction frees + reuses an id()), and the
        already-converted
        display matrix is handed to ``plot_or_update_heatmap`` with
        ``amplitude_mode='amplitude'`` plus explicit ``vmin``/``vmax`` so
        the heatmap's internal dB/auto branch never re-derives the
        levels. The explicit ``vmin``/``vmax`` survive because the linear
        branch of ``plot_or_update_heatmap`` only fills them from
        nanmin/nanmax when they are ``None``.

        ``amplitude_label`` / ``colorbar_label`` / ``z_unit_suffix`` are the
        explicit label context (spec §15 C2, Task 7): when the caller (the
        FFT-vs-Time mixin) supplies them, the colorbar, slice amplitude axis
        and readout/remark ALL show the same formatted ``dB[A] re ...``
        text. Omitting them (``None``) reproduces the historical inline
        ``f"Amplitude{unit} (dB re {db_ref:g})"`` colorbar text and the bare
        ``'Amplitude (dB)'`` slice label, so existing direct callers/tests
        that never pass the new kwargs see unchanged output. A MANUAL
        (``z_auto=False``) z-window is shifted by ``delta =
        20*log10(old_ref/new_ref)`` whenever this canvas's dB reference
        changes between renders (spec §8.3.1) — the shift only ever moves
        the display LEVELS, never the stored matrix.
        """
        self._note_presentation_content_invalidated()
        self._cancel_presentation_paint_ack()
        raw = np.asarray(result.amplitude)
        frequencies = np.asarray(result.frequencies, dtype=float)
        times = np.asarray(result.times, dtype=float)
        if frequencies.ndim != 1 or times.ndim != 1 or raw.shape != (frequencies.size, times.size):
            raise ValueError('spectrogram coordinates and amplitude shape must match')
        finite_freq = frequencies[np.isfinite(frequencies)]
        if raw.size == 0 or finite_freq.size == 0 or not np.any(np.isfinite(times)):
            self.full_reset()
            self.show_empty_hint('没有可显示的分析结果')
            return
        self._result = result
        # Pin the amplitude mode so annotation/slice labels read the value as
        # 'dB' (not the channel unit) in dB mode, and the slice y-label
        # switches accordingly — parity with SpectrogramCanvas
        # (canvases.py:1762, 1879, 1942, 2028).
        self._amplitude_mode = amplitude_mode
        unit = f" ({result.unit})" if result.unit else ""
        # db_reference is DISPLAY-only: it arrives as a kwarg (sourced from the
        # inspector at render time), NOT from result.params — SpectrogramParams
        # no longer carries it, so changing it never invalidates the compute
        # cache key.
        db_ref = float(db_reference)
        if amplitude_mode_is_db(amplitude_mode):
            key = (self._result_db_token(result), db_ref)
            if self._db_cache is None or self._db_cache[0] != key:
                from ...signal.spectrogram import SpectrogramAnalyzer
                self._db_cache = (key, SpectrogramAnalyzer.amplitude_to_db(
                    result.amplitude, db_ref))
            m = self._db_cache[1]
            # Do NOT clip the matrix to [z_floor, z_ceiling] in manual mode.
            # The display LEVELS (vmin/vmax below) clamp the COLOURS, while the
            # stored matrix must stay full-range so a colorbar drag — which only
            # changes display levels, not the stored data — can remap it without
            # a recompute.  Clipping baked the colour window into the data:
            # computing at e.g. [27, 67] when the data lived in [-47, 6]
            # flattened the whole matrix to 27, and a later drag to [-33, 6.72]
            # could not recover any detail (the user's all-black → all-red →
            # must-recompute report). Slice and annotation read _matrix_disp too,
            # so an unclipped matrix also makes them show the true dB values.
            #
            # Spec §8.3.1: diff THIS render's reference against the last one
            # this canvas actually used, so a manual window can be shifted by
            # the same delta as the (unclipped) matrix below.
            if levels_are_resolved:
                # The owner has a View/pane basis; another canvas frame is not
                # part of this request. Track only for standalone compatibility.
                self._last_db_reference = db_ref
                reference_delta = None
            else:
                reference_delta = self.reference_delta_since_last_render(db_ref)
            if z_auto:
                # Use a fixed SPAN anchored at a robust high-percentile
                # ceiling so the auto window is expressed in *absolute* dB —
                # matching the manual-mode semantics of z_floor/z_ceiling.
                # This eliminates the 30-40 dB jump that occurred when the old
                # code used z_floor/z_ceiling as *peak offsets* while the
                # manual path treated them as absolute values.
                #
                # Floor is the percentile minus _AUTO_SPAN_DB. Ceiling is that
                # percentile plus _AUTO_CEILING_HEADROOM_DB, capped at the
                # finite max. A lone transient still saturates instead of
                # burying the bulk; a ridge within the headroom stays on the
                # scale. Neither number is read from the spin widgets.
                # Auto levels re-derive from the new matrix — no
                # reference-delta shift (spec §8.3.1: "自动色阶不需处理").
                window = _auto_db_window(m)
                if window is None:
                    # All-non-finite matrix: keep a display placeholder (B5).
                    # Callers re-read _automatic_color_window(), which is None
                    # for this matrix, and skip spin write-back.
                    vmin, vmax = 0.0, 1.0
                else:
                    vmin, vmax = window
                self._last_manual_levels_shifted = None
            else:
                vmin, vmax = float(z_floor), float(z_ceiling)
                if reference_delta is not None:
                    # An already-tuned MANUAL window must track the SAME
                    # shift as the (unclipped) matrix, else the map goes
                    # black/blank when the effective reference changes.
                    vmin, vmax = vmin + reference_delta, vmax + reference_delta
                    self._last_manual_levels_shifted = (vmin, vmax)
                else:
                    self._last_manual_levels_shifted = None
            cbar = (
                colorbar_label if colorbar_label is not None
                else f"Amplitude{unit} (dB re {db_ref:g})"
            )
        else:
            m = result.amplitude
            if not z_auto:
                vmin, vmax = float(z_floor), float(z_ceiling)
            else:
                bounds = _finite_data_bounds(m)
                if bounds is None:
                    vmin, vmax = 0.0, 1.0
                else:
                    vmin, vmax = bounds
            self._last_manual_levels_shifted = None
            cbar = colorbar_label if colorbar_label is not None else f"Amplitude{unit}"

        y_lo = float(finite_freq.min())
        y_hi = float(finite_freq.max())
        if freq_range is not None:
            # freq_range controls the Y axis only; (lo, hi) with hi<=lo or
            # hi<=0 falls back to the Nyquist bin (parity with
            # SpectrogramCanvas.plot_result, canvases.py:1808-1811).
            lo, hi = float(freq_range[0]), float(freq_range[1])
            if hi <= 0 or hi <= lo:
                hi = y_hi
            y_auto, y_min, y_max = False, lo, hi

        # amplitude is (freq_bins, frames) → rows=freq(Y), cols=time(X).
        # amplitude_mode='amplitude' here: dB conversion already done
        # above, so vmin/vmax pass through untouched (the dB branch would
        # re-clip and could re-derive levels).
        self.plot_or_update_heatmap(
            matrix=m,
            x_extent=time_axis_display_extent(
                result.times,
                params=result.params,
                metadata=getattr(result, 'metadata', None),
                fallback=(float(result.times[0]), float(result.times[-1])),
            ),
            y_extent=(y_lo, y_hi),
            x_label='Time (s)', y_label='Frequency (Hz)',
            title=f'FFT vs Time - {result.channel_name}',
            cmap=cmap, cbar_label=cbar,
            amplitude_mode='amplitude',  # conversion already done above
            interp=interp,
            z_auto=True, vmin=vmin, vmax=vmax,
            x_auto=x_auto, x_min=x_min, x_max=x_max,
            y_auto=y_auto, y_min=y_min, y_max=y_max,
            x_coords=result.times, y_coords=result.frequencies,
            amplitude_label=amplitude_label, z_unit_suffix=z_unit_suffix,
            amplitude_valid_mask=(np.isfinite(result.amplitude) & (result.amplitude > 0)
                                  if amplitude_mode_is_db(amplitude_mode)
                                  else np.isfinite(result.amplitude)),
        )
        # plot_or_update_heatmap is called with z_auto=True because vmin/vmax
        # are already resolved. The product flag is this method's z_auto.
        self._remember_color_policy(bool(z_auto))
        # plot_or_update_heatmap stores the matrix it was handed (the
        # display matrix) in self._matrix_disp; re-pin it explicitly so
        # the slice and remarks read the same display-space values.
        self._matrix_disp = m
        # Bind the slice axes to the inspector knobs (display-only). The X axis
        # is TIME (panel x_*), the Y axis is FREQUENCY/ORDER (panel freq_range,
        # carried through y_* after the freq_range block above). A None means
        # "auto" → the slice falls back to the live heatmap view range.
        #   slice dir 'y' (curve vs time)      → horizontal axis = time range
        #   slice dir 'x' (curve vs frequency) → horizontal axis = freq range
        # plot_or_update_heatmap reset these to None just above, so set them
        # only when the corresponding axis is manual.
        self._panel_time_range = (
            None if x_auto else (float(x_min), float(x_max)))
        self._panel_freq_range = (
            None if y_auto else (float(y_min), float(y_max)))
        # Amplitude axis: manual z (z_auto=False) clamps the slice's amplitude
        # axis to [z_floor, z_ceiling] — same window as the colorbar. z_auto
        # leaves it None so the slice auto-fits the (freq-range-clipped) data.
        self._panel_amp_range = (
            None if z_auto else (float(vmin), float(vmax)))
        if self._slice_curve is not None and len(result.times):
            self._seed_slice()
        self.layout_geometry_changed.emit()

    # ------------------------------------------------------------------
    # slice (X / Y direction)
    # ------------------------------------------------------------------
    def _slice_coords(self):
        return self._slice._slice_coords()

    def _seed_slice(self):
        return self._slice._seed_slice()

    def set_slice_direction(self, direction: str) -> None:
        self._note_presentation_content_invalidated()
        self._cancel_presentation_paint_ack()
        return self._slice.set_slice_direction(direction)

    def select_time_index(self, idx: int) -> None:
        self._note_presentation_content_invalidated()
        self._cancel_presentation_paint_ack()
        return self._slice.select_time_index(idx)

    def _main_view_range(self, axis: str):
        """Return the actual applied main viewport, including empty windows."""
        if self._extents is None:
            return None
        axis_index = 1 if axis == 'y' else 0
        lo, hi = self._plot.vb.viewRange()[axis_index]
        return tuple(sorted((float(lo), float(hi))))

    @staticmethod
    def _slice_visible_mask(coords, lo: float, hi: float):
        return _SliceStrip._slice_visible_mask(coords, lo, hi)

    def _set_slice_x_range(self, lo: float, hi: float, values) -> None:
        return self._slice._set_slice_x_range(lo, hi, values)

    def _slice_axis_range(self, panel_range, view_axis: str, coords):
        return self._slice._slice_axis_range(panel_range, view_axis, coords)

    def _apply_slice_amp_range(self, values) -> None:
        return self._slice._apply_slice_amp_range(values)

    def _fit_slice_y_to_visible_x(self) -> None:
        return self._slice.fit_y_to_visible_x()

    def _apply_slice(self) -> None:
        return self._slice._apply_slice()

    def _on_slice_marker_dragged(self, *_args) -> None:
        self._note_presentation_content_invalidated()
        self._cancel_presentation_paint_ack()
        return self._slice._on_slice_marker_dragged(*_args)

    @staticmethod
    def _short_axis_label(label: str):
        """Split an axis label like 'Time (s)' / 'Frequency (Hz)' / 'Order'
        into a short prefix ('Time' / 'Freq' / 'Order') and a unit ('s' / 'Hz'
        / '')."""
        raw = (label or '').strip()
        if '(' in raw:
            name = raw.split('(', 1)[0].strip()
            unit = raw.split('(', 1)[1].split(')', 1)[0].strip()
        else:
            name, unit = raw, ''
        abbr = {
            'Frequency': 'Freq', 'frequency': 'Freq', '频率': 'Freq',
            'Time': 'Time', '时间': 'Time',
            'Order': 'Order', '阶次': 'Order',
        }.get(name, name)
        return (abbr or 'X'), unit

    def _update_slice_hint(self, label: str, value: float) -> None:
        return self._slice._update_slice_hint(label, value)

    def _select_slice_at(self, x: float, y: float) -> None:
        self._note_presentation_content_invalidated()
        self._cancel_presentation_paint_ack()
        return self._slice._select_slice_at(x, y)

    def set_slice_button_labels(self, x_label: str, y_label: str) -> None:
        return self._slice.set_slice_button_labels(x_label, y_label)

    def _align_slice_to_main(self) -> None:
        return self._slice._align_slice_to_main()

    def _position_slice_panel(self) -> None:
        return self._slice._position_slice_panel()

    def _split_top_plot(self):
        return self._plot

    def _split_bottom_plot(self):
        return self._slice_plot

    def _set_bottom_collapsed(self, collapsed: bool) -> None:
        if not self._split_is_ready():
            return
        collapsed = bool(collapsed)
        if collapsed == bool(getattr(self, "_bottom_collapsed", False)):
            return
        self._note_presentation_content_invalidated()
        self._cancel_presentation_paint_ack()
        super()._set_bottom_collapsed(collapsed)

    def _after_split_collapse_changed(self) -> None:
        if self._slice_panel is not None:
            self._slice_panel.setVisible(not self._bottom_collapsed)
        if not self._bottom_collapsed:
            self._align_slice_to_main()
            self._position_slice_panel()

    def _after_split_height_changed(self) -> None:
        self._position_slice_panel()

    def _after_split_drag_finished(self) -> bool:
        # Single pane self-aligns; in split mode the page owns alignment, so
        # the shared layout_geometry_changed signal asks the page to align it.
        if not self._split_aligned:
            self._align_slice_to_main()
            self._position_slice_panel()
        return True

    def _after_split_reset(self) -> None:
        if not self._split_aligned:
            self._align_slice_to_main()
            self._position_slice_panel()

    def resizeEvent(self, event):
        self._cancel_presentation_paint_ack()
        with analysis_resize_quality(
            self, event, populated=self._has_result and self._slice_curve is not None,
            held=self._slice._slice_discrete_quality_hold is not None,
        ):
            super().resizeEvent(event)
            # AnalysisSectionPage owns slice alignment and shared split reserve.
            self._position_slice_panel()
            self._position_collapse_ctrl()
            self._refresh_bottom_x_ticks()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.FontChange, QEvent.StyleChange):
            self._position_slice_panel()

    def hideEvent(self, event):
        self._cancel_presentation_paint_ack()
        super().hideEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        if not self._has_result:
            self._apply_default_axis_labels()
        self._align_slice_to_main()
        self._position_slice_panel()
        self._position_collapse_ctrl()
        self._refresh_bottom_x_ticks()
        # First-show left-axis unification: on the FIRST entry the eager
        # alignment above runs before the on-screen GraphicsLayout geometry /
        # tick-label widths are realized, so _unify_stacked_left_axes measures
        # stale (equal) widths and no-ops — the wide main Y axis ("0–1000") and
        # the narrow slice Y axis ("0.8") then settle to DIFFERENT natural
        # widths with nothing re-unifying them, leaving the slice's left edge
        # off the map's until a later layout_geometry_changed (collapse/expand)
        # re-runs the page sync against realized geometry. Defer a re-alignment
        # to AFTER the first paint/realize so it measures real widths.
        if self._slice_plot is not None:
            QTimer.singleShot(0, self._deferred_first_show_align)

    def _deferred_first_show_align(self) -> None:
        """Re-run left-axis/slice alignment after the first paint realizes the
        GraphicsLayout geometry (scheduled from showEvent via singleShot(0)).

        Split-pane-safe: it does NOT unconditionally call
        reset_split_layout_alignment (which sets _split_aligned=False and would
        fight the page's apply_split_layout_alignment in compare/split mode).
        Instead it always re-emits layout_geometry_changed so the owning
        AnalysisSectionPage re-runs its single/split-aware sync against the now-
        realized geometry; and ONLY for the page-less single-pane case (not
        already split-aligned, slice not collapsed) does it also self-align
        directly so a standalone canvas still unifies its left edges. Both
        reset_split_layout_alignment and _unify_stacked_left_axes do NOT emit
        layout_geometry_changed, so the emit chain terminates (no loop)."""
        if self._slice_plot is None:
            return
        # Always notify the page (if any) to re-sync against realized geometry.
        self.layout_geometry_changed.emit()
        # Page-less single-pane fallback: self-align so a standalone canvas
        # (no AnalysisSectionPage driving alignment) unifies its left edges.
        if not self._split_aligned and not self._bottom_collapsed:
            self.reset_split_layout_alignment()

    # ------------------------------------------------------------------
    # split-pane layout alignment
    # ------------------------------------------------------------------
    def recommended_split_title_width(self) -> float:
        """Conservative title width that cannot widen a split pane's scene.

        Long per-channel titles otherwise increase the PlotItem's minimum
        width beyond the viewport, making side-by-side panes drift even when
        their outer QSplitter slots are equal.
        """
        viewport_w = 0.0
        try:
            viewport_w = float(self._glw.viewport().width())
        except Exception:
            viewport_w = float(self._glw.width())
        return max(120.0, viewport_w - 160.0)

    def _release_split_right_spacers(self) -> None:
        self._set_slice_right_spacer(None)

    def _release_split_titles(self) -> None:
        align_title_rows([self._plot])

    def reset_split_layout_alignment(self) -> None:
        """Single-pane path, with the slice's own follow-up geometry.

        Overridden rather than inherited for two reasons. The ``_split_aligned``
        flag is heatmap-only -- it tells the ``_after_split_*`` divider hooks
        that the page owns alignment right now, and the line canvas overrides
        none of them. And order matters here: unify the left axes FIRST (that
        shifts each plot's left edge), then pull the slice's RIGHT edge in to
        the heatmap's, then re-place the info panel in the freed column.

        A collapsed heatmap has no slice to position. Keep the same
        numeric column on its main plot as on the expanded pair.
        """
        # The spacer release and re-pin emit multiple synchronous sigResized
        # signals at transient widths. Fit both axes at the final width before
        # returning, so the first natural paint sees the settled tick labels.
        was_aligning = self._aligning_bottom_ticks
        self._aligning_bottom_ticks = True
        try:
            self._split_aligned = False
            if self._slice_plot is not None:
                self._slice._set_slice_readout_column(self._slice._readout_column_width)
            self.prepare_split_layout_alignment(None)
            if not getattr(self, '_bottom_collapsed', False):
                self._unify_stacked_left_axes()
                self._align_slice_to_main()
                self._position_slice_panel()
            elif self._slice_plot is not None:
                self._axis_left.setWidth(self._stacked_left_width())
                self._activate_graphics_layout()
        finally:
            self._aligning_bottom_ticks = was_aligning
        self._refresh_bottom_x_ticks()

    def heatmap_layout_metrics(self) -> dict:
        bottom_heights = []
        for axis in self._alignment_bottom_axes():
            try:
                bottom_heights.append(float(axis.height()))
            except Exception:
                pass
        metrics = {
            'left_axis_width': self._stacked_left_width(),
            'colorbar_axis_width': self._colorbar_axis_width(),
            'slice_readout_column_width': self._slice._readout_column_width,
            'main_bottom_axis_height': (
                bottom_heights[0] if bottom_heights else 0.0
            ),
            'slice_bottom_axis_height': (
                bottom_heights[1] if len(bottom_heights) > 1 else 0.0
            ),
            'slice_right_reserve': 0.0,
        }
        if self._slice_plot is not None:
            try:
                main_rect = self._plot.vb.sceneBoundingRect()
                slice_rect = self._slice_plot.vb.sceneBoundingRect()
                metrics['slice_right_reserve'] = max(
                    0.0, float(slice_rect.right() - main_rect.right())
                )
            except Exception:
                pass
        return metrics

    def _ensure_colorbar(self, cm: pg.ColorMap, cbar_label: str):
        if self._cbar is None:
            self._img.setColorMap(cm)
            self._img.setLevels((-70.0, -20.0))
            self._cbar = pg.ColorBarItem(
                colorMap=cm, interactive=True, label=cbar_label,
                colorMapMenu=False,
            )
            self._cbar.setImageItem(self._img, insert_in=self._plot)
            self._cbar.sigLevelsChanged.connect(self._on_cbar_levels)
            self._cbar.sigLevelsChangeFinished.connect(self._on_cbar_levels_finished)
            self._cbar.blockSignals(True)
            self._cbar.setLevels((-70.0, -20.0))
            self._cbar.blockSignals(False)
        else:
            self._cbar.setColorMap(cm)
            self._cbar.getAxis('left').setLabel(cbar_label)
        _apply_pg_axis_font(self._cbar.getAxis('left'))
        _apply_pg_axis_font(self._cbar.getAxis('right'))
        for side in ('left', 'right'):
            self._cbar.getAxis(side).setStyle(maxTickLevel=0)
        self._size_colorbar_value_axis()
        return self._cbar

    def apply_split_layout_alignment(
        self, *,
        left_axis_width: float,
        main_bottom_axis_height: float | None = None,
        slice_bottom_axis_height: float | None = None,
        slice_right_reserve: float | None = None,
        colorbar_axis_width: float | None = None,
        slice_readout_column_width: float | None = None,
    ) -> None:
        self._split_aligned = True
        if slice_readout_column_width and self._slice_plot is not None:
            self._slice._set_slice_readout_column(slice_readout_column_width)
        if colorbar_axis_width is not None and self._cbar is not None:
            self._cbar.axis.setWidth(float(colorbar_axis_width))
            activate_item_layouts((self._cbar,))
        self._pin_split_left_axes(left_axis_width)
        self._pin_split_bottom_heights((
            (self._plot, main_bottom_axis_height),
            (self._slice_plot, slice_bottom_axis_height),
        ))
        if slice_right_reserve is not None:
            self._set_slice_right_spacer(float(slice_right_reserve))
        self._activate_graphics_layout()
        if slice_right_reserve is not None:
            self._position_slice_panel()

    def _alignment_left_axes(self):
        axes = [self._plot.getAxis('left')]
        if self._slice_plot is not None:
            axes.append(self._slice_plot.getAxis('left'))
        return axes

    def _alignment_bottom_axes(self):
        axes = [self._plot.getAxis('bottom')]
        if self._slice_plot is not None:
            axes.append(self._slice_plot.getAxis('bottom'))
        return axes

    def _set_slice_right_spacer(self, width: float | None) -> None:
        return self._slice._set_slice_right_spacer(width)

    def _apply_title_text(self) -> None:
        title = self._title_override
        if isinstance(title, str) and title.strip():
            self._plot.setTitle(title)
            return
        _collapse_plot_title(self._plot)

    def _remember_color_policy(self, z_auto: bool) -> None:
        self._z_color_auto = bool(z_auto)
        self._color_window_policy = (
            "db" if amplitude_mode_is_db(self._amplitude_mode) else "bounds"
        )

    def _automatic_color_window(self):
        matrix = self._matrix_disp
        if matrix is None:
            return None
        if self._color_window_policy == "db":
            return _auto_db_window(matrix)
        return _finite_data_bounds(matrix)

    def _install_color_levels(self, lo: float, hi: float) -> bool:
        """Write image and colorbar levels. Do not emit ``levels_changed``."""
        if colorbar_interaction_active(self._cbar):
            return False
        self._note_presentation_content_invalidated()
        self._cancel_presentation_paint_ack()
        self._img.setLevels((float(lo), float(hi)))
        if self._cbar is not None:
            self._cbar.rounding = max((float(hi) - float(lo)) / 1000.0, 1e-9)
            self._cbar.blockSignals(True)
            self._cbar.setLevels((float(lo), float(hi)))
            self._cbar.blockSignals(False)
        self.layout_geometry_changed.emit()
        self._size_colorbar_value_axis()
        return True

    def _mark_color_levels_manual(self, lo: float, hi: float) -> None:
        self._z_color_auto = False
        self._panel_amp_range = (float(lo), float(hi))
        self._sync_slice_to_color_policy()

    def _sync_slice_to_color_policy(self) -> None:
        if self._slice_curve is None:
            return
        if self._panel_amp_range is not None:
            self._apply_slice_amp_range(())
            return
        if self._matrix_disp is not None:
            self._apply_slice()

    def project_color_levels(
        self, auto: bool, lo: float, hi: float, *, reset_baseline: bool = False,
    ) -> bool:
        """Install a resolved window silently, preserving active drag origins.

        Unlike apply_color_policy, this never derives another automatic window
        or emits user intent. The transaction owner supplies final group levels.
        A completed render can publish that final group window as the double-click
        reset baseline; ordinary user edits retain the previous render baseline.
        """
        legal = _legal_color_levels(lo, hi)
        if legal is None or not self._install_color_levels(*legal):
            return False
        if reset_baseline:
            self._rendered_levels = legal
        self._z_color_auto = bool(auto)
        # A projected union is presentation only. The natural window stays
        # _automatic_color_window() of the current matrix.
        self._panel_amp_range = None if auto else legal
        self._sync_slice_to_color_policy()
        return True

    def apply_color_policy(self, auto: bool, lo: float, hi: float) -> None:
        """Apply Z auto or a manual window and emit ``color_policy_committed``.

        Auto reuses the same dB percentile window or finite-data bounds the
        last plot path used. Illegal manual ranges keep the previous levels
        and do not emit.
        """
        auto = bool(auto)
        if auto:
            window = self._automatic_color_window()
            if window is None:
                window = (0.0, 1.0)
            lo, hi = float(window[0]), float(window[1])
        else:
            legal = _legal_color_levels(lo, hi)
            if legal is None:
                return
            lo, hi = legal
        if not (math.isfinite(lo) and math.isfinite(hi) and lo < hi):
            return
        if not self._install_color_levels(lo, hi):
            return
        self._z_color_auto = auto
        self._panel_amp_range = None if auto else (lo, hi)
        self._sync_slice_to_color_policy()
        self.color_policy_committed.emit(auto, lo, hi)

    def apply_user_appearance(self, spec: Mapping | None) -> None:
        """Overlay one pane's saved appearance on the default projection.

        Missing keys and ``None`` values keep whatever ``plot_*`` just drew.
        Call this after the default projection, then settle layout once.
        """
        if not isinstance(spec, Mapping) or len(spec) == 0:
            return
        if "title" in spec:
            self._set_title_override(spec.get("title"))
        if "x_label" in spec and spec.get("x_label") is not None:
            text = str(spec["x_label"])
            self._plot.setLabel("bottom", text)
            self._x_label = text
        if "y_label" in spec and spec.get("y_label") is not None:
            text = str(spec["y_label"])
            self._plot.setLabel("left", text)
            self._y_label = text
        if "grid" in spec and spec.get("grid") is not None:
            enabled = bool(spec["grid"])
            show_major_grid_left_bottom_only(
                self._plot, x=enabled, y=enabled, alpha=0.25,
            )
        if "cmap" in spec and spec.get("cmap") is not None:
            self._apply_live_colormap(spec["cmap"])
        if any(key in spec for key in ("z_auto", "z_min", "z_max")):
            self._apply_appearance_color(spec)

    def _set_title_override(self, title) -> None:
        if title is None:
            self._title_override = None
        elif isinstance(title, str) and title.strip():
            self._title_override = title
        else:
            self._title_override = ""
        self._apply_title_text()

    def _apply_live_colormap(self, name) -> None:
        """Retint the current image and colorbar. Do not write preset params."""
        normalized = _NamedColorMap(name).name
        cmap = _resolve_colormap(normalized)
        self._note_presentation_content_invalidated()
        self._cancel_presentation_paint_ack()
        self._cmap_name = normalized
        self._img.setColorMap(cmap)
        if self._cbar is not None:
            self._cbar.setColorMap(cmap)
        self.layout_geometry_changed.emit()

    def _apply_appearance_color(self, spec: Mapping) -> None:
        if "z_auto" in spec:
            auto = bool(spec.get("z_auto"))
        else:
            auto = bool(self._z_color_auto)
        if auto:
            self.apply_color_policy(True, 0.0, 1.0)
            return
        lo = spec.get("z_min") if "z_min" in spec else None
        hi = spec.get("z_max") if "z_max" in spec else None
        if lo is None or hi is None:
            current_lo, current_hi = _HeatmapMappable(self).get_clim()
            if lo is None:
                lo = current_lo
            if hi is None:
                hi = current_hi
        self.apply_color_policy(False, lo, hi)

    def _activate_graphics_layout(self) -> None:
        try:
            self._glw.ci.resize(self._glw.width(), self._glw.height())
        except Exception:
            pass
        for item in (self._plot, self._slice_plot, self._cbar, self._glw.ci):
            if item is None:
                continue
            layout = getattr(item, 'layout', None)
            if layout is None:
                continue
            try:
                layout.invalidate()
                layout.activate()
            except Exception:
                pass

    def _time_index_for(self, x: float) -> int:
        """Nearest X (time) column index to a view-space ``x``. Coordinate-
        based so it works for the Order map too (no SpectrogramResult)."""
        xc, _ = self._slice_coords()
        if xc is None or len(xc) == 0:
            return 0
        return int(np.argmin(np.abs(xc - x)))

    def _freq_index_for(self, y: float) -> int:
        """Nearest Y (frequency / order) row index to a view-space ``y``."""
        _, yc = self._slice_coords()
        if yc is None or len(yc) == 0:
            return 0
        return int(np.argmin(np.abs(yc - y)))

    def _readout_unit(self) -> str:
        """Unit token for annotation values (slice mode).

        dB mode labels the value with the caller-supplied ``z_unit_suffix``
        (spec §15 C2/C3: a reference-aware ``dB[A] re ...`` phrase) when set,
        else the historical bare ``'dB'`` literal (the matrix is already in
        dB); every other mode uses the channel unit.
        """
        if self._z_unit_suffix:
            return self._z_unit_suffix
        if amplitude_mode_is_db(self._amplitude_mode):
            return 'dB'
        return self._result.unit or ''

    def _on_scene_hover(self, scene_pos) -> None:
        """Heatmap passive XYZ hover readout is retired; clear any stale pill."""
        self.cursor_info.emit('')

    # ------------------------------------------------------------------
    # remarks (annotation parity with the matplotlib canvases)
    # ------------------------------------------------------------------
    @staticmethod
    def _axis_label_unit(label: str) -> str:
        text = str(label or "")
        start = text.rfind("(")
        end = text.rfind(")")
        if start >= 0 and end > start:
            return text[start + 1:end].strip()
        return ""

    def _z_unit(self) -> str:
        """Same reference-aware unit token as :meth:`_readout_unit`, used by
        the shared remark point (spec §15 C2/C3: colorbar/slice/readout/
        remark share ONE label context)."""
        if self._z_unit_suffix:
            return self._z_unit_suffix
        if amplitude_mode_is_db(self._amplitude_mode):
            return 'dB'
        result = self._result
        return str(getattr(result, 'unit', '') or '')

    def set_overlay_source(self, source) -> None:
        if isinstance(source, (list, tuple)) and len(source) == 2:
            self._overlay_source = (str(source[0]), str(source[1]))
            return
        self._overlay_source = None

    def set_remark_enabled(self, enabled: bool) -> None:
        self._remark_enabled = bool(enabled)
        # Right-click priority (measured, pg 0.14.0): ViewBox.mouseClickEvent
        # raises the context menu BEFORE GraphicsScene emits sigMouseClicked
        # (GraphicsScene.sendClickEvent emits at the end), so ev.accept() in
        # _on_scene_click cannot stop the popup. mouseClickEvent is gated on
        # menuEnabled(), so disable the menu while annotating — right-click
        # then reaches _on_scene_click un-consumed and deletes the nearest
        # remark, mirroring the mpl tooltip contract (chart_stack.py:1263).
        self._remark_interaction.set_enabled(
            self._remark_enabled,
            viewport=self._glw.viewport(),
            menu_viewboxes=(self._plot.vb,),
        )

    def clear_remarks(self) -> None:
        self._remark_intent.clear()
        if not self._remarks:
            return
        self._drop_remark_projection()
        self._bump_markup_revision()

    def _drop_remark_projection(self) -> None:
        if not self._remarks:
            return
        # Rebuilding for a theme or matrix change must keep dragged labels.
        # The intent can include hidden sources, so don't zip the two lists.
        for remark in self._remarks:
            offset = remark_label_offset(remark)
            intent = remark.get("intent")
            if offset is not None and intent is not None:
                intent["label_dx"], intent["label_dy"] = offset
        self._remark_artist.clear(self._remarks)

    def _project_remarks(self) -> None:
        self._drop_remark_projection()
        for item in list(self._remark_intent.items):
            self._restore_one_remark(item)

    def snapshot_remarks(self):
        return self._remark_intent.snapshot(self._remarks)

    def restore_remarks(self, payload) -> None:
        self._remark_intent.replace(payload)
        self._project_remarks()

    def _restore_one_remark(self, item) -> None:
        if not isinstance(item, dict):
            return
        source = item.get("source")
        if source is not None and self._overlay_source is not None:
            parsed = (str(source[0]), str(source[1])) if (
                isinstance(source, (list, tuple)) and len(source) == 2
            ) else None
            if parsed is not None and parsed != self._overlay_source:
                return
        try:
            x = float(item["x"])
            y = float(item["y"])
        except (KeyError, TypeError, ValueError):
            return
        if self._extents is not None:
            x0, x1, y0, y1 = self._extents
            x = min(max(x, x0), x1)
            y = min(max(y, y0), y1)
        point = self._remark_point_at(
            x, y,
            label_dx=item.get("label_dx"),
            label_dy=item.get("label_dy"),
        )
        if point is None:
            return
        remark = self._remark_artist.add(point)
        remark["intent"] = item
        remark["panel"] = "heatmap"
        if self._overlay_source is not None:
            remark["source"] = self._overlay_source
        elif source is not None:
            remark["source"] = source
        self._remarks.append(remark)

    def _bump_markup_revision(self) -> None:
        self.markup_revision = int(self.markup_revision) + 1
        self.markup_revision_changed.emit()

    def remark_count(self) -> int:
        return len(self._remarks)

    def _remark_point_at(self, x: float, y: float, *, label_dx=None, label_dy=None):
        if not self._has_result or self._matrix_disp is None:
            return None
        if self._extents is None:
            return None
        x0, x1, y0, y1 = self._extents
        if not (x0 <= x <= x1 and y0 <= y <= y1):
            return None
        rows, cols = self._matrix_disp.shape
        if rows == 0 or cols == 0:
            return None
        t_idx = min(self._time_index_for(x), cols - 1)
        f_idx = min(self._freq_index_for(y), rows - 1)
        xc, yc = self._slice_coords()
        sx = float(xc[t_idx]) if xc is not None and len(xc) > t_idx else float(x)
        sy = float(yc[f_idx]) if yc is not None and len(yc) > f_idx else float(y)
        val = float(self._matrix_disp[f_idx, t_idx])
        return RemarkPoint(
            vb=self._plot.vb,
            x=sx,
            y=sy,
            z=val,
            color=REMARK_FALLBACK_COLOR,
            unit_x=self._axis_label_unit(self._x_label),
            unit_y=self._axis_label_unit(self._y_label),
            unit_z=self._z_unit(),
            label_dx=label_dx,
            label_dy=label_dy,
        )

    def add_remark_at(self, x: float, y: float) -> None:
        if not self._remark_enabled:
            return
        point = self._remark_point_at(x, y)
        if point is None:
            return
        remark = self._remark_artist.add(point)
        remark["panel"] = "heatmap"
        if self._overlay_source is not None:
            remark["source"] = self._overlay_source
        self._remarks.append(remark)
        remark["intent"] = self._remark_intent.record(remark, panel="heatmap")
        self._bump_markup_revision()

    def remove_remark_near(self, x: float, y: float) -> None:
        if not self._remarks:
            return
        (x0, x1, y0, y1) = self._extents
        sx = max(x1 - x0, 1e-12)
        sy = max(y1 - y0, 1e-12)

        def dist(r):
            p = r['dot'].getData()
            return ((p[0][0] - x) / sx) ** 2 + ((p[1][0] - y) / sy) ** 2

        nearest = min(self._remarks, key=dist)
        self._remark_intent.discard(nearest)
        self._remark_artist.remove(nearest)
        self._remarks.remove(nearest)
        self._bump_markup_revision()

    def _viewport_pos_to_scene(self, viewport_pos):
        return viewport_pos_to_scene(self._glw, viewport_pos)

    def _add_remark_at_viewport_pos(self, viewport_pos) -> None:
        scene_pos = self._viewport_pos_to_scene(viewport_pos)
        if scene_pos is None or not self._plot.vb.sceneBoundingRect().contains(scene_pos):
            return
        p = self._plot.vb.mapSceneToView(scene_pos)
        self.add_remark_at(p.x(), p.y())

    def _remove_remark_at_viewport_pos(self, viewport_pos) -> None:
        scene_pos = self._viewport_pos_to_scene(viewport_pos)
        if scene_pos is None or not self._plot.vb.sceneBoundingRect().contains(scene_pos):
            return
        p = self._plot.vb.mapSceneToView(scene_pos)
        if self._extents is None:
            return
        x0, x1, y0, y1 = self._extents
        if not (x0 <= p.x() <= x1 and y0 <= p.y() <= y1):
            return
        self.remove_remark_near(p.x(), p.y())

    def _remark_item_at_viewport_pos(self, viewport_pos):
        return remark_at_viewport_pos(self._remarks, self._glw, viewport_pos)

    def eventFilter(self, obj, event):
        try:
            if obj is self._glw.viewport():
                # Double-click on the colorbar resets the colour window to the
                # render's levels — independent of remark mode. Consumes the
                # event so it does not also fall through to slice/remark clicks.
                if event.type() == QEvent.MouseButtonDblClick:
                    if (self._pos_on_colorbar(event.pos())
                            and self.reset_colorbar_levels()):
                        return True
            if obj is self._glw.viewport() and self._remark_enabled:
                if event.type() == QEvent.MouseButtonPress:
                    result = self._remark_interaction.handle_mouse_press(event)
                    if result is not None:
                        return result
                elif event.type() == QEvent.MouseMove:
                    result = self._remark_interaction.handle_mouse_move(event)
                    if result is not None:
                        return result
                elif event.type() == QEvent.MouseButtonRelease:
                    result = self._remark_interaction.handle_mouse_release(event)
                    if result is not None:
                        return result
        except Exception:
            pass
        return super().eventFilter(obj, event)

    def _value_at(self, x: float, y: float):
        if self._matrix_disp is None or self._extents is None:
            return None
        x0, x1, y0, y1 = self._extents
        rows, cols = self._matrix_disp.shape
        if not (x0 <= x <= x1 and y0 <= y <= y1):
            return None
        if self._result is not None:
            # Slice (FFT-vs-Time) mode: the matrix rows/cols correspond
            # exactly to result.frequencies / result.times, so pick the
            # cell by argmin-nearest over those axes. This keeps annotation
            # labels and _value_at in agreement on boundary cells, where
            # floor-fraction and argmin-nearest disagree (caliber unification,
            # 裁决 3). Order mode (self._result is None) keeps the
            # floor-fraction mapping below untouched: it has no
            # times/frequencies axis arrays and its remark tests pin the
            # floor-fraction cell.
            row = min(self._freq_index_for(y), rows - 1)
            col = min(self._time_index_for(x), cols - 1)
            return float(self._matrix_disp[row, col])
        col = min(int((x - x0) / max(x1 - x0, 1e-12) * cols), cols - 1)
        row = min(int((y - y0) / max(y1 - y0, 1e-12) * rows), rows - 1)
        return float(self._matrix_disp[row, col])

    def _on_scene_click(self, ev) -> None:
        if not self._plot.sceneBoundingRect().contains(ev.scenePos()):
            return
        p = self._plot.vb.mapSceneToView(ev.scenePos())
        if ev.button() == Qt.LeftButton:
            if self._remark_enabled:
                self.add_remark_at(p.x(), p.y())
            elif self._slice_curve is not None:
                # Left-click positions the slice at the nearest cell along the
                # active axis (X slice → snap time; Y slice → snap freq/order).
                # Works for both FFT-vs-Time and Order.
                self._select_slice_at(p.x(), p.y())
        elif ev.button() == Qt.RightButton and self._remark_enabled:
            # ``insert_in`` puts the ColorBarItem inside the PlotItem
            # layout, so _plot.sceneBoundingRect() includes the colorbar
            # column. Guard out-of-extent points (symmetric with the
            # left-click path, where _value_at rejects them) so a
            # right-click on the colorbar never deletes a remark.
            if self._extents is None:
                return
            x0, x1, y0, y1 = self._extents
            if not (x0 <= p.x() <= x1 and y0 <= p.y() <= y1):
                return
            self.remove_remark_near(p.x(), p.y())
            ev.accept()

    # ------------------------------------------------------------------
    def colorbar_interaction_active(self) -> bool:
        return colorbar_interaction_active(self._cbar)

    def _on_cbar_levels(self, bar) -> None:
        self._note_presentation_content_invalidated()
        self._cancel_presentation_paint_ack()
        lo, hi = float(bar.levels()[0]), float(bar.levels()[1])
        # A drag is a manual window. Chart-options auto uses a different signal.
        # The flag stays set until release so listeners project without committing.
        self._z_color_auto = False
        self._cbar_drag_open = True
        # ImageItem levels are already owned by ColorBarItem._update_items.
        # Keep the slice amplitude axis on the same window without a replot.
        if hi > lo:
            self._panel_amp_range = (lo, hi)
            apply_amp = getattr(self._slice, '_apply_slice_amp_range', None)
            if callable(apply_amp):
                apply_amp(())
        self.levels_changed.emit(lo, hi)

    def _on_cbar_levels_finished(self, bar) -> None:
        # pg 0.14 may emit finish twice as the handles snap back. Keep the
        # size refresh for programmatic finishes, but commit each drag once.
        was_dragging = self._cbar_drag_open
        self._cbar_drag_open = False
        self._size_colorbar_value_axis()
        if not was_dragging:
            return
        try:
            lo, hi = float(bar.levels()[0]), float(bar.levels()[1])
        except (TypeError, ValueError, IndexError, AttributeError):
            return
        self.levels_changed.emit(lo, hi)

    def _colorbar_axis_width(self) -> float:
        """Tick need and the realized axis width, matching the left axis."""
        if self._cbar is None:
            return 0.0
        try:
            axis = self._cbar.axis
            return max(
                float(left_axis_width_for_ticks(axis)),
                float(axis.width()),
            )
        except Exception:
            return 0.0

    def _size_colorbar_value_axis(self) -> None:
        """Release the library's 45 px numeric-axis pin and fit real tick text.

        Vertical ``ColorBarItem`` puts values on the right axis and the title
        on the left. The colorband column is a separate fixed-width layout
        cell and must stay untouched.

        While the page owns split alignment, a local pin would move only this
        pane's colorbar and pull its main plot off the sibling. Ask the page
        to re-run ``sync_heatmap_layouts`` instead. ``apply_split_layout_alignment``
        does not call back into this method, so the scheduled sync cannot loop.
        """
        if self._cbar is None:
            return
        if self._split_aligned:
            self.layout_geometry_changed.emit()
            return
        self._activate_graphics_layout()
        axis = getattr(self._cbar, "axis", None)
        if axis is None:
            axis = self._cbar.getAxis("right")
        pin_value_axis_to_tick_need(
            axis,
            layout_owners=(self._cbar, self._plot, self._slice_plot, self._glw.ci),
        )
        self._activate_graphics_layout()

    # ------------------------------------------------------------------
    def _pos_on_colorbar(self, viewport_pos) -> bool:
        """True if a viewport-space point falls inside the colorbar item."""
        if self._cbar is None:
            return False
        try:
            scene_pos = self._glw.mapToScene(viewport_pos)
            return self._cbar.sceneBoundingRect().contains(scene_pos)
        except Exception:
            return False

    def reset_colorbar_levels(self) -> bool:
        """Restore image + colorbar levels to the last render's window.

        Wired to a double-click on the colorbar. The colour window is
        display-only (the matrix is never clipped to it), so this re-maps
        colour without touching data. Emits ``levels_rebased`` — the
        programmatic-reset signal — NOT ``levels_changed`` (which the
        analysis-page locked-levels linkage treats as a real user drag).
        Also emits ``colorbar_restored(lo, hi)`` so the inspector and any
        locked sibling can take the restored window without a replot.
        Returns True if levels were restored.
        """
        if self._rendered_levels is None or self._cbar is None:
            return False
        self._note_presentation_content_invalidated()
        self._cancel_presentation_paint_ack()
        lo, hi = self._rendered_levels
        self._img.setLevels((lo, hi))
        self._cbar.blockSignals(True)
        self._cbar.setLevels((lo, hi))
        self._cbar.blockSignals(False)
        if hi > lo:
            self._panel_amp_range = (lo, hi)
            apply_amp = getattr(self._slice, '_apply_slice_amp_range', None)
            if callable(apply_amp):
                apply_amp(())
        self.colorbar_restored.emit(float(lo), float(hi))
        self.levels_rebased.emit()
        self._size_colorbar_value_axis()
        return True

    def colorbar_dead(self) -> bool:
        """True if the current colour window leaves the heatmap ~contrast-free."""
        if self._matrix_disp is None:
            return False
        levels = self._img.getLevels()
        if levels is None:
            return False
        return _colorbar_is_dead(
            self._matrix_disp, float(levels[0]), float(levels[1]))

    def nudge_signals(self) -> dict:
        """Situational signals for the footer nudge surface (see hints.py)."""
        return {"colorbar_dead": self.colorbar_dead()}

    # ------------------------------------------------------------------
    def grab_pixmap(self, scale: float = 2.0) -> QPixmap:
        """Snapshot of the canvas for copy/export.

        Consumed by ``chart_stack._grab_pixmap_hidpi`` (chart_stack.py:30)
        as its first-preference branch. Grabs the whole canvas widget (not just
        ``_glw``) so QWidget overlays such as the lower-right slice info panel
        are included in copy/export. Uses ``QWidget.grab()`` + smooth
        magnification rather than ``QWidget.render(QPainter)`` with a scale
        transform: a scaled render() clips to the widget rect in device pixels,
        exporting only the top-left quadrant at 2x (verified offscreen, Qt
        5.15.14). grab() is also the
        realizability probe (lesson
        2026-04-25-tightbbox-survives-offscreen-qt); pattern mirrors
        PgLineCanvas.grab_pixmap (line_canvas.py:209) and
        Renderer.grab_pixmap / _grab_widget_scaled (renderer.py:283).
        Callers must check ``pix.isNull()`` — the degenerate 1x1
        fallback is never scaled up.
        """
        base = self.grab()
        if base.isNull() or base.width() <= 0 or base.height() <= 0:
            fallback = QPixmap(1, 1)
            fallback.fill(Qt.transparent)
            return fallback
        if scale <= 1.0:
            return base
        return base.scaled(
            int(round(base.width() * scale)),
            int(round(base.height() * scale)),
            Qt.KeepAspectRatio, Qt.SmoothTransformation,
        )

    # ------------------------------------------------------------------
    # full/main export modes (FFT-vs-Time copy command, M9 wires the modes)
    # ------------------------------------------------------------------
    def grab_full_view(self) -> QPixmap:
        """Snapshot of the entire widget (heatmap + slice row).

        Phase-1 export contract consumed by
        ``MainWindow._copy_fft_time_image`` with ``mode='full'`` (M9
        wiring). Mirrors ``SpectrogramCanvas.grab_full_view``
        (canvases.py:2053 → ``self.grab()``); here the grab targets the
        inner GraphicsLayoutWidget via the shared ``grab_pixmap`` so the
        hi-DPI 2× scaling and the un-scaled 1×1 degenerate fallback stay
        identical to the plain copy/export path.
        """
        return self.grab_pixmap(scale=2.0)

    def grab_main_chart(self) -> QPixmap:
        """Heatmap + colorbar only (no slice row).

        Renders the scene region covering row 0 of the GraphicsLayout
        (the heatmap PlotItem plus its nested colorbar), excluding the
        ``with_slice=True`` frequency-slice strip in row 1. Parity with
        ``SpectrogramCanvas.grab_main_chart`` (canvases.py:2064), used by
        ``MainWindow._copy_fft_time_image`` with ``mode='main'``.

        Falls back to :meth:`grab_full_view` when the scene geometry is
        degenerate (no result plotted, layout not yet realized, or the
        scene rects collapse under offscreen Qt) — the documented headless
        fallback the SpectrogramCanvas original also keeps, so the export
        button never returns a null pixmap when ``has_result()`` is True.
        With ``with_slice=False`` (Order map) there is no row 1, so the
        row-0 region already spans the whole map and ``main ≈ full``.
        """
        scale = 2.0
        scene = self._glw.scene()
        rect = self._plot.sceneBoundingRect()
        if self._cbar is not None:
            # The colorbar is nested in the PlotItem layout via
            # ``insert_in=self._plot``, so it is normally already inside
            # the plot's scene rect; union defensively in case a future
            # pg version lays it out beyond that rect.
            rect = rect.united(self._cbar.sceneBoundingRect())
        if rect.width() < 2 or rect.height() < 2:
            return self.grab_full_view()
        target = QPixmap(int(rect.width() * scale), int(rect.height() * scale))
        target.fill(QColor(PLOT_COLORS["PLOT_BG"]))
        painter = QPainter(target)
        painter.setRenderHint(QPainter.Antialiasing)
        # scene.render(painter, target_rect, source_rect): map the row-0
        # scene rect (heatmap + colorbar) onto the scaled pixmap, cropping
        # out the slice row that sits below it in the scene.
        scene.render(
            painter,
            QRectF(0, 0, rect.width() * scale, rect.height() * scale),
            rect,
        )
        painter.end()
        return target
