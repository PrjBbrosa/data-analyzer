"""Floating non-blocking acknowledgement toast."""
from functools import partial
import logging

from PyQt5.QtCore import QEvent, QPoint, QRect, Qt, QPropertyAnimation, QTimer
from PyQt5.QtWidgets import QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QPushButton, QWIDGETSIZE_MAX

from ...ui_kit.qt_lifecycle import as_weak_callable

_LOG = logging.getLogger(__name__)


class Toast(QFrame):
    """Floating non-blocking acknowledgement toast.

    One toast at a time per parent: a new message replaces the current one
    instead of stacking, which keeps the bottom edge of the window clean and
    matches user expectation that "the latest action wins". Levels map to
    accent colors (info/success/warning/error) defined in style.qss.
    """

    _HOLD_MS = {'info': 3500, 'success': 3500, 'warning': 5000, 'error': 7000}
    #: A toast with buttons stays long enough to reach them.
    _ACTION_HOLD_MS = 5000

    #: Final fallback clearance when no host-derived margin is available
    #: (construct-time estimate / headless hosts without chrome). Prefer a
    #: ``margin_provider`` or ``set_bottom_margin`` from real neighbor heights
    #: at display time — see MainWindow / BatchSheet / MarkupEditor.
    DEFAULT_BOTTOM_MARGIN = 100
    #: Fits the main window's 32 px bottom bar.
    COMPACT_HEIGHT = 30

    _STATUS_HEIGHT = 23
    _FLOAT_MARGINS = (14, 9, 14, 9)
    _STATUS_MARGINS = (9, 0, 9, 0)

    def __init__(self, parent=None, *, bottom_margin=None, margin_provider=None,
                 action_margin_provider=None, quiet_area_provider=None):
        super().__init__(parent)
        # Explicit pin (BatchSheet historically passed footer+gap once). ``None``
        # means "resolve via provider, else DEFAULT_BOTTOM_MARGIN".
        self._bottom_margin_override = (
            None if bottom_margin is None else int(bottom_margin)
        )
        # Bound-method providers must not keep the host alive past Qt teardown
        # (BatchSheet→Toast→bound method→BatchSheet cycle → zombie wrapper).
        self._margin_provider = as_weak_callable(margin_provider)
        # A host with a bottom bar can seat toasts with buttons inside it.
        self._action_margin_provider = as_weak_callable(action_margin_provider)
        self._compact = False
        self._quiet_area_provider = as_weak_callable(quiet_area_provider)
        self.setObjectName("toast")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.NoFocus)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(*self._FLOAT_MARGINS)
        lay.setSpacing(10)
        self._icon = QLabel(self)
        self._icon.setObjectName("toastIcon")
        self._msg = QLabel("", self)
        self._msg.setObjectName("toastText")
        self._msg.setTextFormat(Qt.PlainText)
        lay.addWidget(self._icon)
        lay.addWidget(self._msg)
        self._actions_layout = QHBoxLayout()
        self._actions_layout.setContentsMargins(0, 0, 0, 0)
        self._actions_layout.setSpacing(4)
        lay.addLayout(self._actions_layout)
        self._action_buttons = []
        self._action_callbacks = ()
        self._full_message = ""
        self._detail_tooltip = ""
        if parent is not None:
            parent.installEventFilter(self)

        self._effect = QGraphicsOpacityEffect(self)
        self._effect.setOpacity(0.0)
        self.setGraphicsEffect(self._effect)
        self._anim = QPropertyAnimation(self._effect, b"opacity", self)
        self._anim.setDuration(180)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._fade_out)

        self.hide()

    _GLYPHS = {
        'info': '✓',
        'success': '✓',
        'warning': '!',
        'error': '✕',
    }

    def set_bottom_margin(self, margin):
        """Pin clearance in px, or ``None`` to resume provider / default."""
        self._bottom_margin_override = None if margin is None else int(margin)
        if self.isVisible():
            self._reposition()

    def set_margin_provider(self, provider):
        """Callable returning clearance px at show/reposition time."""
        self._margin_provider = as_weak_callable(provider)
        if self.isVisible():
            self._reposition()

    def _resolved_bottom_margin(self):
        if self._bottom_margin_override is not None:
            return max(0, int(self._bottom_margin_override))
        provider = self._action_margin_provider if self._compact else self._margin_provider
        if callable(provider):
            try:
                value = provider()
            except Exception:
                _LOG.warning(
                    "toast margin_provider raised; falling back to DEFAULT_BOTTOM_MARGIN",
                    exc_info=True,
                )
                value = None
            if value is not None:
                try:
                    return max(0, int(value))
                except (TypeError, ValueError):
                    pass
        return self.DEFAULT_BOTTOM_MARGIN

    def show_message(self, text, level='info', actions=(), *, tooltip=""):
        """Show ``text``; ``actions`` are ``(label, callback)`` buttons.

        A toast without actions lets clicks through unless its status-row
        tooltip needs a mouse target. An action toast stays longer. A clicked
        action runs its callback once and fades the toast out.
        """
        level = level if level in self._HOLD_MS else 'info'
        self._set_compact(bool(actions) and self._action_margin_provider is not None)
        self._set_actions(actions)
        self.setProperty('level', level)
        self._icon.setProperty('level', level)
        # Re-polish to reapply QSS based on new property value.
        self.style().unpolish(self); self.style().polish(self)
        self._icon.style().unpolish(self._icon); self._icon.style().polish(self._icon)
        self._icon.setText(self._GLYPHS[level])
        self._full_message = text
        self._detail_tooltip = tooltip
        self._msg.setAccessibleName(f"{text}\n{tooltip}" if tooltip else text)
        self._reposition()
        self.show()
        self.raise_()
        # Drop any leftover fade-out → hide connection so this fade-in
        # doesn't get auto-dismissed when it reaches full opacity.
        self._anim.stop()
        try:
            self._anim.finished.disconnect()
        except TypeError:
            pass
        self._anim.setStartValue(self._effect.opacity())
        self._anim.setEndValue(1.0)
        self._anim.start()
        self._hide_timer.start(self._ACTION_HOLD_MS if self._action_buttons
                               else self._HOLD_MS[level])

    def _set_compact(self, compact):
        if compact == self._compact:
            return
        self._compact = compact
        self.setProperty("compact", compact)
        self.layout().setContentsMargins(*((8, 4, 8, 4) if compact else self._FLOAT_MARGINS))
        self.layout().setSpacing(8 if compact else 10)
        self.setMinimumHeight(self.COMPACT_HEIGHT if compact else 0)
        self.setMaximumHeight(self.COMPACT_HEIGHT if compact else QWIDGETSIZE_MAX)

    def _set_actions(self, actions):
        for button in self._action_buttons:
            self._actions_layout.removeWidget(button)
            button.hide()
            button.deleteLater()
        self._action_buttons = []
        self._action_callbacks = tuple(callback for _label, callback in actions or ())
        for label, callback in actions or ():
            button = QPushButton(str(label), self)
            button.setObjectName("toastAction")
            button.setCursor(Qt.PointingHandCursor)
            button.setFocusPolicy(Qt.NoFocus)
            button.clicked.connect(partial(self._run_action, callback))
            self._actions_layout.addWidget(button)
            button.show()
            self._action_buttons.append(button)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, not self._action_buttons)

    def action_labels(self):
        return [button.text() for button in self._action_buttons]

    def dismiss_action(self, callback):
        """Fade out early if this toast still offers ``callback``.

        The owner calls it when the offer no longer matches what the user is
        doing. A toast that has since been replaced belongs to someone else.
        """
        if self.isVisible() and callback in self._action_callbacks:
            self._set_actions(())
            self._hide_timer.stop()
            self._fade_out()

    def _run_action(self, callback, _checked=False):
        self._hide_timer.stop()
        self._fade_out()
        # The callback may show a new toast; the fade above must not hide it.
        callback()

    def _fade_out(self):
        self._anim.stop()
        try:
            self._anim.finished.disconnect()
        except TypeError:
            pass
        self._anim.finished.connect(self.hide)
        self._anim.setStartValue(self._effect.opacity())
        self._anim.setEndValue(0.0)
        self._anim.start()

    def refresh_placement(self):
        """Follow a changed status-row budget without restarting the hold."""
        if self.isVisible():
            self._reposition()

    def _set_placement(self, status):
        placement = "status" if status else "floating"
        if self.property("placement") == placement:
            return
        self.setProperty("placement", placement)
        # An action toast has its own 30 px layout, even after a status hint.
        if not self._compact:
            layout = self.layout()
            layout.setContentsMargins(*(self._STATUS_MARGINS if status else self._FLOAT_MARGINS))
            layout.setSpacing(6 if status else 10)
        self.style().unpolish(self)
        self.style().polish(self)

    def _place_in_status(self, area):
        if area.height() < self._STATUS_HEIGHT or area.isEmpty():
            return False
        self._set_placement(True)
        # QFrame's hint includes both border pixels omitted by layout.sizeHint().
        # Keep one more pixel for QLabel's rounding at an elision boundary.
        chrome = self.sizeHint().width() - self._msg.sizeHint().width()
        width = area.width() - chrome - 1
        if width <= 0:
            return False
        line = " ".join(self._full_message.splitlines())
        text = self._msg.fontMetrics().elidedText(line, Qt.ElideMiddle, width)
        if text != line and text.strip() in ("", "…"):
            return False
        self._msg.setText(text)
        self.layout().activate()
        hint = self.sizeHint()
        if hint.height() > self._STATUS_HEIGHT or hint.width() > area.width():
            return False
        tooltip = self._msg.accessibleName() if text != self._full_message else self._detail_tooltip
        self._msg.setToolTip(tooltip)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, not tooltip)
        rect = QRect(0, 0, hint.width(), self._STATUS_HEIGHT)
        rect.moveCenter(area.center())
        self.setGeometry(rect)
        return True

    def _reposition(self):
        parent = self.parentWidget()
        if self._quiet_area_provider is not None:
            if (parent is not None and self.property("level") == "info"
                    and not self._action_buttons and not self._compact):
                area = self._quiet_area_provider()
                if area is not None and self._place_in_status(area.intersected(parent.rect())):
                    return
            self._set_placement(False)
            self.setAttribute(Qt.WA_TransparentForMouseEvents, not self._action_buttons)
        text = self._full_message
        if parent is not None:
            bounds = parent.rect()
            if parent.isVisible():
                origin = parent.mapToGlobal(QPoint())
                work_area = parent.screen().availableGeometry().translated(-origin)
                visible = bounds.intersected(work_area)
                if not visible.isEmpty():
                    bounds = visible
            layout = self.layout()
            chrome = layout.sizeHint().width() - self._msg.sizeHint().width()
            width = max(0, bounds.width() - 16 - chrome)
            text = self._msg.fontMetrics().elidedText(text, Qt.ElideMiddle, width)
        self._msg.setText(text)
        self._msg.setToolTip(self._detail_tooltip or (
            self._full_message if text != self._full_message else ""
        ))
        self.adjustSize()
        if parent is None:
            return
        x = bounds.x() + (bounds.width() - self.width()) // 2
        y = bounds.bottom() + 1 - self.height() - self._resolved_bottom_margin()
        self.move(max(bounds.x() + 8, x), max(bounds.y() + 8, y))

    def eventFilter(self, watched, event):
        if (watched is self.parentWidget() and event.type() in (QEvent.Resize, QEvent.Move)
                and self.isVisible()):
            self._reposition()
        return super().eventFilter(watched, event)
