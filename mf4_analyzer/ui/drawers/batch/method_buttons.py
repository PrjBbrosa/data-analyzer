"""Method-selector button group + dynamic per-method parameter form.

Exposes exactly five method buttons — ``time``, ``fft``, ``fft_time``,
``frf``, ``order_time``. ``order_rpm`` was removed by upstream commit ``cfb301b``
and ``order_track`` was removed 2026-04-28; ``batch.BatchRunner.SUPPORTED_METHODS``
no longer accepts either, and ``fft_time`` was added in Wave 3a so the UI
selection stays in lock-step with the dispatcher (see
``signal-processing/2026-04-27-plan-verbatim-source-must-reconcile-with-recent-removals.md``).

The dynamic parameter form swaps QFormLayout rows on ``set_method`` per
spec §3.3 (minus the dropped ``order_rpm`` / ``order_track`` columns).
At the end of ``set_method`` we re-run the visibility helper once to seed
the initial state — required by
``pyqt-ui/2026-04-26-conditional-visibility-init-sync-and-paired-field-children.md``.
"""
from __future__ import annotations

from functools import partial
from collections.abc import Mapping, Sequence
import math

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QPointF, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QFormLayout,
    QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSpinBox,
    QStyle, QStyleOptionButton, QVBoxLayout, QWidget,
)

from ...widgets.compact_spinbox import CompactDoubleSpinBox, no_buttons
from ...widgets.pill_switch import PillSwitch
from ....ui_kit.control_style import (
    CONTROL_COLORS,
    painted_grouping_radio,
    painted_grouping_title,
    painted_semantic_hex,
    painted_state_hex,
)
from ....ui_kit.motion import POLICY_LIGHT, resolve_policy
from ....ui_kit.page_accent import set_page_accent
from ....ui_kit.widgets.segmented_choice import SegmentedChoice
from ....ui_kit.widgets.selection_indicator import (
    SelectionIndicator,
    SelectionIndicatorStyle,
)
from ....signal.analysis_defaults import (
    ANALYSIS_WINDOW_CANDIDATES,
    DEFAULT_COHERENCE_THRESHOLD,
    DEFAULT_FFT_T_WIN_S,
    average_overlap_fraction,
    normalize_overlap_fraction,
)
from ....ui_kit.themes.active import BATCH_COLORS


_METHODS: tuple[tuple[str, str], ...] = (
    ("time", "时域"),
    ("fft", "频谱"),
    ("fft_time", "时频"),
    ("order_time", "阶次"),
    ("frf", "频响"),
)


_METHOD_TAB_INSET_PX = 11
_METHOD_TAB_GAP_PX = 4
_METHOD_TAB_MIN_WIDTH_PX = 58
_METHOD_ROW_HEIGHT_PX = 40
_METHOD_TAB_MIN_HEIGHT_PX = 28

# The plate owns the checked fill except while pressed. Leave the pressed
# background and text to batch/methods.qss in both motion modes.
_MOTION_PILL_HOST_QSS = """
QWidget#BatchMethodGroup QPushButton[batchMethod]:checked {
    border-color: transparent;
}
QWidget#BatchMethodGroup QPushButton[batchMethod]:checked:!pressed {
    background-color: transparent;
}
QWidget#BatchMethodGroup QPushButton[batchMethod]:checked:disabled,
QWidget#BatchMethodGroup QPushButton[batchMethod]:checked:disabled:hover,
QWidget#BatchMethodGroup QPushButton[batchMethod]:checked:disabled:pressed,
QWidget#BatchMethodGroup QPushButton[batchMethod]:checked:disabled:focus {
    background-color: transparent;
    border-color: transparent;
}
"""


def _is_living(obj) -> bool:
    try:
        return obj is not None and not sip.isdeleted(obj)
    except RuntimeError:
        return False


def _selection_style():
    return SelectionIndicatorStyle(
        fill=CONTROL_COLORS["CONTROL_ACCENT_SURFACE_TOP"],
        fill_bottom=CONTROL_COLORS["CONTROL_ACCENT_WASH"],
        hover_fill=CONTROL_COLORS["CONTROL_SELECT_HOVER_TOP"],
        hover_fill_bottom=CONTROL_COLORS["CONTROL_SELECT_HOVER_BOTTOM"],
        border=CONTROL_COLORS["CONTROL_ACCENT_HI"],
        focus_border=CONTROL_COLORS["CONTROL_ACCENT"],
        disabled_fill=CONTROL_COLORS["CONTROL_DISABLED_BG"],
        disabled_border=CONTROL_COLORS["CONTROL_DISABLED_LINE"],
        radius=4,
    )


class MethodButtonGroup(QWidget):
    """Compact text tabs for the five analysis methods.

    ``methodChanged`` stays the programmatic/user method-switch signal.
    ``methodActivated`` is a separate user-click notice: it fires even when
    the already-selected method is clicked, and it never calls ``set_method``
    on its own.
    """

    methodChanged = pyqtSignal(str)
    methodActivated = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("BatchMethodGroup")
        self.setFixedHeight(_METHOD_ROW_HEIGHT_PX)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self._buttons: dict[str, QPushButton] = {}
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(_METHOD_TAB_GAP_PX)

        for key, label in _METHODS:
            btn = QPushButton(label, self)
            btn.setCheckable(True)
            btn.setFocusPolicy(Qt.StrongFocus)
            btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            btn.setMinimumHeight(_METHOD_TAB_MIN_HEIGHT_PX)
            btn.setFixedHeight(32)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setProperty("batchMethod", key)
            set_page_accent(btn, key, "tab")
            btn.installEventFilter(self)
            btn.clicked.connect(partial(self._on_button_clicked_from_click, key))
            self._group.addButton(btn)
            self._buttons[key] = btn
            lay.addWidget(btn)
        self._sync_button_widths()
        # Default to FFT.
        self._current = "fft"
        self._buttons["fft"].setChecked(True)
        self._motion_policy = resolve_policy(None)
        self._indicator = None
        self.set_motion_policy(POLICY_LIGHT)

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt override
        return QSize(self._preferred_width(), _METHOD_ROW_HEIGHT_PX)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt override
        return self.sizeHint()

    def _tab_width_for(self, button: QPushButton) -> int:
        font = button.font()
        font.setBold(True)
        text_width = QFontMetrics(font).horizontalAdvance(button.text())
        return max(_METHOD_TAB_MIN_WIDTH_PX, text_width + (2 * _METHOD_TAB_INSET_PX))

    def _preferred_width(self) -> int:
        widths = [self._tab_width_for(button) for button in self._buttons.values()]
        gaps = _METHOD_TAB_GAP_PX * max(0, len(widths) - 1)
        return sum(widths) + gaps

    def _sync_button_widths(self) -> None:
        for button in self._buttons.values():
            width = self._tab_width_for(button)
            button.setMinimumWidth(width)
            button.setFixedWidth(width)

    def changeEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().changeEvent(event)
        if event.type() == QEvent.FontChange:
            self._sync_button_widths()
            self.updateGeometry()
            self._snap_indicator()

    def eventFilter(self, obj, event):  # noqa: N802 - Qt override
        if (
            event.type() == QEvent.KeyPress
            and obj in self._buttons.values()
            and self._activate_from_key(event.key())
        ):
            return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt override
        if self._activate_from_key(event.key()):
            event.accept()
            return
        super().keyPressEvent(event)

    def _activate_from_key(self, key: int) -> bool:
        keys = tuple(self._buttons)
        current = keys.index(self._current) if self._current in keys else 0
        if key == Qt.Key_Right:
            next_key = keys[(current + 1) % len(keys)]
        elif key == Qt.Key_Left:
            next_key = keys[(current - 1) % len(keys)]
        elif key == Qt.Key_Home:
            next_key = keys[0]
        elif key == Qt.Key_End:
            next_key = keys[-1]
        else:
            return False
        button = self._buttons[next_key]
        button.click()
        # A synchronous receiver may have redirected focus or closed the sheet.
        if _is_living(button) and self._current == next_key:
            button.setFocus(Qt.TabFocusReason)
        return True

    def _on_button_clicked_from_click(self, key, _checked=False):
        self._on_button_clicked(key)

    def _on_button_clicked(self, method: str) -> None:
        """Apply a user selection only when it changes the active method."""
        self._apply_method(method, animate=True)
        if _is_living(self):
            self.methodActivated.emit(method)

    def set_method(self, method: str) -> None:
        if method not in self._buttons:
            return
        self._apply_method(method, animate=False)

    def _apply_method(self, method: str, *, animate: bool) -> None:
        btn = self._buttons[method]
        if not btn.isChecked():
            btn.setChecked(True)
        changed = method != self._current
        if changed:
            # Qt 5 does not reapply a font when only the checked state changes.
            for button in (self._buttons[self._current], btn):
                button.style().unpolish(button)
                button.style().polish(button)
            self._current = method
        # Target the new tab before receivers rebuild the form or change it again.
        self._follow_indicator(animate=animate)
        if changed or not animate:
            # Program set_method still emits on the same value; user repeats do not.
            self.methodChanged.emit(method)

    def current_method(self) -> str:
        return self._current

    def motion_policy(self):
        return self._motion_policy

    def set_motion_policy(self, policy) -> None:
        """Apply an explicit per-instance policy and snap chrome to the method."""
        self._motion_policy = resolve_policy(policy)
        self._apply_motion_chrome()
        helper = self._indicator
        if _is_living(helper):
            helper.set_motion_policy(self._motion_policy)
        if self._motion_policy.interpolates():
            self._snap_indicator()
        else:
            self._teardown_visible_indicator()

    @property
    def _motion_driver(self):
        helper = self._indicator
        if not _is_living(helper):
            return None
        return helper.driver()

    @property
    def _selection_pill(self):
        helper = self._indicator
        if not _is_living(helper):
            return None
        plate = helper._plate
        if not _is_living(plate):
            return None
        return plate

    def _current_button(self) -> QPushButton | None:
        return self._buttons.get(self._current)

    def _apply_motion_chrome(self) -> None:
        if self._motion_policy.interpolates():
            self.setStyleSheet(_MOTION_PILL_HOST_QSS)
            return
        self.setStyleSheet("")

    def _ensure_indicator(self) -> SelectionIndicator | None:
        helper = self._indicator
        if _is_living(helper):
            return helper
        buttons = tuple(self._buttons[key] for key, _label in _METHODS)
        helper = SelectionIndicator(
            self,
            buttons=buttons,
            duration_name="selection_navigation",
            style=_selection_style,
        )
        self._indicator = helper
        helper.set_motion_policy(self._motion_policy)
        return helper

    def _snap_indicator(self) -> None:
        if not self._motion_policy.interpolates():
            self._teardown_visible_indicator()
            return
        helper = self._ensure_indicator()
        if helper is None:
            return
        helper.follow(self._current_button(), animate=False)
        helper.snap_to_selection()

    def _follow_indicator(self, *, animate: bool) -> None:
        if not self._motion_policy.interpolates():
            self._teardown_visible_indicator()
            return
        helper = self._ensure_indicator()
        if helper is None:
            return
        helper.follow(self._current_button(), animate=animate)
        if not animate:
            helper.snap_to_selection()

    def _teardown_visible_indicator(self) -> None:
        helper = self._indicator
        if not _is_living(helper):
            return
        helper.set_motion_policy(self._motion_policy)


