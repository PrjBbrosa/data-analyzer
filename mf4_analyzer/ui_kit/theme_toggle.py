"""Toolbar action for switching the running application theme."""

from PyQt5.QtCore import QEasingCurve, QPropertyAnimation, QSize, Qt
from PyQt5.QtWidgets import QApplication, QGraphicsOpacityEffect, QLabel, QToolButton

from .. import theme_choice
from .icons import Icons
from .theme_runtime import switch_theme


class _ThemeVeil(QLabel):
    def __init__(self, window):
        frame = window.grab()
        super().__init__(window)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setGeometry(window.rect())
        self.setPixmap(frame)
        self.show()
        self.raise_()
        self.repaint()

    def fade(self):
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
        dark = self._target() == "graphite"
        label = "切换到石墨" if dark else "切换到浅色"
        self.setIcon(Icons.theme_moon() if dark else Icons.theme_sun())
        self.setToolTip(label)
        self.setAccessibleName(label)

    def _switch(self):
        self.setEnabled(False)
        window = self.window()
        veil = None
        succeeded = False
        try:
            if window.isVisible():
                veil = _ThemeVeil(window)
            saved = switch_theme(QApplication.instance(), self._target())
            succeeded = saved is not None
            if saved is False:
                next_theme = (theme_choice.environment_theme_override()
                              or theme_choice.read_theme_preference()
                              or theme_choice.DEFAULT_THEME)
                label = theme_choice.THEME_LABELS[next_theme]
                notify = getattr(window, "toast", None)
                if notify is not None:
                    notify(f"未能保存外观，下次启动仍为 {label}。", "error")
        finally:
            self.setEnabled(True)
            if veil is not None:
                if succeeded and self._toolbar.motion_policy().interpolates():
                    veil.fade()
                else:
                    veil.hide()
                    veil.deleteLater()


def make_theme_toggle_button(toolbar):
    return _ThemeToggleButton(toolbar)
