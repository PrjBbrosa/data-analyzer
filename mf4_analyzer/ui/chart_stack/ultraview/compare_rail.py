"""UltraView compare-filter rail.

Presentation-only filter chrome. Page keeps the live overlay identity through
the widgets façade.
"""
from __future__ import annotations

from collections.abc import Iterable

from PyQt5.QtCore import QSize, Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QScrollArea,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from mf4_analyzer.ui.ultraview_state import (
    COMPARE_FILTER_ALL,
    COMPARE_FILTERS,
    card_matches_compare_filter,
)

from .floating_layout import MENU_ROW_HEIGHT

COMPARE_FILTER_LABELS_ZH = {
    COMPARE_FILTER_ALL: "全部",
    "time": "时间轴",
    "frequency": "频率轴",
    "time_freq": "时频轴",
    "order": "阶次轴",
}


class CompareRail(QFrame):
    compare_filter_changed = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ultraViewCompareRail")
        self.setAttribute(Qt.WA_StyledBackground, True)
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 10)
        scroll = QScrollArea(self)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        root.addWidget(scroll)
        self._body = QWidget()
        content = QVBoxLayout(self._body)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(2)
        heading = QLabel("突出显示", self._body)
        heading.setProperty("role", "popoverTitle")
        content.addWidget(heading)
        scroll.setWidget(self._body)
        self._counts: dict[str, QLabel] = {}
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: dict[str, QPushButton] = {}
        for filter_id in COMPARE_FILTERS:
            button = QPushButton(COMPARE_FILTER_LABELS_ZH[filter_id], self._body)
            button.setObjectName("ultraViewCompareButton")
            button.setFixedHeight(MENU_ROW_HEIGHT)
            button.setCheckable(True)
            button.setProperty("filterId", filter_id)
            button.setFocusPolicy(Qt.TabFocus)
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            self._group.addButton(button)
            self._buttons[filter_id] = button
            count = QLabel(button)
            count.setAttribute(Qt.WA_TransparentForMouseEvents)
            self._counts[filter_id] = count
            row = QHBoxLayout(button)
            row.setContentsMargins(0, 0, 10, 0)
            row.addStretch()
            row.addWidget(count)
            content.addWidget(button)
        self._buttons[COMPARE_FILTER_ALL].setChecked(True)
        self._group.buttonClicked.connect(self._on_button)
        self._warning = QLabel("", self._body)
        self._warning.setObjectName("ultraViewAxisWarning")
        self._warning.setWordWrap(True)
        self._warning.hide()
        content.addWidget(self._warning)
        content.addStretch()
        self.set_axis_kinds(())
        self._filter_id = COMPARE_FILTER_ALL

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(216, 20 + self._body.sizeHint().height())

    def set_axis_kinds(self, axis_kinds: Iterable[str | None]) -> None:
        # Count exactly the same cards the filter highlights, including
        # previews with missing axis metadata only under "all".
        kinds = tuple(axis_kinds)
        for key, button in self._buttons.items():
            total = sum(card_matches_compare_filter(kind, key) for kind in kinds)
            self._counts[key].setText(str(total))
            description = f"{button.text()}，{total} 张卡片"
            button.setAccessibleName(description)
            button.setToolTip(description)

    def filter_id(self) -> str:
        return self._filter_id

    def set_filter_id(self, filter_id: str) -> None:
        if filter_id not in self._buttons:
            filter_id = COMPARE_FILTER_ALL
        self._filter_id = filter_id
        button = self._buttons[filter_id]
        blocked = button.blockSignals(True)
        button.setChecked(True)
        button.blockSignals(blocked)

    def set_axis_warning(self, text: str) -> None:
        self._warning.setText(text)
        self._warning.setVisible(bool(text))

    def _on_button(self, button: QPushButton) -> None:
        filter_id = str(button.property("filterId") or COMPARE_FILTER_ALL)
        if filter_id == self._filter_id:
            return
        self._filter_id = filter_id
        self.compare_filter_changed.emit(filter_id)
