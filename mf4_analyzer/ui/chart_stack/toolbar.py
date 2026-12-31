"""PgNavigationToolbar, ToolbarScrollHost, and _TickDensityPopover."""
import weakref

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QPoint, QRect, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QKeySequence, QLinearGradient, QPainter, QPen
from PyQt5.QtWidgets import (
    QAbstractButton, QAbstractSpinBox, QAction, QButtonGroup, QFileDialog,
    QFrame, QGridLayout, QHBoxLayout, QLabel, QMessageBox, QPushButton,
    QScrollArea, QSizePolicy, QSlider, QSpinBox, QToolBar, QToolButton,
    QVBoxLayout, QWidget,
)

from ...ui_kit.themes.active import SURFACE_COLORS, decorative_effects
from ..chart_defaults import DEFAULT_CHART_TICK_DENSITY
from ._helpers import _grab_pixmap_hidpi


class _TickDensityPopover(QFrame):
    density_changed = pyqtSignal(int, int)

    _DEFAULT = DEFAULT_CHART_TICK_DENSITY
    _PRESETS = {
        "疏": (6, 5),
        "标准": (10, 10),
        "密": DEFAULT_CHART_TICK_DENSITY,
    }

    def __init__(self, parent=None):
        super().__init__(
            parent,
            Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint,
        )
        self.setObjectName("TickDensityPopover")
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setFixedWidth(240)
        self._updating = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._surface = QFrame(self)
        self._surface.setObjectName("TickDensitySurface")
        lay = QVBoxLayout(self._surface)
        lay.setContentsMargins(11, 11, 11, 11)
        lay.setSpacing(9)
        root.addWidget(self._surface)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(8)
        title = QLabel("刻度密度", self._surface)
        title.setObjectName("tickDensityTitle")
        scope = QLabel("全局", self._surface)
        scope.setObjectName("tickDensityScope")
        title_row.addWidget(title)
        title_row.addStretch(1)
        title_row.addWidget(scope)
        lay.addLayout(title_row)

        self._preset_host = QFrame(self._surface)
        self._preset_host.setObjectName("tickDensityPresetHost")
        preset_lay = QHBoxLayout(self._preset_host)
        preset_lay.setContentsMargins(0, 0, 0, 0)
        preset_lay.setSpacing(6)
        self._preset_group = QButtonGroup(self)
        self._preset_group.setExclusive(True)
        self._preset_buttons = {}
        for label, pair in self._PRESETS.items():
            btn = QPushButton(label, self._preset_host)
            btn.setObjectName("tickDensityPresetButton")
            btn.setCheckable(True)
            btn.setProperty("role", "tick-density-preset")
            btn.clicked.connect(
                lambda _checked=False, p=pair: self.set_density(*p, emit=True)
            )
            self._preset_group.addButton(btn)
            self._preset_buttons[label] = btn
            preset_lay.addWidget(btn)
        lay.addWidget(self._preset_host)

        default_x, default_y = self._DEFAULT
        self._x_row, self._slider_x, self._spin_x = self._build_axis_row(
            "X", 3, 30, default_x
        )
        self._y_row, self._slider_y, self._spin_y = self._build_axis_row(
            "Y", 3, 20, default_y
        )
        lay.addWidget(self._x_row)
        lay.addWidget(self._y_row)

        self._reset_btn = QPushButton(
            f"恢复默认 {default_x} / {default_y}", self._surface
        )
        self._reset_btn.setObjectName("tickDensityResetButton")
        self._reset_btn.clicked.connect(
            lambda: self.set_density(default_x, default_y, emit=True)
        )
        lay.addWidget(self._reset_btn)

        self._slider_x.valueChanged.connect(
            lambda value: self.set_density(value, self._spin_y.value(), emit=True)
        )
        self._slider_y.valueChanged.connect(
            lambda value: self.set_density(self._spin_x.value(), value, emit=True)
        )
        self._spin_x.valueChanged.connect(
            lambda value: self.set_density(value, self._spin_y.value(), emit=True)
        )
        self._spin_y.valueChanged.connect(
            lambda value: self.set_density(self._spin_x.value(), value, emit=True)
        )
        # Seed sliders + activate the matching preset (「密」).
        self.set_density(default_x, default_y, emit=False)

    def _build_axis_row(self, label, minimum, maximum, value):
        row = QFrame(self._surface)
        row.setObjectName("tickDensityAxisRow")
        grid = QGridLayout(row)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(9)
        grid.setVerticalSpacing(0)
        axis_label = QLabel(label, row)
        axis_label.setObjectName("tickDensityAxisLabel")
        slider = QSlider(Qt.Horizontal, row)
        slider.setObjectName("tickDensitySlider")
        slider.setRange(minimum, maximum)
        slider.setValue(value)
        spin = QSpinBox(row)
        spin.setObjectName("tickDensitySpin")
        spin.setButtonSymbols(QAbstractSpinBox.NoButtons)
        spin.setRange(minimum, maximum)
        spin.setValue(value)
        spin.setFixedWidth(38)
        grid.addWidget(axis_label, 0, 0)
        grid.addWidget(slider, 0, 1)
        grid.addWidget(spin, 0, 2)
        return row, slider, spin

    def density(self):
        return self._spin_x.value(), self._spin_y.value()

    def set_density(self, x, y, *, emit=False):
        if self._updating:
            return
        x = max(3, min(30, int(x)))
        y = max(3, min(20, int(y)))
        self._updating = True
        widgets = (
            self._slider_x, self._spin_x,
            self._slider_y, self._spin_y,
        )
        old = [w.blockSignals(True) for w in widgets]
        try:
            self._slider_x.setValue(x)
            self._spin_x.setValue(x)
            self._slider_y.setValue(y)
            self._spin_y.setValue(y)
        finally:
            for widget, blocked in zip(widgets, old):
                widget.blockSignals(blocked)
            self._updating = False
        self._sync_preset_checks(x, y)
        if emit:
            self.density_changed.emit(x, y)

    def _sync_preset_checks(self, x, y):
        self._preset_group.setExclusive(False)
        try:
            for label, btn in self._preset_buttons.items():
                btn.setChecked(self._PRESETS[label] == (x, y))
                # Programmatic setChecked can leave QSS :checked stale until
                # the next hover; force a polish so 「密」looks activated on open.
                style = btn.style()
                if style is not None:
                    style.unpolish(btn)
                    style.polish(btn)
                btn.update()
        finally:
            self._preset_group.setExclusive(True)


