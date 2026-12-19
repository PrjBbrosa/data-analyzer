"""One shared-input strip per FRF overlay, with a single lazy output panel."""
from __future__ import annotations

from dataclasses import dataclass

from PyQt5 import sip
from PyQt5.QtCore import QSize, Qt, pyqtSignal
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QToolButton, QWidget

from ...ui_kit.icons import Icons
from ...ui_kit.popup_trigger import bind_popup_trigger
from ...ui_kit.themes.active import CONTROL_COLORS, PLOT_COLORS, SURFACE_COLORS
from .frf_legend_labels import full_input, input_caption
from .frf_legend_popup import FrfOutputPopup


@dataclass(frozen=True)
class FrfLegendRow:
    """The output key alone identifies a row. chip_text is the full output name."""

    key: tuple
    label: str
    color: str
    tooltip: str = ""
    failed: bool = False
    chip_text: str = ""
    input_label: str = ""
    input_unit: str = ""


class _StatusLabel(QLabel):
    def minimumSizeHint(self):  # noqa: N802
        return QSize(0, super().minimumSizeHint().height())


class _OutputButton(QToolButton):
    def __init__(self, parent):
        super().__init__(parent)
        self.keyboard_open = False

    def mousePressEvent(self, event):  # noqa: N802
        self.keyboard_open = False
        super().mousePressEvent(event)

    def keyPressEvent(self, event):  # noqa: N802
        self.keyboard_open = True
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.click()
            return
        super().keyPressEvent(event)


