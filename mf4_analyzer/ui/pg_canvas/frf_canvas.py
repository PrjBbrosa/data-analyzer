"""Pyqtgraph canvas for one SISO frequency-response result.

The numerical owner supplies the immutable ``FrfResult``.  This widget only
derives presentation arrays (magnitude/phase), applies display-only masking,
and owns the three linked plotting surfaces.
"""
from __future__ import annotations

from mf4_analyzer.ui._color_utils import FRF_COHERENCE_COLOR, FRF_RESPONSE_COLOR
from mf4_analyzer.ui.data_color import display_data_color
from mf4_analyzer.ui_kit.theme_paint import preblend, theme_text
from mf4_analyzer.ui_kit.themes.active import PLOT_COLORS
from .theme_refresh import recolor_curve, recolor_frequency_cursors, recolor_lines, recolor_pen
from functools import partial
from html import escape
import logging

import numpy as np
import pyqtgraph as pg
from PyQt5 import sip
from PyQt5.QtCore import QEvent, QPointF, QRect, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QPixmap
from PyQt5.QtWidgets import QApplication, QVBoxLayout, QWidget

from mf4_analyzer.render_profile import (
    envelope_ink_dev_px,
    log_frequency_minor_tick_levels,
    log_frequency_tick_levels,
)
from mf4_analyzer.signal.analysis_defaults import DEFAULT_COHERENCE_THRESHOLD
from mf4_analyzer.signal.frf import (
    magnitude_db,
    magnitude_linear,
    phase_unwrapped_deg,
    phase_wrapped_deg,
)

from .empty_hint import EmptyHintOverlay
from .analysis_axes import _apply_axis_tick_density, _tick_counts_to_density, _visual_padded_bounds
from .context_menu import redesign_pg_context_menu
from .frf_plot_host import FrfStackedPlotHost
from .frf_cursor_markers import FrfCursorMarkers
from .frf_legend import FrfLegendRow, FrfPairLegend
from .frf_legend_capture import capture_overlay
from .quality import (
    _BACKSTOP_BLACKLIST_MAX,
    _BACKSTOP_EPOCH_PROPERTY,
    _BACKSTOP_FIRST_AA_MS,
    _BACKSTOP_STEADY_AA_MS,
    _BACKSTOP_STEADY_EMA_ALPHA,
    analysis_in_live_resize,
    analysis_resize_quality,
    install_frame_paint_timer,
    retained_aa_is_cheap,
)
from .quality_backstop import AaFrameLatch
from .time_tiled_aa import bind_analysis_curve
from .remark_scene import position_remark, settle_remarks
from .remarks import (
    quiet_capture,
    RemarkArtist,
    RemarkInteraction,
    RemarkPoint,
    remark_at_viewport_pos,
    viewport_pos_to_scene,
)
from .overlay_intent import AnalysisRemarkStore, snapshot_frequency_cursor
from .pinned_cursor_overlay import PinnedCursorOverlay
from mf4_analyzer.ui.cursor_display_model import (
    FrfCursorPoint,
    FrfCursorSample,
    FrfLiveCursorFacts,
    FrfPairCursorReading,
    PinnedCursorSample,
)
from mf4_analyzer.ui.view_overlay_state import normalize_cursor_placement
from mf4_analyzer.ui.pinned_cursor_state import PinnedCursorBinding
from mf4_analyzer.ui.frf_overlay_model import (
    FrfPairEntry,
    grid_half_step,
    nearest_valid_index,
    normalize_key,
    normalize_pair,
    validate_frf_entries,
    validate_frf_result_arrays,
)
from mf4_analyzer.ui.ultraview_capture_facts import (
    analysis_idle_timer_is_busy,
    build_capture_facts,
    dual_cursor_geometry,
    iter_axes_rubberband_items,
    quality_settled_from_status,
    widget_visible_and_sized,
)
from .renderer import _quantize_y_span_key


logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# FRF AA BUDGET (spec
# docs/analyzer/specs/2026-08-15-view-switch-quality-settlement-spec.md
# §3.4 / §5, calibrated 2026-08-15 on macOS Cocoa @ dpr 2.0, canvas 1400x900;
# magnitude/phase rows 296 px, coherence row 255 px).
#
# TWO legs, ANDed. Neither is sufficient on its own, and the spec's §5 warning
# is precisely about that:
#
#   * The INK leg is the cost metric (CLAUDE.md "时域渲染成本判据: ink"): a
#     9-point sweep (bins 1k/2k/4k x clean / noisy phase / noisy coherence),
#     summing the ink of all three rows, fits 3.21 ms per 1k dev-px and crosses
#     _BACKSTOP_STEADY_AA_MS (250 ms) at 117k, hence OFF = 115k and
#     ON = OFF x 2/3 = 75k (the same 2:3 hysteresis ratio as the time-domain
#     200k/300k band). The fit is the CONSERVATIVE one: noisy phase measured
#     1.44 ms/k while noisy coherence measured 3.55 ms/k, because the coherence
#     row's Y span is pinned to [0, 1] so a full-row stroke costs more than the
#     same ink spread over short strokes.
#
#   * The POINT leg exists because the ink leg is BLIND to bin count. A
#     "clean" FRF (smooth magnitude, flat phase, flat coherence) has ink ~2.5k
#     no matter how many bins it has, yet its AA frame still grows with the
#     grid: 8.2 ms at 1k bins to 20.7 ms at 4k. Points are summed over the
#     visible curves of all three rows, so ~2k bins is ~6-10k points (which
#     must pass; measured 21 ms) and ~8k bins is ~25-41k points (which must
#     not). ON/OFF = 12k / 18k sits between them, at the same order of
#     magnitude as line_canvas._SPECTRUM_AA_SEGMENT_ON/OFF (5000/8000) scaled
#     for three rows.
#
# All four are CALIBRATIONS, not knobs: change spec §5 first, then re-measure
# on real hardware with `scripts/probe_view_switch_quality.py analysis-frames`
# (an offscreen suite cannot measure paint cost — CLAUDE.md Gotchas). The point
# band in particular is DERIVED from the §5 frame table rather than swept
# directly, and is pending a Windows re-calibration alongside the ink band
# (plan Task 8 risk note).
# ---------------------------------------------------------------------------
_FRF_INK_AA_ON = 75_000
_FRF_INK_AA_OFF = 115_000
_FRF_POINT_AA_ON = 12_000
_FRF_POINT_AA_OFF = 18_000

_DEFAULT_DISPLAY = {
    "magnitude_scale": "db",
    "frequency_scale": "log",
    "phase_mode": "unwrapped",
    "coherence_threshold": DEFAULT_COHERENCE_THRESHOLD,
    "fade_low_coherence": True,
}
_STATE_TEXT = {
    "empty": "请选择输入和输出",
    "stale": "参数已变化，点击计算",
    "progress": "正在计算",
    "cancelled": "已取消，点击计算可重试",
    "error": "计算失败",
}

def _dual_cursor_delta_style():
    return theme_text(
        "color:{{WORKSPACE_CURSOR_FRF_DELTA_TEXT}}; "
        "background-color:{{WORKSPACE_CURSOR_FRF_DELTA_BG}}; font-weight:700;"
    )



def _finite_singleton_mask(x_values, y_values) -> np.ndarray:
    """Return finite samples whose contiguous finite run has length one."""

    finite = np.isfinite(x_values) & np.isfinite(y_values)
    if finite.size == 0:
        return finite
    left = np.r_[False, finite[:-1]]
    right = np.r_[finite[1:], False]
    return finite & ~left & ~right


class _FrfCurveSlot:
    """The ten plot items that draw ONE pair across the three rows.

    Slot 0 is built with the canvas and keeps the historical attribute
    names (``_magnitude_curve`` ...); a multi-output result borrows further
    slots from a pool that only grows to the largest pair count seen, so a
    redraw never adds plot items or signal connections.
    """

    ROW_NAMES = (
        "magnitude", "magnitude_low", "phase", "phase_low",
        "magnitude_low_points", "phase_low_points",
        "magnitude_singletons", "phase_singletons",
        "coherence_singletons", "coherence",
    )
    __slots__ = ROW_NAMES + ("color_key", "visible", "fade")

    def __init__(self, plots, response_color, coherence_color, *,
                 singleton_brushes=None):
        magnitude_plot, phase_plot, coherence_plot = plots
        normal_pen = pg.mkPen(response_color, width=1.6)
        # Preblend the old alpha-70 blue onto FrfStackedPlotHost's white
        # surface (also used by captures). Opaque ink lets pyqtgraph use its
        # fast drawLines path while interactive AA is off; translucent wide
        # strokes forced drawPath even on every cursor-only repaint.
        faded_pen = pg.mkPen(
            preblend(response_color, PLOT_COLORS["PLOT_BG"], 70), width=1.4
        )
        coherence_pen = pg.mkPen(coherence_color, width=1.5)
        if singleton_brushes is None:
            singleton_brushes = (
                pg.mkBrush(response_color), pg.mkBrush(coherence_color),
            )
        response_brush, coherence_brush = singleton_brushes
        # AA-OFF at construction (spec 2026-08-15 §3.4): a freshly built FRF
        # used to paint its first frame antialiased from inside the call that
        # created it, which is how a 2k-bin noisy result charged 527 ms to a
        # View switch. AA now lands on the discrete timer, after the gate has
        # seen the real geometry.
        self.magnitude = magnitude_plot.plot(
            [], [], pen=normal_pen, connect="finite", antialias=False
        )
        self.magnitude_low = magnitude_plot.plot(
            [], [], pen=faded_pen, connect="finite", antialias=False,
        )
        self.phase = phase_plot.plot(
            [], [], pen=normal_pen, connect="finite", antialias=False
        )
        self.phase_low = phase_plot.plot(
            [], [], pen=faded_pen, connect="finite", antialias=False,
        )
        # The pale base includes every finite bin. Keep trusted runs above it
        # without changing their z-order relative to axes and other overlays.
        self.magnitude_low.stackBefore(self.magnitude)
        self.phase_low.stackBefore(self.phase)
        self.magnitude_low_points = magnitude_plot.plot(
            [], [], pen=None, symbol="o", symbolSize=4.5, symbolPen=None,
            symbolBrush=pg.mkBrush(faded_pen.color()),
        )
        self.phase_low_points = phase_plot.plot(
            [], [], pen=None, symbol="o", symbolSize=4.5, symbolPen=None,
            symbolBrush=pg.mkBrush(faded_pen.color()),
        )
        self.magnitude_singletons = magnitude_plot.plot(
            [], [], pen=None, symbol="o", symbolSize=4.5, symbolPen=None,
            symbolBrush=response_brush,
        )
        self.phase_singletons = phase_plot.plot(
            [], [], pen=None, symbol="o", symbolSize=4.5, symbolPen=None,
            symbolBrush=response_brush,
        )
        self.coherence_singletons = coherence_plot.plot(
            [], [], pen=None, symbol="o", symbolSize=4.5, symbolPen=None,
            symbolBrush=coherence_brush,
        )
        self.coherence = coherence_plot.plot(
            [], [], pen=coherence_pen, connect="finite", antialias=False
        )
        for curve in self.interactive_curves():
            bind_analysis_curve(curve.curve)
        self.color_key = None
        self.visible = True
        self.fade = True

    def items(self):
        return tuple(getattr(self, name) for name in self.ROW_NAMES)

    def interactive_curves(self):
        return (
            self.magnitude, self.magnitude_low, self.phase, self.phase_low,
            self.coherence,
        )

    def recolor(self, response_color, coherence_color, *, points=True) -> None:
        faded = preblend(response_color, PLOT_COLORS["PLOT_BG"], 70)
        for curve in (self.magnitude, self.phase):
            curve.setPen(recolor_pen(curve.opts["pen"], response_color))
        for curve in (self.magnitude_low, self.phase_low):
            curve.setPen(recolor_pen(curve.opts["pen"], faded))
        self.coherence.setPen(recolor_pen(self.coherence.opts["pen"], coherence_color))
        if points:
            for item in (self.magnitude_low_points, self.phase_low_points):
                item.setSymbolBrush(pg.mkBrush(faded))
            for item in (self.magnitude_singletons, self.phase_singletons):
                item.setSymbolBrush(pg.mkBrush(response_color))
            self.coherence_singletons.setSymbolBrush(pg.mkBrush(coherence_color))

    def set_z(self, z: float) -> None:
        for item in self.items():
            item.setZValue(float(z))

    def apply_visibility(self) -> None:
        shown = bool(self.visible)
        faded = shown and bool(self.fade)
        for item in (
            self.magnitude, self.phase, self.coherence,
            self.magnitude_singletons, self.phase_singletons,
            self.coherence_singletons,
        ):
            item.setVisible(shown)
        for item in (
            self.magnitude_low, self.phase_low,
            self.magnitude_low_points, self.phase_low_points,
        ):
            item.setVisible(faded)

    def clear(self) -> None:
        for item in self.items():
            item.setData([], [])


class _PairDraw:
    """Display arrays of one accepted pair (presentation only)."""

    __slots__ = (
        "pair", "output", "result", "context", "color", "detail", "label",
        "frequencies", "magnitude", "phase", "coherence", "ordered_margin",
    )

    def __init__(self, *, pair, result, context, color="", detail="", label=""):
        self.pair = pair
        self.output = None if pair is None else pair[1]
        self.result = result
        self.context = dict(context or {})
        self.color = str(color or "")
        self.detail = str(detail or "")
        self.label = str(label or "")
        empty = np.empty(0, dtype=float)
        self.frequencies = empty
        self.magnitude = empty
        self.phase = empty
        self.coherence = empty
        self.ordered_margin = None

    def cursor_index(self, hz):
        # Coordinate first. Missing Y measurements are independent per panel.
        return nearest_valid_index(
            self.frequencies, None, hz, ordered_margin=self.ordered_margin,
        )


class _AxisShim:
    __slots__ = ("view_box",)

    def __init__(self, view_box):
        self.view_box = view_box


class _HistoryHandle:
    __slots__ = ("_canvas", "_plot")

    def __init__(self, canvas, plot):
        self._canvas = canvas
        self._plot = plot

    def get_xlim(self):
        xlim = self._canvas.get_xlim()
        if xlim is None:
            raise RuntimeError("FRF canvas has no frequency range")
        return xlim

    def set_xlim(self, lo, hi):
        self._canvas.set_xlim(lo, hi)

    def get_ylim(self):
        return tuple(float(value) for value in self._plot.vb.viewRange()[1])

    def set_ylim(self, lo, hi):
        self._plot.setYRange(float(lo), float(hi), padding=0)
        self._canvas._emit_visible_range_changed()