# ---------------------------------------------------------------------------
# Dynamic parameter form
# ---------------------------------------------------------------------------
_WINDOWS: tuple[str, ...] = ANALYSIS_WINDOW_CANDIDATES
_WEIGHTINGS: tuple[str, ...] = ("None", "A")
_BINARY_CHOICE_FIELDS = frozenset({
    "estimator", "nfft_mode", "weighting", "magnitude_scale",
    "frequency_scale", "phase_mode",
    # Time-domain binary editors share the same one-click SegmentedChoice
    # surface as FRF display toggles / 切片维度.
    "render_layout", "x_source", "x_origin",
})
_FRF_ESTIMATION_FIELDS = (
    "estimator", "window", "t_win_s", "overlap", "nfft_mode", "nfft",
    "align_then_compute",
)
_FRF_DISPLAY_FIELDS = (
    "magnitude_scale", "frequency_scale", "phase_mode",
    "coherence_threshold", "fade_low_coherence",
)


_RENDER_LAYOUT_NONE_HINT = (
    "每项单独输出时，图内布局不生效；合并图片后可设置。"
)
_FFT_T_WIN_SINGLE_FRAME_HINT = "单帧 FFT 不使用窗长设置"
_FFT_T_WIN_FIXED_NFFT_HINT = "固定 NFFT 时，窗长由 NFFT 与采样率决定"


# Per-method visible field set, taken verbatim from spec §3.3 minus the
# removed ``order_rpm`` column. FFT hides ordinary ``overlap``; get_params
# still emits the hidden widget value for payload compatibility.
_METHOD_FIELDS: dict[str, tuple[str, ...]] = {
    "time": (
        "render_grouping_cards", "render_layout", "x_source", "x_channel",
        "x_origin",
    ),
    "fft": (
        "window", "nfft_mode", "nfft", "t_win_s",
        "avg_mode", "avg_overlap", "amplitude_definition", "weighting",
    ),
    "fft_time": (
        "window", "nfft_mode", "nfft", "t_win_s", "overlap",
        "weighting",
    ),
    "frf": (
        "estimator", "window", "t_win_s", "overlap",
        "nfft_mode", "nfft", "align_then_compute", "magnitude_scale",
        "frequency_scale", "phase_mode", "coherence_threshold",
        "fade_low_coherence",
    ),
    "order_time": (
        "window", "nfft_mode", "nfft", "max_order", "order_res", "time_res",
        "samples_per_rev", "weighting",
    ),
}


def _set_form_row_visible(form, field_widget: QWidget, visible: bool) -> None:
    """Show or hide both halves of one Qt 5 form row."""
    setter = getattr(form, "set_field_visible", None)
    if callable(setter):
        setter(field_widget, visible)
        return
    field_widget.setVisible(visible)
    label = form.labelForField(field_widget)
    if label is not None:
        label.setVisible(visible)


