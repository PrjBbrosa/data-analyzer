"""Single-line text that can shrink with its layout."""
from PyQt5.QtCore import QEvent, Qt
from PyQt5.QtWidgets import QLabel, QSizePolicy


class ElidedLabel(QLabel):
    def __init__(self, text="", parent=None, *, tooltip=""):
        super().__init__(parent)
        self._full_text = ""
        self._full_tooltip = tooltip
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setText(text)

    def setText(self, text):
        self._full_text = text or ""
        self._apply_elided()

    def full_text(self):
        return self._full_text

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_elided()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.FontChange, QEvent.StyleChange):
            self._apply_elided()

    def _apply_elided(self):
        width = max(0, self.contentsRect().width())
        visible = self.fontMetrics().elidedText(self._full_text, Qt.ElideMiddle, width)
        super().setText(visible)
        self.setToolTip(self._full_tooltip or (self._full_text if visible != self._full_text else ""))
