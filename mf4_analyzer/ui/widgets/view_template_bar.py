"""Focused time View template link and status. The coordinator owns comparison."""
from PyQt5.QtCore import QEvent, Qt, pyqtSignal
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy, QWidget

from ...ui_kit.menu_button import CARET_ROOM_PX, make_menu_button


class ViewTemplateBar(QWidget):
    menu_requested = pyqtSignal()
    status_requested = pyqtSignal()
    CONTROL_HEIGHT = 28

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(self.CONTROL_HEIGHT)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.menu_button = make_menu_button(
            self, "View 模板", None, caret=True, object_name="viewTemplateMenu",
        )
        self.menu_button.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.menu_button.setMinimumWidth(86)
        self.menu_button.clicked.connect(self.menu_requested)
        # The searchable popup is not a QMenu. Qt omits ::menu-indicator
        # without a QMenu, so use the same icon inside the reserved inset.
        self._caret = QLabel(self.menu_button)
        self._caret.setObjectName("viewTemplateCaret")
        self._caret.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._caret.setFixedSize(12, 12)
        self.status_button = QPushButton(self)
        self.status_button.setObjectName("viewTemplateStatus")
        self.status_button.setProperty("role", "quiet")
        self.status_button.clicked.connect(self.status_requested)
        for button in (self.menu_button, self.status_button):
            button.setFixedHeight(self.CONTROL_HEIGHT)
        layout.addWidget(self.menu_button, 1)
        layout.addWidget(self.status_button)
        self.set_context(None, None, can_save=False)
        self.menu_button.installEventFilter(self)

    def set_context(self, template, status, *, can_save, missing_name=""):
        self._name = template.name if template else "View 模板"
        self._linked = template is not None
        hint = f"原模板“{missing_name}”不在本机" if missing_name else self._name
        self.menu_button.setToolTip(hint)
        self.menu_button.setAccessibleName(self._name)
        self._elide()
        if template is None:
            text, enabled = "存为模板", can_save
            hint = "把当前 View 存为模板" if can_save else "先勾选通道"
        elif status.missing:
            text, enabled = f"缺 {len(status.missing)} 个", True
            hint = "查看缺少的通道和设置差异"
        elif status.differences:
            text, enabled = f"{len(status.differences)} 处不同", True
            hint = "查看与模板的差异"
        else:
            text, enabled = "✓ 一致", False
            hint = "当前 View 与模板一致"
        self.status_button.setText(text)
        self.status_button.setEnabled(enabled)
        self.status_button.setToolTip(hint)

    def set_can_save(self, can_save):
        if not self._linked:
            self.status_button.setEnabled(can_save)
            self.status_button.setToolTip("把当前 View 存为模板" if can_save else "先勾选通道")

    def _elide(self):
        button = self.menu_button
        width = max(0, button.width() - CARET_ROOM_PX - 16)
        text = button.fontMetrics().elidedText(self._name, Qt.ElideRight, width)
        button.setText(text.replace("&", "&&"))
        self._caret.move(button.width() - 18, (button.height() - 12) // 2)

    def eventFilter(self, obj, event):
        if obj is self.menu_button and event.type() in (QEvent.Resize, QEvent.FontChange):
            self._elide()
        return super().eventFilter(obj, event)