class _GroupingCard(QPushButton):
    """Self-painted semantic preview for one time-render grouping mode."""

    _COLORS = ("#1769e0", "#0ea5a4", "#f97316", "#8b5cf6")

    def __init__(self, label: str, mode: str, parent=None) -> None:
        super().__init__(label, parent)
        self._mode = mode
        self._title = label.splitlines()[0]
        self._source_count = 0
        self._signal_count = 0
        self._planned_count = None
        self._count_status = "legacy"
        self._images_enabled = True
        self._show_explanation = True
        self.setCheckable(True)
        self.setObjectName("BatchGroupingCard")
        self.setMinimumHeight(132)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)

    def set_counts(self, source_count: int, signal_count: int) -> None:
        self._source_count = max(0, int(source_count))
        self._signal_count = max(0, int(signal_count))
        self._planned_count = None
        self._count_status = "legacy"
        self._images_enabled = True
        self.update()

    def apply_planned(
        self,
        *,
        status: str,
        count: int | None,
        images_enabled: bool,
    ) -> None:
        self._count_status = str(status or "ready")
        self._planned_count = None if count is None else max(0, int(count))
        self._images_enabled = bool(images_enabled)
        self.update()

    def set_title(self, text: str) -> None:
        self.setText(str(text))
        self._title = str(text).splitlines()[0]
        self.update()

    def set_compact_mode(self, compact: bool) -> None:
        self._show_explanation = not bool(compact)
        self.setMinimumHeight(112 if compact else 132)
        self.updateGeometry()
        self.update()

    def formula_text(self) -> str:
        if self._count_status in {"pending", "failed", "incomplete"}:
            return "待确定"
        if self._planned_count is not None:
            count = self._planned_count
            if not self._images_enabled:
                return f"分组示意 {count} · 0 张实际图片"
            if self._mode == "none":
                return f"{count} 项 → {count} 张"
            if self._mode == "source":
                return f"{count} 个数据源 → {count} 张"
            return f"{count} 个信号 → {count} 张"
        sources = self._source_count
        signals = self._signal_count
        if self._mode == "none":
            return f"{sources} × {signals} → {sources * signals} 张"
        if self._mode == "source":
            return f"{sources} 个数据源 → {sources} 张"
        return f"{signals} 个信号 → {signals} 张"

    def explanation_text(self) -> str:
        if self._mode == "none":
            return "每张：1 个数据源 + 1 个信号"
        if self._mode == "source":
            return "固定 F1，合并 S1 / S2 / S3"
        return "固定 S1，对比 F1 / F2 / F3"

    def wave_semantics(self) -> str:
        return {
            "none": "source-signal-pairs",
            "source": "fixed-source-vary-signal",
            "channel": "fixed-signal-vary-source",
        }[self._mode]

    def preview_row_labels(self) -> tuple[str, ...]:
        """Return the split-screen row identities shown in the mini chart."""
        return {
            "none": (),
            # One data-source page keeps its different signal categories apart.
            "source": ("S1", "S2", "S3"),
            # One signal page compares that signal across data sources.
            "channel": ("F1", "F2", "F3"),
        }[self._mode]

    @staticmethod
    def _wave_path(rect: QRectF, phase: float = 0.0, offset: float = 0.0) -> QPainterPath:
        path = QPainterPath()
        for index in range(25):
            ratio = index / 24.0
            x = rect.left() + ratio * rect.width()
            y = (
                rect.center().y() + offset
                + math.sin(ratio * math.pi * 4.0 + phase) * rect.height() * 0.24
                + math.sin(ratio * math.pi * 9.0 + phase * 0.7) * rect.height() * 0.08
            )
            if index == 0:
                path.moveTo(QPointF(x, y))
            else:
                path.lineTo(QPointF(x, y))
        return path

    @staticmethod
    def _step_path(rect: QRectF) -> QPainterPath:
        """A deliberately non-sinusoidal signal category for the source card."""
        points = (
            (0.00, 0.68), (0.24, 0.68), (0.24, 0.24), (0.44, 0.24),
            (0.44, 0.68), (0.69, 0.68), (0.69, 0.24), (0.87, 0.24),
            (0.87, 0.68), (1.00, 0.68),
        )
        path = QPainterPath()
        for index, (x_ratio, y_ratio) in enumerate(points):
            point = QPointF(
                rect.left() + x_ratio * rect.width(),
                rect.top() + y_ratio * rect.height(),
            )
            if index == 0:
                path.moveTo(point)
            else:
                path.lineTo(point)
        return path

    @staticmethod
    def _vibration_path(rect: QRectF) -> QPainterPath:
        """A dense vibration trace, distinct from the smooth and step lanes."""
        path = QPainterPath()
        for index in range(33):
            ratio = index / 32.0
            x = rect.left() + ratio * rect.width()
            y = (
                rect.center().y()
                + math.sin(ratio * math.tau * 11.0) * rect.height() * 0.30
            )
            if index == 0:
                path.moveTo(QPointF(x, y))
            else:
                path.lineTo(QPointF(x, y))
        return path

    def changeEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().changeEvent(event)
        if event.type() == QEvent.EnabledChange:
            self.update()

    def _category_hex(self, index: int) -> str:
        return painted_semantic_hex(self._COLORS[index], enabled=self.isEnabled())

    def _draw_frame(self, painter: QPainter, rect: QRectF) -> None:
        painter.setPen(QPen(QColor(BATCH_COLORS["BATCH_GROUPING_PREVIEW_EDGE"]), 1))
        painter.setBrush(QColor(BATCH_COLORS["BATCH_GROUPING_PREVIEW_BG"]))
        painter.drawRoundedRect(rect, 2, 2)
        painter.setPen(QPen(QColor(BATCH_COLORS["BATCH_GROUPING_PREVIEW_DIVIDER"]), 1))
        painter.drawLine(
            QPointF(rect.left() + 4, rect.center().y()),
            QPointF(rect.right() - 4, rect.center().y()),
        )

    def _draw_wave_preview(self, painter: QPainter, rect: QRectF) -> None:
        enabled = self.isEnabled()
        if self._mode == "none":
            gap = 4.0
            cell_w = (rect.width() - gap) / 2.0
            cell_h = (rect.height() - gap) / 2.0
            for index in range(4):
                row, column = divmod(index, 2)
                cell = QRectF(
                    rect.left() + column * (cell_w + gap),
                    rect.top() + row * (cell_h + gap), cell_w, cell_h,
                )
                self._draw_frame(painter, cell)
                painter.setPen(QPen(QColor(self._category_hex(index)), 1.5))
                painter.drawPath(self._wave_path(cell.adjusted(4, 3, -4, -3), index * 0.7))
            return

        self._draw_frame(painter, rect)
        painter.setFont(QFont(self.font().family(), 6, QFont.Bold))
        tag = "F1" if self._mode == "source" else "S1"
        painter.setPen(QPen(QColor(painted_semantic_hex(BATCH_COLORS["BATCH_GROUPING_PREVIEW_TAG_EDGE"], enabled=enabled)), 1))
        painter.setBrush(QColor(painted_semantic_hex(BATCH_COLORS["BATCH_GROUPING_PREVIEW_TAG_BG"], enabled=enabled)))
        tag_rect = QRectF(rect.left() + 4, rect.top() + 4, 19, 11)
        painter.drawRoundedRect(tag_rect, 2, 2)
        painter.setPen(QColor(painted_state_hex(
            enabled=enabled,
            checked=False,
            accent=painted_grouping_title(),
            idle=painted_grouping_title(),
            disabled_idle=CONTROL_COLORS["CONTROL_TEXT_MUTED"],
        )))
        painter.drawText(tag_rect, Qt.AlignCenter, tag)

        rows_top = rect.top() + 17
        row_height = (rect.bottom() - rows_top - 2) / 3.0
        # These lanes are strokes, not areas. QPainter fills a QPainterPath
        # with the current brush, so say so explicitly rather than relying on
        # whatever brush the frame or a legend dot happened to leave behind.
        painter.setBrush(Qt.NoBrush)
        if self._mode == "source":
            for index, label in enumerate(self.preview_row_labels()):
                if index:
                    painter.setPen(QPen(QColor(BATCH_COLORS["BATCH_GROUPING_PREVIEW_ROW_DIVIDER"]), 0.8, Qt.DotLine))
                    divider_y = rows_top + index * row_height
                    painter.drawLine(
                        QPointF(rect.left() + 4, divider_y),
                        QPointF(rect.right() - 4, divider_y),
                    )
                row_top = rows_top + index * row_height
                painter.setPen(QColor(BATCH_COLORS["BATCH_GROUPING_PREVIEW_ROW_LABEL"]))
                painter.drawText(
                    QRectF(rect.left() + 4, row_top, 14, row_height),
                    Qt.AlignLeft | Qt.AlignVCenter, label,
                )
                wave_rect = QRectF(
                    rect.left() + 18, row_top + 1, rect.width() - 23, row_height - 2,
                )
                painter.setPen(QPen(QColor(self._category_hex(index)), 1.45))
                if index == 0:
                    painter.drawPath(self._wave_path(wave_rect, 0.0))
                elif index == 1:
                    painter.drawPath(self._step_path(wave_rect))
                else:
                    painter.drawPath(self._vibration_path(wave_rect))
            return

        for index, label in enumerate(self.preview_row_labels()):
            legend_x = rect.right() - 51 + index * 17
            painter.setBrush(QColor(self._category_hex(index)))
            painter.setPen(Qt.NoPen)
            painter.drawEllipse(QPointF(legend_x, rect.top() + 9), 2, 2)
            painter.setPen(QColor(BATCH_COLORS["BATCH_GROUPING_PREVIEW_ROW_LABEL"]))
            painter.drawText(QRectF(legend_x + 3, rect.top() + 4, 15, 9), Qt.AlignLeft, label)
        # The legend dots above are filled, so drop their brush before stroking
        # the lanes; otherwise every lane is flooded with the last dot's colour.
        painter.setBrush(Qt.NoBrush)
        for index, _label in enumerate(self.preview_row_labels()):
            if index:
                painter.setPen(QPen(QColor(BATCH_COLORS["BATCH_GROUPING_PREVIEW_ROW_DIVIDER"]), 0.8, Qt.DotLine))
                divider_y = rows_top + index * row_height
                painter.drawLine(
                    QPointF(rect.left() + 4, divider_y),
                    QPointF(rect.right() - 4, divider_y),
                )
            wave_rect = QRectF(
                rect.left() + 5, rows_top + index * row_height + 1,
                rect.width() - 10, row_height - 2,
            )
            pen = QPen(QColor(self._category_hex(index)), 1.45)
            painter.setPen(pen)
            painter.drawPath(self._wave_path(wave_rect, index * 0.13))

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt override
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        option = QStyleOptionButton()
        option.initFrom(self)
        option.text = ""
        if self.isChecked():
            option.state |= QStyle.State_On
        self.style().drawControl(QStyle.CE_PushButton, option, painter, self)

        enabled = self.isEnabled()
        checked = self.isChecked()
        radio_ink = painted_state_hex(
            enabled=enabled,
            checked=checked,
            accent=painted_grouping_radio(),
            idle=BATCH_COLORS["BATCH_GROUPING_RADIO_IDLE"],
            disabled_checked=CONTROL_COLORS["CONTROL_ACCENT_LINE_SOFT"],
        )
        title_ink = painted_state_hex(
            enabled=enabled,
            checked=checked,
            accent=painted_grouping_title(),
            idle=BATCH_COLORS["BATCH_GROUPING_TITLE_IDLE"],
        )
        formula_ink = painted_state_hex(
            enabled=enabled,
            checked=True,
            accent=painted_grouping_title(),
            idle=painted_grouping_title(),
            disabled_checked=CONTROL_COLORS["CONTROL_TEXT_MUTED"],
            disabled_idle=CONTROL_COLORS["CONTROL_TEXT_MUTED"],
        )

        content = QRectF(self.rect()).adjusted(8, 7, -8, -7)
        radio_rect = QRectF(content.left(), content.top() + 1, 13, 13)
        painter.setBrush(QColor(BATCH_COLORS["BATCH_GROUPING_RADIO_BG"]))
        painter.setPen(QPen(QColor(radio_ink), 1))
        painter.drawEllipse(radio_rect)
        if checked:
            painter.setBrush(QColor(radio_ink))
            painter.setPen(Qt.NoPen)
            painter.drawEllipse(radio_rect.adjusted(3, 3, -3, -3))

        painter.setPen(QColor(title_ink))
        painter.setFont(QFont(self.font().family(), 9, QFont.Bold))
        painter.drawText(
            QRectF(content.left() + 18, content.top(), content.width() - 18, 16),
            Qt.AlignLeft | Qt.AlignVCenter, self._title,
        )

        wave_top = content.top() + 22
        wave_height = 52 if self._show_explanation else 47
        self._draw_wave_preview(
            painter, QRectF(content.left(), wave_top, content.width(), wave_height),
        )
        painter.setPen(QColor(formula_ink))
        painter.setFont(QFont("Menlo", 8, QFont.Bold))
        formula_top = wave_top + wave_height + 4
        painter.drawText(
            QRectF(content.left(), formula_top, content.width(), 14),
            Qt.AlignLeft | Qt.AlignVCenter, self.formula_text(),
        )
        if self._show_explanation:
            painter.setPen(QColor(CONTROL_COLORS["CONTROL_TEXT_MUTED"]))
            painter.setFont(QFont(self.font().family(), 7))
            painter.drawText(
                QRectF(content.left(), formula_top + 15, content.width(), 13),
                Qt.AlignLeft | Qt.AlignVCenter, self.explanation_text(),
            )
        painter.end()


