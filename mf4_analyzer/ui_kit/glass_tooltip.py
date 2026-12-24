"""Glass-style tooltip replacement for the entire application.

Call ``install_glass_tooltips(app)`` once after QApplication is created.
All widgets that have a toolTip() set will use the glass popup instead of
the native Qt tooltip. Placement goes through ``hover_placement.plan_hover``:
anchored on the whole hovered widget (or the cursor, for tall widgets),
never over the cursor, and the popup lets mouse input through.
"""
from PyQt5 import sip
from PyQt5.QtCore import QEvent, QObject, QPoint, QRect, QTimer, Qt
from PyQt5.QtGui import QColor, QFontMetrics, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import (
    QApplication, QFrame, QLabel, QProxyStyle, QScrollArea, QStyle, QStyleFactory,
    QVBoxLayout, QWidget,
)

from .application_events import install_application_event_filter
from .dialog_geometry import (
    FrameInsets,
    IntRect,
    SCREEN_MARGIN,
    as_rect,
    client_budget,
    resolve_available_rect,
)
from .hover_placement import (
    POSITION_ABOVE, POSITION_BELOW, make_input_transparent, place_hover_popup, plan_hover,
)
from .themes.active import decorative_effects, WORKSPACE_COLORS
from .theme_paint import theme_qcolor, set_themed_style

_PREFERRED_WIDTH = 380
_LAYOUT_H_MARGINS = 24
_LAYOUT_V_MARGINS = 12
_LIST_SUMMARY_TRIGGER = 12
_LIST_SUMMARY_KEEP = 8
_TOOLTIP_WAKE_DELAY_MS = 350
_TOOLTIP_GAP = 5
_tooltip_wake_style = None
# Opt in to a high-contrast tooltip that appears above the widget on hover or Tab focus.
EMPHASIZED_TOOLTIP_PROPERTY = "emphasizedToolTip"
_LABEL_STYLE = "background: transparent; color: {{WORKSPACE_GLASS_TOOLTIP_TEXT}}; font-size: 12px;"
_EMPHASIZED_LABEL_STYLE = (
    "background: transparent; color: {{WORKSPACE_EMPHASIZED_TOOLTIP_TEXT}}; font-size: 13px;"
)


def _wrap_anywhere(text, font, max_width):
    """Insert breaks so long unspaced paths wrap inside *max_width*."""
    if max_width <= 0:
        return text
    fm = QFontMetrics(font)
    out = []
    for paragraph in text.split("\n"):
        if not paragraph:
            out.append("")
            continue
        line = ""
        for char in paragraph:
            trial = line + char
            if line and fm.horizontalAdvance(trial) > max_width:
                out.append(line)
                line = char
            else:
                line = trial
        out.append(line)
    return "\n".join(out)


def _display_tooltip_text(text):
    """Summarize huge item lists for display only; leave ordinary paths intact."""
    lines = text.splitlines()
    nonempty = [line for line in lines if line.strip()]
    if len(nonempty) < _LIST_SUMMARY_TRIGGER:
        return text
    kept = nonempty[:_LIST_SUMMARY_KEEP]
    omitted = len(nonempty) - len(kept)
    return "\n".join(kept) + f"\n另有 {omitted} 项"


