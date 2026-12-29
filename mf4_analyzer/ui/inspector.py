"""Right pane: persistent top + contextual bottom card.

The primary button of each page is pinned below the scroll area, with the help
link under it.

Owns the inspector_state_dict (per section 12.1 of the design spec):
caches the user's last input on each mode's contextual widget so that
switching modes preserves context.
"""

from functools import partial

from PyQt5.QtCore import QCoreApplication, QEvent, QPoint, QSize, Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
    QWidgetItem,
)

from ..ui_kit.page_accent import set_page_accent
from ..ui_kit.widgets.segmented_choice import SegmentedChoice
from .inspector_sections import (
    FFTContextual,
    FFTTimeContextual,
    FrfContextual,
    OrderContextual,
    PersistentTop,
    TimeContextual,
)
from .inspector_sections.time_align import TimeAlignPanel
from .inspector_sections.time_filter import FilterPanel


# 2026-04-26 R3 紧凑化 fix-1: cap the Inspector's content width so
# Expanding children (QSpinBox / QComboBox / QLineEdit) stop growing
# unboundedly when the right splitter pane is dragged wider. The cap
# should be just wide enough to host the longest legitimate content.
# 2026-06-05 narrow-pane: the inspector was retuned from 360px → 288px so
# its initial width matches the left file column (~250–288). The visible
# right pane is 288px wide; the content body is 272px so the scroll area
# has room for its scrollbar and 2px pane margins. The 坐标轴设置 group
# was made fluid (range editors fill the remaining width, dB/Linear unit
# wraps to its own right-aligned line) so it shrinks with the pane instead
# of forcing a horizontal scrollbar — see _build_axis_row.
_INSPECTOR_CONTENT_MAX_WIDTH = 272
# Same gutter as between two cards.
_CARD_GAP = 8


def _accent_choice(choice, mode):
    for button in choice.buttons():
        set_page_accent(button, mode, "choice")


class _InspectorHelpLink(QPushButton):
    """QPushButton ignores child-layout sizeHint when its own text is empty.

    The '? 使用说明' labels live in an inner layout; without this override
    the button sizes to an empty-text chip and the trailing CJK is clipped
    by Inspector's 7px corner radius.
    """

    def sizeHint(self):  # noqa: N802 - Qt API
        base = super().sizeHint()
        layout = self.layout()
        if layout is None:
            return base
        inner = layout.sizeHint()
        return QSize(
            max(base.width(), inner.width()),
            max(base.height(), inner.height()),
        )

    def minimumSizeHint(self):  # noqa: N802 - Qt API
        return self.sizeHint()


