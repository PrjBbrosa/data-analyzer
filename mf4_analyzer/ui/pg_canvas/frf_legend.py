"""Pair legend strip for a multi-output FRF canvas (spec S6.1, plan T7).

The strip lives *above* the three plots in the canvas layout, never on top
of a plot area, so it cannot cover data.  It shows the shared input, one
chip per successful pair (color dot + ``output/input``), the round status
and a 「全部输出」menu that always lists every pair with its full name,
visibility toggle, "set as current output" and per-pair details -- the menu
is what keeps every operation reachable when a narrow pane has room for
fewer chips than pairs (chips that do not fit are hidden, not squeezed into
a horizontal scroll).

Chips are pooled: a redraw reuses existing chip widgets and their single
signal connection, so repeated results never accumulate Qt objects or
connections (``tests/ui/test_frf_overlay.py`` counts both).
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import partial

from PyQt5.QtCore import QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QIcon, QPainter, QPixmap
from PyQt5.QtWidgets import (
    QAction,
    QHBoxLayout,
    QLabel,
    QMenu,
    QSizePolicy,
    QToolButton,
    QWidget,
)

from mf4_analyzer.ui.data_color import display_data_color
from mf4_analyzer.ui_kit.icons import Icons
from mf4_analyzer.ui_kit.menu_button import make_menu_button
from mf4_analyzer.ui_kit.themes.active import PLOT_COLORS


@dataclass(frozen=True)
class FrfLegendRow:
    """One legend row.  ``key`` is the output identity; labels are display.

    ``chip_text`` is what the narrow chip shows (default: ``label``).  The
    strip already names the shared input, so the chip needs only the output.
    """

    key: tuple
    label: str
    color: str
    tooltip: str = ""
    failed: bool = False
    chip_text: str = ""


def _dot_icon(color: str, *, hollow: bool = False) -> QIcon:
    pixmap = QPixmap(12, 12)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    try:
        painter.setRenderHint(QPainter.Antialiasing, True)
        qcolor = QColor(color)
        if hollow:
            painter.setPen(qcolor)
            painter.setBrush(Qt.NoBrush)
        else:
            painter.setPen(Qt.NoPen)
            painter.setBrush(qcolor)
        painter.drawEllipse(2, 2, 8, 8)
    finally:
        painter.end()
    return QIcon(pixmap)


class _LegendChip(QWidget):
    """Eye toggle + named button.  Built once per pool slot."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("frfLegendChip")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.eye = QToolButton(self)
        self.eye.setObjectName("frfLegendEye")
        self.eye.setCheckable(True)
        self.eye.setAutoRaise(True)
        self.eye.setIconSize(QSize(16, 16))
        self.eye.setAccessibleName("显示或隐藏该输出")
        self.name = QToolButton(self)
        self.name.setObjectName("frfLegendName")
        self.name.setCheckable(True)
        self.name.setAutoRaise(True)
        self.name.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.name.setIconSize(QSize(12, 12))
        self.name.setAccessibleName("设为当前输出")
        layout.addWidget(self.eye)
        layout.addWidget(self.name)
        self.key = None
        self.full_label = ""

    def apply(self, row: FrfLegendRow, *, visible: bool, focus: bool,
              max_text_px: int) -> None:
        self.key = row.key
        self.full_label = row.label
        color = display_data_color(row.color)
        self.name.setIcon(_dot_icon(color, hollow=not visible))
        metrics = self.name.fontMetrics()
        self.name.setText(metrics.elidedText(
            row.chip_text or row.label, Qt.ElideMiddle, max_text_px))
        font = self.name.font()
        font.setBold(bool(focus))
        self.name.setFont(font)
        for button, value in ((self.eye, visible), (self.name, focus)):
            blocked = button.blockSignals(True)
            button.setChecked(bool(value))
            button.blockSignals(blocked)
        self.eye.setIcon(Icons.eye_open() if visible else Icons.eye_closed())
        tip = row.tooltip or row.label
        self.name.setToolTip(f"{tip}\n单击设为当前输出")
        self.eye.setToolTip(f"{'隐藏' if visible else '显示'} {row.label}")