class PgFrfCanvas(QWidget):
    """Three-row magnitude/phase/coherence work surface with shared X."""

    cursor_info = pyqtSignal(str)
    dual_cursor_info = pyqtSignal(str)
    # Structured live reading. ChartStack paints managed FRF from this payload
    # only; the string signals stay for compatibility callers.
    frf_cursor_facts = pyqtSignal(object)
    context_menu_requested = pyqtSignal()
    layout_geometry_changed = pyqtSignal()
    manual_zoom_changed = pyqtSignal(bool)
    # UltraView reads this, not manual_zoom_changed: the zoom bool stays True
    # across later pans, Y zooms, Home, and axis edits.
    visible_range_changed = pyqtSignal()
    markup_revision_changed = pyqtSignal()
    # Emitting this (plus quality_status() below) is what makes
    # chart_stack.cards attach the reader-facing quality dot to an FRF card,
    # exactly as it already does for the time-domain and FFT canvases.
    quality_status_changed = pyqtSignal(object)
    # User display intent for a multi-output pane: ``{"hidden": (...),
    # "focus": output_key | None}``.  Emitted only for legend / curve-hit
    # actions, never for an automatic focus fallback, and never computes.
    pair_display_changed = pyqtSignal(object)
    # A presentation transition may retire its cover only after this canvas'
    # GraphicsView has naturally painted the requested final content.  This is
    # deliberately separate from AA settlement and layout_geometry_changed.
    presentation_paint_acknowledged = pyqtSignal(object)
    # Semantic replacement of the admitted FRF target (set_result,
    # set_display_params, clear / full_reset, set_state including empty /
    # stale / error / progress).  Ordinary expose, quality settle, AA, and
    # layout_geometry_changed must not emit this.
    presentation_content_invalidated = pyqtSignal()

    def chart_options_availability(self):
        """FRF's three plots are not one chart-options target yet."""
        return (
            False,
            "FRF 的幅值、相位和相干是三种量纲，当前图表选项还不能同时编辑这三张图。",
        )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("pgFrfCanvas")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._plot_host = FrfStackedPlotHost(self)
        self._glw = self._plot_host.widget
        # Multi-output legend strip: above the plots, never over them.
        self._legend = FrfPairLegend(self)
        self._legend.hide()
        self._legend.visibility_toggled.connect(self._on_legend_visibility)
        self._legend.focus_requested.connect(self._on_legend_focus)
        layout.addWidget(self._legend)
        layout.addWidget(self._glw)

        self._plot_magnitude, self._plot_phase, self._plot_coherence = self._plot_host.plots
        self._plot = self._plot_magnitude  # AnalysisSectionPage primary surface
        self.plots = self._plot_host.plots
        self._plot_coherence.setLabel("bottom", "Frequency (Hz)")
        self._plot_magnitude.setLabel("left", "Magnitude (dB)")
        self._plot_phase.setLabel("left", "Phase (deg)")
        self._plot_coherence.setLabel("left", "Coherence")
        self._plot_coherence.setYRange(0.0, 1.0, padding=0)
        self._plot_coherence.vb.enableAutoRange(axis="y", enable=False)
        # Slot 0 keeps the historical single-pair colors and the literal
        # singleton brushes; further slots come from ``_slot`` on demand.
        self._slots = [_FrfCurveSlot(
            self.plots,
            display_data_color(FRF_RESPONSE_COLOR),
            display_data_color(FRF_COHERENCE_COLOR),
            singleton_brushes=(
                pg.mkBrush(23, 105, 224, 255), pg.mkBrush(15, 159, 131, 255),
            ),
        )]
        self._slots[0].color_key = "legacy"
        slot = self._slots[0]
        self._magnitude_curve = slot.magnitude
        self._magnitude_low_curve = slot.magnitude_low
        self._phase_curve = slot.phase
        self._phase_low_curve = slot.phase_low
        self._magnitude_low_points = slot.magnitude_low_points
        self._phase_low_points = slot.phase_low_points
        self._magnitude_singleton_points = slot.magnitude_singletons
        self._phase_singleton_points = slot.phase_singletons
        self._coherence_singleton_points = slot.coherence_singletons
        self._coherence_curve = slot.coherence
        # Multi-output overlay state (plan T7).  ``_pair_draws`` is in the
        # pane's selection order; ``_draw_*`` below always mirror the
        # effective focus pair so the single-pair readout, remark and range
        # code keeps one meaning.
        self._overlay = False
        self._pair_draws = []
        self.bound_picture_owner = None
        self._hidden_outputs = frozenset()
        self._user_focus_output = None
        self._focus_output = None
        self._overlay_input_text = ""
        self._overlay_status = ("", "")
        self._pair_display_revision = 0
        # Keep the settled FRF curves crisp, but do not rasterize five
        # full-length AA curves on every interactive zoom frame.  This mirrors
        # the FFT canvas policy: AA drops immediately, then comes back after a
        # short hands-off interval.
        self._aa_on = False
        self._aa_idle_timer = QTimer(self)
        self._aa_idle_timer.setSingleShot(True)
        self._aa_idle_timer.setInterval(150)
        self._aa_idle_timer.timeout.connect(self._enable_idle_quality)
        # A SEPARATE zero-delay timer, never `_aa_idle_timer.start(0)`:
        # QTimer.start(int) rewrites the interval PERMANENTLY, so reusing the
        # idle timer would silently collapse the 150 ms quiet window that the
        # continuous pan/zoom path depends on (spec §3.2, the Qt trap).
        # Rendering a new result is a DISCRETE event — nothing follows it —
        # so there is nothing to merge and nothing to wait for.
        self._discrete_aa_timer = QTimer(self)
        self._discrete_aa_timer.setSingleShot(True)
        self._discrete_aa_timer.setInterval(0)
        self._discrete_aa_timer.timeout.connect(self._enable_idle_quality)
        self._discrete_quality_hold = None
        self._discrete_quality_deferred = False
        self.destroyed.connect(self._stop_aa_timers)
        self.destroyed.connect(self._on_presentation_paint_destroyed)
        # Hysteresis state for the two AA legs (ink + drawn points). Both are
        # re-seeded whenever a new result lands, because a replacement result
        # changes the very geometry the previous verdict was about.
        self._frf_ink_allowed = False
        self._frf_ink_seeded = False
        self._frf_point_allowed = False
        self._frf_point_seeded = False
        self._frf_last_point_total = 0
        self._aa_block_reason = None
        self._last_quality_status = None
        # --- measured-frame backstop (spec §3.3 / §3.4) -------------------
        # Everything above is a PREDICTION. The latch is what measures the
        # frame that actually happened, so a wrong prediction costs at most one
        # bad frame per view signature. Same calibrated ceilings as the
        # time-domain canvas: those are the user's patience, not a property of
        # a particular canvas family.
        self._aa_latch = AaFrameLatch(
            _BACKSTOP_FIRST_AA_MS,
            _BACKSTOP_STEADY_AA_MS,
            _BACKSTOP_STEADY_EMA_ALPHA,
            _BACKSTOP_BLACKLIST_MAX,
        )
        self._aa_backstop_armed = False
        self._last_frame_paint_ms = None
        self._backstop_timer = QTimer(self)
        self._backstop_timer.setSingleShot(True)
        self._backstop_timer.timeout.connect(self._on_aa_backstop_timeout)
        if not install_frame_paint_timer(self):
            logger.warning(
                "FRF canvas frame-paint timer not installed; the measured-AA-"
                "frame backstop is inactive for this canvas",
            )
        self._presentation_paint_ack_generation = 0
        self._presentation_paint_ack_pending = False
        self._presentation_paint_ack_request_id = None
        self._presentation_paint_ack_geometry = None
        self._threshold_line = pg.InfiniteLine(
            pos=_DEFAULT_DISPLAY["coherence_threshold"],
            angle=0,
            movable=False,
            pen=pg.mkPen(PLOT_COLORS["PLOT_THRESHOLD_LINE"], width=1.2, style=Qt.DashLine),
        )
        self._plot_coherence.addItem(self._threshold_line)

        self._cursor_lines = self._make_cursor_lines(PLOT_COLORS["PLOT_CURSOR_HOVER"])
        self._cursor_a_lines = self._make_cursor_lines(PLOT_COLORS["PLOT_FREQ_CURSOR_A"])
        self._cursor_b_lines = self._make_cursor_lines(PLOT_COLORS["PLOT_FREQ_CURSOR_B"])
        self._cursor_markers = FrfCursorMarkers(self.plots)
        self._single_anchor_hz = None
        self._pinned_overlay = PinnedCursorOverlay(self, kind="frf")
        self._cursor_mode = "off"
        self._dual_cursor_consumed = False
        self._cursor_a_frequency = None
        self._cursor_b_frequency = None
        self._next_dual_cursor = "a"
        self._cursor_data_revision = 0

        # The three FRF panels share the standard pyqtgraph point-remark
        # artist/interaction contract used by FFT and heatmap canvases.  The
        # only FRF-specific part lives in _remark_point_at: it chooses one
        # panel's nearest physical-frequency sample and preserves Hz labels on
        # log axes whose ViewBox coordinates are log10(Hz).
        self._remarks = []
        self._remark_intent = AnalysisRemarkStore()
        self._remark_enabled = False
        self.markup_revision = 0
        self._remark_artist = RemarkArtist(on_moved=self._bump_markup_revision)
        self._remark_interaction = RemarkInteraction(
            add_at_viewport_pos=self._add_remark_at_viewport_pos,
            remove_at_viewport_pos=self._remove_remark_at_viewport_pos,
            remark_at_viewport_pos=self._remark_item_at_viewport_pos,
            view=self._glw,
        )
        self._remark_viewport = self._glw.viewport()
        self._remark_viewport.setMouseTracking(True)
        self._remark_viewport.installEventFilter(self)

        self.axes_list = [_AxisShim(plot.vb) for plot in self.plots]
        self._channel_lines = {
            name: (_HistoryHandle(self, plot), None)
            for name, plot in zip(
                ("magnitude", "phase", "coherence"), self.plots
            )
        }
        self._result = None
        self._context = {}
        self._display_params = dict(_DEFAULT_DISPLAY)
        self._draw_frequencies = np.empty(0, dtype=float)
        self._draw_magnitude = np.empty(0, dtype=float)
        self._draw_phase = np.empty(0, dtype=float)
        self._draw_coherence = np.empty(0, dtype=float)
        self._state = "empty"
        self._empty_hint_item = None
        self._empty_hint_text = ""
        self._replot_callbacks = []
        self._mouse_mode_controller = None
        self._copy_image_handler = None
        self._empty_hint = EmptyHintOverlay(
            viewbox_getter=lambda: self._plot_magnitude.vb,
            reposition_slot=self._reposition_empty_hint,
            on_state=self._store_empty_hint_state,
        )
        self._scene_mouse_slot = self._on_scene_mouse_moved
        self._glw.scene().sigMouseMoved.connect(self._scene_mouse_slot)
        self._scene_click_slot = self._on_scene_mouse_clicked
        self._glw.scene().sigMouseClicked.connect(self._scene_click_slot)
        self._frequency_range_slot = self._sync_frequency_ticks
        self._plot_magnitude.vb.sigXRangeChanged.connect(
            self._frequency_range_slot
        )
        self._interactive_range_slot = self._on_interactive_range_changed
        for plot in self.plots:
            plot.vb.sigRangeChangedManually.connect(
                self._interactive_range_slot
            )
        self.set_state("empty")
        self._plot_host.schedule_alignment()

    def refresh_theme(self):
        self._plot_host.refresh_theme()
        if self._overlay:
            for slot in self._slots:
                slot.color_key = None
            self._recolor_overlay_slots()
        else:
            response = display_data_color(FRF_RESPONSE_COLOR)
            faded = preblend(response, PLOT_COLORS["PLOT_BG"], 70)
            for curve in (self._magnitude_curve, self._phase_curve):
                curve.setPen(recolor_pen(curve.opts["pen"], response))
            for curve in (self._magnitude_low_curve, self._phase_low_curve):
                curve.setPen(recolor_pen(curve.opts["pen"], faded))
            recolor_curve(self._coherence_curve, stored=FRF_COHERENCE_COLOR)
        self._legend.refresh_theme()
        recolor_lines((self._threshold_line,), "PLOT_THRESHOLD_LINE")
        recolor_frequency_cursors(self)
        self._empty_hint.refresh_theme()
        self._project_remarks()
        self._pinned_overlay.reproject()
        self._project_frequency_cursors()

    def _store_empty_hint_state(self, item, text):
        self._empty_hint_item = item
        self._empty_hint_text = text

    def _make_cursor_lines(self, color):
        lines = []
        for plot in self.plots:
            line = pg.InfiniteLine(
                angle=90, movable=False, pen=pg.mkPen(color, width=1.2)
            )
            line.setZValue(50)
            line.hide()
            plot.addItem(line, ignoreBounds=True)
            lines.append(line)
        return lines

    def _interactive_curves(self):
        """Every pooled slot's strokes; hidden ones simply are not judged."""
        curves = []
        for slot in self._slots:
            curves.extend(slot.interactive_curves())
        return tuple(curves)

    @staticmethod
    def _set_curve_aa(curve, on) -> None:
        on = bool(on)
        try:
            curve.opts["antialias"] = on
        except (AttributeError, TypeError):
            pass
        # pyqtgraph applies PlotDataItem AA to its child PlotCurveItem only
        # through setData().  Zooming intentionally does not call setData(),
        # so update the painted child directly.
        child = getattr(curve, "curve", None)
        if child is not None:
            try:
                child.opts["antialias"] = on
                child.update()
            except (AttributeError, RuntimeError, TypeError):
                pass

    def _ink_rows(self):
        """The three (ViewBox owner, curves that paint into it) pairs.

        The faded low-coherence curves carry the FULL magnitude/phase arrays
        (see ``_apply_curve_data``), so when fading is on they are a second
        full-length stroke per row and must be counted — their ink is real
        ink. The scatter overlays are not: they mark isolated bins only.
        """
        # Multi-output: every visible pair's strokes are summed into the same
        # three rows -- the cost of an overlay is the ink of ALL its curves.
        # Hidden pairs are skipped by the isVisible() check in the walk.
        return (
            (self._plot_magnitude, tuple(
                curve for slot in self._slots
                for curve in (slot.magnitude, slot.magnitude_low)
            )),
            (self._plot_phase, tuple(
                curve for slot in self._slots
                for curve in (slot.phase, slot.phase_low)
            )),
            (self._plot_coherence, tuple(slot.coherence for slot in self._slots)),
        )

    def _frf_draw_totals(self):
        """Return ``(ink_dev_px, drawn_points)`` over the three rows, or None.

        One walk for both legs: each visible curve's Y array is read once and
        charged to its own row's Y span and row height, because the three rows
        have independent Y geometry (the coherence row's span is pinned to
        [0, 1], which is why a full-height coherence stroke is the most
        expensive ink this canvas can paint).

        ``None`` means "could not measure", which is NOT the same as zero —
        CLAUDE.md's ink rule is explicit that an unmeasured curve must never be
        treated as costing nothing.
        """
        try:
            dpr = float(self.devicePixelRatioF())
        except (AttributeError, RuntimeError, TypeError, ValueError):
            return None
        total_ink = 0.0
        total_points = 0
        for plot, curves in self._ink_rows():
            try:
                view_box = plot.vb
                # enableAutoRange is applied LAZILY, and the discrete 0 ms
                # timer can run before the first paint has flushed it. Without
                # this the Y span read below would be the PREVIOUS result's.
                view_box.updateAutoRange()
                lo, hi = view_box.viewRange()[1]
                y_span = float(hi) - float(lo)
                row_height = float(view_box.sceneBoundingRect().height())
            except (AttributeError, IndexError, RuntimeError, TypeError,
                    ValueError):
                return None
            for curve in curves:
                try:
                    if not curve.isVisible():
                        continue
                    values = curve.getData()[1]
                except (AttributeError, IndexError, RuntimeError, TypeError):
                    return None
                if values is None:
                    continue
                total_ink += envelope_ink_dev_px(
                    values,
                    y_span=y_span,
                    row_height_px=row_height,
                    dpr=dpr,
                )
                total_points += int(np.asarray(values).size)
        return total_ink, total_points

    def _frf_ink_total(self):
        """Summed three-row ink in device pixels, or ``None`` if unmeasurable."""
        totals = self._frf_draw_totals()
        return None if totals is None else totals[0]

    def _frf_point_total(self):
        """Summed drawn points across the three rows' visible curves."""
        totals = self._frf_draw_totals()
        return None if totals is None else totals[1]

    def _frf_aa_allowed(self) -> bool:
        """AND of the ink leg and the drawn-point leg, both with hysteresis.

        The two legs are orthogonal, and the spec §5 calibration is explicit
        that neither substitutes for the other: a clean FRF keeps ink flat
        while its frame cost grows with bin count, and a 2k-bin noisy FRF
        keeps its point count low while its ink explodes. Rejecting on either
        is correct; requiring both to fail would let each pathology through.
        """
        totals = self._frf_draw_totals()
        if totals is None:
            # Unknown is not cheap. Refuse this frame WITHOUT touching the
            # hysteresis state, so one unreadable curve cannot re-seed the
            # gate on a fiction.
            self._aa_block_reason = "unknown-ink"
            return False
        ink, points = totals
        self._frf_last_point_total = points
        if not self._frf_ink_seeded:
            # A replacement result is seeded against the OFF threshold, so it
            # starts allowed only if it is comfortably affordable.
            self._frf_ink_allowed = ink <= _FRF_INK_AA_OFF
            self._frf_ink_seeded = True
        elif ink <= _FRF_INK_AA_ON:
            self._frf_ink_allowed = True
        elif ink > _FRF_INK_AA_OFF:
            self._frf_ink_allowed = False
        if not self._frf_point_seeded:
            self._frf_point_allowed = points <= _FRF_POINT_AA_OFF
            self._frf_point_seeded = True
        elif points <= _FRF_POINT_AA_ON:
            self._frf_point_allowed = True
        elif points > _FRF_POINT_AA_OFF:
            self._frf_point_allowed = False
        if not self._frf_ink_allowed:
            self._aa_block_reason = "high-ink"
            return False
        if not self._frf_point_allowed:
            self._aa_block_reason = "high-density"
            return False
        self._aa_block_reason = None
        return True

    def _reset_aa_gates(self) -> None:
        """Re-seed both AA legs for a replacement result."""
        self._frf_ink_allowed = False
        self._frf_ink_seeded = False
        self._frf_point_allowed = False
        self._frf_point_seeded = False

    def _frf_view_signature(self):
        """Identity of the geometry an AA verdict was measured for.

        Everything that changes what gets painted, and nothing that does not:
        the bin count, each row's quantized Y span and integer row height, the
        pixel width, and the display parameters that reshape the curves
        (frequency/magnitude scale, phase wrapping, fading and its threshold).
        Used as the backstop blacklist key, so it must be hashable and stable
        across a rebuild of the same view. It flushes the lazy auto-range for
        the same reason ``_frf_draw_totals`` does, and so that the key a
        verdict is FILED under is read from the same geometry the verdict was
        MEASURED on — otherwise a blacklist entry could never be matched back.
        """
        try:
            spans = []
            heights = []
            for plot in self.plots:
                view_box = plot.vb
                view_box.updateAutoRange()
                lo, hi = view_box.viewRange()[1]
                spans.append(_quantize_y_span_key(float(hi) - float(lo)))
                heights.append(
                    int(round(view_box.sceneBoundingRect().height()))
                )
            width = int(
                round(self._plot_magnitude.vb.sceneBoundingRect().width())
            )
        except (AttributeError, IndexError, RuntimeError, TypeError,
                ValueError):
            return None
        params = self._display_params
        return (
            self._drawn_bin_signature(),
            tuple(spans),
            tuple(heights),
            width,
            str(params.get("frequency_scale")),
            str(params.get("magnitude_scale")),
            str(params.get("phase_mode")),
            bool(params.get("fade_low_coherence")),
            float(params.get("coherence_threshold", 0.0)),
        )

    def _aa_timer_alive(self, timer):
        if timer is None:
            return None
        try:
            if sip.isdeleted(self) or sip.isdeleted(timer):
                return None
        except RuntimeError:
            # sip wrapper already gone; nothing left to start/stop.
            return None
        return timer

    def _stop_aa_timers(self, *_args) -> None:
        for name in ("_aa_idle_timer", "_discrete_aa_timer"):
            timer = self._aa_timer_alive(getattr(self, name, None))
            if timer is None:
                continue
            try:
                timer.stop()
            except RuntimeError:
                # QTimer C++ object already deleted with the canvas.
                continue

    def _aa_timers_active(self) -> bool:
        for name in ("_aa_idle_timer", "_discrete_aa_timer"):
            timer = self._aa_timer_alive(getattr(self, name, None))
            if timer is None:
                continue
            try:
                if timer.isActive():
                    return True
            except RuntimeError:
                continue
        return False

    def arm_discrete_aa(self) -> None:
        """Render a result AA-off now and settle AA on the next event turn.

        Spec §3.4 step 1. The caller (a recompute, a display-parameter change,
        a View switch) gets a cheap non-AA frame and returns; the antialiased
        frame — if the gate allows one at all — arrives one event-loop turn
        later instead of inside the call.
        """
        for curve in self._interactive_curves():
            self._set_curve_aa(curve, False)
        self._aa_on = False
        self._close_aa_backstop_session()
        self._reset_aa_gates()
        self._aa_block_reason = None
        self._stop_aa_timers()
        timer = self._aa_timer_alive(getattr(self, "_discrete_aa_timer", None))
        if timer is None:
            self._discrete_quality_deferred = False
        elif self._discrete_quality_hold is not None:
            self._discrete_quality_deferred = True
        else:
            self._discrete_quality_deferred = False
            timer.start()
        self._emit_quality_status()

    def section_quality_pending(self) -> bool:
        """Whether this canvas still has a deferred or scheduled AA decision."""
        return self._discrete_quality_deferred or self._aa_timers_active()

    def hold_discrete_quality(self, token) -> None:
        """Defer the discrete AA upgrade while a page transition holds ``token``."""
        self._discrete_quality_hold = token
        if self._aa_on and not retained_aa_is_cheap(
            self._aa_latch, (self._frf_view_signature(), self.devicePixelRatioF()),
        ):
            self.disable_interactive_quality()
            self._discrete_quality_deferred = True
        timer = self._aa_timer_alive(getattr(self, "_discrete_aa_timer", None))
        if timer is not None and timer.isActive():
            timer.stop()
            self._discrete_quality_deferred = True

    def release_discrete_quality(self, token) -> None:
        """Arm one deferred discrete settle after the matching transition."""
        if self._discrete_quality_hold != token:
            return
        self._discrete_quality_hold = None
        deferred = self._discrete_quality_deferred
        self._discrete_quality_deferred = False
        idle = self._aa_timer_alive(self._aa_idle_timer)
        if not deferred or (idle is not None and idle.isActive()):
            return
        timer = self._aa_timer_alive(getattr(self, "_discrete_aa_timer", None))
        if timer is not None:
            timer.start()
        self._emit_quality_status()

    def disable_interactive_quality(self) -> None:
        """Use AA-off curves while an FRF pan or zoom is in progress."""
        timers_were_active = self._aa_timers_active()
        self._discrete_quality_deferred = False
        self._stop_aa_timers()
        self._close_aa_backstop_session()
        if not self._aa_on:
            # Hot path: after the first pan/zoom tick AA is already off. Only
            # rebuild the reader-facing status when cancelling a pending
            # upgrade actually changed it (yellow -> red).
            if timers_were_active:
                self._emit_quality_status()
            return
        for curve in self._interactive_curves():
            self._set_curve_aa(curve, False)
        self._aa_on = False
        self._glw.update()
        self._emit_quality_status()

    def schedule_idle_quality(self) -> None:
        """Restore anti-aliasing only after the interactive gesture settles."""
        timer = self._aa_timer_alive(getattr(self, "_aa_idle_timer", None))
        if timer is not None:
            timer.start()
        self._emit_quality_status()

    def _enable_idle_quality(self) -> None:
        if sip.isdeleted(self):
            return
        if self._discrete_quality_hold is not None:
            self._discrete_quality_deferred = not self._aa_on
            return
        if analysis_in_live_resize(self):
            self.schedule_idle_quality()
            return
        if self._aa_on:
            if self._remarks and not QApplication.mouseButtons():
                settle_remarks(self, self._remarks)
            self._stop_aa_timers()
            return
        if QApplication.mouseButtons() != Qt.NoButton:
            # Still hands-on: fall back to the continuous path's quiet window
            # rather than re-deciding on every event turn.
            self.schedule_idle_quality()
            return
        self._stop_aa_timers()
        settle_remarks(self, self._remarks)
        signature = self._frf_view_signature()
        if self._aa_latch.blocked(signature):
            # This geometry already paid its one bad AA frame.
            self._aa_block_reason = "aa-backstop"
            self._emit_quality_status()
            return
        if not self._frf_aa_allowed():
            self._emit_quality_status()
            return
        for curve in self._interactive_curves():
            self._set_curve_aa(curve, True)
        self._aa_on = True
        self._open_aa_backstop_session(signature)
        self._glw.update()
        self._emit_quality_status()

    # ------------------------------------------------------------------
    # Measured-frame backstop (spec §3.3): the Qt half. The arithmetic and
    # the bookkeeping live in AaFrameLatch, which is safe to run inside a
    # paint; turning AA back off is a scene mutation and is not, so it is
    # deferred onto a zero-delay, epoch-tagged timer.
    # ------------------------------------------------------------------

    def _open_aa_backstop_session(self, signature) -> None:
        self._aa_latch.open(signature, memo_key=(signature, self.devicePixelRatioF()))
        self._aa_backstop_armed = True

    def _close_aa_backstop_session(self) -> None:
        if not self._aa_backstop_armed:
            return
        self._aa_backstop_armed = False
        self._aa_latch.close()

    def _note_aa_frame(self, frame_ms) -> None:
        """Feed one measured AA frame to the latch. Called FROM ``paintEvent``.

        The armed flag is the pairing token: it is raised only when AA is
        actually switched on and dropped on every path that switches it off,
        so a non-AA frame can never be miscounted as "the first AA frame".
        """
        if not self._aa_backstop_armed:
            return
        trip = self._aa_latch.note_frame(frame_ms)
        if trip is not None:
            self._trip_aa_backstop(trip[0], trip[1])

    def _trip_aa_backstop(self, reason: str, measured_ms: float) -> None:
        # Disarm FIRST: further frames of this session must not re-trip while
        # the deferred disable is still in flight.
        self._aa_backstop_armed = False
        self._aa_latch.reason = (str(reason), float(measured_ms))
        timer = self._aa_timer_alive(getattr(self, "_backstop_timer", None))
        if timer is None:
            logger.warning(
                "FRF AA backstop tripped (%s, %.1f ms) but its timer is gone; "
                "antialiasing stays on for this session",
                reason, float(measured_ms),
            )
            return
        try:
            timer.setProperty(
                _BACKSTOP_EPOCH_PROPERTY, int(self._aa_latch.epoch)
            )
            timer.start(0)
        except RuntimeError:
            logger.warning(
                "FRF AA backstop trip could not be queued", exc_info=True,
            )

    def _on_aa_backstop_timeout(self) -> None:
        """Deferred half of a trip: drop AA, but only for the epoch measured."""
        try:
            epoch = int(
                self._backstop_timer.property(_BACKSTOP_EPOCH_PROPERTY)
            )
        except (RuntimeError, TypeError, ValueError):
            return
        if epoch != int(self._aa_latch.epoch):
            # A rebuild or a newer session already superseded what was
            # measured; tearing AA off the CURRENT session would be wrong.
            return
        self.disable_interactive_quality()
        self._aa_block_reason = "aa-backstop"
        self._emit_quality_status()

    # ------------------------------------------------------------------
    # Natural-paint acknowledgement for local chart transitions.
    # Same fence as PgLineCanvas: one GraphicsView paint, not layout.
    # Magnitude / phase / coherence share ``_glw``; the ready set is this host.
    # ------------------------------------------------------------------

    # Same structural cap as the line canvas. Not shared: this request
    # still resets plot-host alignment and flushes autorange first, and the
    # geometry key's plots are magnitude, phase, coherence.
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

        Called after ``reset_alignment`` and ``updateAutoRange``. Paint
        still runs ``prepareForPaint`` later; doing it here makes the
        snapshot match that paint. RuntimeError means the view is already
        going away, and the geometry key then fails the request closed.
        """
        try:
            self._glw.scene().prepareForPaint()
        except (AttributeError, RuntimeError):
            return

    def _presentation_paint_ack_geometry_delta(self, previous, current) -> str:
        """Name which snapshot component moved. Plots are magnitude, phase, coherence."""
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
        names = ("magnitude", "phase", "coherence")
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
            for plot in self.plots:
                rect = plot.vb.sceneBoundingRect()
                x_range, y_range = plot.vb.viewRange()
                plots.append((
                    tuple(float(value) for value in rect.getRect()),
                    tuple(float(value) for value in x_range),
                    tuple(float(value) for value in y_range),
                ))
        except (AttributeError, RuntimeError, TypeError, ValueError):
            return None
        return (
            self.width(), self.height(),
            viewport.width(), viewport.height(),
            dpr,
            tuple(plots),
        )

    def request_presentation_paint_ack(self, request_id) -> bool:
        """Request one acknowledgement after the next natural viewport paint.

        Does not flush data, settle quality, run an event loop, or call
        ``repaint()``.  ``update()`` only schedules the ordinary QWidget paint
        whose completion is reported from the resident GraphicsView hook.
        ``layout_geometry_changed`` is not a ready signal.
        """
        self._cancel_presentation_paint_ack()
        host = getattr(self, "_plot_host", None)
        reset = getattr(host, "reset_alignment", None)
        if callable(reset):
            reset()
        # Magnitude/phase Y autorange is applied on the ViewBox, not on the
        # next expose.  Capture the settled ranges so the first natural paint
        # is not rejected as a geometry change.
        for plot in self.plots:
            try:
                plot.vb.updateAutoRange()
            except (AttributeError, RuntimeError, TypeError):
                pass
        if not self._presentation_paint_ack_visible():
            return False
        # Alignment and updateAutoRange above are FRF-specific. prepareForPaint
        # still has to run before the snapshot; line canvas has neither step.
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

    # ------------------------------------------------------------------
    # AA status (reader-facing traffic light). Shape mirrors
    # PgLineCanvas.quality_status so chart_stack.cards can consume both
    # without knowing which canvas it holds.
    # ------------------------------------------------------------------

    def quality_status(self):
        """Return the ``{state, tooltip}`` dict consumed by the quality dot."""
        if self._result is None or not self._has_drawn_bins():
            return {
                "state": "idle",
                "tooltip": "无曲线",
                "block_reason": "no-curves",
            }
        judged = []
        for curve in self._interactive_curves():
            try:
                if curve.isVisible():
                    judged.append(bool(curve.opts.get("antialias", False)))
            except (AttributeError, RuntimeError, TypeError):
                judged.append(False)
        if self._aa_on and judged and all(judged):
            return {"state": "green", "tooltip": "精细显示"}
        if self._aa_timers_active():
            return {"state": "yellow", "tooltip": "正在细化：等待空闲刷新"}
        reason = self._aa_block_reason
        if reason == "high-ink":
            return {
                "state": "preview",
                "tooltip": (
                    "流畅预览：相位翻转/相干填满绘图区，绘制量超预算"
                    "（已按墨迹预算关闭抗锯齿）"
                ),
                "block_reason": "high-ink",
            }
        if reason == "high-density":
            return {
                "state": "preview",
                "tooltip": (
                    f"流畅预览：曲线密度 {self._frf_last_point_total} "
                    f"> {_FRF_POINT_AA_OFF}"
                    "（已按墨迹预算关闭抗锯齿）"
                ),
                "block_reason": "high-density",
            }
        if reason == "aa-backstop":
            return {
                "state": "red",
                "tooltip": "绘制异常：实测帧超时",
                "block_reason": "aa-backstop",
            }
        if reason == "unknown-ink":
            return {
                "state": "red",
                "tooltip": "绘制异常：绘制量无法测量",
                "block_reason": "unknown-ink",
            }
        return {
            "state": "red",
            "tooltip": "绘制异常：抗锯齿未激活",
            "block_reason": None,
        }

    def _emit_quality_status(self) -> None:
        """Emit ``quality_status_changed`` only when the status changes."""
        try:
            status = self.quality_status()
        except (AttributeError, RuntimeError, TypeError, ValueError):
            logger.warning("FRF quality status unavailable", exc_info=True)
            return
        if status == self._last_quality_status:
            return
        self._last_quality_status = status
        self.quality_status_changed.emit(status)

    def _on_interactive_range_changed(self, *_args) -> None:
        """Treat native ViewBox wheel/pan updates like modifier-wheel zoom."""
        self.disable_interactive_quality()
        self.schedule_idle_quality()
        # sigRangeChangedManually is the pan / plain-wheel path. Modifier
        # wheel uses setXRange/setYRange and does not emit it.
        self._emit_visible_range_changed()

    def _reposition_empty_hint(self, *_args):
        self._empty_hint.reposition()

    def show_empty_hint(self, text):
        self._empty_hint.show(text)

    def clear_empty_hint(self):
        self._empty_hint.clear()

    def state(self) -> str:
        return self._state

    def set_state(self, state: str, detail=None) -> None:
        token = str(state)
        if token not in _STATE_TEXT:
            raise ValueError(f"unknown FRF canvas state: {state!r}")
        self._note_presentation_content_invalidated()
        self._cancel_presentation_paint_ack()
        self._state = token
        text = _STATE_TEXT[token]
        if detail:
            text = f"{text}：{detail}"
        self.show_empty_hint(text)

    def show_progress(self) -> None:
        self.set_state("progress")

    def show_error(self, detail=None) -> None:
        self.set_state("error", detail)

    def mark_stale(self) -> None:
        self.set_state("stale")

    def matches_display(self, display_params) -> bool:
        requested = self._normalise_display_params(dict(display_params))
        return all(self._display_params.get(k) == v for k, v in requested.items())

    def retains_single_pair(self, result, context) -> bool:
        return (
            not self._overlay and self._result is result and self._context == context
            and len(self._pair_draws) == 1
        )

    def retain_overlay(self, entries, *, focus_output, hidden_outputs,
                       input_text, status_text, status_detail) -> bool:
        """Keep only identical applied draws. Update legend intent in place."""
        if not self._overlay or len(entries) != len(self._pair_draws):
            return False
        for draw, entry in zip(self._pair_draws, entries):
            if (
                draw.result is not entry.result or draw.pair != entry.pair
                or draw.context != entry.context or draw.color != entry.color
                or draw.detail != entry.detail or draw.label != entry.label
            ):
                return False
        # Restoring a page retires the old popup's callbacks even when
        # the result and the legend rows are identical.
        self._legend.invalidate()
        previous = self._user_focus_output, self._hidden_outputs
        self._user_focus_output = normalize_key(focus_output)
        self._hidden_outputs = frozenset(map(normalize_key, hidden_outputs or ()))
        self._normalize_hidden_outputs()
        legend = self._overlay_input_text, self._overlay_status
        self._overlay_input_text = input_text
        self._overlay_status = status_text, status_detail
        if previous != (self._user_focus_output, self._hidden_outputs):
            self._after_pair_display_change(user=False)
        elif legend != (self._overlay_input_text, self._overlay_status):
            self._sync_legend()
        return True

    def set_result(self, result, display_params=None, context=None) -> None:
        """Single-pair adapter: the historical one-result entry point."""
        validate_frf_result_arrays(result)
        context = dict(context or {})
        pair = normalize_pair((context.get("input_source"), context.get("output_source")))
        draw = _PairDraw(pair=pair, result=result, context=context)
        self._accept_draws([draw], display_params, overlay=False)

    def set_results(self, entries, display_params=None, *, focus_output=None,
                    hidden_outputs=(), input_text="", status_text="",
                    status_detail="") -> None:
        """Ordered multi-output entry point (plan T7, spec S6).

        ``entries`` are :class:`FrfPairEntry` in the pane's selection order.
        Every entry is validated (dimensions, equal length within the entry,
        unique outputs) BEFORE anything on screen changes; different pairs
        may have different grids and lengths.  ``focus_output`` /
        ``hidden_outputs`` are the user's saved display intent; an invalid
        or hidden focus falls back to the first visible pair without being
        reported as a user choice.
        """
        checked = validate_frf_entries(entries)
        draws = [
            _PairDraw(
                pair=entry.pair, result=entry.result,
                # The entry's pair is the identity; the context only
                # describes it (labels, units) and may not contradict it.
                context={
                    **dict(entry.context or {}),
                    "input_source": entry.pair[0],
                    "output_source": entry.pair[1],
                },
                color=entry.color, detail=entry.detail, label=entry.label,
            )
            for entry in checked
        ]
        outputs = {draw.output for draw in draws}
        self._hidden_outputs = frozenset(
            key for key in map(normalize_key, hidden_outputs or ())
            if key is not None and key in outputs
        )
        self._user_focus_output = normalize_key(focus_output)
        self._overlay_input_text = str(input_text or "")
        self._overlay_status = (str(status_text or ""), str(status_detail or ""))
        self._accept_draws(draws, display_params, overlay=True)

    def _accept_draws(self, draws, display_params, *, overlay) -> None:
        from ._shared import notify_content_replacement

        # A new result can reuse every channel key. Retire old row actions
        # before replacing the binding, independently of display-only edits.
        self.bound_picture_owner = None
        self._legend.invalidate()
        notify_content_replacement(self)
        self._note_presentation_content_invalidated()
        self._cancel_presentation_paint_ack()
        self._cursor_data_revision += 1
        # Point labels include panel values, so a new calculation must
        # re-snap Y. Intent stays; Qt items are a projection.
        self._drop_remark_projection()
        self._overlay = bool(overlay)
        if not self._overlay:
            self._hidden_outputs = frozenset()
            self._user_focus_output = None
            self._overlay_input_text = ""
            self._overlay_status = ("", "")
        self._pair_draws = list(draws)
        self._normalize_hidden_outputs()
        self._pair_display_revision += 1
        focus = self._resolve_focus_draw()
        self._result = focus.result
        self._context = dict(focus.context)
        if display_params:
            self._display_params.update(
                self._normalise_display_params(dict(display_params))
            )
        self._state = "ready"
        self._hide_frequency_cursor_items()
        self.clear_empty_hint()
        self._render_result()
        self._sync_legend()
        # Spec §3.4 step 1: the caller returns after a cheap non-AA frame; the
        # gate and (if it allows one) the AA frame land on the next event turn.
        self.arm_discrete_aa()
        self._plot_host.schedule_alignment()
        self._run_replot_callbacks()
        self._project_remarks()
        self._project_frequency_cursors()
        self.layout_geometry_changed.emit()

    def set_display_params(self, params) -> None:
        self._note_presentation_content_invalidated()
        self._cancel_presentation_paint_ack()
        self._cursor_data_revision += 1
        old_xlim = self.get_xlim()
        self._display_params.update(
            self._normalise_display_params(dict(params or {}))
        )
        if self._result is not None:
            # Magnitude scale, phase wrapping, and coherence presentation can
            # all change the value written into an existing remark label.
            self._drop_remark_projection()
            self._render_result()
            if old_xlim is not None:
                self.set_xlim(*old_xlim)
            # Magnitude scale / phase wrapping / fading all reshape the drawn
            # curves, so the previous AA verdict was about a different picture.
            self.arm_discrete_aa()
            self._project_remarks()
            self._project_frequency_cursors()
            self.layout_geometry_changed.emit()
            self._plot_host.schedule_alignment()

    @staticmethod
    def _normalise_display_params(params: dict) -> dict:
        """Strip/lower frequency_scale so ``"Log"`` matches batch FRF specs."""
        if "frequency_scale" in params:
            params["frequency_scale"] = str(
                params["frequency_scale"]
            ).strip().lower()
        return params

    def display_params(self) -> dict:
        return dict(self._display_params)

    def _render_result(self) -> None:
        if self._result is None or not self._pair_draws:
            return
        log_frequency = str(self._display_params["frequency_scale"]).lower() == "log"
        db = str(self._display_params["magnitude_scale"]).lower() == "db"
        unwrapped = str(self._display_params["phase_mode"]).lower() == "unwrapped"
        for draw in self._pair_draws:
            # Each pair on its OWN grid: never index one pair by another's
            # bins, never fill its invalid bins.
            frequencies, transfer, coherence = validate_frf_result_arrays(draw.result)
            mask = frequencies > 0 if log_frequency else np.ones(frequencies.shape, dtype=bool)
            draw.frequencies = frequencies[mask].copy()
            draw.ordered_margin = (
                grid_half_step(draw.frequencies)
                if self._overlay and np.all(np.isfinite(draw.frequencies))
                and np.all(np.diff(draw.frequencies) > 0) else None
            )
            draw_transfer = transfer[mask]
            draw.coherence = coherence[mask].copy()
            draw.magnitude = (
                magnitude_db(draw_transfer) if db else magnitude_linear(draw_transfer)
            )
            draw.phase = (
                phase_unwrapped_deg(draw_transfer) if unwrapped
                else phase_wrapped_deg(draw_transfer)
            )
        self._mirror_focus_arrays()
        if db:
            self._plot_magnitude.setLabel("left", "Magnitude (dB)")
        else:
            self._plot_magnitude.setLabel(
                "left", f"Magnitude ({self._magnitude_axis_unit()})"
            )

        for plot in self.plots:
            plot.setLogMode(x=log_frequency, y=False)
        self._sync_frequency_ticks()
        self._threshold_line.setValue(float(self._display_params["coherence_threshold"]))
        self._apply_curve_data()
        self._plot_coherence.setYRange(0.0, 1.0, padding=0)
        self._plot_coherence.vb.enableAutoRange(axis="y", enable=False)
        if self._has_drawn_bins():
            self.reset_view_to_data_extents()

    # -- multi-output overlay ------------------------------------------------

    def _visible_draws(self):
        return [
            draw for draw in self._pair_draws
            if not (self._overlay and draw.output in self._hidden_outputs)
        ]

    def _has_drawn_bins(self) -> bool:
        return any(draw.frequencies.size for draw in self._visible_draws())

    def _drawn_bin_signature(self):
        if not self._overlay:
            return int(self._draw_frequencies.size)
        return tuple(
            (draw.output, int(draw.frequencies.size)) for draw in self._visible_draws()
        )

    def _normalize_hidden_outputs(self) -> None:
        """At least one pair stays visible; the first is shown again."""
        if not self._overlay or not self._pair_draws:
            self._hidden_outputs = frozenset()
            return
        outputs = [draw.output for draw in self._pair_draws]
        hidden = frozenset(key for key in self._hidden_outputs if key in outputs)
        if len(hidden) >= len(outputs):
            hidden = hidden - {outputs[0]}
        self._hidden_outputs = hidden

    def _resolve_focus_draw(self):
        """User focus if visible, else the first visible pair (S6.1)."""
        visible = self._visible_draws() or self._pair_draws
        chosen = next(
            (draw for draw in visible if draw.output == self._user_focus_output),
            visible[0],
        )
        self._focus_output = chosen.output
        return chosen

    def _focus_draw(self):
        for draw in self._pair_draws:
            if draw.output == self._focus_output:
                return draw
        return self._pair_draws[0] if self._pair_draws else None

    def _mirror_focus_arrays(self) -> None:
        draw = self._resolve_focus_draw()
        self._result = draw.result
        self._context = dict(draw.context)
        self._draw_frequencies = draw.frequencies
        self._draw_magnitude = draw.magnitude
        self._draw_phase = draw.phase
        self._draw_coherence = draw.coherence

    def _magnitude_axis_unit(self) -> str:
        """Linear magnitude unit.  An overlay never claims an unverified unit."""
        if not self._overlay:
            return self._ratio_unit_label()
        labels = set()
        for draw in self._visible_draws():
            output_unit = str(draw.context.get("output_unit") or "").strip()
            input_unit = str(draw.context.get("input_unit") or "").strip()
            if not output_unit or not input_unit:
                return "单位未核实"
            labels.add("1" if output_unit == input_unit else f"{output_unit}/{input_unit}")
        if len(labels) == 1:
            return labels.pop()
        return "单位不一致" if labels else "ratio"

    def _slot(self, index: int) -> _FrfCurveSlot:
        while len(self._slots) <= index:
            self._slots.append(_FrfCurveSlot(
                self.plots, display_data_color(FRF_RESPONSE_COLOR),
                display_data_color(FRF_COHERENCE_COLOR),
            ))
        return self._slots[index]

    def _recolor_overlay_slots(self) -> None:
        for index, draw in enumerate(self._pair_draws):
            slot = self._slot(index)
            key = (draw.color, PLOT_COLORS["PLOT_BG"])
            if slot.color_key == key:
                continue
            color = display_data_color(draw.color or FRF_RESPONSE_COLOR)
            # Same color for a pair in all three panels (spec S6.1).
            slot.recolor(color, color)
            slot.color_key = key

    def _restore_legacy_slot_colors(self) -> None:
        slot = self._slots[0]
        if slot.color_key == "legacy":
            return
        response = display_data_color(FRF_RESPONSE_COLOR)
        slot.recolor(response, display_data_color(FRF_COHERENCE_COLOR), points=False)
        for item in (slot.magnitude_low_points, slot.phase_low_points):
            item.setSymbolBrush(pg.mkBrush(preblend(response, PLOT_COLORS["PLOT_BG"], 70)))
        slot.magnitude_singletons.setSymbolBrush(pg.mkBrush(23, 105, 224, 255))
        slot.phase_singletons.setSymbolBrush(pg.mkBrush(23, 105, 224, 255))
        slot.coherence_singletons.setSymbolBrush(pg.mkBrush(15, 159, 131, 255))
        slot.color_key = "legacy"

    def _apply_slot_z(self) -> None:
        for index, slot in enumerate(self._slots):
            draw = self._pair_draws[index] if index < len(self._pair_draws) else None
            focus = draw is not None and draw.output == self._focus_output
            slot.set_z(1.0 if focus else 0.0)

    def _sync_legend(self) -> None:
        if not self._overlay:
            self._legend.hide()
            self._legend.set_pairs((), focus=None, hidden=())
            return
        rows = tuple(
            FrfLegendRow(
                key=draw.output,
                label=draw.label or str(draw.output[1]),
                color=draw.color or FRF_RESPONSE_COLOR,
                tooltip=draw.detail or draw.label,
                chip_text=str(draw.context.get("output_label") or draw.output[1]),
                input_label=str(draw.context.get("input_label") or draw.pair[0][1]),
                input_unit=str(draw.context.get("input_unit") or ""),
            )
            for draw in self._pair_draws
        )
        status_text, status_detail = self._overlay_status
        self._legend.set_pairs(
            rows, focus=self._focus_output, hidden=self._hidden_outputs,
            input_text=self._overlay_input_text,
            status_text=status_text, status_detail=status_detail,
        )
        self._legend.show()

    def set_overlay_status(self, status_text="", status_detail="") -> None:
        """Round status beside the legend (k/N done, failures, last result)."""
        self._overlay_status = (str(status_text or ""), str(status_detail or ""))
        if self._overlay:
            self._sync_legend()

    def overlay_status(self) -> tuple[str, str]:
        return self._overlay_status

    def overlay_mode(self) -> bool:
        return bool(self._overlay)

    def pair_outputs(self) -> tuple:
        """Outputs of the drawn pairs, in selection order."""
        return tuple(draw.output for draw in self._pair_draws)

    def drawn_pairs(self) -> tuple:
        return tuple(draw.pair for draw in self._pair_draws)

    def hidden_outputs(self) -> tuple:
        return tuple(draw.output for draw in self._pair_draws
                     if draw.output in self._hidden_outputs)

    def focus_output(self):
        return self._focus_output if self._overlay else None

    def frf_overlay_signature(self):
        """What the overlay shows: pairs in order, hidden set, focus, revision.

        Display-only identity for captures (T8): it changes with visibility
        and focus but never asks for a recompute.
        """
        if not self._overlay:
            return None
        return (
            tuple(draw.pair for draw in self._pair_draws),
            self.hidden_outputs(),
            self._focus_output,
            int(self._pair_display_revision),
        )

    def set_output_visible(self, output_key, visible, *, user=True) -> bool:
        """Show/hide one pair in all three panels; never recomputes."""
        if not self._overlay:
            return False
        key = normalize_key(output_key)
        if key is None or key not in self.pair_outputs():
            return False
        hidden = set(self._hidden_outputs)
        if visible:
            hidden.discard(key)
        else:
            if len(self._pair_draws) - len(hidden | {key}) < 1:
                # At least one pair stays visible (S6.1): refuse, resync.
                self._sync_legend()
                return False
            hidden.add(key)
        if frozenset(hidden) == self._hidden_outputs:
            return False
        self._hidden_outputs = frozenset(hidden)
        self._after_pair_display_change(user=user)
        return True

    def set_focus_output(self, output_key, *, user=True) -> bool:
        """Make one visible pair the current output; never recomputes."""
        if not self._overlay:
            return False
        key = normalize_key(output_key)
        visible = {draw.output for draw in self._visible_draws()}
        if key is None or key not in visible:
            return False
        if key == self._focus_output and key == self._user_focus_output:
            return False
        self._user_focus_output = key
        self._after_pair_display_change(user=user)
        return True

    def _after_pair_display_change(self, *, user) -> None:
        self._note_presentation_content_invalidated()
        self._cancel_presentation_paint_ack()
        self._cursor_data_revision += 1
        self._pair_display_revision += 1
        self._drop_remark_projection()
        self._mirror_focus_arrays()
        self._apply_slot_visibility()
        self._apply_slot_z()
        if not str(self._display_params["magnitude_scale"]).lower() == "db":
            self._plot_magnitude.setLabel(
                "left", f"Magnitude ({self._magnitude_axis_unit()})"
            )
        self._sync_legend()
        # A different set of visible strokes is a different picture for the
        # AA gate (ink of all visible curves) and for the backstop key.
        self.arm_discrete_aa()
        self._project_remarks()
        self._reproject_live_cursor()
        self.layout_geometry_changed.emit()
        self._emit_visible_range_changed()
        if user:
            self.pair_display_changed.emit({
                "hidden": self.hidden_outputs(),
                "focus": self._user_focus_output,
            })

    def _on_legend_visibility(self, output_key, visible) -> None:
        self.set_output_visible(output_key, bool(visible), user=True)

    def _on_legend_focus(self, output_key) -> None:
        if not self.set_focus_output(output_key, user=True):
            self._sync_legend()

    def _apply_slot_visibility(self) -> None:
        fade = bool(self._display_params["fade_low_coherence"])
        for index, slot in enumerate(self._slots):
            draw = self._pair_draws[index] if index < len(self._pair_draws) else None
            slot.fade = fade
            slot.visible = draw is not None and (
                not self._overlay or draw.output not in self._hidden_outputs
            )
            slot.apply_visibility()

    def _reproject_live_cursor(self) -> None:
        """Re-read the live cursor for the new focus; no FRF math reruns."""
        if self._cursor_mode == "single" and self._single_anchor_hz is not None:
            self._place_single(self._single_anchor_hz, reproject=True)
            return
        self._project_frequency_cursors()

    def _ratio_unit_label(self) -> str:
        output_unit = str(self._context.get("output_unit") or "").strip()
        input_unit = str(self._context.get("input_unit") or "").strip()
        if output_unit and input_unit:
            return "1" if output_unit == input_unit else f"{output_unit}/{input_unit}"
        if output_unit:
            return output_unit
        if input_unit:
            return f"1/{input_unit}"
        return "ratio"

    def _pair_magnitude_unit_suffix(self, context) -> str:
        """``_magnitude_unit_suffix`` for one pair's own units."""
        if str(self._display_params.get("magnitude_scale")).lower() == "db":
            return " dB"
        output_unit = str(context.get("output_unit") or "").strip()
        input_unit = str(context.get("input_unit") or "").strip()
        if output_unit and input_unit:
            unit = "1" if output_unit == input_unit else f"{output_unit}/{input_unit}"
        elif output_unit:
            unit = output_unit
        elif input_unit:
            unit = f"1/{input_unit}"
        else:
            unit = "ratio"
        return "" if unit in ("ratio", "1") else f" {unit}"

    def _magnitude_unit_suffix(self) -> str:
        """Return the unit written after the cursor's ``|H|`` value.

        The magnitude panel's own axis label already carries this unit; the
        readout used to print a bare number, so a dB figure and a linear ratio
        were indistinguishable. ``"ratio"``/``"1"`` are dropped because a
        trailing ``1`` reads as part of the number.
        """
        if str(self._display_params.get("magnitude_scale")).lower() == "db":
            return " dB"
        unit = self._ratio_unit_label()
        return "" if unit in ("ratio", "1") else f" {unit}"

    def _apply_curve_data(self) -> None:
        threshold = float(self._display_params["coherence_threshold"])
        fade = bool(self._display_params["fade_low_coherence"])
        if self._overlay:
            self._recolor_overlay_slots()
        else:
            self._restore_legacy_slot_colors()
        for index, draw in enumerate(self._pair_draws):
            self._apply_slot_data(
                self._slot(index), draw.frequencies, draw.magnitude,
                draw.phase, draw.coherence, threshold=threshold, fade=fade,
            )
        for slot in self._slots[len(self._pair_draws):]:
            slot.clear()
        self._apply_slot_visibility()
        self._apply_slot_z()

    @staticmethod
    def _apply_slot_data(slot, frequencies, magnitude, phase, coherence, *,
                         threshold, fade) -> None:
        low = ~np.isfinite(coherence) | (coherence < threshold)
        if fade:
            high_magnitude = magnitude.copy()
            high_phase = phase.copy()
            high_magnitude[low] = np.nan
            high_phase[low] = np.nan
            low_magnitude = magnitude
            low_phase = phase
            low_only_magnitude = np.where(low, magnitude, np.nan)
            low_only_phase = np.where(low, phase, np.nan)
        else:
            high_magnitude = magnitude
            high_phase = phase
            low_magnitude = np.empty(0, dtype=float)
            low_phase = np.empty(0, dtype=float)
            low_only_magnitude = np.empty(0, dtype=float)
            low_only_phase = np.empty(0, dtype=float)
        slot.magnitude.setData(frequencies, high_magnitude, connect="finite")
        slot.phase.setData(frequencies, high_phase, connect="finite")
        low_x = frequencies if fade else np.empty(0, dtype=float)
        slot.magnitude_low.setData(low_x, low_magnitude, connect="finite")
        slot.phase_low.setData(low_x, low_phase, connect="finite")
        # ScatterPlotItem computes bounds with nanmin/nanmax.  Supplying a
        # full-length all-NaN array raises during Qt auto-range, so point
        # overlays receive only actual finite low-coherence bins.  This also
        # keeps an isolated low bin visible even when line gaps surround it.
        magnitude_singletons = _finite_singleton_mask(frequencies, high_magnitude)
        phase_singletons = _finite_singleton_mask(frequencies, high_phase)
        slot.magnitude_singletons.setData(
            frequencies[magnitude_singletons], high_magnitude[magnitude_singletons],
        )
        slot.phase_singletons.setData(
            frequencies[phase_singletons], high_phase[phase_singletons],
        )
        if fade:
            low_magnitude_singletons = _finite_singleton_mask(
                frequencies, low_only_magnitude
            )
            low_phase_singletons = _finite_singleton_mask(frequencies, low_only_phase)
            slot.magnitude_low_points.setData(
                frequencies[low_magnitude_singletons],
                low_only_magnitude[low_magnitude_singletons],
            )
            slot.phase_low_points.setData(
                frequencies[low_phase_singletons],
                low_only_phase[low_phase_singletons],
            )
        else:
            slot.magnitude_low_points.setData([], [])
            slot.phase_low_points.setData([], [])
        # A missing coherence bin stays a gap (``connect="finite"``); it is
        # never drawn as zero.
        coherence_singletons = _finite_singleton_mask(frequencies, coherence)
        slot.coherence_singletons.setData(
            frequencies[coherence_singletons], coherence[coherence_singletons],
        )
        slot.coherence.setData(frequencies, coherence, connect="finite")

    def _sync_frequency_ticks(self, *_args) -> None:
        axes = [plot.getAxis("bottom") for plot in self.plots]
        if not self._is_log_frequency():
            # A restored linear scale may reuse this axis after a log view.
            # Do not let its former 2..9 decade positions shorten unrelated
            # adaptive linear ticks in the custom draw path.
            for axis in axes:
                setattr(axis, "_frf_minor_tick_values", ())
                axis.setTicks(None)
            return
        lo, hi = self._plot_magnitude.vb.viewRange()[0]
        # Shared with the batch report's log frequency axis so a zoom and its
        # exported PNG agree on which frequencies get labelled.
        ticks = log_frequency_tick_levels(float(lo), float(hi))
        if not ticks:
            # Degenerate view range mid-transition; keep the existing row
            # rather than blanking the axis.
            return
        minor_ticks = log_frequency_minor_tick_levels(lo, hi, ticks)
        for axis in axes:
            setter = getattr(axis, "set_frf_log_ticks", None)
            if callable(setter):
                setter(ticks, minor_ticks)
            else:
                axis.setTicks([
                    list(ticks), [(value, "") for value in minor_ticks],
                ])

    def set_xlim(self, xmin, xmax) -> None:
        lo, hi = float(xmin), float(xmax)
        if hi <= lo:
            raise ValueError("xmax must be greater than xmin")
        if self._is_log_frequency() and lo <= 0:
            positive = self._visible_frequency_union()
            positive = positive[positive > 0]
            if positive.size:
                lo = float(positive.min())
        self._plot_magnitude.setXRange(
            self._hz_to_view_x(lo), self._hz_to_view_x(hi), padding=0
        )
        self._emit_visible_range_changed()

    def get_xlim(self):
        if self._result is None:
            return None
        view_range = self._plot_magnitude.vb.viewRange()[0]
        return tuple(self._view_x_to_hz(value) for value in view_range)

    def get_visible_xlim(self):
        """Physical Hz window used by UltraView. Empty results stay None."""
        return self.get_xlim()

    def get_data_x_union(self):
        """Return ``(lo, hi)`` of the plotted analysis time window, or None.

        FRF's chart X is frequency, but「全部」/ draft-local checks need the
        *time* extent that produced this result. Prefer
        ``FrfEffectiveFacts.time_start/time_end`` (same contract shape as
        ``PgTimedomainCanvas.get_data_x_union``: raw data span or None).
        """
        result = self._result
        if result is None:
            return None
        effective = getattr(result, "effective", None)
        if effective is None:
            return None
        try:
            lo = float(effective.time_start)
            hi = float(effective.time_end)
        except (TypeError, ValueError, AttributeError):
            return None
        if not (np.isfinite(lo) and np.isfinite(hi)) or hi <= lo:
            return None
        return lo, hi

    def _is_log_frequency(self) -> bool:
        return str(self._display_params.get("frequency_scale")).lower() == "log"

    def _hz_to_view_x(self, frequency: float) -> float:
        value = float(frequency)
        if not self._is_log_frequency():
            return value
        if value <= 0:
            raise ValueError("log-frequency view requires positive Hz")
        return float(np.log10(value))

    def _view_x_to_hz(self, coordinate: float) -> float:
        value = float(coordinate)
        return float(10.0 ** value) if self._is_log_frequency() else value

    def set_ylim(self, panel, ymin, ymax) -> None:
        plot = self._plot_for_panel(panel)
        lo, hi = float(ymin), float(ymax)
        if hi <= lo:
            raise ValueError("ymax must be greater than ymin")
        if str(panel) == "coherence":
            lo, hi = 0.0, 1.0
        plot.vb.enableAutoRange(axis="y", enable=False)
        plot.setYRange(lo, hi, padding=0)
        self._emit_visible_range_changed()

    def get_ylim(self, panel):
        plot = self._plot_for_panel(panel)
        return tuple(float(value) for value in plot.vb.viewRange()[1])

    def get_ylims(self):
        return {name: self.get_ylim(name) for name in ("magnitude", "phase", "coherence")}

    def get_visible_ylims(self):
        """Stable magnitude/phase/coherence windows, or None with no result."""
        if self._result is None:
            return None
        return self.get_ylims()

    def _emit_visible_range_changed(self) -> None:
        if self._result is None:
            return
        self.visible_range_changed.emit()

    def _plot_for_panel(self, panel):
        try:
            return {
                "magnitude": self._plot_magnitude,
                "phase": self._plot_phase,
                "coherence": self._plot_coherence,
            }[str(panel)]
        except KeyError:
            raise ValueError(f"unknown FRF panel: {panel!r}") from None

    def set_remark_enabled(self, enabled: bool) -> None:
        """Enable the shared add/delete point-remark interaction for FRF."""
        self._remark_enabled = bool(enabled)
        self._remark_interaction.set_enabled(
            self._remark_enabled,
            viewport=self._remark_viewport,
            menu_viewboxes=tuple(plot.vb for plot in self.plots),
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
        self._remark_artist.clear(self._remarks)

    def _project_remarks(self) -> None:
        self._drop_remark_projection()
        for item in list(self._remark_intent.items):
            before = len(self._remarks)
            self._restore_one_remark(item)
            if len(self._remarks) > before:
                self._remarks[-1]["_intent"] = item

    def snapshot_remarks(self):
        return self._remark_intent.snapshot(self._remarks)

    def restore_remarks(self, payload) -> None:
        self._remark_intent.replace(payload)
        self._project_remarks()

    def _overlay_source(self):
        raw = self._context.get("output_source")
        if isinstance(raw, (list, tuple)) and len(raw) == 2:
            return (str(raw[0]), str(raw[1]))
        return None

    def _attach_remark(self, remark):
        self._remarks.append(remark)
        label = remark["text"]
        label.enable_delete()
        label.delete_requested.connect(partial(self._remove_remark, remark))
        position_remark(self, remark)

    def _restore_one_remark(self, item) -> None:
        if not isinstance(item, dict):
            return
        panel = str(item.get("panel") or "magnitude")
        try:
            frequency = float(item["x"])
        except (KeyError, TypeError, ValueError):
            return
        source = item.get("source")
        if self._overlay:
            # Pair-level: project onto the remark's OWN pair, never the
            # current output; a hidden or vanished pair draws nothing.
            draw = self._draw_for_remark(item)
            if draw is None or draw.output in self._hidden_outputs:
                return
            point = self._remark_point_at(
                panel, frequency, draw=draw,
                label_dx=item.get("label_dx"), label_dy=item.get("label_dy"),
            )
            if point is None:
                return
            remark = self._remark_artist.add(point)
            remark["panel"] = panel
            remark["source"] = draw.output
            remark["input_source"] = draw.pair[0]
            self._attach_remark(remark)
            return
        overlay = self._overlay_source()
        if source is not None and overlay is not None:
            parsed = (str(source[0]), str(source[1])) if (
                isinstance(source, (list, tuple)) and len(source) == 2
            ) else None
            if parsed is not None and parsed != overlay:
                return
            if not self._remark_input_matches(item, self._context.get("input_source")):
                return
        point = self._remark_point_at(
            panel, frequency,
            label_dx=item.get("label_dx"),
            label_dy=item.get("label_dy"),
        )
        if point is None:
            return
        remark = self._remark_artist.add(point)
        remark["panel"] = panel
        if overlay is not None:
            remark["source"] = overlay
        elif source is not None:
            remark["source"] = source
        input_source = item.get("input_source")
        if input_source is not None:
            remark["input_source"] = input_source
        self._attach_remark(remark)

    @staticmethod
    def _remark_input_matches(item, input_source) -> bool:
        """Legacy remarks (no ``input_source``) match by output alone."""
        saved = normalize_key(item.get("input_source"))
        if saved is None:
            return True
        return saved == normalize_key(input_source)

    def _draw_for_remark(self, item):
        output = normalize_key(item.get("source"))
        if output is None:
            return None
        for draw in self._pair_draws:
            if draw.output == output:
                return draw if self._remark_input_matches(item, draw.pair[0]) else None
        return None

    def _bump_markup_revision(self) -> None:
        self.markup_revision = int(self.markup_revision) + 1
        self.markup_revision_changed.emit()

    def remark_count(self) -> int:
        return len(self._remarks)

    def _remark_panel_at_scene_pos(self, scene_pos):
        if scene_pos is None:
            return None
        for panel, plot in (
            ("magnitude", self._plot_magnitude),
            ("phase", self._plot_phase),
            ("coherence", self._plot_coherence),
        ):
            if plot.vb.sceneBoundingRect().contains(scene_pos):
                return panel, plot
        return None

    def _remark_point_at(self, panel: str, frequency: float, *, draw=None,
                         label_dx=None, label_dy=None):
        if draw is None:
            frequencies = self._draw_frequencies
            arrays = (self._draw_magnitude, self._draw_phase, self._draw_coherence)
            colors = (FRF_RESPONSE_COLOR, FRF_RESPONSE_COLOR, FRF_COHERENCE_COLOR)
            ratio_unit = self._ratio_unit_label()
            idx = self._nearest_frequency_index(frequency)
        else:
            # An overlay remark reads its own pair's grid and color.
            frequencies = draw.frequencies
            arrays = (draw.magnitude, draw.phase, draw.coherence)
            colors = (draw.color or FRF_RESPONSE_COLOR,) * 3
            unit = self._pair_magnitude_unit_suffix(draw.context).strip()
            ratio_unit = unit or "ratio"
            finite = np.flatnonzero(np.isfinite(frequencies))
            idx = (
                None if finite.size == 0 else
                int(finite[np.argmin(np.abs(frequencies[finite] - float(frequency)))])
            )
        if idx is None:
            return None
        try:
            plot, values, color, unit_y = {
                "magnitude": (
                    self._plot_magnitude,
                    arrays[0],
                    colors[0],
                    "dB" if str(self._display_params.get("magnitude_scale")).lower() == "db"
                    else ratio_unit,
                ),
                "phase": (
                    self._plot_phase,
                    arrays[1],
                    colors[1],
                    "deg",
                ),
                "coherence": (
                    self._plot_coherence,
                    arrays[2],
                    colors[2],
                    "",
                ),
            }[str(panel)]
        except KeyError:
            raise ValueError(f"unknown FRF panel: {panel!r}") from None
        physical_frequency = float(frequencies[idx])
        value = float(values[idx])
        if not (np.isfinite(physical_frequency) and np.isfinite(value)):
            return None
        source = draw.output if draw is not None else self._overlay_source()
        return RemarkPoint(
            name=source[1] if source else "",
            vb=plot.vb,
            x=self._hz_to_view_x(physical_frequency),
            y=value,
            color=color,
            unit_x="Hz",
            unit_y=unit_y,
            display_x=physical_frequency,
            label_dx=label_dx,
            label_dy=label_dy,
        )

    def add_remark_at(self, panel: str, frequency: float) -> None:
        if not self._remark_enabled:
            return
        # Overlay: a new remark belongs to the CURRENT output's pair and keeps
        # that pair identity (output + input) for good.
        draw = self._focus_draw() if self._overlay else None
        point = self._remark_point_at(panel, frequency, draw=draw)
        if point is None:
            return
        remark = self._remark_artist.add(point)
        remark["panel"] = str(panel)
        source = self._overlay_source()
        if source is not None:
            remark["source"] = source
        if draw is not None:
            remark["input_source"] = draw.pair[0]
        self._attach_remark(remark)
        self._remark_intent.record(remark, panel=str(panel))
        self._bump_markup_revision()

    def _remove_remark(self, remark) -> None:
        self._remark_intent.discard(remark)
        self._remark_artist.remove(remark)
        try:
            self._remarks.remove(remark)
        except ValueError:
            return
        self._bump_markup_revision()

    def remove_remark_near(self, panel: str, frequency: float) -> None:
        plot = self._plot_for_panel(panel)
        candidates = [
            remark for remark in self._remarks if remark.get("vb") is plot.vb
        ]
        if not candidates:
            return
        target_x = self._hz_to_view_x(float(frequency))
        nearest = min(
            candidates,
            key=lambda remark: abs(float(remark["data_x"]) - target_x),
        )
        self._remove_remark(nearest)

    def _viewport_pos_to_scene(self, viewport_pos):
        return viewport_pos_to_scene(self._glw, viewport_pos)

    def _add_remark_at_viewport_pos(self, viewport_pos) -> None:
        scene_pos = self._viewport_pos_to_scene(viewport_pos)
        target = self._remark_panel_at_scene_pos(scene_pos)
        if target is None:
            return
        panel, plot = target
        position = plot.vb.mapSceneToView(scene_pos)
        self.add_remark_at(panel, self._view_x_to_hz(position.x()))

    def _remove_remark_at_viewport_pos(self, viewport_pos) -> None:
        scene_pos = self._viewport_pos_to_scene(viewport_pos)
        target = self._remark_panel_at_scene_pos(scene_pos)
        if target is None:
            return
        panel, plot = target
        position = plot.vb.mapSceneToView(scene_pos)
        self.remove_remark_near(panel, self._view_x_to_hz(position.x()))

    def _remark_item_at_viewport_pos(self, viewport_pos):
        return remark_at_viewport_pos(self._remarks, self._glw, viewport_pos)

    def eventFilter(self, obj, event):
        if obj is self._remark_viewport and self._remark_enabled:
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
        return super().eventFilter(obj, event)

    def _visible_frequency_union(self):
        """Finite Hz of every visible pair (the overlay's shared X extent)."""
        parts = [draw.frequencies for draw in self._visible_draws() if draw.frequencies.size]
        if not parts:
            return np.empty(0, dtype=float)
        values = np.concatenate(parts)
        return values[np.isfinite(values)]

    def reset_view_to_data_extents(self) -> None:
        if not self._has_drawn_bins():
            return
        finite_x = self._visible_frequency_union()
        if finite_x.size:
            lo, hi = _visual_padded_bounds(
                self._hz_to_view_x(float(finite_x.min())),
                self._hz_to_view_x(float(finite_x.max())),
            )
            self._plot_magnitude.setXRange(
                lo, hi, padding=0,
            )
        self._plot_magnitude.vb.enableAutoRange(axis="y", enable=True)
        self._plot_phase.vb.enableAutoRange(axis="y", enable=True)
        self._plot_coherence.setYRange(0.0, 1.0, padding=0)
        self._plot_coherence.vb.enableAutoRange(axis="y", enable=False)
        self._plot_host.schedule_alignment()
        self._emit_visible_range_changed()

    def _fit_y_to_visible_x(self, plot) -> None:
        if plot is self._plot_coherence:
            self._plot_coherence.setYRange(0.0, 1.0, padding=0)
            self._emit_visible_range_changed()
            return
        lo, hi = plot.vb.viewRange()[0]
        hz_lo, hz_hi = self._view_x_to_hz(lo), self._view_x_to_hz(hi)
        # Only visible, valid values of visible pairs decide the range.
        chunks = []
        for draw in self._visible_draws():
            values = draw.magnitude if plot is self._plot_magnitude else draw.phase
            frequencies = draw.frequencies
            mask = (
                np.isfinite(frequencies) & np.isfinite(values)
                & (frequencies >= hz_lo) & (frequencies <= hz_hi)
            )
            chunks.append(values[mask])
        visible = np.concatenate(chunks) if chunks else np.empty(0, dtype=float)
        if visible.size == 0:
            return
        y_lo, y_hi = _visual_padded_bounds(float(visible.min()), float(visible.max()))
        if y_hi <= y_lo:
            y_lo -= 0.5
            y_hi += 0.5
        plot.vb.enableAutoRange(axis="y", enable=False)
        plot.setYRange(y_lo, y_hi, padding=0)
        self._plot_host.schedule_alignment()
        self._emit_visible_range_changed()

    def _redesign_context_menu_for_viewbox(self, view_box, menu) -> None:
        plot = next((item for item in self.plots if item.vb is view_box), None)
        if plot is None:
            return
        redesign_pg_context_menu(
            menu, plot, self._mouse_mode_controller,
            view_all_handler=self.reset_view_to_data_extents,
            y_autofit_handler=lambda: self._fit_y_to_visible_x(plot),
            copy_image_handler=self._copy_image_handler,
            allow_y_grid=True, keep_plot_options=False, view_box=view_box,
        )

    def _handle_wheel_dispatch(self, *, delta, modifiers, x_pos, y_pos,
                               view_box=None, scene_pos=None, axis=None):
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
                    center + (hi - center) * factor, padding=0,
                )
                self.manual_zoom_changed.emit(True)
            else:
                lo, hi = y_range
                center = float(y_pos) if np.isfinite(y_pos) else (lo + hi) / 2.0
                view_box.enableAutoRange(axis="y", enable=False)
                view_box.setYRange(
                    center - (center - lo) * factor,
                    center + (hi - center) * factor, padding=0,
                )
        except (RuntimeError, TypeError, ValueError, FloatingPointError):
            return False
        # Programmatic ranges do not emit sigRangeChangedManually, so this
        # modifier-wheel path must enter the same AA-off interaction state.
        self.disable_interactive_quality()
        self.schedule_idle_quality()
        self.layout_geometry_changed.emit()
        self._emit_visible_range_changed()
        self._plot_host.schedule_alignment()
        return True

    def set_tick_density(self, x, y) -> None:
        try:
            x_count, y_count = max(3, int(x)), max(3, int(y))
        except (TypeError, ValueError):
            return
        x_density, y_density = _tick_counts_to_density(x_count, y_count)
        for plot in self.plots:
            _apply_axis_tick_density(plot.getAxis("left"), y_density)
        bottom = self._plot_coherence.getAxis("bottom")
        if self._is_log_frequency():
            self._sync_frequency_ticks()
        else:
            _apply_axis_tick_density(bottom, x_density)
        self.layout_geometry_changed.emit()
        self._plot_host.schedule_alignment()

    def frf_layout_metrics(self) -> dict:
        return self._plot_host.layout_metrics()

    def prepare_frf_layout_alignment(self) -> None:
        self._plot_host.prepare_alignment()

    def reset_frf_layout_alignment(self) -> None:
        self._plot_host.reset_alignment()

    def apply_frf_layout_alignment(self, *, left_axis_width: float) -> None:
        self._plot_host.apply_alignment(left_axis_width=left_axis_width)

    def _on_scene_mouse_moved(self, scene_pos) -> None:
        if self._cursor_mode != "single":
            return
        for plot in self.plots:
            if plot.vb.sceneBoundingRect().contains(scene_pos):
                frequency = self._view_x_to_hz(
                    plot.vb.mapSceneToView(scene_pos).x()
                )
                self.set_cursor_frequency(frequency)
                return

    _CURVE_PICK_PX = 6.0

    def pick_output_at_scene_pos(self, scene_pos):
        """Visible pair whose curve passes within a few px of ``scene_pos``.

        Each pair is tested on its own grid; an invalid bin never matches.
        """
        if not self._overlay or scene_pos is None:
            return None
        for plot, attr in (
            (self._plot_magnitude, "magnitude"),
            (self._plot_phase, "phase"),
            (self._plot_coherence, "coherence"),
        ):
            if not plot.vb.sceneBoundingRect().contains(scene_pos):
                continue
            hz = self._view_x_to_hz(plot.vb.mapSceneToView(scene_pos).x())
            best = None
            for draw in self._visible_draws():
                values = getattr(draw, attr)
                index = nearest_valid_index(
                    draw.frequencies,
                    np.isfinite(draw.frequencies) & np.isfinite(values), hz,
                )
                if index is None:
                    continue
                point = plot.vb.mapViewToScene(QPointF(
                    self._hz_to_view_x(float(draw.frequencies[index])),
                    float(values[index]),
                ))
                distance = abs(point.y() - scene_pos.y())
                if distance <= self._CURVE_PICK_PX and (best is None or distance < best[0]):
                    best = (distance, draw.output)
            return None if best is None else best[1]
        return None

    def _on_scene_mouse_clicked(self, event) -> None:
        if self._remark_enabled:
            return
        if event.button() != Qt.LeftButton:
            return
        if self._overlay and self._cursor_mode != "dual":
            # S6.4: clicking a curve makes that pair the current output.
            picked = self.pick_output_at_scene_pos(event.scenePos())
            if picked is not None:
                self.set_focus_output(picked, user=True)
                event.accept()
            return
        if self._cursor_mode != "dual":
            return
        scene_pos = event.scenePos()
        for plot in self.plots:
            if plot.vb.sceneBoundingRect().contains(scene_pos):
                frequency = self._view_x_to_hz(
                    plot.vb.mapSceneToView(scene_pos).x()
                )
                if self._next_dual_cursor == "a":
                    self.set_dual_cursor_frequencies(frequency, None)
                else:
                    self._place_dual(
                        self._cursor_a_frequency, frequency, retain_a=True,
                    )
                event.accept()
                return

    def _nearest_frequency_index(self, frequency):
        query = self._optional_finite(frequency)
        if query is None or (self._is_log_frequency() and query <= 0):
            return None
        draw = self._focus_draw()
        if draw is None:
            return None
        if self._overlay:
            return draw.cursor_index(query)
        finite_indices = np.flatnonzero(np.isfinite(self._draw_frequencies))
        if not finite_indices.size:
            return None
        return int(finite_indices[np.argmin(
            np.abs(self._draw_frequencies[finite_indices] - query)
        )])

    def set_frf_cursor_display_options(self, options) -> None:
        changed = self._cursor_markers.set_options(options, self._focus_draw(), self._hz_to_view_x)
        if changed and self._cursor_mode == "dual":
            self._note_presentation_content_invalidated()
            self._bump_markup_revision()

    def _show_frequency_lines(self, lines, frequency) -> None:
        for line in lines:
            line.setValue(self._hz_to_view_x(frequency))
            line.show()

    @staticmethod
    def _hide_frequency_lines(lines) -> None:
        for line in lines:
            line.hide()

    def _hide_frequency_cursor_items(self, *, emit_empty: bool = True) -> None:
        self._single_anchor_hz = None
        self._cursor_markers.clear()
        self._hide_frequency_lines(self._cursor_lines)
        self._hide_frequency_lines(self._cursor_a_lines)
        self._hide_frequency_lines(self._cursor_b_lines)
        if emit_empty:
            self.cursor_info.emit("")
            self.dual_cursor_info.emit("")
            self.frf_cursor_facts.emit(FrfLiveCursorFacts(mode="off"))

    def _clear_frequency_cursor_readout(self) -> None:
        """Wipe A/B placement and hide lines. File-close / empty-canvas path."""
        self._dual_cursor_consumed = False
        self._cursor_a_frequency = None
        self._cursor_b_frequency = None
        self._next_dual_cursor = "a"
        self._hide_frequency_cursor_items()

    def hide_live_cursor_items(self) -> None:
        """Consume the live candidate without changing mode or A/B placement."""
        self._dual_cursor_consumed = self._cursor_mode == "dual"
        self._hide_frequency_cursor_items(emit_empty=False)

    def _project_frequency_cursors(self) -> None:
        # A Pin retains A/B anchors. Repainting must not create a second,
        # live measurement on top of it.
        if self._dual_cursor_consumed:
            return
        if self._cursor_mode == "dual" and self._cursor_a_frequency is not None:
            self._place_dual(
                self._cursor_a_frequency, self._cursor_b_frequency, retain_a=True, retain_b=True,
            )
            return
        self._hide_frequency_cursor_items()

    def snapshot_cursor_placement(self):
        return snapshot_frequency_cursor(
            self._cursor_a_frequency,
            self._cursor_b_frequency,
            cursor_mode=self._cursor_mode,
        )

    def restore_cursor_placement(self, payload) -> None:
        self._dual_cursor_consumed = False
        normalized = normalize_cursor_placement(
            payload, cursor_mode=self._cursor_mode,
        )
        if normalized is None:
            self._cursor_a_frequency = None
            self._cursor_b_frequency = None
            self._next_dual_cursor = "a"
        else:
            self._cursor_a_frequency = normalized["ax"]
            self._cursor_b_frequency = normalized.get("bx")
            self._next_dual_cursor = "b" if self._cursor_b_frequency is None else "a"
        self._project_frequency_cursors()

    @staticmethod
    def _optional_finite(value):
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        if not np.isfinite(number):
            return None
        return number

    @staticmethod
    def _format_frf_qty(value, spec):
        number = float("nan") if value is None else float(value)
        return format(number, spec)

    @staticmethod
    def _signed_delta(a_value, b_value):
        if a_value is None or b_value is None:
            return None
        return b_value - a_value

    def _frf_point_at_index(self, index) -> FrfCursorPoint | None:
        if index is None:
            return None
        frequency = self._optional_finite(self._draw_frequencies[index])
        if frequency is None:
            return None
        return FrfCursorPoint(
            frequency_hz=frequency,
            magnitude=self._optional_finite(self._draw_magnitude[index]),
            phase_deg=self._optional_finite(self._draw_phase[index]),
            coherence=self._optional_finite(self._draw_coherence[index]),
        )

    def _draw_point_at(self, draw, index) -> FrfCursorPoint | None:
        if index is None:
            return None
        frequency = self._optional_finite(draw.frequencies[index])
        if frequency is None:
            return None
        return FrfCursorPoint(
            frequency_hz=frequency,
            magnitude=self._optional_finite(draw.magnitude[index]),
            phase_deg=self._optional_finite(draw.phase[index]),
            coherence=self._optional_finite(draw.coherence[index]),
        )

    def _pair_reading_point(self, draw, hz, focus_point):
        """One pair at the reference Hz: the focus keeps its snapped point."""
        if draw.output == self._focus_output:
            return focus_point
        point = self._draw_point_at(draw, draw.cursor_index(hz))
        if point is None or (point.magnitude is None and point.phase_deg is None
                             and point.coherence is None):
            return None
        return point

    def _cursor_reference(self, hz):
        """Return (line Hz, actual focus point). Peers can cover a focus gap."""
        query = self._optional_finite(hz)
        if query is None or (self._is_log_frequency() and query <= 0):
            return None, None
        point = self._frf_point_at_index(self._nearest_frequency_index(query))
        if point is None:
            return (query if self._overlay and self._has_drawn_bins() else None), None
        return point.frequency_hz, point

    def pair_cursor_readings(self, a_hz, b_hz=None) -> tuple:
        """Visible pairs at the focus reference, without drawing or emitting."""
        if not self._overlay:
            return ()
        a, left = self._cursor_reference(a_hz)
        b, right = self._cursor_reference(b_hz)
        if a is None or (b_hz is not None and b is None):
            return ()
        return self._pair_readings(a, left, b, right)

    def _pair_readings(self, reference_a, focus_a, reference_b=None, focus_b=None):
        if not self._overlay:
            return ()
        readings = []
        for draw in self._visible_draws():
            readings.append(FrfPairCursorReading(
                output_key=draw.output,
                label=draw.label or str(draw.output[1]),
                color=draw.color,
                focus=draw.output == self._focus_output,
                magnitude_unit=self._pair_magnitude_unit_suffix(draw.context),
                point=self._pair_reading_point(draw, reference_a, focus_a),
                b=(
                    None if reference_b is None
                    else self._pair_reading_point(draw, reference_b, focus_b)
                ),
            ))
        return tuple(readings)

    def _single_sample(self, point):
        return FrfCursorSample(
            frequency_hz=point.frequency_hz,
            magnitude=point.magnitude,
            phase_deg=point.phase_deg,
            coherence=point.coherence,
            magnitude_unit=self._magnitude_unit_suffix(),
        )

    def evaluate_frequency_cursor(self, hz):
        """Return structured FRF facts at the snapped Hz. Does not draw or emit."""
        point = self._frf_point_at_index(self._nearest_frequency_index(hz))
        return None if point is None else self._single_sample(point)

    def cursor_source_bindings(self) -> tuple[PinnedCursorBinding, ...]:
        """The complete SISO source pair, preserving input/output roles."""
        bindings = []
        for role in ("input", "output"):
            source = self._context.get(f"{role}_source")
            if not isinstance(source, (tuple, list)) or len(source) != 2:
                return ()
            fid, channel = source
            if not fid or not channel:
                return ()
            bindings.append(PinnedCursorBinding(str(fid), str(channel), role=role))
        return tuple(bindings)

    def cursor_data_revision(self) -> int:
        return int(self._cursor_data_revision)

    # -- pair-level pins (multi-output overlay) ----------------------------

    def _draw_for_bindings(self, bindings):
        """The drawn pair whose input/output roles equal ``bindings``."""
        roles = {}
        for binding in tuple(bindings or ()):
            role = str(getattr(binding, "role", "") or "")
            if role in ("input", "output"):
                roles[role] = (str(binding.fid), str(binding.channel))
        if set(roles) != {"input", "output"}:
            return None
        for draw in self._pair_draws:
            if draw.pair == (roles["input"], roles["output"]):
                return draw
        return None

    def frf_pin_pair_state(self, bindings):
        """``None`` outside overlay; else ``visible`` / ``hidden`` / ``missing``."""
        if not self._overlay:
            return None
        draw = self._draw_for_bindings(bindings)
        if draw is None:
            return "missing"
        return "hidden" if draw.output in self._hidden_outputs else "visible"

    def pin_marker_suppressed(self, intent) -> bool:
        """A pin of a hidden (or vanished) pair draws no marker on the plot."""
        if getattr(intent, "domain", None) != "frf":
            return False
        state = self.frf_pin_pair_state(tuple(getattr(intent, "bindings", ()) or ()))
        return state in ("hidden", "missing")

    def _pair_bindings(self, draw):
        return (
            PinnedCursorBinding(draw.pair[0][0], draw.pair[0][1], role="input"),
            PinnedCursorBinding(draw.pair[1][0], draw.pair[1][1], role="output"),
        )

    def _pair_point_near(self, draw, hz):
        """Own-grid bin nearest ``hz`` inside the pair's coverage, or None."""
        query = self._optional_finite(hz)
        if query is None:
            return None
        return self._draw_point_at(draw, draw.cursor_index(query))

    def evaluate_pair_frequency_cursor_sample(self, bindings, hz):
        draw = self._draw_for_bindings(bindings)
        if draw is None:
            return None
        point = self._pair_point_near(draw, hz)
        if point is None:
            return None
        sample = FrfCursorSample(
            frequency_hz=point.frequency_hz,
            magnitude=point.magnitude,
            phase_deg=point.phase_deg,
            coherence=point.coherence,
            magnitude_unit=self._pair_magnitude_unit_suffix(draw.context),
        )
        return PinnedCursorSample(
            data_revision=int(self._cursor_data_revision),
            domain="frf",
            mode="single",
            x=sample.frequency_hz,
            frf_sample=sample,
            bindings=self._pair_bindings(draw),
        )

    def evaluate_pair_dual_frequency_cursor_sample(self, bindings, a_hz, b_hz):
        draw = self._draw_for_bindings(bindings)
        if draw is None or b_hz is None:
            return None
        a_point = self._pair_point_near(draw, a_hz)
        b_point = self._pair_point_near(draw, b_hz)
        if a_point is None or b_point is None:
            return None
        sample = FrfCursorSample(
            magnitude_unit=self._pair_magnitude_unit_suffix(draw.context),
            a=a_point,
            b=b_point,
            delta_frequency_hz=b_point.frequency_hz - a_point.frequency_hz,
            delta_magnitude=self._signed_delta(a_point.magnitude, b_point.magnitude),
            delta_phase_deg=self._signed_delta(a_point.phase_deg, b_point.phase_deg),
            delta_coherence=self._signed_delta(a_point.coherence, b_point.coherence),
        )
        return PinnedCursorSample(
            data_revision=int(self._cursor_data_revision),
            domain="frf",
            mode="dual",
            ax=a_point.frequency_hz,
            bx=b_point.frequency_hz,
            frf_sample=sample,
            bindings=self._pair_bindings(draw),
        )

    def current_single_cursor_x(self):
        """Visible live frequency in physical Hz; dual placement stays separate."""
        if self._cursor_mode != "single":
            return None
        return self._visible_cursor_hz(self._cursor_lines)

    def _visible_cursor_hz(self, lines):
        for line in lines:
            if line.isVisible():
                return self._optional_finite(self._view_x_to_hz(line.value()))
        return None

    def evaluate_frequency_cursor_sample(self, hz):
        sample = self.evaluate_frequency_cursor(hz)
        if sample is None:
            return None
        return PinnedCursorSample(
            data_revision=int(self._cursor_data_revision),
            domain="frf",
            mode="single",
            x=sample.frequency_hz,
            frf_sample=sample,
            bindings=self.cursor_source_bindings(),
        )

    def evaluate_dual_frequency_cursor(self, a_hz, b_hz):
        """All-or-nothing A/B facts. Incomplete or failed B is None, no mutation."""
        if b_hz is None:
            return None
        a_query = self._optional_finite(a_hz)
        b_query = self._optional_finite(b_hz)
        if a_query is None or b_query is None:
            return None
        a_index = self._nearest_frequency_index(a_query)
        b_index = self._nearest_frequency_index(b_query)
        if a_index is None or b_index is None:
            return None
        a_point = self._frf_point_at_index(a_index)
        b_point = self._frf_point_at_index(b_index)
        if a_point is None or b_point is None:
            return None
        return self._dual_sample(a_point, b_point)

    def _dual_sample(self, a_point, b_point, *, reference_only=False):
        return FrfCursorSample(
            magnitude_unit=self._magnitude_unit_suffix(),
            a=a_point,
            b=b_point,
            delta_frequency_hz=None if reference_only else b_point.frequency_hz - a_point.frequency_hz,
            delta_magnitude=self._signed_delta(a_point.magnitude, b_point.magnitude),
            delta_phase_deg=self._signed_delta(a_point.phase_deg, b_point.phase_deg),
            delta_coherence=self._signed_delta(a_point.coherence, b_point.coherence),
        )

    def evaluate_dual_frequency_cursor_sample(self, a_hz, b_hz):
        sample = self.evaluate_dual_frequency_cursor(a_hz, b_hz)
        if sample is None:
            return None
        return PinnedCursorSample(
            data_revision=int(self._cursor_data_revision),
            domain="frf",
            mode="dual",
            ax=None if sample.a is None else sample.a.frequency_hz,
            bx=None if sample.b is None else sample.b.frequency_hz,
            frf_sample=sample,
            bindings=self.cursor_source_bindings(),
        )

    def set_cursor_frequency(self, frequency) -> str:
        return self._place_single(frequency, reproject=False)

    def _place_single(self, frequency, *, reproject):
        hz, point = self._cursor_reference(frequency)
        if hz is None:
            self._hide_frequency_cursor_items()
            return ""
        if not reproject:
            self._single_anchor_hz = hz
        sample = self._single_sample(point or FrfCursorPoint(hz))
        pairs = self._pair_readings(hz, point)
        self._cursor_markers.project(
            self._focus_draw(), self._hz_to_view_x, dual=False, a=point, pairs=pairs,
        )
        self._show_frequency_lines(self._cursor_lines, sample.frequency_hz)
        text = (
            f"f={sample.frequency_hz:g} Hz | "
            f"|H|={self._format_frf_qty(sample.magnitude, '.5g')}"
            f"{sample.magnitude_unit} | "
            f"phase={self._format_frf_qty(sample.phase_deg, '.5g')}° | "
            f"coherence={self._format_frf_qty(sample.coherence, '.4g')}"
        )
        self.cursor_info.emit(text)
        self.frf_cursor_facts.emit(FrfLiveCursorFacts(
            mode="single", sample=sample,
            pairs=pairs,
        ))
        return text

    def _format_dual_sample(self, prefix, point) -> str:
        return (
            f"{prefix}: f={point.frequency_hz:g} Hz | "
            f"|H|={self._format_frf_qty(point.magnitude, '.5g')}{self._magnitude_unit_suffix()} | "
            f"phase={self._format_frf_qty(point.phase_deg, '.5g')}° | "
            f"coherence={self._format_frf_qty(point.coherence, '.4g')}"
        )

    def _format_dual_delta(self, sample) -> str:
        return (
            f'<span style="{_dual_cursor_delta_style()}">'
            "ΔY："
            f"Δ|H|={self._format_frf_qty(sample.delta_magnitude, '+.5g')}"
            f"{escape(sample.magnitude_unit)} | "
            f"Δphase={self._format_frf_qty(sample.delta_phase_deg, '+.5g')}° | "
            f"Δcoherence={self._format_frf_qty(sample.delta_coherence, '+.4g')}"
            "</span>"
        )

    def set_dual_cursor_frequencies(self, a_frequency, b_frequency) -> str:
        """Place the FRF A/B cursors and publish fA/fB/Δf plus both values."""
        return self._place_dual(a_frequency, b_frequency)

    def _place_dual(self, a_frequency, b_frequency, *, retain_a=False, retain_b=False):
        # Store the original placement in Hz. A change of focus can snap to
        # another grid, but must never overwrite either stored anchor.
        a_hz, left = self._cursor_reference(a_frequency)
        b_hz, right = self._cursor_reference(b_frequency)
        if a_hz is None or (b_frequency is not None and b_hz is None):
            if retain_a and retain_b:
                self._hide_frequency_cursor_items()
            else:
                self._clear_frequency_cursor_readout()
            return ""
        if not retain_a:
            self._dual_cursor_consumed = False
            self._cursor_a_frequency = a_hz
        if not retain_b:
            self._cursor_b_frequency = b_hz
        self._next_dual_cursor = "b" if b_hz is None else "a"
        self._show_frequency_lines(self._cursor_a_lines, a_hz)
        pairs = self._pair_readings(a_hz, left, b_hz, right)
        self._cursor_markers.project(
            self._focus_draw(), self._hz_to_view_x, dual=True,
            a=left, b=right, pairs=pairs,
        )
        if b_hz is None:
            self._hide_frequency_lines(self._cursor_b_lines)
            primary = f"A: f={a_hz:g} Hz | 点击 B 选择第二点"
            self.cursor_info.emit(primary)
            self.dual_cursor_info.emit("")
            self.frf_cursor_facts.emit(FrfLiveCursorFacts(
                mode="dual", awaiting_b=True, a_frequency_hz=a_hz, pairs=pairs,
            ))
            return primary
        self._show_frequency_lines(self._cursor_b_lines, b_hz)
        sample = self._dual_sample(
            left or FrfCursorPoint(a_hz), right or FrfCursorPoint(b_hz),
            reference_only=left is None or right is None,
        )
        delta = "—" if sample.delta_frequency_hz is None else f"{sample.delta_frequency_hz:+g}"
        primary = (
            f"A={sample.a.frequency_hz:g} Hz | "
            f"B={sample.b.frequency_hz:g} Hz | "
            f'<span style="{_dual_cursor_delta_style()}">'
            f"Δf={delta} Hz</span>"
        )
        self.cursor_info.emit(primary)
        self.dual_cursor_info.emit(
            f"{self._format_dual_sample('A', sample.a)}<br>"
            f"{self._format_dual_sample('B', sample.b)}<br>"
            f"{self._format_dual_delta(sample)}"
        )
        self.frf_cursor_facts.emit(FrfLiveCursorFacts(
            mode="dual", sample=sample,
            pairs=pairs,
        ))
        return primary

    def cursor_mode(self) -> str:
        return self._cursor_mode

    def set_cursor_mode(self, mode: str) -> None:
        if mode not in {"off", "single", "dual"}:
            return
        if mode != self._cursor_mode:
            self._dual_cursor_consumed = False
        self._cursor_mode = mode
        self._project_frequency_cursors()

    def cursor_enabled(self) -> bool:
        """Whether this FRF pane exposes its linked frequency readout."""
        return self._cursor_mode != "off"

    def frequency_cursor_host_rect(self):
        """Union of the three FRF data viewports in this widget's coordinates.

        Returns ``None`` when any required ViewBox has no usable layout yet.
        Coordinates are Qt logical pixels of this widget, not scene or device
        pixels. Split panes must not share this rect with another canvas.
        """
        try:
            if sip.isdeleted(self):
                return None
            if self.width() <= 0 or self.height() <= 0:
                return None
            glw = self._glw
            mapped = None
            for plot in self.plots:
                view_box = getattr(plot, "vb", None)
                if view_box is None:
                    return None
                scene_rect = view_box.sceneBoundingRect()
                if (
                    scene_rect is None
                    or scene_rect.isNull()
                    or scene_rect.width() <= 1
                    or scene_rect.height() <= 1
                ):
                    return None
                top_left = glw.mapFromScene(scene_rect.topLeft())
                bottom_right = glw.mapFromScene(scene_rect.bottomRight())
                view_rect = QRect(
                    int(min(top_left.x(), bottom_right.x())),
                    int(min(top_left.y(), bottom_right.y())),
                    max(1, int(abs(bottom_right.x() - top_left.x()))),
                    max(1, int(abs(bottom_right.y() - top_left.y()))),
                )
                part = QRect(
                    glw.mapTo(self, view_rect.topLeft()),
                    glw.mapTo(self, view_rect.bottomRight()),
                ).intersected(self.rect())
                if not part.isValid() or part.width() <= 1 or part.height() <= 1:
                    return None
                mapped = part if mapped is None else mapped.united(part)
            if mapped is None or not mapped.isValid() or mapped.width() <= 1:
                return None
            return mapped
        except (RuntimeError, TypeError, AttributeError, ValueError):
            return None

    def set_cursor_enabled(self, enabled: bool) -> None:
        """Compatibility bridge for schema-4 callers (true → single)."""
        self.set_cursor_mode("single" if enabled else "off")

    def register_replot_callback(self, callback) -> None:
        if callable(callback):
            self._replot_callbacks.append(callback)

    def _run_replot_callbacks(self) -> None:
        for callback in tuple(self._replot_callbacks):
            try:
                callback()
            except (RuntimeError, TypeError):
                logger.debug("FRF replot callback failed", exc_info=True)

    def register_mouse_mode_controller(self, controller) -> None:
        self._mouse_mode_controller = controller

    def register_copy_image_handler(self, handler) -> None:
        self._copy_image_handler = handler

    def has_result(self) -> bool:
        return self._result is not None

    def focus_result(self):
        """The current output's result (the single result outside overlays)."""
        return self._result

    def has_plotted_result(self) -> bool:
        return self.has_result()

    def capture_quality_settled(self) -> bool:
        return quality_settled_from_status(self.quality_status() or {})

    def capture_interaction_idle(self) -> bool:
        timer = self._aa_timer_alive(getattr(self, "_aa_idle_timer", None))
        return not analysis_idle_timer_is_busy(timer)

    def capture_cursor_facts(self):
        dual = self.cursor_mode() == "dual"
        # The capture follows the rendered reference, which can differ from
        # the persisted anchor after a focus change or be consumed by a Pin.
        geometry = dual_cursor_geometry(
            dual=dual,
            ax=self._visible_cursor_hz(self._cursor_a_lines),
            bx=self._visible_cursor_hz(self._cursor_b_lines),
        )
        return dual, geometry

    def capture_markup_revision(self) -> int:
        return int(self.markup_revision or 0)

    def iter_transient_overlay_items(self, *, section: str = "unknown"):
        yield from self._cursor_lines or ()
        if self._cursor_mode != "dual":
            yield from self._cursor_markers.rings
            yield from self._cursor_markers.edges
        yield from iter_axes_rubberband_items(self)

    def presentation_capture_facts(self):
        dual, geometry = self.capture_cursor_facts()
        return build_capture_facts(
            host_kind="frf",
            visible_and_sized=widget_visible_and_sized(self),
            has_real_result=self.has_plotted_result(),
            quality_settled=self.capture_quality_settled(),
            interaction_idle=self.capture_interaction_idle(),
            cursor_dual=dual,
            cursor_geometry=geometry,
            markup_revision=self.capture_markup_revision(),
        )

    def clear(self) -> None:
        self._legend.invalidate()
        self._note_presentation_content_invalidated()
        self._cancel_presentation_paint_ack()
        self._cursor_data_revision += 1
        self.clear_remarks()
        self._result = None
        self._context = {}
        self._draw_frequencies = np.empty(0, dtype=float)
        self._draw_magnitude = np.empty(0, dtype=float)
        self._draw_phase = np.empty(0, dtype=float)
        self._draw_coherence = np.empty(0, dtype=float)
        for slot in self._slots:
            slot.clear()
        self._pair_draws = []
        self.bound_picture_owner = None
        self._overlay = False
        self._hidden_outputs = frozenset()
        self._user_focus_output = None
        self._focus_output = None
        self._overlay_input_text = ""
        self._overlay_status = ("", "")
        self._pair_display_revision += 1
        self._sync_legend()
        # No curves left to upgrade: cancel any pending AA settlement and end
        # the measurement session rather than letting it time out on nothing.
        self._discrete_quality_deferred = False
        self._stop_aa_timers()
        self._close_aa_backstop_session()
        self._reset_aa_gates()
        self._aa_block_reason = None
        self._clear_frequency_cursor_readout()
        self.set_state("empty")
        self._run_replot_callbacks()
        self.layout_geometry_changed.emit()
        self._emit_quality_status()

    def full_reset(self) -> None:
        from ._shared import notify_history_reset

        notify_history_reset(self)
        self.clear()

    def grab_pixmap(self, scale: float = 2.0) -> QPixmap:
        with quiet_capture():
            base = self.grab() if self._overlay else self._glw.grab()
        if base.isNull() or base.width() <= 0 or base.height() <= 0:
            fallback = QPixmap(1, 1)
            fallback.fill(Qt.transparent)
            return fallback
        if self._overlay:
            return capture_overlay(self, base, scale)
        if scale <= 1.0:
            return base
        return base.scaled(
            int(round(base.width() * scale)),
            int(round(base.height() * scale)),
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation,
        )

    def closeEvent(self, event):
        self._stop_aa_timers()
        try:
            self._glw.scene().sigMouseMoved.disconnect(self._scene_mouse_slot)
        except (TypeError, RuntimeError):
            # The scene or signal wrapper may already be gone during QObject
            # child teardown; no live callback remains in either case.
            pass
        try:
            self._glw.scene().sigMouseClicked.disconnect(self._scene_click_slot)
        except (TypeError, RuntimeError):
            # The scene or signal wrapper may already be gone during QObject
            # child teardown; no live callback remains in either case.
            pass
        try:
            self._plot_magnitude.vb.sigXRangeChanged.disconnect(
                self._frequency_range_slot
            )
        except (TypeError, RuntimeError):
            # The ViewBox wrapper can already be invalid during child teardown.
            pass
        for plot in self.plots:
            try:
                plot.vb.sigRangeChangedManually.disconnect(
                    self._interactive_range_slot
                )
            except (TypeError, RuntimeError):
                # The ViewBox wrapper can already be invalid during teardown.
                pass
        self._empty_hint.clear()
        super().closeEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        self._plot_host.schedule_alignment()

    def hideEvent(self, event):
        self._legend.invalidate()
        self._cancel_presentation_paint_ack()
        super().hideEvent(event)

    def on_plot_layout_settled(self):
        """Align the rows, then place plot-following widgets, in this frame."""
        overlay = getattr(self, "_pinned_overlay", None)  # Not built yet.
        if overlay is not None:
            self._plot_host.align_resized()
            overlay.sync_geometry()

    def resizeEvent(self, event):
        self._cancel_presentation_paint_ack()
        with analysis_resize_quality(
            self, event, populated=self._has_drawn_bins(),
            held=self._discrete_quality_hold is not None, remarks=self._remarks,
        ):
            super().resizeEvent(event)


__all__ = ["PgFrfCanvas"]