class _ContextualStack(QStackedWidget):
    """Elastic stack whose sizeHint follows the *current* analysis page.

    The four contextual pages differ a lot in height (FRF is the tallest).
    QStackedWidget's default sizeHint takes the maximum across pages, which
    leaves dead white under a short page after switching away from FRF.
    Mirror ``batch.input_panel._TargetStack``: hint from the current page and
    invalidate on ``currentChanged``. The inspector propagates this height to
    the scroll area before the new page paints.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.currentChanged.connect(self._refresh_current_page_geometry)

    def _refresh_current_page_geometry(self, _index: int) -> None:
        self.updateGeometry()
        parent = self.parentWidget()
        if parent is not None and parent.layout() is not None:
            parent.layout().invalidate()

    def sizeHint(self):  # noqa: N802 (Qt API)
        hint = super().sizeHint()
        current = self.currentWidget()
        if current is None:
            return hint
        return QSize(hint.width(), current.sizeHint().height())

    def minimumSizeHint(self):  # noqa: N802 (Qt API)
        current = self.currentWidget()
        height = current.minimumSizeHint().height() if current is not None else 0
        return QSize(0, height)


class _ContextualStackItem(QWidgetItem):
    """Ask only the visible page for its wrapped height.

    QWidgetItem normally asks the widget's layout directly, bypassing
    QStackedWidget.heightForWidth and counting even the hidden FRF page.
    """

    def heightForWidth(self, width):  # noqa: N802 - Qt API
        page = self.widget().currentWidget()
        if page is None or self.isEmpty():
            return -1
        if page.hasHeightForWidth():
            return page.heightForWidth(width)
        return page.sizeHint().height()


class Inspector(QWidget):
    plot_time_requested = pyqtSignal()
    fft_requested = pyqtSignal()
    fft_time_requested = pyqtSignal()
    frf_requested = pyqtSignal()
    frf_view_in_time_requested = pyqtSignal()
    order_time_requested = pyqtSignal()
    xaxis_apply_requested = pyqtSignal()
    xaxis_drop_hint_dismissed = pyqtSignal()
    tick_density_changed = pyqtSignal(int, int)
    remark_toggled = pyqtSignal(bool)
    # Fs auto-sync: relayed from fft_ctx/order_ctx combo_sig change
    signal_changed = pyqtSignal(str, object)  # (mode, (fid, ch) | None)
    # FFT vs Time signal-change relay (T6 hand-off; reviewer Important #2).
    # The fft_time panel needs its own signal-change channel for downstream
    # listeners (Fs auto-sync, worker invalidation hooks). Kept separate
    # from `signal_changed` so consumers can opt in without filtering on
    # mode strings; the (fid, ch) payload mirrors what fft_time_ctx emits.
    fft_time_signal_changed = pyqtSignal(object)  # (fid, ch) | None
    # Preset save/load acknowledgement (level, message) — surfaced as toasts
    preset_acknowledged = pyqtSignal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        # QSS (Inspector { border-radius:10px; background:#fff }) only paints on a
        # plain QWidget subclass once WA_StyledBackground is set; without it Qt
        # skips the styled fill/border and the rounded card never renders.
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAutoFillBackground(False)
        # 2026-04-26 fix: cap the inspector widget itself so the splitter cannot
        # allocate more width than its capped content (_INSPECTOR_CONTENT_MAX_WIDTH).
        # Surplus split-pane width was previously absorbed by host_lay.addStretch,
        # producing a visible empty column on the right at large window sizes.
        # +16 covers the QScrollArea vertical scrollbar + 2px-each-side margins.
        self.setFixedWidth(_INSPECTOR_CONTENT_MAX_WIDTH + 16)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(0)

        self._scroll = QScrollArea(self)
        self._scroll.setObjectName("inspectorScroll")
        self._scroll.setAutoFillBackground(False)
        self._scroll.viewport().setAutoFillBackground(False)
        self._scroll.viewport().setAttribute(Qt.WA_TranslucentBackground, True)
        self._scroll.viewport().setAttribute(Qt.WA_NoSystemBackground, True)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        lay.addWidget(self._scroll, 1)

        # Shown only while content continues below the visible part. Its pixel
        # stays reserved, so that scrolling moves nothing.
        self._action_edge = QFrame(self)
        self._action_edge.setObjectName("inspectorActionEdge")
        self._action_edge.setFixedSize(_INSPECTOR_CONTENT_MAX_WIDTH, 1)
        policy = self._action_edge.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self._action_edge.setSizePolicy(policy)
        self._action_edge.hide()
        lay.addWidget(self._action_edge)
        bar = self._scroll.verticalScrollBar()
        bar.valueChanged.connect(self._sync_action_edge)
        bar.rangeChanged.connect(self._sync_action_edge)
        bar.valueChanged.connect(self._sync_alert_row)
        bar.rangeChanged.connect(self._sync_alert_row)
        self._action_stack = _ContextualStack(self)
        self._action_stack.setObjectName("inspectorActionStack")
        self._action_stack.setFixedWidth(_INSPECTOR_CONTENT_MAX_WIDTH)
        self._action_stack.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 0, 0, 0)
        action_row.addItem(_ContextualStackItem(self._action_stack))
        action_row.addStretch(1)
        lay.addLayout(action_row)

        # 2026-06-22 unify-help-link: one persistent '?  使用说明' link pinned
        # to the Inspector's bottom-right, OUTSIDE the scroll area, so it sits
        # at the same visual position in every mode regardless of how tall the
        # current contextual content is — and never scrolls out of view. The
        # per-contextual help rows that used to float just under each panel's
        # last control (visibly mid-pane for the short Time mode) were removed
        # in favour of this single link. Its target guide is rebound per mode
        # in set_mode → _update_help_guide.
        self._help_guide_name = 'time'
        help_row = QFrame(self)
        help_row.setObjectName("inspectorHelpRow")
        help_row.setFrameShape(QFrame.NoFrame)
        help_box = QHBoxLayout(help_row)
        # Right inset must clear Inspector's 7px corner radius so 「说明」
        # is not shaved by the card edge. Bottom inset keeps the 1px card
        # stroke visible above the status-bar hairline.
        help_box.setContentsMargins(0, 2, 10, 6)
        help_box.setSpacing(0)
        help_box.addStretch(1)
        self._help_link = _InspectorHelpLink(help_row)
        self._help_link.setObjectName("inspectorHelpLink")
        self._help_link.setProperty("role", "link")
        self._help_link.setCursor(Qt.PointingHandCursor)
        self._help_link.setToolTip("打开本面板的使用说明")
        self._help_link.setFlat(True)
        self._help_link.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
        self._help_link.clicked.connect(self._open_current_guide)
        help_inner = QHBoxLayout(self._help_link)
        help_inner.setContentsMargins(2, 0, 4, 0)
        help_inner.setSpacing(3)
        help_mark = QLabel("?", self._help_link)
        help_mark.setObjectName("inspectorHelpMark")
        help_mark.setAlignment(Qt.AlignCenter)
        help_text = QLabel("使用说明", self._help_link)
        help_text.setObjectName("inspectorHelpText")
        help_text.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        help_text.setWordWrap(False)
        help_text.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Preferred)
        help_inner.addWidget(help_mark, 0, Qt.AlignVCenter)
        help_inner.addWidget(help_text, 0, Qt.AlignVCenter)
        help_box.addWidget(self._help_link, 0)
        lay.addWidget(help_row, 0)

        # 2026-04-26 R3 紧凑化 fix-1:
        # The scroll uses a *host* widget that fills the viewport horizontally,
        # while ``_scroll_body`` (the actual form host) is capped at
        # ``_INSPECTOR_CONTENT_MAX_WIDTH`` and pushed to the leading edge by a
        # trailing addStretch. Without the cap, Expanding child controls
        # (QSpinBox / QComboBox / QLineEdit) grow unboundedly whenever the
        # splitter widens the right pane, producing the "toggle a checkbox →
        # pane visually balloons" defect that the user reported.
        host = QWidget(self._scroll)
        host.setAutoFillBackground(False)
        host.setAttribute(Qt.WA_TranslucentBackground, True)
        host.setAttribute(Qt.WA_NoSystemBackground, True)
        host_lay = QHBoxLayout(host)
        host_lay.setContentsMargins(0, 0, 0, 0)
        host_lay.setSpacing(0)

        self._scroll_body = QWidget(host)
        self._scroll_body.setObjectName("inspectorScrollBody")
        self._scroll_body.setAttribute(Qt.WA_StyledBackground, True)
        self._scroll_body.setFixedWidth(_INSPECTOR_CONTENT_MAX_WIDTH)
        body_lay = QVBoxLayout(self._scroll_body)
        body_lay.setContentsMargins(0, 0, 0, _CARD_GAP)
        body_lay.setSpacing(6)

        self._current_mode = 'time'
        self._time_domain_card = QFrame(self._scroll_body)
        self._time_domain_card.setObjectName("timeDomainSettingsCard")
        self._time_domain_card.setAttribute(Qt.WA_StyledBackground, True)
        time_card_lay = QVBoxLayout(self._time_domain_card)
        time_card_lay.setContentsMargins(0, 0, 0, 0)
        time_card_lay.setSpacing(0)
        self.top = PersistentTop(self._time_domain_card)
        time_card_lay.addWidget(self.top)
        # `filter_changed` is intentionally NOT wired to a replot — the filter
        # is read on the next 「绘图」 submit (avoids recompute on every
        # keystroke). Filtering is opt-in via the panel's 「滤波」 checkbox
        # (default OFF), placed as the filter section title row.
        self._xaxis_card = self.top.xaxis_card()
        self.align_panel = TimeAlignPanel(self.top.range_card())
        self.top.range_card_layout().addWidget(self.align_panel)
        self.filter_panel = FilterPanel(self.top.filter_card())
        self.top.filter_card_layout().addWidget(self.filter_panel)
        # Nothing is left to show in it once its action card is pinned.
        self.time_ctx = TimeContextual(self._time_domain_card)
        self.time_ctx.hide()
        set_page_accent(self.time_ctx.btn_plot, "time", "primary")
        set_page_accent(self.top.btn_apply_xaxis, "time", "secondary")
        _accent_choice(self.top.choice_xaxis, "time")
        for check in (self.filter_panel.chk_orig, self.filter_panel.chk_filt):
            set_page_accent(check, "time", "check")
        body_lay.addWidget(self._time_domain_card)

        self.contextual_stack = _ContextualStack(self._scroll_body)
        self.fft_ctx = FFTContextual(self.contextual_stack)
        self.fft_time_ctx = FFTTimeContextual(self.contextual_stack)
        self.frf_ctx = FrfContextual(self.contextual_stack)
        self.order_ctx = OrderContextual(self.contextual_stack)
        self.contextual_stack.addWidget(self.fft_ctx)
        self.contextual_stack.addWidget(self.fft_time_ctx)
        self.contextual_stack.addWidget(self.frf_ctx)
        self.contextual_stack.addWidget(self.order_ctx)
        self._analysis_target_titles = {}
        for section, context, action in (
            ('fft', self.fft_ctx, self.fft_ctx.btn_fft),
            ('fft_time', self.fft_time_ctx, self.fft_time_ctx.btn_compute),
            ('frf', self.frf_ctx, self.frf_ctx.btn_compute),
            ('order', self.order_ctx, self.order_ctx.btn_ot),
        ):
            title = context.findChild(QLabel, "inspectorGroupTitle")
            self._analysis_target_titles[section] = (title, title.text())
            # Bind each permanent control once, before the shared time row moves in.
            set_page_accent(action, section, "primary")
            for choice in context.findChildren(SegmentedChoice):
                _accent_choice(choice, section)
            for check in context.findChildren(QCheckBox):
                set_page_accent(check, section, "check")
            set_page_accent(context.btn_view_alerts, section, "link")
            context.preset_bar.set_custom_slot_accent(section)
            if section != 'frf':
                set_page_accent(context.db_reference_control.manage_button, section, "icon")
            if section in ('fft_time', 'order'):
                set_page_accent(context.btn_selection_details, section, "link")
        for button in (self.frf_ctx.btn_outputs, self.frf_ctx.btn_swap, self.frf_ctx.btn_view_time):
            set_page_accent(button, "frf", "secondary")
        body_lay.addItem(_ContextualStackItem(self.contextual_stack))
        self.contextual_stack.setVisible(False)
        self._action_cards = {'time': self.time_ctx.action_card}
        for section in self._analysis_target_titles:
            self._action_cards[section] = self._analysis_context(section).action_card
        for card in self._action_cards.values():
            self._action_stack.addWidget(card)
            card.installEventFilter(self)

        # Do not addStretch here. The host layout already pins this body to
        # the top and absorbs leftover viewport height. An inner stretch
        # steals ~10px from the time card, and QFormLayout spends that deficit
        # by collapsing FilterPanel's ``_configure_form`` 4px row gaps.

        # Anchor the capped body to the leading edge; the trailing stretch
        # absorbs any extra width the splitter hands us.
        host_lay.addWidget(self._scroll_body, 0, Qt.AlignTop | Qt.AlignLeft)
        host_lay.addStretch(1)

        self._scroll.setWidget(host)
        self._range_group_owner_layout = self.top.range_group_layout()
        self._wire()
        self._place_range_group_for_mode('time')

    def _wire(self):
        # Settle before Qt paints the new body inside the old page height.
        self.top.range_rows_changed.connect(self._settle_page)
        for section in (self.fft_ctx._fft_section, self.fft_time_ctx._tf_section,
                        self.order_ctx._order_section, self.frf_ctx._params_section,
                        self.fft_ctx._axis_section, self.fft_time_ctx._axis_section,
                        self.order_ctx._axis_section, self.frf_ctx._display_section):
            section.presentation_settled.connect(partial(self._show_settled_fold, section))
        for ctx in (self.fft_ctx, self.order_ctx, self.frf_ctx):
            ctx.optional_rows_changed.connect(self._settle_page)
        for ctx in (self.fft_ctx, self.fft_time_ctx, self.order_ctx, self.frf_ctx):
            ctx.btn_facts.toggled.connect(self._show_opened_facts)
            ctx.btn_view_alerts.clicked.connect(self._reveal_alerts)
            ctx.alerts_refreshed = partial(self._settle_new_alerts, ctx)
            ctx._facts_card.installEventFilter(self)
        self.fft_ctx.field_rejected.connect(self._show_field)
        self.align_panel.layout_changed.connect(self._align_layout_changed)
        self.filter_panel.settings_shown_changed.connect(self._settle_page)
        self.filter_panel.enable_clicked.connect(self._show_opened_filter)
        self.top.xaxis_apply_requested.connect(self.xaxis_apply_requested)
        self.top.xaxis_drop_hint_dismissed.connect(self.xaxis_drop_hint_dismissed)
        self.top.tick_density_changed.connect(self.tick_density_changed)
        self.time_ctx.plot_time_requested.connect(self.plot_time_requested)
        self.fft_ctx.fft_requested.connect(self.fft_requested)
        self.fft_ctx.remark_toggled.connect(self.remark_toggled)
        self.fft_ctx.signal_changed.connect(self.signal_changed)
        self.order_ctx.order_time_requested.connect(self.order_time_requested)
        self.order_ctx.signal_changed.connect(self.signal_changed)
        self.fft_ctx.preset_bar.acknowledged.connect(self.preset_acknowledged)
        self.order_ctx.preset_bar.acknowledged.connect(self.preset_acknowledged)
        # R3 C: FFTTimeContextual now also owns a (builtin-aware) PresetBar.
        self.fft_time_ctx.preset_bar.acknowledged.connect(self.preset_acknowledged)
        # FFT vs Time primary compute relay.
        self.fft_time_ctx.fft_time_requested.connect(self.fft_time_requested)
        self.fft_time_ctx.signal_changed.connect(self.fft_time_signal_changed)
        self.frf_ctx.frf_requested.connect(self.frf_requested)
        self.frf_ctx.view_in_time_requested.connect(
            self.frf_view_in_time_requested
        )
        self.frf_ctx.preset_bar.acknowledged.connect(self.preset_acknowledged)

    def set_analysis_target(self, section, view_name, pane_index):
        """Name the projected View in the existing source-group heading."""
        title, base = self._analysis_target_titles[section]
        target = f"{view_name} · 窗格 {int(pane_index) + 1}"
        ctx = self._analysis_context(section)
        ctx.target_view.setText(" ".join(str(view_name).splitlines()))
        ctx.target_pane.setText(f"· 窗格 {int(pane_index) + 1}")
        title.setToolTip(target)
        title.setAccessibleName(f"{base} · {target}")
        if section == self._current_mode:
            self._settle_page()

    def set_mode(self, mode):
        if mode not in ('time', 'fft', 'fft_time', 'frf', 'order'):
            mode = 'time'
        self._current_mode = mode
        if mode == 'time':
            self._time_domain_card.setVisible(True)
            self.contextual_stack.setVisible(False)
        else:
            idx = {
                'fft': 0, 'fft_time': 1, 'frf': 2, 'order': 3,
            }[mode]
            self._time_domain_card.setVisible(False)
            self.contextual_stack.setVisible(True)
            self.contextual_stack.setCurrentIndex(idx)
        self._action_stack.setCurrentWidget(self._action_cards[mode])
        self._place_range_group_for_mode(mode)
        self._update_help_guide(mode)
        self._settle_page()

    def eventFilter(self, watched, event):  # noqa: N802 - Qt API
        # Left to Qt, a card that lost a line keeps its old height for a few
        # event loop turns, and the button can be painted above its place.
        if (event.type() == QEvent.LayoutRequest
                and watched is self._action_stack.currentWidget()):
            self._settle_action_card()
        elif (event.type() in (QEvent.Show, QEvent.Move, QEvent.Resize)
                and self._current_mode != 'time'
                and watched is self.contextual_stack.currentWidget()._facts_card):
            self._sync_alert_row()
        return super().eventFilter(watched, event)

    def _alert_span(self, ctx):
        """Top and bottom, in the scrolled page, of what holds the alerts."""
        page, spans = self._scroll.widget(), []
        for widget in ctx.alert_widgets():
            top = widget.mapTo(page, QPoint()).y()
            spans.append((top, top + widget.height()))
        if not spans:
            return None
        return min(top for top, _ in spans), max(bottom for _, bottom in spans)

    def _sync_alert_row(self, *_args):
        """Count the alerts above the button only while they are out of view.

        Judged against the room the page has without that line, so that showing
        or hiding it cannot change the answer.
        """
        if self._current_mode == 'time' or not self.isVisible():
            return
        ctx = self.contextual_stack.currentWidget()
        span = self._alert_span(ctx)
        if span is None:
            ctx.set_alerts_in_view(False)
            return
        card = ctx.action_card
        needed = card.heightForWidth(card.width()) if card.hasHeightForWidth() else (
            card.sizeHint().height())
        room = (self._scroll.height() + self._action_stack.height()
                - needed + ctx.alert_row_height())
        (top, bottom), seen = span, self._scroll.verticalScrollBar().value()
        # Alerts taller than the page count as seen while they fill it.
        ctx.set_alerts_in_view(
            seen <= top and bottom <= seen + room or top <= seen and seen + room <= bottom)

    def _settle_new_alerts(self, ctx):
        if self._current_mode != 'time' and ctx is self.contextual_stack.currentWidget():
            self._settle_page()

    def _sync_action_edge(self, *_args):
        bar = self._scroll.verticalScrollBar()
        # The last stretch is only the gap under the last card.
        self._action_edge.setVisible(bar.maximum() - bar.value() > _CARD_GAP)

    def _settle_action_card(self):
        for layout in reversed(self._action_stack.currentWidget().findChildren(QLayout)):
            layout.activate()
        self._action_stack.updateGeometry()
        self.layout().activate()

    def _settle_page(self):
        """Propagate changed size hints before the next backing-store flush.

        Moving the range group changes the form height even on warm returns.
        Restoring the target can then change the source row and View heading.
        Process dirty layouts inside out, without pumping queued UI events.
        """
        if not self.isVisible():
            return
        self._settle_action_card()
        page = (self._time_domain_card if self._current_mode == 'time'
                else self.contextual_stack.currentWidget())
        for layout in reversed(page.findChildren(QLayout)):
            layout.activate()
        if self._current_mode != 'time':
            self.contextual_stack.layout().activate()
        self._scroll_body.layout().activate()
        self._scroll.widget().layout().activate()
        # Updating child hints alone leaves QScrollArea using the previous
        # page's scrollbar range and viewport width for its first paint.
        QCoreApplication.sendEvent(self._scroll, QEvent(QEvent.LayoutRequest))
        self._sync_alert_row()

    def _show_settled_fold(self, section):
        self._settle_page()
        if not section.is_expanded():
            return
        self._reveal(section)
        # Unfolded to correct a rejected field: that field matters more.
        field = QApplication.focusWidget()
        if field is not None and section.isAncestorOf(field):
            self._show_field(field)

    def _show_field(self, field):
        self._settle_page()
        self._scroll.ensureWidgetVisible(field, 0, _CARD_GAP)

    def _show_opened_filter(self, opened):
        if opened:
            self._reveal(self.filter_panel)

    def _show_opened_facts(self, opened):
        self._settle_page()
        if opened:
            self._reveal_facts()

    def _reveal_facts(self):
        self._reveal(self.contextual_stack.currentWidget()._facts_card)

    def _reveal_alerts(self):
        ctx = self.contextual_stack.currentWidget()
        card = ctx._facts_card
        if card.height() + _CARD_GAP <= self._scroll.viewport().height():
            self._reveal(card)
            return
        span = self._alert_span(ctx)
        if span is not None:
            self._reveal_span(*span)

    def _reveal(self, widget):
        """Scroll just far enough to show ``widget``, never past its top."""
        if widget.isVisible():
            top = widget.mapTo(self._scroll.widget(), QPoint()).y()
            self._reveal_span(top, top + widget.height())

    def _reveal_span(self, top, bottom):
        bottom += _CARD_GAP
        bar = self._scroll.verticalScrollBar()
        wanted = max(bar.value(), bottom - self._scroll.viewport().height())
        bar.setValue(min(wanted, top))

    def _update_help_guide(self, mode):
        # The persistent bottom-right help link targets the current mode's
        # guide; mode strings map 1:1 to open_guide() names.
        self._help_guide_name = mode if mode in (
            'time', 'fft', 'fft_time', 'frf', 'order',
        ) else 'time'

    def _open_current_guide(self):
        from ..help import open_guide
        open_guide(self._help_guide_name)

    def _place_range_group_for_mode(self, mode):
        # Restore the mode's own range selection before moving the shared
        # controls. Specifying an FFT interval must not arm time-domain cropping.
        self.top.checkout_range_for_mode(mode)
        _accent_choice(self.top.choice_range, mode)
        group = self.top.range_group()
        old_layout = self._range_group_owner_layout
        if old_layout is not None:
            old_layout.removeWidget(group)
        if mode == 'time':
            target_layout = self.top.range_group_layout()
            self.top.set_range_group_embedded(False)
            self.top.setVisible(True)
            target_layout.insertWidget(0, group)
            group.setVisible(True)
            self._range_group_owner_layout = target_layout
            self._fit_range_group(mode)
            return
        target_layout = self._analysis_context(mode).time_range_layout()
        self.top.set_range_group_embedded(True)
        self.top.setVisible(False)
        target_layout.addWidget(group)
        self._range_group_owner_layout = target_layout
        group.setVisible(True)
        self._fit_range_group(mode)

    def _align_layout_changed(self):
        if self._current_mode == "time":
            self._fit_range_group("time")
            self._settle_page()

    def _fit_range_group(self, mode):
        """Line the shared rows up with the card they were just moved into.

        Each page has its own label column, and moving a widget inside one
        window leaves its place in the Tab chain behind.
        """
        top, stops = self.top, self.top.range_tab_stops()
        top.set_range_field_inset(mode != 'frf')
        own, column = top.range_labels(), 0
        if mode == 'time':
            # Share the label column and Tab chain across all time cards.
            card = top
            stops += self.align_panel.tab_stops() + self.filter_panel.tab_stops()
            before = self._help_link
        else:
            card = top.range_group().parentWidget()
            ctx = self._analysis_context(mode)
            before = {'frf': 'btn_swap', 'order': 'spin_rf'}.get(mode, 'spin_fs')
            before = getattr(ctx, before)
        if mode == 'frf':
            # Not a form row: a dot and a role label lead the field.
            row = ctx.combo_input.parentWidget().layout()
            for index in range(row.indexOf(ctx.combo_input)):
                row.itemAt(index).widget().ensurePolished()
                column += row.itemAt(index).sizeHint().width() + row.spacing()
            column -= row.spacing()
        cells = [form.itemAt(row, QFormLayout.LabelRole)
                 for form in card.findChildren(QFormLayout)
                 for row in range(form.rowCount())]
        others = [cell.widget() for cell in cells
                  if cell is not None and cell.widget() not in own]
        for label in others:
            label.ensurePolished()
            column = max(column, label.sizeHint().width(), label.minimumWidth())
        for label in own:
            # Not sizeHint: QLabel keeps the width of the last page in it, so
            # a mere minimum would not let the column shrink again either.
            column = max(column, label.fontMetrics().horizontalAdvance(label.text()))
        for label in own:
            label.setFixedWidth(column)
        for label in others:
            label.setMinimumWidth(column)
        for stop in stops:
            QWidget.setTabOrder(before, stop)
            before = stop

    def _analysis_context(self, mode):
        return {
            'fft': self.fft_ctx,
            'fft_time': self.fft_time_ctx,
            'frf': self.frf_ctx,
            'order': self.order_ctx,
        }[mode]

    def current_mode(self):
        return self.contextual_widget_name()

    def contextual_widget_name(self):
        return self._current_mode
