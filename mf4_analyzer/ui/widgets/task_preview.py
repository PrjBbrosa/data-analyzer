"""Click-through status-bar disclosure for the current file or FRF View."""
from __future__ import annotations

from math import ceil

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QObject, QPoint, QRectF, Qt
from PyQt5.QtGui import QColor, QPainter, QTextOption
from PyQt5.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QTextEdit, QVBoxLayout, QWidget,
)

from ...ui_kit.themes.active import SURFACE_COLORS


class TaskPreview(QObject):
    """Keep only task metadata until the user asks to see it."""

    def __init__(self, host):
        super().__init__(host)
        self._host = host
        self._content = None
        self.popup = None
        host.label.installEventFilter(self)
        host.bar.installEventFilter(self)

    def set_content(self, title, name, path=""):
        content = (title, name, path)
        if self._content == content:
            return
        if self._content is None:
            self._host.label.setCursor(Qt.PointingHandCursor)
            self._host.bar.setCursor(Qt.PointingHandCursor)
        self._content = content
        if self._visible():
            self.popup.display(*content)
            self.popup.place(self._host)

    def clear(self):
        if self._content is None:
            return
        self._dismiss()
        self._content = None
        self._host.label.unsetCursor()
        self._host.bar.unsetCursor()

    def _visible(self):
        return self.popup is not None and not sip.isdeleted(self.popup) and self.popup.isVisible()

    def _forget(self):
        QApplication.instance().removeEventFilter(self)
        self.popup = None

    def _dismiss(self):
        if self.popup is not None and not sip.isdeleted(self.popup) and not self.popup.isHidden():
            QApplication.instance().removeEventFilter(self)
            self.popup.hide()
            self.popup.display("", "", "")

    def _toggle(self):
        if self._visible():
            self._dismiss()
            return
        if self.popup is None or sip.isdeleted(self.popup):
            card = self.popup = _TaskCard(self._host.window())
            self._host.destroyed.connect(card.deleteLater)
            card.destroyed.connect(self._forget)
            card.close_button.clicked.connect(self._dismiss)
            card.copy_button.clicked.connect(self._copy_path)
        self.popup.display(*self._content)
        # QTextEdit must have a live viewport before measuring wrapped lines.
        # Set final geometry synchronously, before Qt delivers the first paint.
        self.popup.show()
        self.popup.place(self._host)
        self.popup.raise_()
        # Only listen globally while expanded. Outside clicks, including the
        # first click on Cancel, still reach their original receiver.
        QApplication.instance().installEventFilter(self)

    def _copy_path(self):
        if self._visible() and self._content:
            _title, _name, path = self._content
            if not path:
                return
            QApplication.clipboard().setText(path)
            self.popup.copy_button.setText("已复制路径")

    def eventFilter(self, obj, event):  # noqa: N802
        kind = event.type()
        if kind == QEvent.MouseButtonPress and isinstance(obj, QWidget):
            if obj in (self._host.label, self._host.bar):
                if self._content is not None and event.button() == Qt.LeftButton:
                    self._toggle()
                    return True
            elif self._visible() and obj is not self.popup and not self.popup.isAncestorOf(obj):
                self._dismiss()
        elif kind in (QEvent.ShortcutOverride, QEvent.KeyPress) and event.key() == Qt.Key_Escape:
            if self._visible() and isinstance(obj, QWidget) and obj.window() is self.popup.window():
                event.accept()
                if kind == QEvent.KeyPress:
                    self._dismiss()
                return True
        elif kind in (QEvent.Hide, QEvent.WindowDeactivate) and obj is self._host:
            self._dismiss()
        elif kind in (QEvent.Resize, QEvent.Move) and self._visible():
            if obj in (self._host, self._host.parentWidget(), self.popup.parentWidget()):
                self.popup.place(self._host)
        return False


class _TaskCard(QWidget):
    def __init__(self, window):
        super().__init__(window)
        self.setObjectName("computeProgressPreview")
        self.setAttribute(Qt.WA_TranslucentBackground)
        # An unhandled press on the title or padding still belongs to the card.
        self.setAttribute(Qt.WA_NoMousePropagation)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(15, 8, 15, 13)
        layout.setSpacing(4)
        self.header = QHBoxLayout()
        layout.addLayout(self.header)
        self.title = QLabel(self)
        self.title.setTextFormat(Qt.PlainText)
        self.header.addWidget(self.title, 1)
        self.copy_button = QPushButton("复制路径", self)
        self.copy_button.setObjectName("computeProgressCopy")
        self.close_button = QPushButton("×", self)
        self.close_button.setAccessibleName("收起详情")
        self.close_button.setToolTip("收起详情 (Esc)")
        self.close_button.setFixedWidth(25)
        for button in (self.copy_button, self.close_button):
            button.setProperty("role", "quiet")
            button.setAutoDefault(False)
            button.setCursor(Qt.PointingHandCursor)
            button.setFixedHeight(25)
            self.header.addWidget(button)
        self.name = QTextEdit(self)
        self.name.setMinimumHeight(1)
        self.name.setReadOnly(True)
        self.name.setFrameShape(QFrame.NoFrame)
        self.name.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.name.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.name.document().setDocumentMargin(0)
        layout.addWidget(self.name)

    def display(self, title, name, path):
        self.title.setText(title)
        self.name.setPlainText(name)
        self.name.setToolTip(path)
        self.copy_button.setDown(False)
        self.copy_button.setVisible(bool(path))
        self.copy_button.setText("复制路径")

    def place(self, host):
        self.ensurePolished()
        window = self.parentWidget()
        anchor = host.mapTo(window, QPoint(host.width(), 0))
        width = min(400, window.width() - 16)
        margins = self.layout().contentsMargins()
        self.name.document().setTextWidth(max(1, width - margins.left() - margins.right()))
        height = (margins.top() + margins.bottom() + self.header.sizeHint().height()
                  + self.layout().spacing() + ceil(self.name.document().size().height()) + 2)
        height = min(height, max(80, anchor.y() - 16))
        x = max(8, min(anchor.x() - width, window.width() - width - 8))
        self.setGeometry(x, max(8, anchor.y() - height - 8), width, height)

    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor(SURFACE_COLORS["SURFACE_PANEL_BG"]))
        painter.setPen(QColor(SURFACE_COLORS["SURFACE_PANEL_EDGE"]))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 10, 10)
        painter.end()
