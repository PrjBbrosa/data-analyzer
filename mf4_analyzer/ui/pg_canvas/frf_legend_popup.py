"""Single-window FRF visibility list and copyable pair details."""
from __future__ import annotations

from functools import partial

from PyQt5.QtCore import QEvent, QPoint, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
    QScrollArea, QSizePolicy, QStackedWidget, QToolButton, QVBoxLayout, QWidget,
)

from ..data_color import display_data_color
from ...ui_kit.dialog_geometry import move_in_screen
from ...ui_kit.icons import Icons
from ...ui_kit.popup_shell import apply_popup_shell
from ...ui_kit.themes.active import CONTROL_COLORS, SURFACE_COLORS
from .frf_legend_labels import output_names, pair_details


def _info_icon():
    pix = QPixmap(36, 36)
    pix.fill(Qt.transparent)
    pix.setDevicePixelRatio(2)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QPen(QColor(CONTROL_COLORS["CONTROL_TEXT_MUTED"]), 1.3))
    painter.drawEllipse(QRectF(2.5, 2.5, 13, 13))
    painter.drawLine(9, 8, 9, 12)
    painter.drawPoint(9, 6)
    painter.end()
    return QIcon(pix)


class _OutputRow(QFrame):
    def __init__(self, row, panel, parent):
        super().__init__(parent)
        self.setObjectName("frfOutputRow")
        self.key = row.key
        self.label = row.chip_text or str(row.key[1])
        self.color = display_data_color(row.color)
        self.setFixedHeight(panel.row_height)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 2, 4, 2)
        layout.setSpacing(3)
        self.line = QLabel(self)
        self.line.setFixedSize(16, 3)
        self.name = QPushButton(self)
        self.name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.name.setToolTip(self.label)
        self.name.setAccessibleName(f"设为当前输出 {self.label}")
        self.name.clicked.connect(partial(panel.focus_requested.emit, self.key))
        self.current = QLabel(self)
        self.current.setFixedWidth(self.current.fontMetrics().horizontalAdvance("当前") + 6)
        self.current.setAlignment(Qt.AlignCenter)
        self.eye = QToolButton(self)
        self.eye.setIconSize(QSize(20, 20))
        self.eye.setCheckable(True)
        self._drawn_visible = None
        self.eye.clicked.connect(partial(panel.visibility_toggled.emit, self.key))
        self.info = QToolButton(self)
        self.info.setIconSize(QSize(17, 17))
        self.info.setIcon(panel.info_icon)
        self.info.setToolTip("查看配对详情")
        self.info.setAccessibleName(f"查看详情 {self.label}")
        self.info.clicked.connect(partial(panel.show_details, row, self.info))
        for name, button in (("Name", self.name), ("Eye", self.eye), ("Info", self.info)):
            button.setObjectName("frfLegend" + name)
            button.setProperty("outputKey", self.key)
            button.setFocusPolicy(Qt.StrongFocus)
            button.setCursor(Qt.PointingHandCursor)
            button.installEventFilter(panel)
            if button is not self.name:
                button.setFixedSize(28, 28)
        layout.addWidget(self.line)
        layout.addWidget(self.name, 1)
        layout.addWidget(self.current)
        layout.addWidget(self.eye)
        layout.addWidget(self.info)

    def update_state(self, visible, current, only):
        self.current.setText("当前" if current else "")
        self.name.setEnabled(visible)
        self.eye.setEnabled(not only)
        self.eye.setChecked(visible)
        if self._drawn_visible != visible:
            self._drawn_visible = visible
            self.eye.setIcon(Icons.eye_open() if visible else Icons.eye_closed())
            color = self.color if visible else SURFACE_COLORS["SURFACE_DISABLED_TEXT"]
            self.line.setStyleSheet(f"background: {color}; border-radius: 1px")
        action = "隐藏" if visible else "显示"
        tip = "至少保留一个可见输出" if only else f"{action} {self.label}"
        self.eye.setToolTip(tip)
        self.eye.setAccessibleName(tip)
        if self.property("current") != current:
            self.setProperty("current", current)
            self.style().unpolish(self)
            self.style().polish(self)
            self.update()

    def focus_control(self):
        return self.name if self.name.isEnabled() else self.eye


class _StatusText(QLabel):
    """Qt's ordinary word wrap clips unbroken signal names in failure details."""

    _flags = Qt.TextWrapAnywhere | Qt.TextWordWrap | Qt.AlignLeft

    def heightForWidth(self, width):  # noqa: N802
        return 12 + self.fontMetrics().boundingRect(
            0, 0, max(1, width - 12), 0, self._flags, self.text(),
        ).height()

    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        painter.setPen(QColor(CONTROL_COLORS["CONTROL_TEXT_MUTED"]))
        painter.drawText(self.rect().adjusted(6, 6, -6, -6), self._flags, self.text())
        painter.end()