class FrfPairLegend(QWidget):
    """Legend strip.  Emits user intent only; it never reads a View."""

    visibility_toggled = pyqtSignal(object, bool)
    focus_requested = pyqtSignal(object)

    CHIP_MAX_TEXT_PX = 140
    CHIP_MIN_TEXT_PX = 48

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("frfPairLegend")
        self.setAutoFillBackground(True)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 3, 6, 1)
        layout.setSpacing(4)
        self.lbl_input = QLabel("", self)
        self.lbl_input.setObjectName("frfLegendInput")
        self.lbl_input.setTextFormat(Qt.PlainText)
        layout.addWidget(self.lbl_input)
        self._chip_host = QWidget(self)
        self._chip_host.setObjectName("frfLegendChips")
        self._chip_layout = QHBoxLayout(self._chip_host)
        self._chip_layout.setContentsMargins(0, 0, 0, 0)
        self._chip_layout.setSpacing(2)
        self._chip_host.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout.addWidget(self._chip_host, 1)
        self.lbl_status = QLabel("", self)
        self.lbl_status.setObjectName("frfLegendStatus")
        self.lbl_status.setTextFormat(Qt.PlainText)
        layout.addWidget(self.lbl_status)
        self._menu = QMenu(self)
        # Populated only when opened: a redraw never rebuilds menu objects.
        self._menu.aboutToShow.connect(self._rebuild_menu)
        self._submenus: list[QMenu] = []
        self.btn_all = make_menu_button(
            self, "全部输出", self._menu, caret=True,
            object_name="frfLegendAll",
        )
        self.btn_all.setToolTip("全部输出的显示、当前输出与逐对详情")
        layout.addWidget(self.btn_all)
        self._chips: list[_LegendChip] = []
        self._rows: tuple[FrfLegendRow, ...] = ()
        self._hidden: frozenset = frozenset()
        self._focus = None
        self._status_detail = ""
        self.refresh_theme()

    # -- data ------------------------------------------------------------

    def set_pairs(self, rows, *, focus, hidden, input_text="",
                  status_text="", status_detail="") -> None:
        self._rows = tuple(rows or ())
        self._hidden = frozenset(hidden or ())
        self._focus = focus
        self._status_detail = str(status_detail or "")
        self.lbl_input.setText(str(input_text or ""))
        self.lbl_input.setToolTip(str(input_text or ""))
        self.lbl_status.setText(str(status_text or ""))
        self.lbl_status.setToolTip(self._status_detail or str(status_text or ""))
        self.lbl_status.setVisible(bool(status_text))
        self._layout_chips()

    def rows(self) -> tuple[FrfLegendRow, ...]:
        return self._rows

    def chip_count(self) -> int:
        """Pool size (constant across repeated identical results)."""
        return len(self._chips)

    def visible_chip_keys(self) -> tuple:
        return tuple(
            chip.key for chip in self._chips[:len(self._drawable_rows())]
            if not chip.isHidden()
        )

    def _drawable_rows(self):
        return tuple(row for row in self._rows if not row.failed)

    def _ensure_chips(self, count: int) -> None:
        while len(self._chips) < count:
            chip = _LegendChip(self._chip_host)
            index = len(self._chips)
            chip.eye.toggled.connect(partial(self._on_eye_toggled, index))
            chip.name.clicked.connect(partial(self._on_name_clicked, index))
            self._chip_layout.addWidget(chip)
            self._chips.append(chip)

    def _layout_chips(self) -> None:
        rows = self._drawable_rows()
        self._ensure_chips(len(rows))
        available = max(0, self._chip_host.width())
        used = 0
        shown = 0
        for index, chip in enumerate(self._chips):
            if index >= len(rows):
                chip.hide()
                chip.key = None
                continue
            row = rows[index]
            chip.apply(
                row, visible=row.key not in self._hidden,
                focus=row.key == self._focus,
                max_text_px=self.CHIP_MAX_TEXT_PX,
            )
            width = chip.sizeHint().width()
            fits = used + width <= available or (shown == 0 and available <= 0)
            if not fits and used + self._min_chip_width(chip) <= available:
                chip.apply(
                    row, visible=row.key not in self._hidden,
                    focus=row.key == self._focus,
                    max_text_px=self.CHIP_MIN_TEXT_PX,
                )
                width = chip.sizeHint().width()
                fits = used + width <= available
            chip.setVisible(bool(fits))
            if fits:
                used += width + self._chip_layout.spacing()
                shown += 1
        hidden_count = len(rows) - shown
        self.btn_all.setText(
            f"全部输出 · 另 {hidden_count}" if hidden_count else "全部输出"
        )

    def _min_chip_width(self, chip) -> int:
        metrics = chip.name.fontMetrics()
        return (
            chip.eye.sizeHint().width()
            + metrics.horizontalAdvance("…" * 3)
            + self.CHIP_MIN_TEXT_PX
        )

    def _rebuild_menu(self) -> None:
        self._menu.clear()
        for old in self._submenus:
            old.deleteLater()
        self._submenus = []
        for row in self._rows:
            sub = QMenu(row.label, self._menu)
            self._submenus.append(sub)
            sub.setIcon(_dot_icon(
                display_data_color(row.color), hollow=row.failed or row.key in self._hidden,
            ))
            sub.setTitle(row.label + ("（失败）" if row.failed else ""))
            self._menu.addMenu(sub)
            if not row.failed:
                show = QAction("显示", sub)
                show.setCheckable(True)
                show.setChecked(row.key not in self._hidden)
                show.toggled.connect(partial(self.visibility_toggled.emit, row.key))
                sub.addAction(show)
                focus = QAction("设为当前输出", sub)
                focus.setCheckable(True)
                focus.setChecked(row.key == self._focus)
                focus.triggered.connect(partial(self._emit_focus, row.key))
                sub.addAction(focus)
                sub.addSeparator()
            for line in (row.tooltip or row.label).splitlines():
                info = sub.addAction(line)
                info.setEnabled(False)
        if self._status_detail:
            self._menu.addSeparator()
            for line in self._status_detail.splitlines():
                info = self._menu.addAction(line)
                info.setEnabled(False)

    def _emit_focus(self, key, *_args) -> None:
        self.focus_requested.emit(key)

    def _on_eye_toggled(self, index, checked) -> None:
        if 0 <= index < len(self._chips) and self._chips[index].key is not None:
            self.visibility_toggled.emit(self._chips[index].key, bool(checked))

    def _on_name_clicked(self, index, *_args) -> None:
        if 0 <= index < len(self._chips) and self._chips[index].key is not None:
            self.focus_requested.emit(self._chips[index].key)

    # -- geometry / theme --------------------------------------------------

    def resizeEvent(self, event):  # noqa: N802 - Qt override
        super().resizeEvent(event)
        self._layout_chips()

    def showEvent(self, event):  # noqa: N802 - Qt override
        super().showEvent(event)
        self._layout_chips()

    def sizeHint(self):  # noqa: N802 - Qt override
        hint = super().sizeHint()
        return QSize(0, hint.height())

    def minimumSizeHint(self):  # noqa: N802 - Qt override
        hint = super().minimumSizeHint()
        return QSize(0, hint.height())

    def refresh_theme(self) -> None:
        palette = self.palette()
        palette.setColor(self.backgroundRole(), QColor(PLOT_COLORS["PLOT_BG"]))
        palette.setColor(self.foregroundRole(), QColor(PLOT_COLORS["PLOT_READOUT_CAPTION"]))
        self.setPalette(palette)
        if self._rows:
            self._layout_chips()


__all__ = ["FrfLegendRow", "FrfPairLegend"]