class ToolbarScrollHost(QScrollArea):
    """Clip a chart QToolBar to the viewport and pan-scroll when it overflows.

    The inner bar always lays out at its natural ``sizeHint()`` (or the
    viewport width, whichever is larger), so Qt never creates the QToolBar
    extension/overflow button. Edge buttons and a discrete mouse wheel keep
    every action reachable when no empty drag chrome remains. Empty-chrome
    dragging and horizontal wheel/trackpad deltas remain supported.
    """

    HEIGHT = 34
    PAN_START_PX = 8
    EDGE_BUTTON_WIDTH = 28
    EDGE_SCROLL_STEP_PX = 128

    def __init__(self, toolbar, parent=None):
        super().__init__(parent)
        self.setObjectName("chartToolbarScrollHost")
        self.setFixedHeight(self.HEIGHT)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setWidgetResizable(False)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setStyleSheet(
            "QScrollArea#chartToolbarScrollHost { background: transparent; }"
        )
        toolbar.setMovable(False)
        toolbar.setFloatable(False)
        toolbar.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
        self.setWidget(toolbar)
        self._press_global = None
        self._press_offset = 0
        self._panning = False
        self._hint_left = self._make_edge_button(
            "‹", "向左查看更多工具", "向左滚动工具栏"
        )
        self._hint_right = self._make_edge_button(
            "›", "向右查看更多工具", "向右滚动工具栏"
        )
        self._hint_left.clicked.connect(self._scroll_left)
        self._hint_right.clicked.connect(self._scroll_right)
        self._install_filters(toolbar)
        self.viewport().installEventFilter(self)
        self.installEventFilter(self)
        self._hint_left.installEventFilter(self)
        self._hint_right.installEventFilter(self)
        self.horizontalScrollBar().valueChanged.connect(self._sync_edge_hints)

    def sizeHint(self):
        return QSize(0, self.HEIGHT)

    def minimumSizeHint(self):
        return self.sizeHint()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_inner_toolbar()

    def showEvent(self, event):
        super().showEvent(event)
        self.fit_inner_toolbar()

    def wheelEvent(self, event):
        if self._apply_horizontal_wheel(event):
            event.accept()
            return
        event.ignore()

    def mouseMoveEvent(self, event):
        if self._handle_pan_move(event.globalPos()):
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._handle_pan_release():
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def eventFilter(self, obj, event):
        etype = event.type()
        if etype == QEvent.ChildAdded:
            child = event.child()
            if isinstance(child, QWidget):
                self._install_filters(child)
            return False
        if etype == QEvent.LayoutRequest and obj is self.widget():
            self.fit_inner_toolbar()
            # A group may have moved even when the toolbar itself did not.
            obj.update()
            return False
        if etype == QEvent.Wheel:
            if self._is_descended_from_toolbar(obj) or obj in (
                self,
                self.viewport(),
                self.widget(),
                self._hint_left,
                self._hint_right,
            ):
                if self._apply_horizontal_wheel(event):
                    return True
            return False
        if etype == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            if self._is_chrome(obj):
                self._arm_pan(event.globalPos())
            return False
        if etype == QEvent.MouseMove and self._press_global is not None:
            if self._handle_pan_move(event.globalPos()):
                return True
            return False
        if etype == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            return self._handle_pan_release()
        return super().eventFilter(obj, event)

    def fit_inner_toolbar(self):
        """Keep the inner bar at natural width so QToolBar never overflows."""
        bar = self.widget()
        if bar is None:
            return
        hint = bar.sizeHint()
        edge_width = (
            self.EDGE_BUTTON_WIDTH
            if hint.width() > max(0, self.contentsRect().width())
            else 0
        )
        margins = self.viewportMargins()
        if margins.left() != edge_width or margins.right() != edge_width:
            self.setViewportMargins(edge_width, 0, edge_width, 0)
        viewport_w = max(0, self.viewport().width())
        viewport_h = max(0, self.viewport().height())
        target_w = max(hint.width(), viewport_w)
        target_h = max(hint.height(), viewport_h, 1)
        if bar.minimumWidth() != hint.width():
            bar.setMinimumWidth(hint.width())
        if bar.size() != QSize(target_w, target_h):
            bar.resize(target_w, target_h)
        self._sync_edge_hints()

    def ensure_widget_visible(self, widget, xmargin=12):
        if widget is None:
            return
        self.fit_inner_toolbar()
        bar = self.widget()
        if bar is None:
            return
        scroll = self.horizontalScrollBar()
        widget_left = widget.mapTo(bar, QPoint(0, 0)).x()
        wanted_left = max(0, widget_left - xmargin)
        wanted_right = widget_left + widget.width() + xmargin
        visible_left = scroll.value()
        visible_right = visible_left + self.viewport().width()
        if wanted_left < visible_left:
            scroll.setValue(wanted_left)
        elif wanted_right > visible_right:
            scroll.setValue(wanted_right - self.viewport().width())
        self._sync_edge_hints()

    def _install_filters(self, widget):
        widget.installEventFilter(self)
        for child in widget.findChildren(QWidget):
            child.installEventFilter(self)

    def _is_descended_from_toolbar(self, widget):
        bar = self.widget()
        current = widget
        while current is not None:
            if current is bar:
                return True
            current = current.parentWidget()
        return False

    def _is_chrome(self, widget):
        if widget is None or isinstance(widget, QAbstractButton):
            return False
        current = widget
        while current is not None:
            if isinstance(current, QAbstractButton):
                return False
            if current is self.widget() or current is self or current is self.viewport():
                return True
            current = current.parentWidget()
        return False

    def _arm_pan(self, global_pos):
        self._press_global = QPoint(global_pos)
        self._press_offset = self.horizontalScrollBar().value()
        self._panning = False

    def _handle_pan_move(self, global_pos):
        if self._press_global is None:
            return False
        delta_x = global_pos.x() - self._press_global.x()
        if not self._panning:
            if abs(delta_x) < self.PAN_START_PX:
                return False
            self._panning = True
        self.horizontalScrollBar().setValue(self._press_offset - delta_x)
        self._sync_edge_hints()
        return True

    def _handle_pan_release(self):
        was_panning = self._panning
        self._panning = False
        self._press_global = None
        return was_panning

    def _apply_horizontal_wheel(self, event):
        pixel = event.pixelDelta()
        dx = pixel.x()
        if dx == 0:
            angle = event.angleDelta()
            dx = angle.x()
            # A conventional Windows mouse wheel reports only angleDelta().y().
            # Reuse it only for discrete wheel events; a touchpad's vertical
            # pixel gesture remains vertical and is not unexpectedly hijacked.
            if dx == 0 and pixel.isNull():
                dx = angle.y()
        if dx == 0:
            return False
        bar = self.horizontalScrollBar()
        before = bar.value()
        bar.setValue(bar.value() - dx)
        self._sync_edge_hints()
        return bar.value() != before

    def _make_edge_button(self, text, accessible_name, tooltip):
        button = QToolButton(self)
        button.setObjectName("chartToolbarEdgeButton")
        button.setText(text)
        button.setAccessibleName(accessible_name)
        button.setToolTip(tooltip)
        button.setCursor(Qt.PointingHandCursor)
        # The scroll host itself is mouse-only; keeping these overlays out of
        # the focus chain also prevents disabling the end arrow from making
        # QScrollArea auto-scroll to an unrelated focused toolbar action.
        button.setFocusPolicy(Qt.NoFocus)
        button.setAutoRepeat(True)
        button.setAutoRepeatDelay(320)
        button.setAutoRepeatInterval(90)
        button.setFixedWidth(self.EDGE_BUTTON_WIDTH)
        button.hide()
        return button

    def _scroll_left(self, _checked=False):
        self._scroll_by(-self.EDGE_SCROLL_STEP_PX)

    def _scroll_right(self, _checked=False):
        self._scroll_by(self.EDGE_SCROLL_STEP_PX)

    def _scroll_by(self, delta):
        bar = self.horizontalScrollBar()
        bar.setValue(bar.value() + int(delta))
        self._sync_edge_hints()

    def _sync_edge_hints(self, *_args):
        bar = self.horizontalScrollBar()
        rect = self.contentsRect()
        height = max(1, rect.height())
        edge_width = self.EDGE_BUTTON_WIDTH
        self._hint_left.setGeometry(rect.left(), rect.top(), edge_width, height)
        self._hint_right.setGeometry(
            max(rect.left(), rect.right() - edge_width + 1),
            rect.top(),
            edge_width,
            height,
        )
        overflow = bar.maximum() > 0
        self._hint_left.setVisible(overflow)
        self._hint_right.setVisible(overflow)
        self._hint_left.setEnabled(overflow and bar.value() > 0)
        self._hint_right.setEnabled(overflow and bar.value() < bar.maximum())
        if overflow:
            self._hint_left.raise_()
            self._hint_right.raise_()