class FrfOutputPopup(QFrame):
    closed = pyqtSignal()
    focus_requested = pyqtSignal(object)
    visibility_toggled = pyqtSignal(object, bool)

    def __init__(self, rows, parent):
        super().__init__(parent, Qt.Popup)
        self.setObjectName("frfOutputPanel")
        apply_popup_shell(self)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setFrameShape(QFrame.NoFrame)
        self._rows = rows
        self._input = ""
        self._origin = None
        self._list_geometry = None
        self._list_scroll = 0
        self._anchor = None
        self._keyboard = False
        self.info_icon = _info_icon()
        self.row_height = max(36, self.fontMetrics().height() + 14)
        c, s = CONTROL_COLORS, SURFACE_COLORS
        self.setStyleSheet(f"""
            #frfOutputPanel, #frfOutputPanel QWidget {{ background: transparent; }}
            #frfOutputPanel QLabel {{ color: {c['CONTROL_TEXT_MUTED']}; }}
            #frfOutputPanel #frfOutputTitle {{ color: {c['CONTROL_TEXT']}; font-weight: 600; }}
            #frfOutputPanel #frfOutputRow {{ border-radius: 6px; }}
            #frfOutputPanel #frfOutputRow:hover {{ background: {s['SURFACE_HOVER_TINT']}; }}
            #frfOutputPanel #frfOutputRow[current="true"] {{ background: {s['SURFACE_SELECTED_BG']}; }}
            #frfOutputPanel QPushButton, #frfOutputPanel QToolButton {{
                padding: 0 3px; min-height: 0; background: transparent;
                border: 1px solid transparent; border-radius: 5px;
                color: {c['CONTROL_TEXT']}; font-weight: 400; text-align: left;
            }}
            #frfOutputPanel QPushButton:disabled {{ color: {c['CONTROL_TEXT_MUTED']}; }}
            #frfOutputPanel QToolButton:hover {{ background: {c['CONTROL_TRACK']}; }}
            #frfOutputPanel QPushButton[keyFocus="true"]:focus,
            #frfOutputPanel QToolButton[keyFocus="true"]:focus {{
                border-color: {c['CONTROL_ACCENT']};
            }}
            #frfOutputPanel QScrollArea, #frfOutputPanel QPlainTextEdit {{
                border: none; padding: 0; background: transparent;
                color: {c['CONTROL_TEXT']};
            }}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(4)
        header = QHBoxLayout()
        header.setContentsMargins(6, 0, 6, 0)
        header.setSpacing(12)
        self._back = QPushButton("返回", self)
        self._back.setFixedHeight(26)
        self._back.setCursor(Qt.PointingHandCursor)
        self._back.clicked.connect(self._show_list)
        self._back.installEventFilter(self)
        self._back.hide()
        self._title = QLabel("输出通道", self)
        self._title.setFixedHeight(26)
        self._title.setObjectName("frfOutputTitle")
        self._count = QLabel(self)
        header.addWidget(self._back)
        header.addWidget(self._title, 1)
        header.addWidget(self._count)
        layout.addLayout(header)
        self._pages = QStackedWidget(self)
        layout.addWidget(self._pages)
        self._scroll = QScrollArea(self._pages)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFocusPolicy(Qt.NoFocus)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content = QWidget(self._scroll)
        self._scroll.setWidget(content)
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self._items = {}
        for row in rows:
            widget = _OutputRow(row, self, content)
            self._items[row.key] = widget
            body.addWidget(widget)
        self._summary = _StatusText(content)
        self._summary.setTextFormat(Qt.PlainText)
        self._summary.setWordWrap(True)
        self._summary.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Minimum)
        body.addWidget(self._summary)
        body.addStretch(1)
        self._pages.addWidget(self._scroll)
        self._details = QPlainTextEdit(self._pages)
        self._details.setReadOnly(True)
        self._details.setTabChangesFocus(True)
        self._details.installEventFilter(self)
        self._pages.addWidget(self._details)

    def update_state(self, hidden, focus, input_text, status, detail):
        self._input = input_text
        visible = len(self._items.keys() - hidden)
        self._count.setText(f"显示 {visible}/{len(self._items)}")
        for key, widget in self._items.items():
            widget.update_state(key not in hidden, key == focus,
                                visible == 1 and key not in hidden)
        summary = "\n".join(filter(None, (status, detail)))
        if self._summary.text() != summary or not self.isVisible():
            self._summary.setText(summary)
            self._summary.setVisible(bool(summary))
            if self.isVisible() and summary:
                width = self._scroll.width() - self._scroll.verticalScrollBar().sizeHint().width()
                self._summary.setFixedHeight(self._summary.heightForWidth(width))

    def show_at(self, anchor, focus, keyboard=False):
        self._keyboard = keyboard
        self._anchor = anchor
        self._show_list()
        area = self._available_area()
        width = min(360, area.width())
        body = len(self._items) * self.row_height
        if self._summary.text():
            summary_height = self._summary.heightForWidth(width - 16)
            if body + summary_height > min(8 * self.row_height, area.height() - 46):
                gutter = self._scroll.verticalScrollBar().sizeHint().width()
                summary_height = self._summary.heightForWidth(width - 16 - gutter)
            self._summary.setFixedHeight(summary_height)
            body += summary_height
        height = min(area.height(), 46 + min(8 * self.row_height, body))
        self._place(area, width, height)
        self.show()
        self._place(area, width, height)
        self._elide()
        if focus in self._items:
            self._focus_row(self._items[focus])

    def _available_area(self):
        center = self._anchor.mapToGlobal(self._anchor.rect().center())
        screen = QGuiApplication.screenAt(center) or self._anchor.screen()
        return screen.availableGeometry().adjusted(8, 8, -8, -8)

    def _place(self, area, width, height):
        self.setFixedSize(width, height)
        corner = self._anchor.mapToGlobal(self._anchor.rect().bottomRight())
        x = min(area.right(), max(area.left() + width - 1, corner.x())) - width + 1
        y = corner.y() + 5
        if y + height > area.bottom() + 1:
            y = max(area.top(), corner.y() - self._anchor.height() - height - 3)
        move_in_screen(self, QPoint(x, y))

    def _elide(self):
        if not self._items:
            return
        button = next(iter(self._items.values())).name
        # Status updates can introduce a scrollbar while this list is open.
        # Keep labels stable and leave the same gutter even without a thumb.
        bar = self._scroll.verticalScrollBar()
        gutter = 0 if bar.isVisible() else bar.sizeHint().width()
        names = output_names(self._rows, button.fontMetrics(), button.width() - gutter - 10)
        for item, text in zip(self._items.values(), names):
            item.name.setText(text.replace("&", "&&"))

    def show_details(self, row, origin):
        self._origin = origin
        self._list_geometry = self.geometry()
        self._list_scroll = self._scroll.verticalScrollBar().value()
        area = self._available_area()
        # A single successful pair has only one row. Give the read-only facts
        # room to breathe even when the list itself is very short.
        height = max(self.height(), 46 + 12 * self._details.fontMetrics().height())
        self._place(area, self.width(), min(area.height(), height))
        output = row.chip_text or str(row.key[1])
        self._details.setPlainText("\n\n".join(filter(None, (
            f"输出 Y  {output}", self._input, pair_details(row),
        ))))
        self._title.setText("配对详情")
        self._pages.setCurrentWidget(self._details)
        self._back.show()
        self._back.setFocus(Qt.PopupFocusReason)

    def _show_list(self):
        self._title.setText("输出通道")
        self._pages.setCurrentWidget(self._scroll)
        self._back.hide()
        if self._origin is not None:
            self.setFixedSize(self._list_geometry.size())
            move_in_screen(self, self._list_geometry.topLeft())
            self._origin.setFocus(Qt.PopupFocusReason)
            self._scroll.verticalScrollBar().setValue(self._list_scroll)
            self._origin = None

    def _focus_row(self, widget):
        widget.focus_control().setFocus(Qt.PopupFocusReason)
        self._scroll.ensureWidgetVisible(widget, 0, 0)

    def _escape(self):
        if self._origin is not None:
            self._show_list()
        else:
            self.hide()
            self._anchor.setFocus(Qt.PopupFocusReason)

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() == Qt.Key_Escape:
            self._escape()
            return
        super().keyPressEvent(event)

    def eventFilter(self, obj, event):  # noqa: N802
        kind = event.type()
        if kind == QEvent.MouseButtonPress:
            self._keyboard = False
        elif kind == QEvent.KeyPress or (
            kind == QEvent.FocusIn and event.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason)
        ):
            self._keyboard = True
        if (kind in (QEvent.MouseButtonPress, QEvent.KeyPress, QEvent.FocusIn)
                and obj.property("keyFocus") != self._keyboard):
            obj.setProperty("keyFocus", self._keyboard)
            obj.style().unpolish(obj)
            obj.style().polish(obj)
            obj.update()
        if kind == QEvent.KeyPress:
            key = event.key()
            if key == Qt.Key_Escape:
                self._escape()
                return True
            if obj is self._details:
                return False
            if key in (Qt.Key_Enter, Qt.Key_Return):
                obj.click()
                return True
            if self._origin is None and self._items and obj is not self._back:
                row = obj.parentWidget()
                if key in (Qt.Key_Up, Qt.Key_Down):
                    items = list(self._items.values())
                    step = -1 if key == Qt.Key_Up else 1
                    self._focus_row(items[(items.index(row) + step) % len(items)])
                    return True
                if key == Qt.Key_Space and obj is row.name:
                    row.eye.click()
                    self._focus_row(row)
                    return True
        return super().eventFilter(obj, event)

    def mousePressEvent(self, event):  # noqa: N802
        if not self.rect().contains(event.pos()):
            self.setAttribute(Qt.WA_NoMouseReplay)
            self.hide()
            event.accept()
            return
        super().mousePressEvent(event)

    def hideEvent(self, event):  # noqa: N802
        super().hideEvent(event)
        self.closed.emit()

    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(SURFACE_COLORS["SURFACE_PANEL_EDGE"])))
        painter.setBrush(QColor(SURFACE_COLORS["SURFACE_PANEL_BG"]))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 10, 10)
        painter.end()