class _GroupingCards(QWidget):
    changed = pyqtSignal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: dict[str, _GroupingCard] = {}
        for mode, label in (
            ("none", "每项单独\n每任务一张"),
            ("source", "按数据源\n每文件一张"),
            ("channel", "按信号\n每信号一张"),
        ):
            button = _GroupingCard(label, mode, self)
            button.clicked.connect(partial(self._set_mode_from_button, mode))
            self._group.addButton(button)
            layout.addWidget(button, 1)
            self._buttons[mode] = button
        self.set_mode("none", emit=False)

    def set_context(self, method: str) -> None:
        labels = (
            {
                "none": "每对一张",
                "source": "按来源叠加",
                "channel": "按输入/输出对叠加",
            }
            if str(method) == "frf"
            else {
                "none": "每项单独\n每任务一张",
                "source": "按数据源\n每文件一张",
                "channel": "按信号\n每信号一张",
            }
        )
        for mode, button in self._buttons.items():
            button.set_title(labels[mode])
            set_page_accent(button, method, "choice")

    def set_counts(self, source_count: int, signal_count: int) -> None:
        for button in self._buttons.values():
            button.set_counts(source_count, signal_count)

    def apply_snapshot(self, snapshot) -> None:
        groups = dict(getattr(snapshot, "groups_by_mode", {}) or {})
        status = str(getattr(snapshot, "status", "ready") or "ready")
        images_enabled = bool(getattr(snapshot, "images_enabled", True))
        for mode, button in self._buttons.items():
            count = groups.get(mode)
            button.apply_planned(
                status=status,
                count=None if count is None else int(count),
                images_enabled=images_enabled,
            )

    def set_compact_mode(self, compact: bool) -> None:
        for button in self._buttons.values():
            button.set_compact_mode(compact)

    def _set_mode_from_button(self, mode, _checked=False):
        self.set_mode(mode)

    def set_mode(self, mode: str, *, emit: bool = True) -> None:
        if mode not in self._buttons:
            mode = "none"
        self._buttons[mode].setChecked(True)
        if emit:
            self.changed.emit(mode)

    def mode(self) -> str:
        return next(
            (mode for mode, button in self._buttons.items() if button.isChecked()),
            "none",
        )


class _GridFormAdapter:
    """Compatibility view over the two-column parameter layout.

    Historical tests and a few dependency-visibility helpers use the small
    QFormLayout inspection surface (`rowCount`, `indexOf`, `labelForField`).
    The visible renderer is now a QGridLayout, but keeping this adapter avoids
    coupling parameter semantics to the geometry migration.
    """

    def __init__(self, owner: "DynamicParamForm") -> None:
        self._owner = owner

    def rowCount(self) -> int:  # noqa: N802 - Qt-compatible surface
        return len(self._owner._active_fields)

    def indexOf(self, widget: QWidget) -> int:  # noqa: N802
        name = self._owner._name_by_widget.get(widget)
        try:
            return self._owner._active_fields.index(name)
        except (ValueError, TypeError):
            return -1

    def labelForField(self, widget: QWidget):  # noqa: N802
        name = self._owner._name_by_widget.get(widget)
        return self._owner._field_labels.get(name)

    def set_field_visible(self, widget: QWidget, visible: bool) -> None:
        name = self._owner._name_by_widget.get(widget)
        host = self._owner._field_hosts.get(name)
        if host is not None:
            host.setVisible(bool(visible))
        visible_widget = self._owner._visible_widgets.get(name, widget)
        if visible_widget is not widget:
            # SegmentedChoice (and other hosts) own the painted surface; the
            # bound combo must stay hidden even while the row is shown.
            widget.hide()
            visible_widget.setVisible(bool(visible))
        else:
            widget.setVisible(bool(visible))
        label = self._owner._field_labels.get(name)
        if label is not None:
            label.setVisible(bool(visible))


