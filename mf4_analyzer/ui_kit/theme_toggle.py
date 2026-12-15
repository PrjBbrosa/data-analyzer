"""Toolbar action for switching the running application theme."""

from PyQt5.QtCore import QEasingCurve, QPropertyAnimation, QRectF, QSize, Qt, QVariantAnimation
from PyQt5.QtGui import QColor, QFont, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import QApplication, QGraphicsOpacityEffect, QToolButton, QWidget

from .. import theme_choice
from .icons import Icons
from .native_window import present_now
from .theme_runtime import switch_theme
from .themes.active import CONTROL_COLORS, CONTROL_ROLE_COLORS, SURFACE_COLORS


def switching_message(target: str) -> str:
    return f"正在切换到「{theme_choice.THEME_LABELS[target]}」…"


class _ThemeVeil(QWidget):
    """The pre-switch frame held over the window, with a progress card.

    The GUI thread is busy for the whole switch, so the veil cannot animate;
    the switch reports progress and the veil repaints itself synchronously.
    Its colors are the outgoing theme's, captured before anything changes.
    """

    CARD_SIZE = QSize(300, 78)

    def __init__(self, window, target):
        frame = window.grab()
        super().__init__(window)
        self._frame = frame
        self._message = switching_message(target)
        self._fraction = 0.0
        self._card_opacity = 1.0
        self._font = QFont(window.font())
        self._colors = {
            "card": QColor(SURFACE_COLORS["SURFACE_PANEL_BG"]),
            "edge": QColor(SURFACE_COLORS["SURFACE_PANEL_EDGE"]),
            "text": QColor(CONTROL_COLORS["CONTROL_TEXT"]),
            "muted": QColor(CONTROL_COLORS["CONTROL_TEXT_MUTED"]),
            "track": QColor(SURFACE_COLORS["SURFACE_THEME_PROGRESS_TRACK"]),
            "fill": QColor(CONTROL_ROLE_COLORS["CONTROL_PROGRESS_CHUNK"]),
        }
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        # Fully covered by the frame: nothing below it needs painting.
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.setGeometry(window.rect())
        self.show()
        self.raise_()
        present_now(self)

    @property
    def message(self):
        return self._message

    @property
    def fraction(self):
        return self._fraction

    def card_rect(self):
        card = QRectF(0, 0, self.CARD_SIZE.width(), self.CARD_SIZE.height())
        card.moveCenter(QRectF(self.rect()).center())
        return card

    def set_progress(self, fraction):
        self._fraction = max(0.0, min(float(fraction), 1.0))
        # Only the card changes; repainting the whole frame each tick would
        # add a full-window blit per report to the switch.
        present_now(self, self.card_rect().toAlignedRect().adjusted(-1, -1, 1, 1))

    def paintEvent(self, _event):
        colors = self._colors
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._frame)
        painter.setOpacity(self._card_opacity)
        painter.setRenderHint(QPainter.Antialiasing)
        card = self.card_rect()
        painter.setPen(QPen(colors["edge"], 1))
        painter.setBrush(colors["card"])
        painter.drawRoundedRect(card.adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)

        text_row = QRectF(card.left() + 20, card.top() + 14, card.width() - 40, 24)
        painter.setFont(self._font)
        painter.setPen(colors["text"])
        painter.drawText(text_row, Qt.AlignLeft | Qt.AlignVCenter, self._message)
        painter.setPen(colors["muted"])
        painter.drawText(text_row, Qt.AlignRight | Qt.AlignVCenter, f"{round(self._fraction * 100)}%")

        track = QRectF(card.left() + 20, card.bottom() - 26, card.width() - 40, 6)
        painter.setPen(Qt.NoPen)
        painter.setBrush(colors["track"])
        painter.drawRoundedRect(track, 3, 3)
        if self._fraction > 0:
            filled = QRectF(track)
            filled.setWidth(max(track.height(), track.width() * self._fraction))
            painter.setBrush(colors["fill"])
            painter.drawRoundedRect(filled, 3, 3)
        painter.end()

    def _set_card_opacity(self, opacity):
        self._card_opacity = opacity
        self.update()

    def fade(self):
        if QApplication.platformName() == "windows":
            # The new frame is ready. Reveal it immediately and animate the
            # small progress card, avoiding a full-window opacity layer on
            # every frame of the fade.
            card = self.card_rect().toAlignedRect()
            self._frame = QPixmap()
            self.setAttribute(Qt.WA_OpaquePaintEvent, False)
            self.setGeometry(card)
            animation = QVariantAnimation(self)
            animation.valueChanged.connect(self._set_card_opacity)
            animation.setDuration(100)
        else:
            effect = QGraphicsOpacityEffect(self)
            effect.setOpacity(1)
            self.setGraphicsEffect(effect)
            animation = QPropertyAnimation(effect, b"opacity", self)
            animation.setDuration(150)
        animation.setStartValue(1.0)
        animation.setEndValue(0.0)
        animation.setEasingCurve(QEasingCurve.OutCubic)
        animation.finished.connect(self.hide)
        animation.finished.connect(self.deleteLater)
        animation.start()


