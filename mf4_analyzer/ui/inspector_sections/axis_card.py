"""Folded 坐标轴设置 card shared by the FFT, time-frequency and order pages."""
from __future__ import annotations

from PyQt5.QtWidgets import QWidget

from ._helpers import _AXIS_ROW_GAP, _make_params_card
from .collapsible import _CollapsibleParamSection

# ``_fit_field`` gives 1/101 of a 178-192 px field cell to its leading stretch.
_FIELD_INSET = 2
_AXIS_NAMES = {"x": "X", "y": "Y", "z": "色阶"}
_INVALID_RANGE_TIP = "{axes} 范围无效：最小值须小于最大值，展开后修改"


def _bound_text(spin):
    text = f"{spin.value():.{spin.decimals()}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


class AxisCardMixin:
    """The header summary is all a folded card shows, so it must never be stale.

    ``_sync_axis_enabled`` ends every program write, including the ones that
    block widget signals; ``_on_preset_param_changed`` covers user edits.
    """

    # Upper bounds whose 0 is a named limit instead of a number.
    _AXIS_ZERO_TOP: dict = {}

    def _build_axis_card(self, group, object_name, *, page_mode, unit_combo):
        card, layout = _make_params_card(self, object_name)
        # A display change can redraw the plot and project its bounds back
        # into these editors. Keep typed drafts local until Enter or focus-out.
        for parts in self._axis_row_parts.values():
            parts["spin_min"].setKeyboardTracking(False)
            parts["spin_max"].setKeyboardTracking(False)
        # The section header is the title now; its card supplies the margins.
        group.setTitle("")
        group.layout().setContentsMargins(0, 0, 0, 0)
        self._axis_unit_combo = unit_combo
        self._axis_section = _CollapsibleParamSection(
            "坐标轴设置", page_mode=page_mode, parent=card,
        )
        self._axis_section.set_body(group)
        layout.addWidget(self._axis_section)
        return card

    def _align_axis_rows(self, form):
        """Start every control of the card where the fields of ``form`` start."""
        label = max(
            form.labelForField(form.itemAt(row, form.FieldRole).widget()).minimumWidth()
            for row in range(form.rowCount())
        )
        width = label + form.horizontalSpacing() + _FIELD_INSET - _AXIS_ROW_GAP
        for host in self._axis_section.findChildren(QWidget, "axisAuxLabelHost"):
            host.setFixedWidth(width)
        for parts in self._axis_row_parts.values():
            parts["label"].setFixedWidth(width)
        header = self._axis_section.findChild(QWidget, "axisHeaderRow").layout()
        # A box layout adds no spacing next to a spacer item.
        header.itemAt(0).spacerItem().changeSize(width + _AXIS_ROW_GAP, 0)
        header.invalidate()

    def refresh_axis_summary(self):
        manual, invalid, single = [], [], ""
        for key, parts in self._axis_row_parts.items():
            if parts["checkbox"].isChecked():
                continue
            name = _AXIS_NAMES[key]
            manual.append(name)
            low, high = parts["spin_min"], parts["spin_max"]
            if key == "z":
                for spin, label in ((low, "下限"), (high, "上限")):
                    spin.setToolTip(f"色阶{label} {_bound_text(spin)}\n缩小区间可增强弱信号对比。")
            zero_top = self._AXIS_ZERO_TOP.get(key) if high.value() == 0 else None
            if zero_top is not None:
                single = f"{name} {_bound_text(low)}–{zero_top}"
            elif low.value() >= high.value():
                invalid.append(name)
            else:
                dash = " – " if low.value() < 0 else "–"
                single = f"{name} {_bound_text(low)}{dash}{_bound_text(high)}{high.suffix()}"
        tooltip = None
        if invalid:
            axes = "、".join(invalid)
            state = f"{axes} 范围无效"
            tooltip = _INVALID_RANGE_TIP.format(axes=axes)
        elif len(manual) > 1:
            state = f"{'、'.join(manual)} 手动"
        else:
            state = single or "范围自动"
        self._axis_section.set_summary(
            f"{state} · {self._axis_unit_combo.currentText()}", tooltip,
        )