class _GlassTooltipPopup(QWidget):
    """Singleton glass-style tooltip popup."""

    _instance = None

    def __init__(self):
        super().__init__(None, Qt.ToolTip | Qt.FramelessWindowHint)
        self.destroyed.connect(type(self)._clear_instance)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        # Display only: if a cramped screen forces it near the cursor it must
        # not take the pointer from the widget (Leave → hide → Enter loop).
        make_input_transparent(self)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 6, 12, 6)

        self._scroll = QScrollArea(self)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
        )
        self._scroll.viewport().setAutoFillBackground(False)

        self._label = QLabel()
        self._label.setWordWrap(True)
        self._label.setTextFormat(Qt.PlainText)
        self._label.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self._set_emphasized(False)
        self._scroll.setWidget(self._label)
        lay.addWidget(self._scroll)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)
        self._closing = False
        QApplication.instance().aboutToQuit.connect(self._shutdown)

    def _set_emphasized(self, emphasized):
        self._emphasized = emphasized
        set_themed_style(self._label, _EMPHASIZED_LABEL_STYLE if emphasized else _LABEL_STYLE)

    def _shutdown(self):
        # This app-wide popup has no widget parent. Dispose it while the Qt
        # event loop still handles DeferredDelete, before SIP's atexit visitor:
        # destroyed clears the singleton and may release the last wrapper ref.
        self._closing = True
        self._hide_timer.stop()
        self.hide()
        self.deleteLater()

    @classmethod
    def _clear_instance(cls, _object=None):
        cls._instance = None

    @classmethod
    def existing(cls):
        """Return the live popup without creating one during teardown."""
        popup = cls._instance
        if popup is not None and sip.isdeleted(popup):
            cls._instance = None
            return None
        return popup

    @classmethod
    def instance(cls):
        popup = cls.existing()
        if popup is None:
            popup = cls()
            cls._instance = popup
        return popup

    def show_for(self, text, anchor, cursor=None, *, emphasized=False):
        """Show *text* for the hovered widget's global rectangle *anchor*.

        *anchor* is a ``QRect``/``IntRect`` (the trigger) or a ``QPoint``
        (a bare point, treated as a 1 px trigger). *cursor* is the pointer
        hotspot; the popup never contains it.
        """
        if self._closing:
            return
        if self._emphasized != emphasized:
            self._set_emphasized(emphasized)
            self.update()
        if isinstance(anchor, QPoint):
            trigger = IntRect(anchor.x(), anchor.y(), 1, 1)
        else:
            trigger = as_rect(anchor)
        centre = QPoint(trigger.x + trigger.width // 2, trigger.y + trigger.height // 2)
        available = resolve_available_rect(anchor_global=centre, widget=self)
        budget = client_budget(available, FrameInsets(), SCREEN_MARGIN)
        max_frame_w = min(_PREFERRED_WIDTH, max(1, budget.width))
        max_label_w = max(1, max_frame_w - _LAYOUT_H_MARGINS)
        display = _wrap_anywhere(
            _display_tooltip_text(text), self._label.font(), max_label_w,
        )
        self._label.setMaximumWidth(max_label_w)
        self._label.setText(display)
        self._label.adjustSize()
        label_hint = self._label.sizeHint()
        inner_w = min(max(1, label_hint.width()), max_label_w)
        inner_h = max(1, label_hint.height())
        max_inner_h = max(1, budget.height - _LAYOUT_V_MARGINS)
        shown_h = min(inner_h, max_inner_h)
        self._scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarAsNeeded if inner_h > shown_h else Qt.ScrollBarAlwaysOff
        )
        self._scroll.setFixedSize(inner_w, shown_h)
        frame_w = inner_w + _LAYOUT_H_MARGINS
        frame_h = shown_h + _LAYOUT_V_MARGINS
        self.resize(frame_w, frame_h)
        frame = plan_hover(
            available, (frame_w, frame_h), trigger,
            cursor=cursor, gap=_TOOLTIP_GAP, margin=SCREEN_MARGIN,
            prefer=POSITION_ABOVE if emphasized else POSITION_BELOW,
        )
        place_hover_popup(self, frame, margin=SCREEN_MARGIN)
        self.show()
        self._hide_timer.stop()

    def schedule_hide(self, delay_ms=120):
        if not self._closing and not self._hide_timer.isActive():
            self._hide_timer.start(delay_ms)

    def paintEvent(self, event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        r = self.rect().adjusted(1, 1, -1, -1)
        path = QPainterPath()
        radius = 5.0 if self._emphasized else 10.0
        path.addRoundedRect(
            float(r.x()), float(r.y()),
            float(r.width()), float(r.height()),
            radius, radius,
        )

        if self._emphasized:
            p.fillPath(path, theme_qcolor(WORKSPACE_COLORS["WORKSPACE_EMPHASIZED_TOOLTIP_FILL"]))
            return

        # Precision Light: frosted, slightly translucent fill. Graphite: opaque
        # (no frosted glass, spec §3.3).
        fill_alpha = 230 if decorative_effects() else 255
        p.fillPath(path, theme_qcolor(WORKSPACE_COLORS["WORKSPACE_GLASS_TOOLTIP_FILL"], fill_alpha))

        # Subtle cool border
        pen = QPen(theme_qcolor(WORKSPACE_COLORS["WORKSPACE_GLASS_TOOLTIP_EDGE"], 200))
        pen.setWidthF(1.0)
        p.setPen(pen)
        p.drawPath(path)


_TOOLTIP_DISMISS_EVENTS = (QEvent.Leave, QEvent.MouseButtonPress, QEvent.Hide)


class _TooltipEventFilter(QObject):
    """Application-level glass tooltips, with keyboard access for emphasized triggers."""

    def eventFilter(self, watched, event):  # noqa: N802
        etype = event.type()

        keyboard_focus = (
            etype == QEvent.FocusIn
            and event.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason)
            and watched.property(EMPHASIZED_TOOLTIP_PROPERTY)
        )
        if etype == QEvent.ToolTip or keyboard_focus:
            try:
                text = watched.toolTip()
            except RuntimeError:
                return False
            if text:
                # The whole widget is the trigger (not a point under it), so a
                # popup that has to flip above lands above the widget instead
                # of on it; the cursor position keeps tall widgets' tips near
                # the pointer and the pointer itself uncovered.
                try:
                    trigger = QRect(watched.mapToGlobal(QPoint(0, 0)), watched.size())
                except RuntimeError:
                    return False
                cursor = event.globalPos() if hasattr(event, "globalPos") else None
                _GlassTooltipPopup.instance().show_for(
                    text, trigger, cursor,
                    emphasized=bool(watched.property(EMPHASIZED_TOOLTIP_PROPERTY)),
                )
                return etype == QEvent.ToolTip  # suppress native tooltip only

        elif etype in _TOOLTIP_DISMISS_EVENTS or (
            etype == QEvent.FocusOut and watched.property(EMPHASIZED_TOOLTIP_PROPERTY)
        ):
            popup = _GlassTooltipPopup.existing()
            if popup is not None and popup.isVisible():
                popup.schedule_hide()

        return False