_SIDE = 28


class _ThemeToggleButton(QToolButton):
    def __init__(self, toolbar):
        super().__init__(toolbar)
        self._toolbar = toolbar
        self.setObjectName("toolbarThemeToggle")
        # The semantic icon role is transparent with no padding. Its QSS
        # min-width/min-height replace the minimum on every polish, which
        # undoes setFixedSize, so the 28 px square comes from sizeHint below.
        self.setProperty("role", "icon")
        self.setFixedSize(_SIDE, _SIDE)
        self.setIconSize(QSize(18, 18))
        self.setAutoRaise(True)
        self.setCursor(Qt.PointingHandCursor)
        self.clicked.connect(self._switch)
        self.refresh_theme()

    def sizeHint(self):
        return QSize(_SIDE, _SIDE)

    @staticmethod
    def _target():
        return "graphite" if theme_choice.active_theme_name() == "precision_light" else "precision_light"

    def refresh_theme(self):
        target = self._target()
        label = f"切换到{theme_choice.THEME_LABELS[target]}"
        self.setIcon(Icons.theme_moon() if target == "graphite" else Icons.theme_sun())
        self.setToolTip(label)
        self.setAccessibleName(label)

    def _switch(self):
        self.setEnabled(False)
        window = self.window()
        target = self._target()
        veil = None
        succeeded = False
        app = QApplication.instance()

        def finish_veil(animate):
            nonlocal veil
            if animate:
                veil.fade()
            else:
                veil.hide()
                veil.deleteLater()
            veil = None

        def present_windows_client():
            # The full-window snapshot still covers the new Qt styles until
            # it gives way to the small progress card.
            finish_veil(self._toolbar.motion_policy().interpolates())
            present_now(window)

        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            if window.isVisible():
                veil = _ThemeVeil(window, target)
            saved = switch_theme(
                app, target,
                progress=veil.set_progress if veil is not None else None,
                present=(present_windows_client
                         if veil is not None and app.platformName() == "windows" else None),
            )
            succeeded = saved is not None
            if saved is False:
                next_theme = (theme_choice.environment_theme_override()
                              or theme_choice.read_theme_preference()
                              or theme_choice.DEFAULT_THEME)
                label = theme_choice.THEME_LABELS[next_theme]
                notify = getattr(window, "toast", None)
                if notify is not None:
                    notify(f"未能保存外观，下次启动仍为「{label}」。", "error")
        finally:
            QApplication.restoreOverrideCursor()
            self.setEnabled(True)
            if veil is not None:
                finish_veil(succeeded and self._toolbar.motion_policy().interpolates())


def make_theme_toggle_button(toolbar):
    return _ThemeToggleButton(toolbar)