class FrfPairLegend(QWidget):
    """Projects the applied canvas state. Only the canvas accepts changes."""

    visibility_toggled = pyqtSignal(object, bool)
    focus_requested = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("frfPairLegend")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setAttribute(Qt.WA_StyledBackground)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 5, 12, 6)
        layout.setSpacing(10)
        self.lbl_input = QLabel(self)
        self.lbl_input.setObjectName("frfLegendInput")
        self.lbl_input.setTextFormat(Qt.PlainText)
        self.lbl_input.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout.addWidget(self.lbl_input, 1)
        self.lbl_status = _StatusLabel(self)
        self.lbl_status.setObjectName("frfLegendStatus")
        self.lbl_status.setTextFormat(Qt.PlainText)
        layout.addWidget(self.lbl_status)
        self.btn_all = _OutputButton(self)
        self.btn_all.setObjectName("frfLegendAll")
        self.btn_all.setFocusPolicy(Qt.StrongFocus)
        self.btn_all.setCursor(Qt.PointingHandCursor)
        self.btn_all.setAccessibleName("全部输出")
        self.btn_all.setToolTip("全部输出的显示、当前输出与逐对详情")
        self.btn_all.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.btn_all.setLayoutDirection(Qt.RightToLeft)
        self.btn_all.setIconSize(QSize(15, 15))
        self.btn_all.clicked.connect(self._toggle_panel)
        layout.addWidget(self.btn_all)
        self._popup = None
        self._rows: tuple[FrfLegendRow, ...] = ()
        self._hidden = frozenset()
        self._focus = None
        self._input = self._status = self._detail = ""
        self.refresh_theme()

    def rows(self) -> tuple:
        return self._rows

    def set_pairs(self, rows, *, focus, hidden, input_text="",
                  status_text="", status_detail="") -> None:
        rows = tuple(rows or ())
        if rows != self._rows:
            self.invalidate()
        self._rows = rows
        self._hidden = frozenset(hidden or ())
        self._focus = focus
        self._input = str(input_text or "")
        self._status = str(status_text or "")
        self._detail = str(status_detail or "")
        self.lbl_input.setToolTip(full_input(rows, self._input))
        self.lbl_status.setToolTip("\n".join(filter(None, (self._status, self._detail))))
        self._fit()
        if self._popup is not None and self._popup.isVisible():
            self._update_popup()

    def _fit(self):
        # Reserve the trigger first. Elide reasons after the completion count.
        metrics = self.lbl_status.fontMetrics()
        available = max(0, self.width() - 24)
        button = self.btn_all
        # Keep the existing result facts intact; shorten only their projection.
        stale = self._status.startswith("上次结果")
        count_text = " · ".join(self._status.split(" · ")[:2 if stale else 1])
        compact = available < (button.fontMetrics().horizontalAdvance("全部输出")
                               + metrics.horizontalAdvance(count_text) + 62)
        button.setText("" if compact else "全部输出")
        remaining = max(0, available - button.sizeHint().width() - 10)
        status = self._status
        if metrics.horizontalAdvance(status) + 80 > remaining:
            status = metrics.elidedText(count_text, Qt.ElideRight, max(0, remaining - 10))
        self.lbl_status.setText(status)
        self.lbl_status.setVisible(bool(status))
        budget = remaining - (metrics.horizontalAdvance(status) + 10 if status else 0)
        self.lbl_input.setText(input_caption(
            self._rows, self._input, self.lbl_input.fontMetrics(), max(0, budget),
        ))

    def invalidate(self):
        """Retire controls before a result replacement, even with equal keys."""
        popup, self._popup = self._popup, None
        if popup is not None and not sip.isdeleted(popup):
            popup.hide()
            popup.deleteLater()
        self._reset_button()

    def _reset_button(self):
        self.btn_all.setIcon(Icons.chevron_down())

    def _popup_destroyed(self):
        if self._popup is not None and sip.isdeleted(self._popup):
            self._popup = None
            self._reset_button()

    def _toggle_panel(self):
        if self._popup is not None and sip.isdeleted(self._popup):
            self._popup = None
        if self._popup is None:
            popup = FrfOutputPopup(self._rows, self)
            bind_popup_trigger(popup, self.btn_all)
            popup.destroyed.connect(self._popup_destroyed)
            popup.closed.connect(self._reset_button)
            popup.visibility_toggled.connect(self._on_eye)
            popup.focus_requested.connect(self._on_name)
            self._popup = popup
        elif self._popup.isVisible():
            self._popup.hide()
            return
        self._update_popup()
        self.btn_all.setIcon(Icons.chevron_up())
        self._popup.show_at(self.btn_all, self._focus, self.btn_all.keyboard_open)

    def _update_popup(self):
        show_status = (self._detail or self._status.startswith("上次结果")
                       or self.lbl_status.text() != self._status)
        self._popup.update_state(
            self._hidden, self._focus, self.lbl_input.toolTip(),
            self._status if show_status else "", self._detail,
        )

    def _on_eye(self, key, visible):
        if self._popup is self.sender() and self._popup.isVisible():
            self.visibility_toggled.emit(key, visible)

    def _on_name(self, key):
        if self._popup is self.sender() and self._popup.isVisible():
            self.focus_requested.emit(key)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._fit()

    def sizeHint(self):  # noqa: N802
        return QSize(0, max(40, super().sizeHint().height()))

    def minimumSizeHint(self):  # noqa: N802
        return self.sizeHint()

    def refresh_theme(self):
        self.invalidate()
        c = CONTROL_COLORS
        self.setStyleSheet(f"""
            #frfPairLegend {{
                background: {PLOT_COLORS['PLOT_BG']};
                border-bottom: 1px solid {SURFACE_COLORS['SURFACE_SOFT_DIVIDER']};
            }}
            #frfLegendInput {{ color: {c['CONTROL_TEXT']}; background: transparent; }}
            #frfLegendStatus {{ color: {c['CONTROL_TEXT_MUTED']}; background: transparent; }}
            #frfLegendAll {{
                padding: 0 5px; min-height: 26px;
                border: 1px solid transparent; border-radius: 6px;
                background: {SURFACE_COLORS['SURFACE_MUTED_FILL']};
                color: {c['CONTROL_TEXT']};
            }}
            #frfLegendAll:hover, #frfLegendAll:pressed {{
                background: {c['CONTROL_ACCENT_WASH']}; color: {c['CONTROL_ACCENT']};
            }}
            #frfLegendAll:focus {{ border-color: {c['CONTROL_ACCENT']}; }}
        """)
        self._fit()


__all__ = ["FrfLegendRow", "FrfPairLegend"]