_filter = None


class _TooltipWakeStyle(QProxyStyle):
    """Keep the active Qt style while giving ordinary tooltips one wake delay."""

    def __init__(self, base_style):
        style_name = base_style.objectName()
        super().__init__(base_style)
        self.setObjectName(style_name)

    def styleHint(self, hint, option=None, widget=None, returnData=None):  # noqa: N802
        if hint == QStyle.SH_ToolTip_WakeUpDelay:
            if widget is not None and widget.property(EMPHASIZED_TOOLTIP_PROPERTY):
                return 0
            return _TOOLTIP_WAKE_DELAY_MS
        return super().styleHint(hint, option, widget, returnData)


def _clear_tooltip_wake_style():
    global _tooltip_wake_style
    # A previous proxy may receive DeferredDelete after its replacement.
    if _tooltip_wake_style is not None and sip.isdeleted(_tooltip_wake_style):
        _tooltip_wake_style = None


def _install_tooltip_wake_policy(app):
    """Wrap the current style once, preserving every hint except tooltip wake."""
    global _tooltip_wake_style
    current = app.style()
    if isinstance(current, _TooltipWakeStyle):
        _tooltip_wake_style = current
        return current
    _clear_tooltip_wake_style()
    cocoa = app.platformName() == "cocoa"
    if cocoa and app.styleSheet():
        # Qt parents the existing proxy to the outer stylesheet style.
        if _tooltip_wake_style is not None and _tooltip_wake_style.parent() is current:
            return _tooltip_wake_style
        # QProxyStyle takes ownership of its base. Handing it Qt's QSS wrapper
        # loses Analyzer's Fusion metrics and falls back to QMacStyle.
        current = QStyleFactory.create("Fusion")
    style = _TooltipWakeStyle(current)
    if cocoa:
        style.destroyed.connect(_clear_tooltip_wake_style)
    app.setStyle(style)
    _tooltip_wake_style = style
    return style


def install_glass_tooltips(app=None):
    """Replace native Qt tooltips with glass-style popups app-wide."""
    global _filter
    target = app or QApplication.instance()
    if target is None:
        raise RuntimeError("QApplication must exist before install_glass_tooltips()")
    _install_tooltip_wake_policy(target)
    if target.platformName() == "cocoa":
        if target.findChild(_TooltipEventFilter, options=Qt.FindDirectChildrenOnly) is not None:
            return
        listener = _TooltipEventFilter(target)
    else:
        _filter = listener = _TooltipEventFilter()
    install_application_event_filter(
        target, listener, (QEvent.ToolTip, QEvent.FocusIn, QEvent.FocusOut, *_TOOLTIP_DISMISS_EVENTS),
    )