class DynamicParamForm(QWidget):
    """Two-column parameter grid whose fields swap per analysis method."""

    paramsChanged = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(10)
        self._grid.setVerticalSpacing(8)
        self._grid.setColumnStretch(0, 1)
        self._grid.setColumnStretch(1, 1)
        self._active_fields: list[str] = []
        self._name_by_widget: dict[QWidget, str] = {}
        self._field_hosts: dict[str, QWidget] = {}
        self._field_labels: dict[str, QLabel] = {}
        self._form = _GridFormAdapter(self)
        self._frf_estimation_title = QLabel("FRF 估计参数", self)
        self._frf_estimation_title.setObjectName("BatchParamColumnTitle")
        self._frf_display_title = QLabel("显示设置", self)
        self._frf_display_title.setObjectName("BatchParamColumnTitle")

        # rpm_factor is owned by InputPanel (Wave 2 Task 5) — no entry
        # here on purpose; if a future preset injects an unmapped key it
        # would surface as a KeyError rather than silently rendering as
        # an extra row.
        self._labels: dict[str, str] = {
            "window": "窗函数",
            "estimator": "估计器",
            "magnitude_scale": "幅值",
            "frequency_scale": "频率轴",
            "phase_mode": "相位",
            "coherence_threshold": "相干阈值",
            "fade_low_coherence": "低相干淡化",
            "align_then_compute": "对齐后计算",
            "nfft_mode": "NFFT 模式",
            "nfft": "NFFT",
            "t_win_s": "窗长",
            "max_order": "最大阶次",
            "order_res": "阶次分辨率",
            "time_res": "时间分辨率",
            "overlap": "重叠率",
            "weighting": "频率加权",
            "avg_mode": "平均模式",
            "avg_overlap": "平均重叠",
            "amplitude_definition": "幅值定义",
            "samples_per_rev": "每转样本",
            "render_grouping_cards": "图片分组",
            "render_layout": "图内布局",
            "x_source": "X 轴来源",
            "x_channel": "X 通道",
            "x_origin": "时间原点",
        }

        self._widgets: dict[str, QWidget] = {}

        self._w_estimator = QComboBox(self)
        self._w_estimator.addItem("H1", "h1")
        self._w_estimator.addItem("H2", "h2")
        self._w_estimator.setItemData(
            0, "H1：适合输出端噪声主导的测量（Pxy / Pxx）。", Qt.ToolTipRole,
        )
        self._w_estimator.setItemData(
            1, "H2：适合输入端噪声主导的测量（Pyy / conj(Pxy)）。", Qt.ToolTipRole,
        )
        self._w_estimator.currentIndexChanged.connect(self.paramsChanged)
        self._widgets["estimator"] = self._w_estimator

        # window — QComboBox
        self._w_window = QComboBox(self)
        self._w_window.addItems(_WINDOWS)
        self._w_window.currentIndexChanged.connect(self.paramsChanged)
        self._widgets["window"] = self._w_window

        self._w_nfft_mode = QComboBox(self)
        self._w_nfft_mode.addItem("Auto", "auto")
        self._w_nfft_mode.addItem("Fixed", "fixed")
        self._w_nfft_mode.currentIndexChanged.connect(self._sync_nfft_mode)
        self._w_nfft_mode.currentIndexChanged.connect(self.paramsChanged)
        self._widgets["nfft_mode"] = self._w_nfft_mode

        # weighting — mirrors the single-analysis contextual panels.
        self._w_weighting = QComboBox(self)
        self._w_weighting.addItems(_WEIGHTINGS)
        self._w_weighting.setToolTip(
            "A 计权（IEC 61672）：相对加权频谱，非绝对 dB SPL"
        )
        self._w_weighting.currentIndexChanged.connect(self.paramsChanged)
        self._widgets["weighting"] = self._w_weighting

        # nfft — QSpinBox
        self._w_nfft = no_buttons(QSpinBox(self))
        self._w_nfft.setRange(64, 1 << 20)
        self._w_nfft.setValue(1024)
        self._w_nfft.valueChanged.connect(self.paramsChanged)
        self._widgets["nfft"] = self._w_nfft

        self._w_magnitude_scale = QComboBox(self)
        self._w_magnitude_scale.addItem("dB", "db")
        self._w_magnitude_scale.addItem("线性", "linear")
        self._w_magnitude_scale.currentIndexChanged.connect(self.paramsChanged)
        self._widgets["magnitude_scale"] = self._w_magnitude_scale

        self._w_frequency_scale = QComboBox(self)
        self._w_frequency_scale.addItem("对数", "log")
        self._w_frequency_scale.addItem("线性", "linear")
        self._w_frequency_scale.currentIndexChanged.connect(self.paramsChanged)
        self._widgets["frequency_scale"] = self._w_frequency_scale

        self._w_phase_mode = QComboBox(self)
        self._w_phase_mode.addItem("展开", "unwrapped")
        self._w_phase_mode.addItem("包裹", "wrapped")
        self._w_phase_mode.currentIndexChanged.connect(self.paramsChanged)
        self._widgets["phase_mode"] = self._w_phase_mode

        self._w_coherence_threshold = no_buttons(CompactDoubleSpinBox(self))
        self._w_coherence_threshold.setRange(0.0, 1.0)
        self._w_coherence_threshold.setDecimals(2)
        self._w_coherence_threshold.setSingleStep(0.05)
        self._w_coherence_threshold.setValue(DEFAULT_COHERENCE_THRESHOLD)
        self._w_coherence_threshold.valueChanged.connect(self.paramsChanged)
        self._widgets["coherence_threshold"] = self._w_coherence_threshold

        self._w_fade_low_coherence = PillSwitch(
            self,
            object_name="batchFrfFadeToggle",
            accessible_name="低相干淡化",
        )
        self._w_fade_low_coherence.setChecked(True)
        self._w_fade_low_coherence.toggled.connect(self.paramsChanged)
        self._widgets["fade_low_coherence"] = self._w_fade_low_coherence

        self._w_align_then_compute = QCheckBox("整数倍降到较慢采样率", self)
        self._w_align_then_compute.setObjectName("batchFrfAlignThenCompute")
        self._w_align_then_compute.setToolTip(
            "默认不跨采样率计算。勾选后，同一起点的整数倍才会抗混叠对齐；"
            "非整数比和分数延时仍然不计算。"
        )
        self._w_align_then_compute.toggled.connect(self.paramsChanged)
        self._widgets["align_then_compute"] = self._w_align_then_compute

        self._w_t_win_s = no_buttons(CompactDoubleSpinBox(self))
        self._w_t_win_s.setRange(0.001, 3600.0)
        self._w_t_win_s.setDecimals(3)
        self._w_t_win_s.setValue(DEFAULT_FFT_T_WIN_S)
        self._w_t_win_s.setSuffix(" s")
        self._w_t_win_s.valueChanged.connect(self.paramsChanged)
        self._widgets["t_win_s"] = self._w_t_win_s

        # max_order
        self._w_max_order = no_buttons(CompactDoubleSpinBox(self))
        self._w_max_order.setRange(0.0, 1000.0)
        self._w_max_order.setDecimals(2)
        self._w_max_order.setValue(20.0)
        self._w_max_order.valueChanged.connect(self.paramsChanged)
        self._widgets["max_order"] = self._w_max_order

        # order_res
        self._w_order_res = no_buttons(CompactDoubleSpinBox(self))
        self._w_order_res.setRange(0.001, 100.0)
        self._w_order_res.setDecimals(3)
        self._w_order_res.setValue(0.05)
        self._w_order_res.valueChanged.connect(self.paramsChanged)
        self._widgets["order_res"] = self._w_order_res

        # time_res
        self._w_time_res = no_buttons(CompactDoubleSpinBox(self))
        self._w_time_res.setRange(0.001, 100.0)
        self._w_time_res.setDecimals(3)
        self._w_time_res.setValue(0.1)
        self._w_time_res.valueChanged.connect(self.paramsChanged)
        self._widgets["time_res"] = self._w_time_res

        # overlap — QDoubleSpinBox 0..0.95
        self._w_overlap = no_buttons(CompactDoubleSpinBox(self))
        self._w_overlap.setRange(0.0, 0.95)
        self._w_overlap.setSingleStep(0.05)
        self._w_overlap.setDecimals(2)
        self._w_overlap.setValue(0.5)
        self._w_overlap.valueChanged.connect(self.paramsChanged)
        self._widgets["overlap"] = self._w_overlap

        self._w_avg_mode = QComboBox(self)
        self._w_avg_mode.addItems(["单帧", "线性平均", "峰值保持"])
        self._w_avg_mode.currentTextChanged.connect(self._sync_avg_mode)
        self._w_avg_mode.currentTextChanged.connect(self.paramsChanged)
        self._widgets["avg_mode"] = self._w_avg_mode

        self._w_avg_overlap = no_buttons(QSpinBox(self))
        self._w_avg_overlap.setRange(0, 95)
        self._w_avg_overlap.setValue(50)
        self._w_avg_overlap.setSuffix(" %")
        self._w_avg_overlap.valueChanged.connect(self.paramsChanged)
        self._widgets["avg_overlap"] = self._w_avg_overlap

        self._w_amplitude_definition = QComboBox(self)
        self._w_amplitude_definition.addItem("算法默认", "native")
        self._w_amplitude_definition.addItem("Peak", "peak")
        self._w_amplitude_definition.addItem("RMS", "rms")
        self._w_amplitude_definition.currentIndexChanged.connect(self.paramsChanged)
        self._widgets["amplitude_definition"] = self._w_amplitude_definition

        self._w_samples_per_rev = no_buttons(QSpinBox(self))
        self._w_samples_per_rev.setRange(2, 1 << 20)
        self._w_samples_per_rev.setValue(256)
        self._w_samples_per_rev.valueChanged.connect(self.paramsChanged)
        self._widgets["samples_per_rev"] = self._w_samples_per_rev

        self._w_render_group_by = QComboBox(self)
        self._w_render_group_by.setProperty("popupValueOnly", True)
        self._w_render_group_by.addItem("每任务", "none")
        self._w_render_group_by.addItem("按数据源", "source")
        self._w_render_group_by.addItem("按通道", "channel")
        self._w_render_group_by.currentIndexChanged.connect(
            self._sync_render_group_by
        )
        self._w_render_group_by.currentIndexChanged.connect(self.paramsChanged)
        self._grouping_cards = _GroupingCards(self)
        self._grouping_cards.changed.connect(self._on_grouping_card_changed)
        self._widgets["render_grouping_cards"] = self._grouping_cards

        self._w_render_layout = QComboBox(self)
        self._w_render_layout.addItem("叠加", "overlay")
        self._w_render_layout.addItem("分屏", "subplot")
        self._w_render_layout.currentIndexChanged.connect(self.paramsChanged)
        self._widgets["render_layout"] = self._w_render_layout

        self._w_x_source = QComboBox(self)
        self._w_x_source.addItem("时间", "time")
        self._w_x_source.addItem("通道", "channel")
        self._w_x_source.currentIndexChanged.connect(self._sync_x_source)
        self._w_x_source.currentIndexChanged.connect(self.paramsChanged)
        self._widgets["x_source"] = self._w_x_source

        self._w_x_channel = QComboBox(self)
        self._w_x_channel.addItem("请选择", "")
        self._w_x_channel.currentIndexChanged.connect(
            self._on_x_channel_changed
        )
        self._widgets["x_channel"] = self._w_x_channel
        self._x_channel_candidates_initialized = False
        self._pending_x_channel = ""
        self._x_channel_validation = ""

        self._w_x_origin = QComboBox(self)
        self._w_x_origin.addItem("从零开始", "zero")
        self._w_x_origin.addItem("绝对时间", "absolute")
        self._w_x_origin.currentIndexChanged.connect(self.paramsChanged)
        self._widgets["x_origin"] = self._w_x_origin

        for combo in (
            self._w_render_group_by,
            self._w_render_layout,
            self._w_x_source,
            self._w_x_channel,
            self._w_x_origin,
        ):
            combo.setMinimumWidth(0)
            combo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        # Compatibility value holder only.  The three semantic waveform
        # cards are the sole visible editor for render_group_by; leaving this
        # unparented-to-layout combo visible makes Qt place it at (0, 0),
        # where it overlaps the first spectral parameter label.
        self._w_render_group_by.hide()

        self._choice_widgets: dict[str, SegmentedChoice] = {}
        self._visible_widgets: dict[str, QWidget] = {}
        self._name_by_widget = {
            widget: name for name, widget in self._widgets.items()
        }
        for name, widget in self._widgets.items():
            host = QWidget(self)
            host.setObjectName("BatchParamCell")
            host.setMinimumWidth(0)
            host.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Minimum)
            cell = QVBoxLayout(host)
            cell.setContentsMargins(0, 0, 0, 0)
            cell.setSpacing(4)
            label = QLabel(self._labels[name], host)
            label.setObjectName("BatchParamLabel")
            label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
            cell.addWidget(label)
            if name in _BINARY_CHOICE_FIELDS:
                widget.setProperty("popupValueOnly", True)
                choice = SegmentedChoice(host)
                if name == "phase_mode":
                    choice.bind(widget, labels=("展开", "±180°"))
                else:
                    choice.bind(widget)
                choice.set_motion_policy(POLICY_LIGHT)
                choice.setMinimumWidth(0)
                choice.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
                self._choice_widgets[name] = choice
                setattr(self, f"_choice_{name}", choice)
                visible_widget = choice
            elif name == "fade_low_coherence":
                # Keep the 44×24 switch centred on the shared 32px field
                # track, so its left edge and row rhythm match the
                # single-analysis FRF display controls.
                switch_host = QWidget(host)
                switch_host.setObjectName("BatchFrfSwitchField")
                switch_host.setFixedHeight(32)
                switch_lay = QHBoxLayout(switch_host)
                switch_lay.setContentsMargins(0, 0, 0, 0)
                switch_lay.addWidget(widget, 0, Qt.AlignLeft | Qt.AlignVCenter)
                switch_lay.addStretch(1)
                visible_widget = switch_host
            else:
                widget.setParent(host)
                visible_widget = widget
            cell.addWidget(visible_widget)
            self._visible_widgets[name] = visible_widget
            self._field_hosts[name] = host
            self._field_labels[name] = label

        # Track current method so set_method works idempotently.
        self._current = "fft"
        self._render_for("fft")
        self._sync_nfft_mode()
        self._sync_avg_mode()
        self._sync_render_group_by()
        self._sync_x_source()

    # ------------------------------------------------------------------
    def set_method(self, method: str, *, emit: bool = True) -> None:
        if method not in _METHOD_FIELDS:
            return
        self._current = method
        self._configure_nfft_mode_for_method(method)
        self._grouping_cards.set_context(method)
        self._render_for(method)
        if emit:
            # Init-sync per the conditional-visibility-init-sync lesson: do
            # not rely on a downstream signal to seed visible state; emit
            # once for direct form users.  The AnalysisPanel method-change
            # transaction emits its completed method state instead.
            self.paramsChanged.emit()

    def set_grouping_counts(self, *, source_count: int, signal_count: int) -> None:
        self._grouping_cards.set_counts(source_count, signal_count)

    def set_grouping_snapshot(self, snapshot) -> None:
        self._grouping_cards.apply_snapshot(snapshot)

    def set_compact_mode(self, compact: bool) -> None:
        self._grouping_cards.set_compact_mode(compact)

    def visible_field_names(self) -> set[str]:
        out: set[str] = set()
        for name, w in self._widgets.items():
            if not self._field_hosts[name].isHidden() and self._form.indexOf(w) >= 0:
                out.add(name)
        return out

    def _sync_nfft_mode(self, *_args) -> None:
        self._sync_fft_field_applicability()

    def _sync_avg_mode(self, *_args) -> None:
        self._sync_fft_field_applicability()

    def _sync_fft_field_applicability(self) -> None:
        """Project NFFT / window-length / avg-overlap from current modes."""
        nfft_fixed = self._w_nfft_mode.currentData() in {"fixed", "manual"}
        self._w_nfft.setEnabled(nfft_fixed)
        single_frame = self._w_avg_mode.currentText() == "单帧"
        t_win_label = self._field_labels.get("t_win_s")
        if getattr(self, "_current", None) == "fft":
            t_win_enabled = (not single_frame) and (not nfft_fixed)
            if single_frame:
                tip = _FFT_T_WIN_SINGLE_FRAME_HINT
            elif nfft_fixed:
                tip = _FFT_T_WIN_FIXED_NFFT_HINT
            else:
                tip = ""
            self._w_t_win_s.setEnabled(t_win_enabled)
            if t_win_label is not None:
                t_win_label.setToolTip(tip)
            self._w_avg_overlap.setEnabled(not single_frame)
            return
        self._w_t_win_s.setEnabled(True)
        if t_win_label is not None:
            t_win_label.setToolTip("")
        self._w_avg_overlap.setEnabled(not single_frame)

    def _configure_nfft_mode_for_method(self, method: str) -> None:
        current = str(self._w_nfft_mode.currentData() or "auto")
        manual = current in {"fixed", "manual"}
        previous = self._w_nfft_mode.blockSignals(True)
        try:
            self._w_nfft_mode.clear()
            self._w_nfft_mode.addItem("自动" if method == "frf" else "Auto", "auto")
            self._w_nfft_mode.addItem(
                "手动" if method == "frf" else "Fixed",
                "manual" if method == "frf" else "fixed",
            )
            self._w_nfft_mode.setCurrentIndex(1 if manual else 0)
        finally:
            self._w_nfft_mode.blockSignals(previous)
        self._choice_nfft_mode.refresh_from_bound_combo()
        self._sync_nfft_mode()

    def _sync_render_group_by(self, *_args) -> None:
        self._grouping_cards.set_mode(
            str(self._w_render_group_by.currentData() or "none"), emit=False,
        )
        enabled = self._w_render_group_by.currentData() != "none"
        self._w_render_layout.setEnabled(enabled)
        choice = self._choice_widgets.get("render_layout")
        if choice is not None:
            choice.setEnabled(enabled)
        label = self._field_labels.get("render_layout")
        if label is not None:
            label.setToolTip("" if enabled else _RENDER_LAYOUT_NONE_HINT)

    def _on_grouping_card_changed(self, mode: str) -> None:
        index = self._w_render_group_by.findData(str(mode))
        if index >= 0:
            self._w_render_group_by.setCurrentIndex(index)

    def _sync_x_source(self, *_args) -> None:
        if self._current != "time":
            _set_form_row_visible(self._form, self._w_x_channel, False)
            _set_form_row_visible(self._form, self._w_x_origin, False)
            return
        use_channel = self._w_x_source.currentData() == "channel"
        _set_form_row_visible(self._form, self._w_x_channel, use_channel)
        _set_form_row_visible(self._form, self._w_x_origin, not use_channel)

    def _on_x_channel_changed(self, *_args) -> None:
        selected = str(self._w_x_channel.currentData() or "")
        if selected:
            self._pending_x_channel = selected
            self._x_channel_validation = ""
        else:
            self._pending_x_channel = ""
            if (
                self._current == "time"
                and self._w_x_source.currentData() == "channel"
            ):
                self._x_channel_validation = "请选择 X 通道"
        self.paramsChanged.emit()

    def x_channel_validation_message(self) -> str:
        return self._x_channel_validation

    def set_x_channel_candidates(
        self,
        common: Sequence[str],
        partial: Mapping[str, str],
        *,
        partial_selectable: Sequence[str] = (),
    ) -> None:
        """Replace the X-channel universe and enable eligible partial rows."""
        selected = str(
            self._w_x_channel.currentData() or self._pending_x_channel or ""
        )
        common_names = tuple(dict.fromkeys(
            str(name) for name in common if str(name)
        ))
        selectable_partial_names = frozenset(
            str(name) for name in partial_selectable if str(name)
        )
        partial_items = tuple(
            (str(name), str(suffix))
            for name, suffix in partial.items()
            if str(name) and str(name) not in common_names
        )
        valid_names = frozenset(common_names) | {
            name for name, _suffix in partial_items
            if name in selectable_partial_names
        }

        previous = self._w_x_channel.blockSignals(True)
        try:
            self._w_x_channel.clear()
            self._w_x_channel.addItem("请选择", "")
            for name in common_names:
                self._w_x_channel.addItem(name, name)
            for name, suffix in partial_items:
                self._w_x_channel.addItem(f"{name} {suffix}".strip(), name)
                item = self._w_x_channel.model().item(
                    self._w_x_channel.count() - 1
                )
                if item is not None and name not in selectable_partial_names:
                    item.setEnabled(False)

            index = self._w_x_channel.findData(selected)
            valid = bool(selected) and selected in valid_names
            self._w_x_channel.setCurrentIndex(index if valid else 0)
        finally:
            self._w_x_channel.blockSignals(previous)

        self._x_channel_candidates_initialized = True
        if selected and not valid:
            self._pending_x_channel = ""
            self._x_channel_validation = (
                f"X 通道 {selected} 不是所有已加载数据源的共同通道"
            )
            self.paramsChanged.emit()
        elif valid:
            self._pending_x_channel = selected
            self._x_channel_validation = ""

    def get_params(self) -> dict:
        if self._current == "time":
            params: dict = {}
            group_by = str(self._w_render_group_by.currentData() or "none")
            if group_by != "none":
                params["render_group_by"] = group_by
                layout = str(self._w_render_layout.currentData() or "overlay")
                if layout != "overlay":
                    params["render_layout"] = layout
            x_source = str(self._w_x_source.currentData() or "time")
            if x_source != "time":
                params["x_source"] = x_source
                channel = str(
                    self._w_x_channel.currentData()
                    or self._pending_x_channel
                    or ""
                )
                if channel:
                    params["x_channel"] = channel
            else:
                origin = str(self._w_x_origin.currentData() or "zero")
                if origin != "zero":
                    params["x_origin"] = origin
            return params
        params: dict = {}
        if "estimator" in self.visible_field_names():
            params["estimator"] = str(self._w_estimator.currentData() or "h1")
        if "window" in self.visible_field_names():
            params["window"] = self._w_window.currentText()
        if "nfft" in self.visible_field_names():
            mode = str(self._w_nfft_mode.currentData() or "auto")
            params["nfft_mode"] = mode
            params["nfft"] = (
                int(self._w_nfft.value()) if mode in {"fixed", "manual"} else None
            )
        if "t_win_s" in self.visible_field_names():
            params["t_win_s"] = float(self._w_t_win_s.value())
        if "max_order" in self.visible_field_names():
            params["max_order"] = float(self._w_max_order.value())
        if "order_res" in self.visible_field_names():
            params["order_res"] = float(self._w_order_res.value())
        if "time_res" in self.visible_field_names():
            params["time_res"] = float(self._w_time_res.value())
        if self._current == "fft" or "overlap" in self.visible_field_names():
            # FFT hides ordinary overlap in the form; the widget value still
            # round-trips so old payloads and effective_facts stay compatible.
            params["overlap"] = float(self._w_overlap.value())
        if "weighting" in self.visible_field_names():
            params["weighting"] = self._w_weighting.currentText()
        if "avg_mode" in self.visible_field_names():
            params["avg_mode"] = self._w_avg_mode.currentText()
        if "avg_overlap" in self.visible_field_names():
            params["avg_overlap"] = int(self._w_avg_overlap.value())
        if "amplitude_definition" in self.visible_field_names():
            params["amplitude_definition"] = str(
                self._w_amplitude_definition.currentData() or "native"
            )
        if "samples_per_rev" in self.visible_field_names():
            params["samples_per_rev"] = int(self._w_samples_per_rev.value())
        if "magnitude_scale" in self.visible_field_names():
            params["magnitude_scale"] = str(
                self._w_magnitude_scale.currentData() or "db"
            )
        if "frequency_scale" in self.visible_field_names():
            params["frequency_scale"] = str(
                self._w_frequency_scale.currentData() or "log"
            )
        if "phase_mode" in self.visible_field_names():
            params["phase_mode"] = str(
                self._w_phase_mode.currentData() or "unwrapped"
            )
        if "coherence_threshold" in self.visible_field_names():
            params["coherence_threshold"] = float(
                self._w_coherence_threshold.value()
            )
        if "fade_low_coherence" in self.visible_field_names():
            params["fade_low_coherence"] = bool(
                self._w_fade_low_coherence.isChecked()
            )
        if (
            "align_then_compute" in self.visible_field_names()
            and self._w_align_then_compute.isChecked()
        ):
            params["align_then_compute"] = True
        return params

    def apply_params(self, params: dict) -> None:
        if not params:
            return
        for key, combo in (
            ("estimator", self._w_estimator),
            ("magnitude_scale", self._w_magnitude_scale),
            ("frequency_scale", self._w_frequency_scale),
            ("phase_mode", self._w_phase_mode),
        ):
            if key in params:
                index = combo.findData(str(params[key]).lower())
                if index >= 0:
                    combo.setCurrentIndex(index)
        for key, combo in (
            ("render_group_by", self._w_render_group_by),
            ("render_layout", self._w_render_layout),
            ("x_source", self._w_x_source),
            ("x_origin", self._w_x_origin),
        ):
            if key in params:
                index = combo.findData(str(params[key]))
                if index >= 0:
                    combo.setCurrentIndex(index)
        if "x_channel" in params:
            channel = str(params.get("x_channel") or "")
            index = self._w_x_channel.findData(channel)
            item = self._w_x_channel.model().item(index) if index >= 0 else None
            if index >= 0 and item is not None and item.isEnabled():
                self._w_x_channel.setCurrentIndex(index)
                self._pending_x_channel = channel
                self._x_channel_validation = ""
            elif channel and not self._x_channel_candidates_initialized:
                self._pending_x_channel = channel
            elif channel:
                self._pending_x_channel = ""
                self._x_channel_validation = (
                    f"X 通道 {channel} 不是所有已加载数据源的共同通道"
                )
        # window (string)
        if "window" in params:
            txt = str(params["window"])
            idx = self._w_window.findText(txt)
            if idx >= 0:
                self._w_window.setCurrentIndex(idx)
        if "nfft_mode" in params or "nfft" in params:
            raw_nfft = params.get("nfft")
            raw_mode = str(params.get("nfft_mode", "") or "").lower()
            auto = raw_mode in {"auto", "自动"} or raw_nfft in {
                None, "", "auto", "自动",
            }
            mode = "auto" if auto else (
                "manual" if self._current == "frf" else "fixed"
            )
            index = self._w_nfft_mode.findData(mode)
            if index >= 0:
                self._w_nfft_mode.setCurrentIndex(index)
            if not auto:
                try:
                    self._w_nfft.setValue(int(raw_nfft))
                except (TypeError, ValueError):
                    pass
            self._sync_nfft_mode()
        if "t_win_s" in params:
            try:
                self._w_t_win_s.setValue(float(params["t_win_s"]))
            except (TypeError, ValueError):
                pass
        for key, widget in (
            ("max_order", self._w_max_order),
            ("order_res", self._w_order_res),
            ("time_res", self._w_time_res),
        ):
            if key in params:
                try:
                    widget.setValue(float(params[key]))
                except (TypeError, ValueError):
                    pass
        if "overlap" in params:
            try:
                self._w_overlap.setValue(
                    normalize_overlap_fraction(params["overlap"])
                )
            except (TypeError, ValueError):
                pass
        if "coherence_threshold" in params:
            try:
                self._w_coherence_threshold.setValue(
                    float(params["coherence_threshold"])
                )
            except (TypeError, ValueError):
                pass
        if "fade_low_coherence" in params:
            self._w_fade_low_coherence.setChecked(
                bool(params["fade_low_coherence"])
            )
        if "align_then_compute" in params:
            self._w_align_then_compute.setChecked(bool(params["align_then_compute"]))
        if "weighting" in params:
            txt = str(params["weighting"])
            idx = self._w_weighting.findText(txt)
            if idx >= 0:
                self._w_weighting.setCurrentIndex(idx)
        if "avg_mode" in params:
            idx = self._w_avg_mode.findText(str(params["avg_mode"]))
            if idx >= 0:
                self._w_avg_mode.setCurrentIndex(idx)
        if "avg_overlap" in params:
            try:
                value = float(params["avg_overlap"])
                self._w_avg_overlap.setValue(
                    int(round(average_overlap_fraction(value) * 100.0))
                )
            except (TypeError, ValueError):
                pass
        if "amplitude_definition" in params:
            idx = self._w_amplitude_definition.findData(
                str(params["amplitude_definition"]).lower()
            )
            if idx >= 0:
                self._w_amplitude_definition.setCurrentIndex(idx)
        if "samples_per_rev" in params:
            try:
                self._w_samples_per_rev.setValue(int(params["samples_per_rev"]))
            except (TypeError, ValueError):
                pass
        self._sync_avg_mode()
        self._sync_render_group_by()
        self._sync_x_source()

    def set_weighting_options(self, options) -> None:
        values = [str(item) for item in (options or ()) if str(item)]
        if not values:
            values = list(_WEIGHTINGS)
        current = self._w_weighting.currentText()
        self._w_weighting.blockSignals(True)
        try:
            self._w_weighting.clear()
            self._w_weighting.addItems(values)
            target = current if current in values else (
                "None" if "None" in values else values[0]
            )
            idx = self._w_weighting.findText(target)
            if idx >= 0:
                self._w_weighting.setCurrentIndex(idx)
        finally:
            self._w_weighting.blockSignals(False)
        self._choice_weighting.refresh_from_bound_combo()

    # ------------------------------------------------------------------
    def _render_for(self, method: str) -> None:
        while self._grid.count():
            self._grid.takeAt(0)
        for host in self._field_hosts.values():
            host.hide()
        self._frf_estimation_title.hide()
        self._frf_display_title.hide()
        self._active_fields = list(_METHOD_FIELDS[method])
        for field in self._active_fields:
            if field in self._choice_widgets:
                for button in self._choice_widgets[field].buttons():
                    set_page_accent(button, method, "choice")
            elif isinstance(self._widgets[field], QCheckBox):
                set_page_accent(self._widgets[field], method, "check")

        if method == "frf":
            # FRF has two stable semantic columns instead of interleaving
            # calculation and display controls by row.  The display controls
            # now mirror the single-analysis card as one vertical group.
            self._frf_estimation_title.show()
            self._frf_display_title.show()
            self._grid.addWidget(self._frf_estimation_title, 0, 0)
            self._grid.addWidget(self._frf_display_title, 0, 1)
            for row, name in enumerate(_FRF_ESTIMATION_FIELDS, start=1):
                host = self._field_hosts[name]
                widget = self._widgets[name]
                visible_widget = self._visible_widgets[name]
                visible_widget.setHidden(False)
                if visible_widget is not widget:
                    if name in _BINARY_CHOICE_FIELDS:
                        widget.hide()
                    else:
                        widget.show()
                host.setHidden(False)
                self._field_labels[name].show()
                self._grid.addWidget(host, row, 0)
            for row, name in enumerate(_FRF_DISPLAY_FIELDS, start=1):
                host = self._field_hosts[name]
                widget = self._widgets[name]
                visible_widget = self._visible_widgets[name]
                visible_widget.setHidden(False)
                if visible_widget is not widget:
                    if name in _BINARY_CHOICE_FIELDS:
                        widget.hide()
                    else:
                        widget.show()
                host.setHidden(False)
                self._field_labels[name].show()
                self._grid.addWidget(host, row, 1)
            self._sync_nfft_mode()
            return

        row = 0
        column = 0
        for name in self._active_fields:
            host = self._field_hosts[name]
            widget = self._widgets[name]
            visible_widget = self._visible_widgets[name]
            visible_widget.setHidden(False)
            if visible_widget is not widget:
                widget.hide()
            host.setHidden(False)
            if name == "render_grouping_cards":
                # The semantic cards are the block itself, not a field next to
                # a narrow form label. Their own titles explain each choice.
                self._field_labels[name].hide()
                self._grid.addWidget(host, row, 0, 1, 2)
                row += 1
                column = 0
                continue
            if name in {"x_channel", "x_origin"}:
                # The time-origin and custom-channel editors are two semantic
                # variants of one dependent X-axis slot.  Keep both hosts in
                # the same right-column grid cell; _sync_x_source() makes
                # exactly one visible without moving the active editor left.
                self._field_labels[name].show()
                self._grid.addWidget(host, row, 1)
                continue
            self._field_labels[name].show()
            self._grid.addWidget(host, row, column)
            column += 1
            if column == 2:
                row += 1
                column = 0
        # Hide widgets not in this method's set so isHidden() honestly
        # reflects visibility for tests / snapshot diffs (per the
        # conditional-visibility paired-field-children lesson).
        active = set(_METHOD_FIELDS[method])
        for name, widget in self._widgets.items():
            if name not in active:
                widget.setHidden(True)
                self._visible_widgets[name].setHidden(True)
                self._field_hosts[name].setHidden(True)
        self._sync_nfft_mode()
        self._sync_avg_mode()
        self._sync_render_group_by()
        self._sync_x_source()