class PgNavigationToolbar(QToolBar):
    """Navigation toolbar for pyqtgraph chart canvases.

    Goals (Task 7 production switch):

    1. Same six action keys (``home``/``back``/``forward``/``pan``/``zoom``/``save``)
       in the same left-to-right order so ``_find_action`` /
       ``_install_nav_shortcuts`` / ``_apply_mdi_icons`` /
       ``apply_chinese_toolbar_labels`` keep working unchanged.
    2. English action text on construction so ``apply_chinese_toolbar_labels``
       still matches by lowercased text (it calls ``act.setData(key)`` on each
       match, after which all downstream lookups use ``act.data()``).
    3. ``mode`` string attribute that mirrors the established toolbar mode
       semantics: empty string when idle, ``'pan'`` or ``'zoom'`` when the
       respective tool is active. Mutually exclusive — selecting one drops
       the other. Tests that read ``str(toolbar.mode).lower()`` keep passing.
    4. ``pan()`` / ``zoom()`` methods that toggle the tool just like
       the previous chart toolbar did (no-op repeat call deactivates).
    5. ``locLabel`` exists only as a compatibility attribute; _ChartCard
       removes toolbar coordinate readouts from the visible action row.
    6. ``home()`` triggers an autoRange on the primary view box; ``back()`` /
       ``forward()`` pop/push view history (xlim+ylim tuples per axis);
       ``save()`` opens a file dialog and writes a grabbed pixmap.

    Not goals:

    - Re-implementing the old renderer's full view-stack semantics (history of all
      axes, blit ghosts, etc). The minimum that keeps the contract tests AND
      the renderer-swap path functional is enough.
    """

    # Match the legacy mode string semantics: '' when idle.
    _MODE_NONE = ''
    _MODE_PAN = 'pan'
    _MODE_ZOOM = 'zoom'

    # Design D: emitted whenever the pan/box-select mouse mode changes via
    # ANY entry (toolbar button or the right-click 鼠标操作 submenu). _ChartCard
    # listens so the hint label + MDI icon active-state refresh, and the
    # right-click menu reads current_mouse_mode() so its checkmark matches.
    mouse_mode_changed = pyqtSignal(str)
    home_triggered = pyqtSignal()

    def __init__(self, canvas, parent=None):
        super().__init__(parent)
        self._canvas = canvas
        self._tool_groups = ()
        # The retired toolbar exposed `.mode` as a str-coercible empty value.
        # We mirror with a plain string; tests do
        # `str(toolbar.mode).lower()` so a bare str works without surprises.
        self.mode = self._MODE_NONE
        # Split-mode action routing: when set to a callable, a user toolbar-
        # button CLICK is forwarded to the toolbar it returns (the focused
        # pane's own canvas-bound toolbar) instead of running on this one.
        # Internal method calls (_ChartCard defaulting to pan, overlay-select
        # handoff) invoke the methods directly and bypass this, so only the
        # six nav buttons' user clicks forward. None ⇒ no forwarding.
        self._action_delegate_provider = None
        # Split-mode peer routing: pan/zoom/back/forward should apply to this
        # toolbar and any visible peer pane toolbar without changing focus.
        self._peer_toolbars_provider = None
        self._save_pixmap_provider = None
        self._export_name_provider = None
        # View history: a single stack
        # of view snapshots plus a pointer into it. ``back()`` decrements the
        # pointer, ``forward()`` increments it, and a brand-new gesture
        # truncates everything past the pointer before appending. Each entry
        # is keyed by CHANNEL NAME (not the live axis handle) so a snapshot
        # survives a plot_channels rebuild that swaps the ViewBox objects.
        # Entry shape: {channel_name: (xlim, ylim)}.
        self._view_stack: list = []
        self._view_pointer: int = -1
        self._history_binding_token = None
        self._history_owner = None
        self._view_stack_max = 32
        # Guard set True while restoring (back/forward/home) so the range-
        # change signal those restores fire does NOT re-push a history entry.
        self._restoring = False
        # Debounce so one continuous drag coalesces to a single history push.
        # sigRangeChangedManually fires many times during a drag; we (re)start
        # this timer on each and commit once it settles.
        self._history_timer = QTimer(self)
        self._history_timer.setSingleShot(True)
        self._history_timer.setInterval(180)
        # The timeout slot no-ops once navigation disarms it, so a late
        # fire cannot append the range that back/forward just restored.
        self._history_timer.timeout.connect(self._on_history_timeout)
        self._pending_snap = None
        self._history_commit_armed = False
        self._viewport_action_conn = None
        # Live (ViewBox, handler) connections to sigRangeChangedManually, so
        # we can disconnect before re-binding to fresh ViewBoxes on rebuild
        # (pyqt-ui/2026-04-25-matplotlib-axes-callbacks-lifecycle).
        self._range_conns: list = []
        options_committed = getattr(canvas, "overlay_options_committed", None)
        if options_committed is not None:
            options_committed.connect(self._sync_history_baseline)
        # Compatibility only. _ChartCard hides/removes toolbar coordinates;
        # pyqtgraph hover details are surfaced elsewhere.
        self.locLabel = QLabel("", self)

        # Build the six actions in the established order so _action_keys()
        # and the ordering-pinning contract test
        # (test_time_chart_card_toolbar_action_keys_ordering_pan_before_zoom)
        # see the same sequence as before the renderer swap.
        self._actions_by_key = {}
        for key, label in (
            ('home', 'Home'),
            ('back', 'Back'),
            ('forward', 'Forward'),
            ('pan', 'Pan'),
            ('zoom', 'Zoom'),
            ('save', 'Save'),
        ):
            act = QAction(label, self)
            # The Chinese i18n pass matches by lowercased text BEFORE setting
            # data, so leaving english text here is the right move.
            self.addAction(act)
            self._actions_by_key[key] = act
        self._actions_by_key['back'].setEnabled(False)
        self._actions_by_key['forward'].setEnabled(False)
        # Wire each action to its handler. We connect by closure so
        # apply_chinese_toolbar_labels can re-tooltip the QAction without
        # disturbing the slot.
        # Route through _click_* wrappers (not the methods directly) so a
        # USER click can be forwarded to the focused pane's toolbar in split
        # mode, while internal method calls stay on this toolbar.
        self._actions_by_key['home'].triggered.connect(self._click_home)
        self._actions_by_key['back'].triggered.connect(self._click_back)
        self._actions_by_key['forward'].triggered.connect(self._click_forward)
        self._actions_by_key['pan'].triggered.connect(self._click_pan)
        self._actions_by_key['zoom'].triggered.connect(self._click_zoom)
        self._actions_by_key['save'].triggered.connect(self._click_save)
        # Do not add locLabel to the toolbar. The attribute is retained for
        # compatibility with old callers, but coordinates are no longer
        # rendered in the top action row.

    def set_tool_groups(self, groups):
        """Register button membership. The card owns the widgets and their layout."""
        self._tool_groups = tuple(tuple(weakref.ref(w) for w in group) for group in groups)
        self.update()

    def _tool_group_rects(self):
        rects = []
        for group in self._tool_groups:
            bounds = QRect()
            for ref in group:
                widget = ref()
                if widget is not None and not sip.isdeleted(widget) and widget.isVisible():
                    bounds = bounds.united(widget.geometry())
            if bounds.isValid():
                rects.append(QRect(bounds.left() - 2, (self.height() - 32) // 2,
                                   bounds.width() + 4, 32))
        return tuple(rects)

    def paintEvent(self, event):
        super().paintEvent(event)
        # Paint behind the child widgets, including the moving selection plate.
        if not self._tool_groups:
            return
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(QPen(QColor(SURFACE_COLORS["CHART_GROUP_EDGE"]), 1))
            top = QColor(SURFACE_COLORS["CHART_GROUP_BG_TOP"])
            if decorative_effects():
                fill = QLinearGradient(0, 1, 0, self.height() - 1)
                fill.setColorAt(0, top)
                fill.setColorAt(1, QColor(SURFACE_COLORS["CHART_GROUP_BG_BOTTOM"]))
                painter.setBrush(fill)
            else:
                painter.setBrush(top)
            for rect in self._tool_group_rects():
                painter.drawRoundedRect(QRectF(rect).adjusted(.5, .5, -.5, -.5), 8, 8)
        finally:
            painter.end()

    # ----- internal helpers ------------------------------------------------
    def _primary_view_box(self):
        """Return the pyqtgraph ``ViewBox`` driving the primary axis (the one
        whose xlim drives the viewport-aware refresh). Falls back to the
        first ViewBox in ``axes_list`` if ``_primary_xaxis_ax`` is unset.
        """
        canvas = self._canvas
        primary = getattr(canvas, '_primary_xaxis_ax', None)
        if primary is None:
            axes_list = getattr(canvas, 'axes_list', None) or []
            if not axes_list:
                return None
            primary = axes_list[0]
        return getattr(primary, 'view_box', None)

    def _view_boxes(self):
        boxes = []
        for ax in getattr(self._canvas, 'axes_list', None) or []:
            vb = getattr(ax, 'view_box', None)
            if vb is not None and vb not in boxes:
                boxes.append(vb)
        # Bug 3 (overlay): the aux ViewBoxes in axes_list are all
        # setMouseEnabled(False); the ACTUAL mouse-capture surface in
        # overlay mode is the X-master ViewBox, which is not in axes_list.
        # Include it so Rect/Pan mode reaches the surface the user drags on.
        if getattr(self._canvas, '_overlay_mode', False):
            master = getattr(self._canvas, '_x_master_handle', None)
            master_vb = getattr(master, 'view_box', None) if master else None
            if master_vb is not None and master_vb not in boxes:
                boxes.append(master_vb)
        if not boxes:
            primary = self._primary_view_box()
            if primary is not None:
                boxes.append(primary)
        return boxes

    def _set_all_mouse_modes(self, mode):
        for vb in self._view_boxes():
            try:
                vb.setMouseMode(mode)
            except Exception:
                continue

    def apply_current_mouse_mode(self):
        """Re-apply the toolbar's current mouse mode to the live ViewBoxes.

        Bug 3: ``plot_channels`` builds NEW ViewBoxes (default PanMode), so
        after any replot/mode-switch the toolbar still reads ``zoom`` while
        the fresh ViewBoxes are PanMode → box-zoom silently dead. The canvas
        invokes this (registered via ``register_replot_callback``) at the end
        of every rebuild. Idempotent and guarded.
        """
        import pyqtgraph as pg

        target = pg.ViewBox.RectMode if self.mode == self._MODE_ZOOM else pg.ViewBox.PanMode
        self._set_all_mouse_modes(target)

    # Heatmap history stores the main X/Y window under this key. It is not a
    # channel name and is never written to a project file.
    _XY_VIEWPORT_KEY = ("__mf4_xy_viewport__",)

    def _history_uses_xy_viewport(self):
        """Heatmaps have no channel map; line/FRF canvases keep axis keys."""
        canvas = self._canvas
        if getattr(canvas, "_channel_lines", None):
            return False
        return callable(getattr(canvas, "capture_xy_viewport", None))

    def _snapshot_view(self):
        """Snapshot the current view by stable axis identity.

        Time-domain ``_ChannelKeyDict`` entries use composite keys so two
        sources that share a display name stay distinct. Plain mappings
        (spectrum / FRF) keep their existing axis keys, including FRF's Hz
        handles. Heatmaps store ``capture_xy_viewport`` instead of inventing
        channel names.
        """
        canvas = self._canvas
        if self._history_uses_xy_viewport():
            captured = canvas.capture_xy_viewport()
            if not captured:
                return {}
            try:
                xlim, ylim = captured
            except (TypeError, ValueError):
                return {}
            return {self._XY_VIEWPORT_KEY: (tuple(xlim), tuple(ylim))}
        snap = {}
        channel_lines = getattr(canvas, "_channel_lines", None) or {}
        if hasattr(channel_lines, "composite_items"):
            rows = (
                (key, pair)
                for key, _label, pair in channel_lines.composite_items()
            )
        else:
            rows = channel_lines.items()
        for key, pair in rows:
            try:
                axis_handle = pair[0]
            except Exception:
                continue
            if axis_handle is None:
                continue
            try:
                snap[key] = (axis_handle.get_xlim(), axis_handle.get_ylim())
            except Exception:
                continue
        return snap

    def _pair_for_history_key(self, channel_lines, key):
        """Resolve a snapshot key without guessing among duplicate labels."""
        if hasattr(channel_lines, "resolve_unique"):
            resolved = channel_lines.resolve_unique(key)
            if resolved is None:
                return None
            try:
                return dict.__getitem__(channel_lines, resolved)
            except KeyError:
                return None
        getter = getattr(channel_lines, "get", None)
        if not callable(getter):
            return None
        return getter(key)

    def _restore_view(self, snap, *, baseline=False):
        """Apply a snapshot onto the current axes.

        Wrapped in the ``_restoring`` guard by the caller so the resulting
        range-change signals do not re-push history. A legacy display-name
        key restores only when it matches exactly one channel.
        """
        if not snap:
            return
        canvas = self._canvas
        if self._XY_VIEWPORT_KEY in snap and callable(
            getattr(canvas, "restore_xy_viewport", None)
        ):
            xlim, ylim = snap[self._XY_VIEWPORT_KEY]
            if not canvas.restore_xy_viewport(xlim, ylim):
                return
            # The baseline step is a home action. Any later history step stays
            # a user action. Project restore calls the canvas directly.
            signal = getattr(canvas, "viewport_action_committed", None)
            if signal is not None:
                signal.emit("home" if baseline else "user", ("x", "y"))
            return
        channel_lines = getattr(canvas, "_channel_lines", None) or {}
        restored = set()
        stop_snap = getattr(canvas, "_stop_manual_y_snap", None)
        for key, (xlim, ylim) in snap.items():
            pair = self._pair_for_history_key(channel_lines, key)
            if not pair:
                continue
            axis_handle = pair[0]
            if axis_handle is None or id(axis_handle) in restored:
                continue
            if not restored and callable(stop_snap):
                stop_snap()
            try:
                axis_handle.set_xlim(*xlim)
                axis_handle.set_ylim(*ylim)
            except Exception:
                continue
            restored.add(id(axis_handle))
        settle = getattr(canvas, "_settle_manual_ylims", None)
        if restored and callable(settle):
            settle()
            canvas.visible_range_changed.emit()

    # ----- view history ----------------------------------------------------
    def rebind_history_capture(self):
        """Re-bind history capture after a rebuild.

        Drops an uncommitted gesture first so the new geometry is not
        appended as that gesture. ViewBox listeners are disconnected before
        reconnecting (cite pyqt-ui/2026-04-25-matplotlib-axes-callbacks-lifecycle).
        Heatmaps listen to ``viewport_action_committed`` only, so one user
        action cannot enter the stack through a second ViewBox path.
        Seeds a baseline the first time a chart has a real view.
        """
        self.discard_pending_history()
        self._disconnect_history_sources()
        if self._history_uses_xy_viewport():
            self._connect_viewport_history()
        else:
            for vb in self._view_boxes():
                sig = getattr(vb, "sigRangeChangedManually", None)
                if sig is None:
                    continue
                try:
                    sig.connect(self._on_manual_range_changed)
                    self._range_conns.append((vb, self._on_manual_range_changed))
                except Exception:
                    continue
        self._sync_history_baseline()

    def _sync_history_baseline(self):
        """Keep history only when the stored ViewBox coordinates still apply."""
        token = self._history_content_token()
        if token != self._history_binding_token:
            self.discard_pending_history()
            # A new View must not replay the previous View's stack.
            # The same channel set (a time-domain replot) keeps this token.
            self._view_stack = []
            self._view_pointer = -1
            self._history_binding_token = token
        if not self._view_stack or (
            len(self._view_stack) == 1 and not self._history_commit_armed
            and getattr(self._canvas, "_overlay_mode", False)
        ):
            snap = self._snapshot_view()
            if snap:
                self._view_stack = [snap]
                self._view_pointer = 0
        self._refresh_history_actions()

    def settle_view_history(self, owner):
        """Start navigation at the restored ranges, after the plot callback.

        Different tabs can reuse every axis, even the same channel keys.
        Keep history on a re-projection of the same object and ranges only.
        """
        snap = self._snapshot_view()
        same_owner = self._history_owner is not None and self._history_owner() is owner
        if same_owner and self._view_pointer >= 0 and self._view_stack[self._view_pointer] == snap:
            return
        self.discard_pending_history()
        self._history_owner = weakref.ref(owner)
        self._history_binding_token = self._history_content_token()
        self._view_stack = [snap] if snap else []
        self._view_pointer = len(self._view_stack) - 1
        self._refresh_history_actions()

    def _history_content_token(self):
        """Identity of the plotted content, stable across a same-channel replot."""

        canvas = self._canvas
        result = getattr(canvas, "_result", None)
        if result is not None:
            return ("result", id(result))
        entries = getattr(canvas, "_entries", None)
        if entries:
            return ("entries", id(entries))
        channel_lines = getattr(canvas, "_channel_lines", None)
        keys = ()
        if channel_lines is not None and hasattr(channel_lines, "composite_items"):
            if getattr(canvas, "_overlay_mode", False):
                # ViewBox ranges are log10 coordinates on a log axis. A
                # regrouping also changes which channels share a viewport.
                slots = {id(h): i for i, h in enumerate(canvas.axes_list)}
                return ("overlay", tuple(
                    (key, slots[id(h)], h.get_xscale(), h.get_yscale())
                    for key, _label, (h, _) in channel_lines.composite_items()
                ))
            keys = tuple(
                key for key, _label, _pair in channel_lines.composite_items()
            )
        elif channel_lines is not None:
            try:
                keys = tuple(channel_lines.keys())
            except Exception:
                keys = ()
        if keys:
            return ("channels", keys)
        image = getattr(getattr(canvas, "_img", None), "image", None)
        if image is not None:
            return ("image", id(image))
        return ("canvas", id(canvas))

    def _connect_viewport_history(self):
        signal = getattr(self._canvas, "viewport_action_committed", None)
        if signal is None:
            return
        try:
            signal.connect(self._on_viewport_action_committed)
        except Exception:
            return
        self._viewport_action_conn = signal

    def _disconnect_history_sources(self):
        self._disconnect_range_listeners()
        signal = self._viewport_action_conn
        self._viewport_action_conn = None
        if signal is None:
            return
        try:
            signal.disconnect(self._on_viewport_action_committed)
        except TypeError:
            pass

    def _disconnect_range_listeners(self):
        for vb, handler in self._range_conns:
            try:
                vb.sigRangeChangedManually.disconnect(handler)
            except (TypeError, RuntimeError):
                pass
        self._range_conns = []

    def _on_manual_range_changed(self, *_args):
        """A user-driven range change (pan/zoom drag, wheel) fired. Restart
        the debounce so a continuous gesture coalesces to one history push.
        Ignored while restoring a history entry."""
        if self._restoring:
            return
        self._arm_history_timer()

    def _on_viewport_action_committed(self, action="user", _axes=("x", "y")):
        """Heatmap user gestures. Home and in-flight restores do not stack."""
        if self._restoring or action != "user":
            return
        self._arm_history_timer()

    def _arm_history_timer(self):
        self._pending_snap = self._snapshot_view()
        self._history_commit_armed = True
        self._history_timer.start()
        self._refresh_history_actions()

    def discard_pending_history(self):
        """Drop an in-flight gesture without appending it."""
        self._history_timer.stop()
        self._history_commit_armed = False
        self._pending_snap = None
        self._refresh_history_actions()

    def clear_view_history(self):
        """Stop pending navigation and forget process-local history."""
        self.discard_pending_history()
        self._view_stack = []
        self._view_pointer = -1
        self._history_owner = None
        self._disconnect_history_sources()
        self._refresh_history_actions()

    def _on_history_timeout(self):
        """Debounce slot. A disarmed timer must not append a restored range."""
        if not self._history_commit_armed or self._restoring:
            return
        self._commit_pending_view()

    def _flush_pending_history(self):
        """Commit the in-flight gesture once before moving the pointer."""
        if not self._history_commit_armed:
            self._history_timer.stop()
            return
        self._commit_pending_view()

    def _commit_pending_view(self):
        """Append the current view as a new history entry.

        Explicit callers (tests, Home) commit even when the debounce timer
        is not armed. The timeout slot checks the arm flag first.
        """
        if self._restoring:
            return
        self._history_timer.stop()
        self._history_commit_armed = False
        snap = self._pending_snap or self._snapshot_view()
        self._pending_snap = None
        self._push_history_snap(snap)
        self._refresh_history_actions()

    def _push_history_snap(self, snap):
        """Append ``snap``, dropping consecutive duplicates and redo tail."""
        if self._restoring or not snap:
            return
        if (
            self._view_stack
            and 0 <= self._view_pointer < len(self._view_stack)
            and snap == self._view_stack[self._view_pointer]
        ):
            return
        if self._view_pointer < len(self._view_stack) - 1:
            del self._view_stack[self._view_pointer + 1:]
        self._view_stack.append(snap)
        if len(self._view_stack) > self._view_stack_max:
            overflow = len(self._view_stack) - self._view_stack_max
            del self._view_stack[:overflow]
        self._view_pointer = len(self._view_stack) - 1

    def _history_can_back(self):
        if self._history_commit_armed and self._view_stack and self._view_pointer >= 0:
            return True
        return self._view_pointer > 0

    def _history_can_forward(self):
        return 0 <= self._view_pointer < len(self._view_stack) - 1

    def _refresh_history_actions(self):
        # A gesture in a hidden peer controller must enable the visible shared
        # actions immediately, including while the history timer is pending.
        group = [self, *self._peers()]
        back = any(toolbar._history_can_back() for toolbar in group)
        forward = any(toolbar._history_can_forward() for toolbar in group)
        for toolbar in group:
            back_act = toolbar._actions_by_key.get("back")
            forward_act = toolbar._actions_by_key.get("forward")
            # Unchanged writes cause unnecessary split-layout recalculation.
            if back_act is not None and back_act.isEnabled() != back:
                back_act.setEnabled(back)
            if forward_act is not None and forward_act.isEnabled() != forward:
                forward_act.setEnabled(forward)

    def _channel_data_x_union(self):
        canvas = self._canvas
        bounds = []
        for row in getattr(canvas, 'channel_data', {}).values():
            try:
                t_values = row[0]
            except Exception:
                continue
            try:
                import numpy as np

                arr = np.asarray(t_values, dtype=float)
                finite = arr[np.isfinite(arr)]
                if finite.size:
                    bounds.append((float(finite.min()), float(finite.max())))
            except Exception:
                continue
        if not bounds:
            return None
        return min(lo for lo, _hi in bounds), max(hi for _lo, hi in bounds)

    # ----- public surface --------------------------------------------------
    def home(self, *_args):
        """Autoscale back to data extents using a deterministic shared-X policy.

        Prefer the canvas-level reset helper when present. Older canvases do
        not expose that helper, so the fallback keeps per-axis Y autoscale but
        pins every axis X range to the union of live raw channel time ranges.
        The in-flight gesture is committed first, then the post-home range, so
        Back can return to the view Home replaced.
        """
        from ..pg_canvas.canvas import TimeDomainCanvasPG

        canvas = self._canvas
        self._flush_pending_history()
        if isinstance(canvas, TimeDomainCanvasPG):
            # Ctrl+wheel can change X without a ViewBox manual-range signal.
            # Consecutive identical snapshots are already coalesced.
            self._commit_pending_view()
        self._restoring = True
        try:
            sync = getattr(canvas, "reset_view_to_data_extents", None)
            if callable(sync):
                sync()
            else:
                x_union = self._channel_data_x_union()
                for ax in getattr(canvas, 'axes_list', None) or []:
                    vb = getattr(ax, 'view_box', None)
                    if vb is None or not hasattr(vb, 'autoRange'):
                        continue
                    try:
                        vb.autoRange()
                    except Exception:
                        continue
                if x_union is not None:
                    for ax in getattr(canvas, 'axes_list', None) or []:
                        try:
                            ax.set_xlim(*x_union)
                        except Exception:
                            continue
        finally:
            self._restoring = False
        self._commit_pending_view()

    def back(self, *_args):
        """Step to the previous view, committing a pending gesture first."""
        self._flush_pending_history()
        self._step_history(-1)

    def forward(self, *_args):
        """Step to the next view, committing a pending gesture first."""
        self._flush_pending_history()
        self._step_history(1)

    def _step_history(self, delta):
        if delta < 0:
            if self._view_pointer <= 0:
                self._refresh_history_actions()
                return
            self._view_pointer -= 1
        else:
            if self._view_pointer >= len(self._view_stack) - 1:
                self._refresh_history_actions()
                return
            self._view_pointer += 1
        self._restoring = True
        try:
            self._restore_view(
                self._view_stack[self._view_pointer],
                baseline=self._view_pointer == 0,
            )
        finally:
            self._restoring = False
        self._refresh_history_actions()

    def pan(self, *_args):
        """Toggle pan mode. Idempotent within mode; mutually exclusive with
        zoom — switching to pan from zoom drops zoom first.
        """
        import pyqtgraph as pg

        if self.mode == self._MODE_PAN:
            # Second call toggles OFF.
            self.mode = self._MODE_NONE
            # pyqtgraph default ViewBox.PanMode is 3; set it explicitly so
            # toggling off leaves every subplot in a sane mouse mode.
            self._set_all_mouse_modes(pg.ViewBox.PanMode)
            self.mouse_mode_changed.emit(self.mode)
            return
        # Switching INTO pan from idle or zoom.
        self.mode = self._MODE_PAN
        self._set_all_mouse_modes(pg.ViewBox.PanMode)
        self.mouse_mode_changed.emit(self.mode)

    def zoom(self, *_args):
        """Toggle zoom (rectangle-drag) mode. Mirror semantics of pan()."""
        import pyqtgraph as pg

        if self.mode == self._MODE_ZOOM:
            self.mode = self._MODE_NONE
            self._set_all_mouse_modes(pg.ViewBox.PanMode)
            self.mouse_mode_changed.emit(self.mode)
            return
        self.mode = self._MODE_ZOOM
        self._set_all_mouse_modes(pg.ViewBox.RectMode)
        self.mouse_mode_changed.emit(self.mode)

    # ----- shared mouse-mode controller surface (design D) -----------------
    # The right-click 鼠标操作 submenu drives these DETERMINISTIC setters (not
    # the pan()/zoom() toggles) so a menu click always lands on the requested
    # mode rather than flipping it off. Both paths mutate the SAME ``self.mode``
    # + ViewBoxes and emit ``mouse_mode_changed`` → single source of truth.

    def current_mouse_mode(self):
        """Return the current mouse mode string: ``'pan'`` / ``'zoom'`` /
        ``''`` (idle). Read by the right-click menu to set its checkmark."""
        return self.mode

    def set_pan_mode(self):
        """Set pan mode unconditionally (idempotent). Used by the menu."""
        import pyqtgraph as pg

        changed = self.mode != self._MODE_PAN
        self.mode = self._MODE_PAN
        self._set_all_mouse_modes(pg.ViewBox.PanMode)
        if changed:
            self.mouse_mode_changed.emit(self.mode)

    def set_zoom_mode(self):
        """Set box-select zoom mode unconditionally (idempotent)."""
        import pyqtgraph as pg

        changed = self.mode != self._MODE_ZOOM
        self.mode = self._MODE_ZOOM
        self._set_all_mouse_modes(pg.ViewBox.RectMode)
        if changed:
            self.mouse_mode_changed.emit(self.mode)

    def _peers(self):
        provider = self._peer_toolbars_provider
        if provider is None:
            return []
        try:
            peers = provider() or []
        except Exception:
            return []
        return [toolbar for toolbar in peers if toolbar is not None and toolbar is not self]

    def set_mouse_mode(self, mode):
        """Set mouse mode on this toolbar only; callers handle peer broadcast."""
        if mode == self._MODE_ZOOM:
            self.set_zoom_mode()
        elif mode == self._MODE_PAN:
            self.set_pan_mode()
        else:
            self.mode = self._MODE_NONE
            self.apply_current_mouse_mode()
            self.mouse_mode_changed.emit(self.mode)

    def set_mouse_mode_broadcast(self, mode):
        """Set this toolbar's mouse mode once, then mirror it to peer panes."""
        if mode == self._MODE_ZOOM:
            self.set_zoom_mode()
        else:
            self.set_pan_mode()
        for toolbar in self._peers():
            toolbar.set_mouse_mode(self.mode)

    def save_figure(self, *_args):
        """Open a Save-As dialog and write the canvas grab to disk.

        Renders at a hi-DPI scale (spec §E) so the saved image is crisp;
        the canvas caps the magnification internally for speed.
        """
        canvas = self._canvas
        if not hasattr(canvas, 'grab_pixmap'):
            return
        # Use the package-namespace QFileDialog so monkeypatch on
        # "mf4_analyzer.ui.chart_stack.QFileDialog" is honoured
        # (lesson: refactor/2026-06-18-monkeypatch-anchor-survives-module-to-package).
        import sys as _sys
        _pkg = _sys.modules.get('mf4_analyzer.ui.chart_stack')
        _QFileDialog = getattr(_pkg, 'QFileDialog', QFileDialog) if _pkg is not None else QFileDialog
        suggested = ""
        name_provider = getattr(self, "_export_name_provider", None)
        if callable(name_provider):
            try:
                suggested = str(name_provider() or "")
            except Exception:
                suggested = ""
        path, _filter = _QFileDialog.getSaveFileName(
            self, "保存图片", suggested, "PNG (*.png);;JPEG (*.jpg *.jpeg)"
        )
        if not path:
            return
        provider = self._save_pixmap_provider
        if callable(provider):
            try:
                pix = provider()
            except Exception:
                pix = None
            if pix is None or pix.isNull():
                QMessageBox.warning(self, "保存失败", "无法生成包含当前读数的图片。")
                return
        else:
            pix = _grab_pixmap_hidpi(canvas)
            if pix is None or pix.isNull():
                return
        ok = False
        try:
            ok = bool(pix.save(path))
        except Exception:
            ok = False
        if not ok:
            QMessageBox.warning(self, "保存失败", f"无法保存图片到：\n{path}")
            return

    # ----- split-mode action routing (forward clicks to focused pane) ------
    def _delegate(self):
        """Toolbar a user click should run on, or None to run on self.

        Returns the provider's toolbar only when it is a *different* toolbar,
        so a missing/identity provider degrades to normal (self) behaviour.
        """
        provider = self._action_delegate_provider
        if provider is None:
            return None
        try:
            target = provider()
        except Exception:
            return None
        if target is None or target is self:
            return None
        return target

    def _click_home(self, *_a):
        (self._delegate() or self).home()
        self.home_triggered.emit()

    def _history_navigation_group(self):
        group = [self]
        for toolbar in self._peers():
            if toolbar not in group:
                group.append(toolbar)
        return group

    def _suspend_range_links(self, toolbars):
        """Unlink peer ViewBoxes so one restore cannot overwrite the other."""
        import pyqtgraph as pg

        saved = []
        seen = set()
        for toolbar in toolbars:
            for vb in toolbar._view_boxes():
                ident = id(vb)
                if ident in seen:
                    continue
                seen.add(ident)
                for axis, setter_name in (
                    (pg.ViewBox.XAxis, "setXLink"),
                    (pg.ViewBox.YAxis, "setYLink"),
                ):
                    linked = None
                    try:
                        linked = vb.linkedView(axis)
                    except Exception:
                        linked = None
                    if linked is None:
                        continue
                    saved.append((vb, setter_name, linked))
                    try:
                        getattr(vb, setter_name)(None)
                    except Exception:
                        continue
        return saved

    def _restore_range_links(self, saved):
        for vb, setter_name, linked in saved:
            try:
                getattr(vb, setter_name)(linked)
            except Exception:
                continue

    def _navigate_history(self, delta):
        """Move every visible peer by one history step as one batch.

        Range links are suspended for the batch so the second pane cannot
        push its restored window back onto the first. Links are put back
        afterwards; a linked pair then follows the master again.
        """
        group = self._history_navigation_group()
        for toolbar in group:
            toolbar._flush_pending_history()
        saved = self._suspend_range_links(group)
        try:
            for toolbar in group:
                toolbar._step_history(delta)
        finally:
            self._restore_range_links(saved)
        for toolbar in group:
            toolbar._refresh_history_actions()

    def _click_back(self, *_a):
        self._navigate_history(-1)

    def _click_forward(self, *_a):
        self._navigate_history(1)

    def paint_nav_highlight(self, mode):
        """Repaint this toolbar's pan/zoom icons for ``mode`` without changing it."""
        from ._helpers import _apply_mdi_icons

        text = str(mode or "")
        if text == self._MODE_PAN:
            key = "pan"
        elif text == self._MODE_ZOOM:
            key = "zoom"
        else:
            key = ""
        _apply_mdi_icons(self, active_key=key)

    def _click_pan(self, *_a):
        self.pan()
        for toolbar in self._peers():
            toolbar.set_mouse_mode(self.mode)

    def _click_zoom(self, *_a):
        self.zoom()
        for toolbar in self._peers():
            toolbar.set_mouse_mode(self.mode)

    def _click_save(self, *_a):
        self.save_figure()
