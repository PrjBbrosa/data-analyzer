"""Cursor-result display preferences, pure projection, and settings popover."""

from __future__ import annotations

from dataclasses import replace
from functools import partial
from html import escape
import json
import math
import sys
from typing import Iterable
import weakref

import qtawesome as qta
from PyQt5 import sip
from PyQt5.QtCore import QRectF, QSettings, QSignalBlocker, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen
from PyQt5.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QToolButton,
    QVBoxLayout,
)

from ..data_color import display_data_color
from ...ui_kit.dialog_geometry import fit_popover
from ...ui_kit.themed_icon import themed_qta

from .. import hints
from ..pinned_cursor_facts import _finite, _frequency_sample_channel_kind
from ..cursor_display_model import (
    cursor_marker_color,
    CursorDisplayBlock,
    CursorDisplayBranch,
    CursorDisplayChannel,
    CursorDisplayOptions,
    CursorDisplayRow,
    CursorTableRow,
    CursorPresentation,
    FrequencyCursorChannel,
    FrfCursorDisplayOptions,
    FrfCursorSample,
    FrfLiveCursorFacts,
    FrfPairCursorReading,
    _OPTION_NAMES,
    enabled_value_fields,
)
from ..plot_helpers import cursor_result_source_count
from ..widgets.pill_switch import PillSwitch, PillSwitchLabel
from ..widgets.wrapped_hint import WrappedHintFrame

from mf4_analyzer.ui_kit.themes.active import PLOT_COLORS
from ...ui_kit.themes.active import WORKSPACE_COLORS
from ...ui_kit.theme_paint import theme_qcolor, theme_text

def _plot_readout_text() -> str:
    return PLOT_COLORS["PLOT_READOUT_TEXT"]

def _plot_readout_sep() -> str:
    return PLOT_COLORS["PLOT_READOUT_SEPARATOR"]

def _plot_readout_muted() -> str:
    return PLOT_COLORS["PLOT_READOUT_MUTED"]


def _popover_bg():
    return theme_qcolor(WORKSPACE_COLORS["WORKSPACE_CURSOR_POPOVER_BG"], 248)

def _popover_border():
    return QColor(WORKSPACE_COLORS["WORKSPACE_CURSOR_POPOVER_EDGE"])

_POPOVER_RADIUS = 10.0
_DOT_MARKER = "●"


CURSOR_DISPLAY_SETTINGS_KEY = "charts/time_cursor/display_options_v1"
_SAMPLE_RINGS_KEY = "charts/time_cursor/sample_rings_visible"
_HINT_VISIBLE_KEY = "charts/time_cursor/hint_visible"


def _load_enabled(settings, key):
    raw = settings.value(key, True)
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() not in {"false", "0", "no", "off"}


class CursorDisplaySettingsStore:
    """Persist one immutable option snapshot under the versioned JSON key."""

    def __init__(self, settings=None):
        self._settings = settings if settings is not None else QSettings()

    def load(self) -> CursorDisplayOptions:
        raw = self._settings.value(CURSOR_DISPLAY_SETTINGS_KEY, None)
        if raw is None:
            return CursorDisplayOptions()
        try:
            payload = json.loads(str(raw))
        except (TypeError, ValueError, json.JSONDecodeError):
            return CursorDisplayOptions()
        if not isinstance(payload, dict):
            return CursorDisplayOptions()
        return CursorDisplayOptions(**{
            name: payload[name] if type(payload.get(name)) is bool else True
            for name in _OPTION_NAMES
        })

    def save(self, options: CursorDisplayOptions) -> None:
        if not isinstance(options, CursorDisplayOptions):
            raise TypeError("options must be CursorDisplayOptions")
        payload = {name: getattr(options, name) for name in _OPTION_NAMES}
        self._settings.setValue(
            CURSOR_DISPLAY_SETTINGS_KEY,
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        )
        self._settings.sync()

    def load_sample_rings(self):
        return _load_enabled(self._settings, _SAMPLE_RINGS_KEY)

    def save_sample_rings(self, visible):
        self._settings.setValue(_SAMPLE_RINGS_KEY, bool(visible))
        self._settings.sync()

    def load_hint(self):
        return _load_enabled(self._settings, _HINT_VISIBLE_KEY)

    def save_hint(self, visible):
        self._settings.setValue(_HINT_VISIBLE_KEY, bool(visible))
        self._settings.sync()


SAMPLE_POINTS_SETTINGS_KEY = "time_domain/sample_points"


class SamplePointSettingsStore:
    """Persist the "显示采样点（放大时）" switch (spec 2026-12-04 §4.2). Default on."""

    def __init__(self, settings=None):
        self._settings = settings if settings is not None else QSettings()

    def load(self) -> bool:
        return _load_enabled(self._settings, SAMPLE_POINTS_SETTINGS_KEY)

    def save(self, enabled: bool) -> None:
        self._settings.setValue(SAMPLE_POINTS_SETTINGS_KEY, bool(enabled))
        self._settings.sync()


def _formatted(value, unit="") -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):.4g}{unit}"
    except (TypeError, ValueError):
        return f"{value}{unit}"


def _face_name(channel) -> str:
    return str(channel.channel_label or channel.qualified_label or "").strip()


_MINI_PRIORITY = ("Δ", "Avg", "Max", "Min")
_BRANCH_ATTR = {
    "min_value": "min_value",
    "max_value": "max_value",
    "avg_value": "avg_value",
    "delta": "delta_value",
}


def _identity_row(name):
    return CursorDisplayRow(name, "")


def _priority_stat(stats):
    return next(
        (row for wanted in _MINI_PRIORITY for row in stats if row.label == wanted),
        None,
    )


_NEAR = "≈"
_MINUS = "−"


def _signed(text: str) -> str:
    return text.replace("-", _MINUS)


def native_delta_text(delta_s) -> str:
    """Δt between the cursor and the record it read, e.g. ``−5.0 ms``."""
    delta = float(delta_s)
    if abs(delta) < 1.0:
        return _signed(f"{delta * 1000.0:+.4g} ms")
    return _signed(f"{delta:+.4g} s")


def _native_sample(channel) -> bool:
    return str(getattr(channel, "read_mode", "") or "") == "nearest"


def _native_multiple_count(channel) -> int:
    if not _native_sample(channel) or channel.current_value is not None:
        return 0
    count = len(tuple(channel.record_indices or ()))
    return count if count > 1 else 0


_READ_NOTES = {
    "interpolated": "端点插值",
    "zero-order-hold": "保持值",
    "computed": "计算值",
    "endpoint-hold": "端点保持",
    "interpolated-and-endpoint-hold": "端点插值、端点保持",
}


def _single_time_value_text(channel, unit) -> str:
    multiple = _native_multiple_count(channel)
    if multiple:
        return f"×{multiple}"
    text = _formatted(channel.current_value, unit)
    if channel.read_mode == "computed":
        return f"{text}（计算值）"
    return f"{_NEAR} {text}" if channel.single_value_approximate else text


def _single_sample_note(channel):
    if channel.read_mode in {"computed", "interpolated", "zero-order-hold"}:
        return {"computed": "计算值", "interpolated": "≈ 插值", "zero-order-hold": "≈ 保持值"}[channel.read_mode]
    if not channel.single_value_approximate:
        return ""
    parts = []
    if channel.read_mode == "shared-sample":
        parts.append(f"原始时间 {channel.sample_time:.4f} s")
    delta = channel.sample_offset_s
    if delta is not None:
        parts.append(f"Δt {native_delta_text(delta)}（采样时间 − 游标时间）")
    if channel.read_mode == "endpoint-hold":
        parts.append("≈ 端点保持，沿用首末测量值")
    else:
        parts.append("≈ 取最近实测点")
    return " · ".join(parts)


def _time_stat_text(channel, attr, unit=""):
    value = getattr(channel, attr)
    text = _formatted(value, unit)
    if value is not None and channel.read_mode == "computed":
        return f"{text}（计算值）"
    if attr == "delta" and value is not None and channel.read_mode in _READ_NOTES:
        return f"{_NEAR} {text}"
    return text


def _sample_detail(channel) -> str:
    if channel.current_value is None:
        return ""
    if channel.read_mode in {"endpoint-hold", "zero-order-hold"}:
        return _READ_NOTES[channel.read_mode]
    if channel.read_mode == "interpolated":
        return "插值"
    delta = channel.sample_offset_s
    records = tuple(channel.record_indices or ())
    if not records and delta is None:
        return ""
    parts = []
    if records:
        parts.append(f"记录 #{int(records[0])}")
    if channel.sample_time is not None:
        parts.append(f"{float(channel.sample_time):.4f} s")
    if delta is not None:
        parts.append(f"Δt {native_delta_text(delta)}")
    return " · ".join(parts)


def _time_rows(channel, options, cursor_mode, mini):
    name = _face_name(channel)
    if cursor_mode == "single":
        sample_note = _single_sample_note(channel)
        value = _single_time_value_text(channel, channel.unit_suffix)
        tooltip = [CursorDisplayRow(name, value)]
        if sample_note:
            tooltip.append(CursorDisplayRow("", sample_note, role="sample-note"))
        if mini:
            return (CursorDisplayRow(_DOT_MARKER, value),), tuple(tooltip)
        visible = [CursorDisplayRow(name, value)]
        detail = _sample_detail(channel)
        if detail:
            visible.append(CursorDisplayRow("", detail, role="detail"))
        return tuple(visible), tuple(tooltip)
    sample_note = _READ_NOTES.get(channel.read_mode)
    stats = []
    for label, attr in enabled_value_fields(options):
        row = CursorDisplayRow(label, _time_stat_text(channel, attr, channel.unit_suffix))
        stats.append(row)
    tooltip = tuple(stats) if stats else (_identity_row(name),)
    if sample_note and options.show_delta_value:
        tooltip += (CursorDisplayRow("", sample_note, role="sample-note"),)
    if mini:
        priority = _priority_stat(stats)
        if priority is None:
            return (_identity_row(name),), tooltip
        return (CursorDisplayRow(name, priority.value, role=priority.label),), tooltip
    return tuple(stats) if stats else (_identity_row(name),), tooltip


def _custom_rows(channel, options, cursor_mode, mini):
    visible = []
    tooltip = []
    enabled = enabled_value_fields(options)
    priority = next(
        (item for wanted in _MINI_PRIORITY for item in enabled if item[0] == wanted),
        None,
    )
    if cursor_mode == "single":
        for branch in channel.branches:
            row = CursorDisplayRow(
                branch.label, _formatted(branch.current_value, channel.unit_suffix)
            )
            visible.append(row)
            tooltip.append(row)
        if visible:
            face = _DOT_MARKER if mini else _face_name(channel)
            visible.insert(0, CursorDisplayRow(face, ""))
        elif channel.diagnostic:
            row = CursorDisplayRow("状态", str(channel.diagnostic))
            visible.append(row)
            tooltip.append(row)
        return tuple(visible), tuple(tooltip)
    for branch in channel.branches:
        visible.append(CursorDisplayRow(branch.label, "", role="branch"))
        tooltip.append(CursorDisplayRow(branch.label, "", role="branch"))
        for label, attr in enabled:
            branch_attr = _BRANCH_ATTR.get(attr, attr)
            row = CursorDisplayRow(
                label, _formatted(getattr(branch, branch_attr), channel.unit_suffix)
            )
            tooltip.append(row)
            if not mini:
                visible.append(row)
        if mini and priority is not None:
            label, attr = priority
            branch_attr = _BRANCH_ATTR.get(attr, attr)
            visible.append(CursorDisplayRow(
                label, _formatted(getattr(branch, branch_attr), channel.unit_suffix)
            ))
    if not visible and channel.diagnostic:
        row = CursorDisplayRow("状态", str(channel.diagnostic))
        visible.append(row)
        tooltip.append(row)
    return tuple(visible), tuple(tooltip)


def _channel_face_name(block: CursorDisplayBlock) -> str:
    return str(block.channel_label or block.qualified_label or "").strip()


def visible_block_label(block: CursorDisplayBlock, omit_source_prefix: bool) -> str:
    """Visible identity: channel-only when D1 omits the source prefix."""
    if omit_source_prefix:
        return _channel_face_name(block)
    return str(block.qualified_label or "").strip()


def _metric_cells(rows, color: str) -> str:
    parts = []
    for row in rows:
        if not row.value:
            parts.append(
                f'<td style="color:{_plot_readout_muted()};padding-right:10px;">{escape(row.label)}</td>'
            )
            continue
        parts.append(
            f'<td style="color:{_plot_readout_muted()};padding-right:4px;">{escape(row.label)}</td>'
            f'<td style="color:{color};font-family:Consolas,monospace;padding-right:10px;">'
            f'{escape(row.value)}</td>'
        )
    return "".join(parts)


def _branch_groups(rows):
    groups = []
    label = None
    metrics = []
    pending = False
    for row in rows:
        if not row.value:
            if pending:
                groups.append((label, tuple(metrics)))
            label = row.label
            metrics = []
            pending = True
            continue
        metrics.append(row)
        pending = True
    if pending:
        groups.append((label, tuple(metrics)))
    return groups


def _dot_html(color: str) -> str:
    return f'<span style="color:{color};">{_DOT_MARKER}</span>'


def _compact_block_html(
    block: CursorDisplayBlock,
    *,
    color: str,
    constrained: bool,
    header_override: str | None,
    mini: bool,
    cursor_mode: str,
    x_mode: str,
) -> str:
    out = ['<table cellspacing="0" cellpadding="0" style="font-size:11px;">']
    face_name = header_override or _channel_face_name(block)
    rows = block.visible_rows
    if cursor_mode == "single" and x_mode in {"time", "frequency"}:
        row = rows[0] if rows else CursorDisplayRow(
            _DOT_MARKER if mini else face_name, "—"
        )
        if mini:
            out.append(
                '<tr>'
                f'<td style="padding-right:5px;line-height:1.15;">{_dot_html(color)}</td>'
                f'<td style="color:{color};line-height:1.15;'
                'font-family:Consolas,monospace;font-weight:650;">'
                f'{escape(row.value)}</td>'
                '</tr>'
            )
        else:
            out.append(
                '<tr>'
                f'<td style="color:{color};font-weight:600;padding-right:8px;">'
                f'{escape(row.label)}</td>'
                f'<td style="color:{color};font-family:Consolas,monospace;">'
                f'{escape(row.value)}</td>'
                '</tr>'
            )
            for extra in rows[1:]:
                if extra.role == "detail":
                    out.append(
                        f'<tr><td colspan="2" style="color:{_plot_readout_muted()};font-size:10px;">'
                        f'{escape(extra.value)}</td></tr>'
                    )
        out.append('</table>')
        return "".join(out)
    if cursor_mode == "dual" and x_mode in {"time", "frequency"} and mini:
        row = rows[0] if rows else CursorDisplayRow(face_name, "—")
        metric_cell = ""
        if row.value:
            if row.role == "Δ":
                prefix = "△"
            elif row.role in {"Min", "Max", "Avg"}:
                prefix = escape(row.role)
            else:
                prefix = "△"
            metric_cell = (
                f'<td style="color:{color};font-family:Consolas,monospace;">'
                f'{prefix}&nbsp;{escape(row.value)}</td>'
            )
        out.append(
            '<tr>'
            f'<td style="padding-right:4px;">{_dot_html(color)}</td>'
            f'{metric_cell}'
            '</tr>'
        )
        out.append('</table>')
        return "".join(out)
    metrics = list(rows)
    identity_label = None
    if (
        cursor_mode == "single"
        and x_mode == "custom"
        and metrics
        and not metrics[0].value
        and metrics[0].label
    ):
        identity_label = metrics[0].label
        metrics = metrics[1:]
    if mini:
        face = f'<td style="padding-right:5px;">{_dot_html(color)}</td>'
    else:
        name = header_override or identity_label or face_name
        face = (
            f'<td style="color:{color};font-weight:600;padding-right:8px;">'
            f'{escape(name)}</td>'
        )
    wrap_branches = (
        constrained and mini and cursor_mode == "dual" and x_mode == "custom"
    )
    groups = _branch_groups(metrics)
    if wrap_branches:
        out.append(f'<tr>{face}</tr>')
        for label, group_rows in groups:
            cells = ""
            if label:
                cells += (
                    f'<td style="color:{_plot_readout_muted()};padding-right:4px;">'
                    f'{escape(label)}</td>'
                )
            cells += _metric_cells(group_rows, color)
            out.append(f'<tr>{cells}</tr>')
    else:
        cells = face
        for label, group_rows in groups:
            if label:
                cells += (
                    f'<td style="color:{_plot_readout_muted()};padding-right:4px;">'
                    f'{escape(label)}</td>'
                )
            cells += _metric_cells(group_rows, color)
        out.append(f'<tr>{cells}</tr>')
    out.append('</table>')
    return "".join(out)


def _block_html(
    block: CursorDisplayBlock,
    *,
    constrained: bool,
    header_override: str | None = None,
    mini: bool = False,
    cursor_mode: str = "dual",
    x_mode: str = "time",
    omit_visible_source_prefix: bool = False,
) -> str:
    color = escape(block.color or _plot_readout_text(), quote=True)
    if block.frequency_note:
        header_override = f"{header_override or block.channel_label} {block.frequency_note}"
    compact = bool(mini) or cursor_mode == "single"
    if compact:
        return _compact_block_html(
            block,
            color=color,
            constrained=constrained,
            header_override=header_override,
            mini=bool(mini),
            cursor_mode=cursor_mode,
            x_mode=x_mode,
        )
    default_header = visible_block_label(block, omit_visible_source_prefix)
    header = escape(header_override or default_header)
    out = [
        '<table cellspacing="0" cellpadding="0" style="font-size:11px;">',
        f'<tr><td colspan="8" style="color:{color};font-weight:600;padding:2px 0;">{header}</td></tr>',
    ]
    if constrained:
        pending = []

        def append_metric_pair(rows):
            values = " · ".join(
                f'<span style="color:{_plot_readout_muted()};">{escape(row.label)}</span> '
                f'<span style="color:{color};font-family:Consolas,monospace;">'
                f'{escape(row.value)}</span>'
                for row in rows
            )
            out.append(
                '<tr><td colspan="4" style="padding-right:4px;">'
                f'{values}</td></tr>'
            )

        for row in block.visible_rows:
            if not row.value:
                if pending:
                    append_metric_pair(pending)
                    pending = []
                out.append(
                    '<tr>'
                    f'<td colspan="4" style="color:{_plot_readout_muted()};">{escape(row.label)}</td>'
                    '</tr>'
                )
                continue
            pending.append(row)
            if len(pending) == 2:
                append_metric_pair(pending)
                pending = []
        if pending:
            append_metric_pair(pending)
    else:
        out.append('<tr>')
        first_cell = True
        for row in block.visible_rows:
            if row.role == "branch":
                if not first_cell:
                    out.append('</tr><tr>')
                first_cell = False
                out.append(
                    f'<td colspan="2" style="color:{_plot_readout_muted()};padding-right:10px;">'
                    f'{escape(row.label)}</td>'
                )
                continue
            first_cell = False
            if not row.value:
                out.append(
                    f'<td colspan="2" style="color:{_plot_readout_muted()};padding-right:10px;">'
                    f'{escape(row.label)}</td>'
                )
                continue
            out.append(
                f'<td style="color:{_plot_readout_muted()};padding-right:4px;">{escape(row.label)}</td>'
                f'<td style="color:{color};font-family:Consolas,monospace;padding-right:10px;">'
                f'{escape(row.value)}</td>'
            )
        out.append('</tr>')
    out.append('</table>')
    return "".join(out)


_VALUE_FONT_STYLE = "font-family:'SF Mono',Menlo,Consolas,monospace;"
def _table_fallback_color():
    return _plot_readout_text()

def _table_secondary_color():
    return _plot_readout_muted()



def _shared_value_cell(width, value, *, color, bold=False, top_pad="0"):
    weight = "font-weight:700;" if bold else ""
    value_html = escape(value)
    if value.startswith(f"{_NEAR} "):
        value_html = (
            f'<span style="color:{_table_secondary_color()};">{_NEAR}</span>'
            f' {escape(value[2:])}'
        )
    return (
        f'<td width="{int(width)}" align="right" '
        f'style="padding-top:{top_pad};color:{color};{_VALUE_FONT_STYLE}{weight}">'
        f'{value_html}</td>'
    )


def _shared_name_span(color, name, unit_html):
    unit = ""
    if unit_html:
        unit = (f'&nbsp;<span style="color:{color};'
                f'font-weight:400;">{unit_html}</span>')
    return (
        f'<span style="color:{color};">{_DOT_MARKER}</span>&nbsp;'
        f'<span style="color:{color};font-weight:600;">'
        f'{name}{unit}</span>'
    )


def _render_shared_table(projection, plan, shown_blocks, header_overrides, header_lines):
    """Render every structured mode in one grid, with whole-channel grouping.

    Layout supplies plain name lines and measured cell widths. This boundary
    alone escapes those lines; explicit line breaks are controlled markup.
    Branches and diagnostics remain inside the same grid as normal values.
    """
    if not shown_blocks:
        return ""
    labels = projection.metric_labels
    k = len(labels)
    horizontal = plan.kind == "horizontal"
    compact = plan.kind == "compact"
    branch_width = getattr(plan, "branch_column_width", 0.0)
    has_branch = any(
        row.branch_label for block in projection.blocks for row in block.table_rows
    )
    branch_columns = int(has_branch)
    slots = 2 * max(1, plan.pairs_per_row) if compact else max(1, k)
    columns = slots + branch_columns + int(horizontal)
    rows = []

    def branch_cell(label, top_pad="0", color=_table_secondary_color()):
        return (f'<td width="{int(branch_width)}" '
                f'style="padding-top:{top_pad};color:{color};">'
                f'{escape(label) or "&nbsp;"}</td>')

    if k and not compact and plan.kind != "identity":
        cells = []
        if horizontal:
            cells.append(f'<td width="{int(plan.signal_column_width)}" '
                         f'style="color:{_table_secondary_color()};">&nbsp;</td>')
        if has_branch:
            cells.append(branch_cell(getattr(projection, "branch_header", "方向")))
        cells.extend(
            f'<td width="{int(plan.column_width)}" align="right" '
            f'style="color:{_table_secondary_color()};">{escape(label)}</td>'
            for label in labels
        )
        rows.append('<tr>' + ''.join(cells) + '</tr>')

    for index, block in enumerate(shown_blocks):
        color = escape(block.color or _table_fallback_color(), quote=True)
        if projection.mini and not projection.retain_mini_labels:
            name = ""
        elif header_lines is not None and index < len(header_lines):
            name = '<br>'.join(escape(line) for line in header_lines[index])
        elif header_overrides is not None and index < len(header_overrides):
            name = escape(header_overrides[index])
        else:
            name = escape(visible_block_label(block, projection.omit_visible_source_prefix))
        identity = _shared_name_span(color, name, escape(str(block.unit_text or "").strip()))
        if block.frequency_note:
            # Frequencies must never participate in the name's middle elision.
            identity += f'<br><span style="color:{color};">{escape(block.frequency_note)}</span>'
        block_rows = block.table_rows or (CursorTableRow(metric_texts=block.metric_texts),)
        top_pad = '7px' if index else '3px'
        if not horizontal:
            rows.append(f'<tr><td colspan="{columns}" style="padding-top:{top_pad};">'
                        f'{identity}</td></tr>')
        span_identity = horizontal and (block.is_current_output or bool(block.frequency_note))
        first = True
        for row in block_rows:
            cell_pad = top_pad if horizontal and first else "0"
            leading = ''
            if horizontal and (first or not span_identity):
                # A wrapped output name and its physical frequencies share
                # the height of all FRF metrics, not just the magnitude row.
                span = f' rowspan="{len(block_rows)}"' if span_identity else ''
                leading = (f'<td width="{int(plan.signal_column_width)}"{span} '
                           f'style="padding-top:{cell_pad};">'
                           f'{identity if first else "&nbsp;"}</td>')
            if has_branch:
                leading += branch_cell(row.branch_label, cell_pad, color=color)
            if row.detail:
                # Small print spans the whole table: squeezed into the value
                # slot it wraps per word (seen on Cocoa, 2026-12-04).
                rows.append(f'<tr><td colspan="{columns}" style="padding-top:{cell_pad};'
                            f'color:{_table_secondary_color()};font-size:10px;">'
                            f'{escape(row.detail)}</td></tr>')
            elif row.diagnostic:
                rows.append('<tr>' + leading +
                            f'<td colspan="{slots}" style="padding-top:{cell_pad};color:{color};">'
                            f'{escape(row.diagnostic)}</td></tr>')
            elif not k:
                # Identity-only settings still preserve real branch labels.
                if horizontal or row.branch_label:
                    rows.append('<tr>' + leading + f'<td colspan="{slots}">&nbsp;</td></tr>')
            elif compact:
                values = row.metric_texts + ('—',) * max(0, k - len(row.metric_texts))
                for offset in range(0, k, max(1, plan.pairs_per_row)):
                    cells = leading if offset == 0 else (branch_cell('') if has_branch else '')
                    items = list(zip(labels, values))[offset:offset + max(1, plan.pairs_per_row)]
                    for label, value in items:
                        cells += (f'<td width="{int(plan.label_column_width)}" '
                                  f'style="color:{_table_secondary_color()};">{escape(label)}</td>')
                        cells += _shared_value_cell(plan.value_column_width, value, color=color, bold=label == 'Δ')
                    missing = slots - 2 * len(items)
                    if missing:
                        cells += f'<td colspan="{missing}">&nbsp;</td>'
                    rows.append('<tr>' + cells + '</tr>')
            else:
                values = row.metric_texts + ('—',) * max(0, k - len(row.metric_texts))
                cells = ''.join(_shared_value_cell(plan.column_width, value, color=color,
                                                 bold=label == 'Δ', top_pad=cell_pad)
                                for label, value in zip(labels, values))
                rows.append('<tr>' + leading + cells + '</tr>')
            first = False
    return ('<table cellspacing="0" cellpadding="0" style="font-size:11px;">'
            + ''.join(rows) + '</table>')


def render_cursor_presentation(
    projection: CursorPresentation,
    *,
    layout_category: str | None = None,
    visible_count: int | None = None,
    header_overrides: tuple[str, ...] | None = None,
    layout_plan=None,
    header_lines: tuple[tuple[str, ...], ...] | None = None,
) -> str:
    category = layout_category or projection.layout_category
    constrained = category == "constrained"
    count = len(projection.blocks) if visible_count is None else max(0, visible_count)
    shown = projection.blocks[:count]
    use_shared_table = layout_plan is not None
    if use_shared_table:
        parts = [_render_shared_table(projection, layout_plan, shown,
                                      header_overrides, header_lines)]
        omitted = len(projection.blocks) - len(shown)
        if omitted:
            parts.append(
                f'<div style="color:{PLOT_COLORS["PLOT_READOUT_CAPTION"]};padding-top:4px;">'
                f'{_omitted_summary(projection, omitted)}</div>'
            )
        return "".join(parts)
    gap = "4px" if constrained else "6px"
    parts = [f'<div style="margin:0;">']
    for index, block in enumerate(shown):
        if index:
            parts.append(f'<div style="height:{gap};"></div>')
        header = (
            header_overrides[index]
            if header_overrides is not None and index < len(header_overrides)
            else None
        )
        parts.append(_block_html(
            block,
            constrained=constrained,
            header_override=header,
            mini=projection.mini,
            cursor_mode=projection.cursor_mode,
            x_mode=projection.x_mode,
            omit_visible_source_prefix=projection.omit_visible_source_prefix,
        ))
    omitted = len(projection.blocks) - len(shown)
    if omitted:
        parts.append(
            f'<div style="color:{PLOT_COLORS["PLOT_READOUT_CAPTION"]};padding-top:4px;">'
            f'{_omitted_summary(projection, omitted)}</div>'
        )
    parts.append('</div>')
    return "".join(parts)


def _omitted_summary(projection: CursorPresentation, omitted: int) -> str:
    """Whole-block overflow line. The noun is a display property, not a parse."""
    noun = str(getattr(projection, "overflow_noun", "") or "channels")
    if noun == "channels":
        return f"+{omitted} channels"
    return f"+{omitted} {noun}"


def _tooltip(blocks: Iterable[CursorDisplayBlock]) -> str:
    lines = []
    for block in blocks:
        lines.append(block.qualified_label)
        branch = ""
        for row in block.tooltip_rows:
            if row.role in {"note", "detail", "sample-note"}:
                lines.append(row.value)
                continue
            if row.role == "branch" or (not row.value and row.label not in {_DOT_MARKER}):
                branch = row.label
                lines.append(branch)
                continue
            prefix = f"{branch} " if branch else ""
            lines.append(f"{prefix}{row.label}={row.value}")
        if block.diagnostic and not any(
            row.value == block.diagnostic for row in block.tooltip_rows
        ):
            lines.append(block.diagnostic)
    return "\n".join(lines)


def build_cursor_presentation(
    channels: Iterable[CursorDisplayChannel],
    options: CursorDisplayOptions,
    *,
    cursor_mode: str,
    x_mode: str,
    mini: bool,
    layout_category: str = "natural",
    scope_keys=None,
) -> CursorPresentation:
    """Build a deterministic, calculation-free cursor-result projection."""
    if cursor_mode not in {"single", "dual"}:
        raise ValueError("cursor_mode must be single or dual")
    if x_mode not in {"time", "custom"}:
        raise ValueError("x_mode must be time or custom")
    channel_list = tuple(channels)
    # Qualify names for the full View even when only one of two like-named
    # channels falls inside the current viewport.
    omit_prefix = cursor_result_source_count(channel_list) <= 1
    if scope_keys is not None:
        by_key = {channel.identity: channel for channel in channel_list}
        channel_list = tuple(by_key[key] for key in scope_keys if key in by_key)
    enabled = enabled_value_fields(options)
    displayed_fields = enabled
    if cursor_mode == "single":
        displayed_fields = (("Value", "current_value"),)
    elif mini:
        displayed_fields = tuple(
            item for wanted in _MINI_PRIORITY for item in enabled if item[0] == wanted
        )[:1]
    metric_labels = tuple(label for label, _attr in displayed_fields)
    blocks = []
    for channel in channel_list:
        # Mixed WinWert pages also carry time-sampled rows with flat values.
        branch_row = x_mode == "custom" and (
            bool(channel.branches) or all(value is None for value in (
                channel.current_value, channel.min_value, channel.max_value,
                channel.avg_value, channel.delta,
            ))
        )
        if branch_row:
            visible, tooltip = _custom_rows(channel, options, cursor_mode, mini)
        else:
            visible, tooltip = _time_rows(channel, options, cursor_mode, mini)
        if not visible:
            continue
        # Display formatting only. Keep original row/tooltip interfaces while
        # the structured grid carries raw units and real branch identities.
        table_rows = []
        if branch_row:
            for branch in channel.branches:
                table_rows.append(CursorTableRow(
                    branch_label=str(branch.label),
                    metric_texts=tuple(
                        _formatted(getattr(branch, _BRANCH_ATTR.get(attr, attr)))
                        for _label, attr in displayed_fields
                    ),
                ))
        elif cursor_mode == "single":
            table_rows.append(CursorTableRow(metric_texts=(
                _single_time_value_text(channel, ""),
            )))
            detail = "" if mini else _sample_detail(channel)
            if detail:
                table_rows.append(CursorTableRow(detail=detail))
        else:
            table_rows.append(CursorTableRow(metric_texts=tuple(
                _time_stat_text(channel, attr) for _label, attr in displayed_fields
            )))
        if channel.diagnostic and _native_multiple_count(channel) and not mini:
            # "×N" sits in the value slot; the per-record list needs the
            # whole row width or it wraps word by word (Cocoa, 2026-12-04).
            table_rows.append(CursorTableRow(detail=str(channel.diagnostic)))
        elif channel.diagnostic:
            table_rows.append(CursorTableRow(diagnostic=str(channel.diagnostic)))
        metric_texts = table_rows[0].metric_texts if table_rows else ()
        unit_text = str(channel.unit_suffix or "")
        blocks.append(CursorDisplayBlock(
            identity=channel.identity,
            qualified_label=channel.qualified_label,
            channel_label=channel.channel_label,
            color=display_data_color(channel.color),
            visible_rows=visible,
            tooltip_rows=tooltip,
            diagnostic=channel.diagnostic,
            metric_texts=metric_texts,
            unit_text=unit_text,
            table_rows=tuple(table_rows),
        ))
    projection = CursorPresentation(
        blocks=tuple(blocks),
        html="",
        tooltip="",
        layout_category=layout_category,
        cursor_mode=cursor_mode,
        x_mode=x_mode,
        mini=bool(mini),
        omit_visible_source_prefix=omit_prefix,
        metric_labels=metric_labels,
    )
    return CursorPresentation(
        blocks=projection.blocks,
        html=render_cursor_presentation(projection),
        tooltip=_tooltip(projection.blocks),
        layout_category=projection.layout_category,
        cursor_mode=projection.cursor_mode,
        x_mode=projection.x_mode,
        mini=projection.mini,
        omit_visible_source_prefix=omit_prefix,
        metric_labels=metric_labels,
    )


def _fft_single_value_text(channel: FrequencyCursorChannel) -> str:
    text = _formatted(channel.value)
    if channel.delta_to_primary is None:
        return text
    return f"{text}  Δ{channel.delta_to_primary:+.4g}"


def _fft_status_block(channel: CursorDisplayChannel, *, mini: bool) -> CursorDisplayBlock:
    """Project an explicit non-numeric frequency placeholder (unchecked / missing)."""
    face = str(channel.channel_label or channel.qualified_label or "").strip()
    text = str(channel.diagnostic)
    visible = (
        (CursorDisplayRow(_DOT_MARKER, text),)
        if mini else (CursorDisplayRow(face, text),)
    )
    return CursorDisplayBlock(
        identity=channel.identity,
        qualified_label=channel.qualified_label,
        channel_label=channel.channel_label,
        color=display_data_color(channel.color),
        visible_rows=visible,
        tooltip_rows=(CursorDisplayRow(face, text),),
        diagnostic=channel.diagnostic,
        metric_texts=(),
        unit_text="",
        table_rows=(CursorTableRow(diagnostic=text),),
    )


def _fft_numeric_block(
    channel: FrequencyCursorChannel,
    *,
    cursor_mode: str,
    mini: bool,
    show_delta: bool,
) -> CursorDisplayBlock:
    face = str(channel.channel_label or channel.qualified_label or "").strip()
    if cursor_mode == "single":
        value_text = _fft_single_value_text(channel)
        table_rows = (CursorTableRow(metric_texts=(value_text,)),)
        tooltip = (CursorDisplayRow(face, value_text),)
        if mini:
            visible = (CursorDisplayRow(_DOT_MARKER, value_text),)
        else:
            visible = (CursorDisplayRow(face, value_text),)
    else:
        a_text = _formatted(channel.a_value)
        b_text = _formatted(channel.b_value)
        delta_text = _formatted(channel.delta_ab)
        metrics = (CursorDisplayRow("A", a_text), CursorDisplayRow("B", b_text))
        if show_delta:
            metrics += (CursorDisplayRow("Δ", delta_text),)
        tooltip = metrics
        if mini and show_delta:
            visible = (CursorDisplayRow(face, delta_text, role="Δ"),)
        else:
            visible = metrics
        table_rows = (CursorTableRow(metric_texts=tuple(row.value for row in visible)),)
    return CursorDisplayBlock(
        identity=channel.identity,
        qualified_label=channel.qualified_label,
        channel_label=channel.channel_label,
        color=display_data_color(channel.color),
        visible_rows=visible,
        tooltip_rows=tooltip,
        metric_texts=table_rows[0].metric_texts,
        unit_text=str(channel.unit_suffix or ""),
        table_rows=table_rows,
    )


def build_fft_cursor_presentation(
    channels: Iterable[FrequencyCursorChannel | CursorDisplayChannel],
    *,
    cursor_mode: str,
    mini: bool,
    show_delta: bool = True,
    layout_category: str = "natural",
) -> CursorPresentation:
    """Project FFT cursor readings, including explicit diagnostic placeholders."""
    if cursor_mode not in {"single", "dual"}:
        raise ValueError("cursor_mode must be single or dual")
    channel_list = tuple(channels)
    omit_prefix = cursor_result_source_count(channel_list) <= 1
    if cursor_mode == "single":
        metric_labels = ("Value",)
    elif not show_delta:
        metric_labels = ("A", "B")
    elif mini:
        metric_labels = ("Δ",)
    else:
        metric_labels = ("A", "B", "Δ")
    blocks = []
    for channel in channel_list:
        kind = _frequency_sample_channel_kind(channel)
        if kind == "status":
            blocks.append(_fft_status_block(channel, mini=mini))
            continue
        blocks.append(_fft_numeric_block(
            channel, cursor_mode=cursor_mode, mini=mini, show_delta=show_delta,
        ))
    projection = CursorPresentation(
        blocks=tuple(blocks),
        html="",
        tooltip="",
        layout_category=layout_category,
        cursor_mode=cursor_mode,
        x_mode="frequency",
        mini=bool(mini),
        omit_visible_source_prefix=omit_prefix,
        metric_labels=metric_labels,
    )
    return CursorPresentation(
        blocks=projection.blocks,
        html=render_cursor_presentation(projection),
        tooltip=_tooltip(projection.blocks),
        layout_category=projection.layout_category,
        cursor_mode=projection.cursor_mode,
        x_mode=projection.x_mode,
        mini=projection.mini,
        omit_visible_source_prefix=omit_prefix,
        metric_labels=metric_labels,
    )


def live_pin_hint_text(cursor_mode: str, *, dual_complete: bool = True) -> str:
    """Live P-button tooltip. Empty hides the control (dual still placing)."""
    if cursor_mode == "single":
        return "按 P 固定当前读数"
    if cursor_mode == "dual":
        return "按 P 固定此组" if dual_complete else ""
    return ""


def pin_status_primary_html(intent, status_text) -> str:
    tag = (
        f'<span style="color:{WORKSPACE_COLORS["WORKSPACE_CURSOR_PIN_TEXT"]};">P{intent.ordinal}</span>'
        f'<span style="color:{_plot_readout_sep()};">  &nbsp;│&nbsp;  </span>'
    )
    return (
        tag
        + f'<span style="color:{PLOT_COLORS["PLOT_READOUT_CAPTION"]};">{escape(str(status_text))}</span>'
    )


def pin_primary_html(intent, sample=None) -> str:
    unit = getattr(sample, "binding_x_unit", None)
    if unit is not None:
        intent = replace(intent, x_unit=unit)
    tag = (
        f'<span style="color:{WORKSPACE_COLORS["WORKSPACE_CURSOR_PIN_TEXT"]};">P{intent.ordinal}</span>'
        f'<span style="color:{_plot_readout_sep()};">  &nbsp;│&nbsp;  </span>'
    )
    return tag + pin_coord_html(intent)


def pin_live_primary_html(domain, mode, sample) -> str:
    unit = "s" if domain == "time" else ("Hz" if domain in {"frequency", "frf"} else "")
    if domain == "channel":
        unit = getattr(sample, "binding_x_unit", None) or ""
    if mode == "single":
        return pin_format_coord_html(domain, getattr(sample, "x", None), unit)
    return pin_format_dual_html(
        domain, getattr(sample, "ax", None), getattr(sample, "bx", None), unit,
    )


def pin_coord_html(intent) -> str:
    unit = intent.x_unit
    if intent.mode == "single":
        return pin_format_coord_html(intent.domain, intent.x, unit)
    return pin_format_dual_html(intent.domain, intent.ax, intent.bx, unit)


def pin_format_coord_html(domain, x, unit) -> str:
    value = _finite(x)
    text = "—" if value is None else pin_format_value(domain, value, unit)
    return f'<span style="color:{_plot_readout_text()};">{text}</span>'


def pin_format_dual_html(domain, ax, bx, unit) -> str:
    a = _finite(ax)
    b = _finite(bx)
    a_text = "—" if a is None else pin_format_number(domain, a, unit)
    b_text = "—" if b is None else pin_format_number(domain, b, unit)
    return (
        f'<span style="color:{_plot_readout_text()};">A={a_text}</span>'
        f'<span style="color:{_plot_readout_sep()};">  &nbsp;│&nbsp;  </span>'
        f'<span style="color:{_plot_readout_text()};">B={b_text}</span>'
    )


def pin_format_value(domain, value, unit) -> str:
    if domain == "time":
        return f"t={value:.4f}{unit or 's'}"
    if domain == "channel":
        suffix = f" {unit}" if unit else ""
        return f"X={value:.4g}{suffix}"
    suffix = f" {unit}" if unit else " Hz"
    return f"f={value:g}{suffix}"


def pin_format_number(domain, value, unit) -> str:
    if domain == "time":
        return f"{value:.4f}{unit or 's'}"
    suffix = f" {unit}" if unit else ""
    if domain in {"frequency", "frf"} and not suffix:
        suffix = " Hz"
    return f"{value:g}{suffix}"


# Live FRF keeps the historical readout precision. Do not route these
# through ``_formatted`` (.4g) or the FFT mini "dot only" name policy.
_FRF_VALUE_SPEC = {
    "magnitude": ".5g",
    "phase": ".5g",
    "coherence": ".4g",
}
_FRF_DELTA_SPEC = {
    "magnitude": "+.5g",
    "phase": "+.5g",
    "coherence": "+.4g",
}
_FRF_METRICS = (
    ("magnitude", "幅值 |H|", "|H|", "magnitude", "magnitude"),
    ("phase", "相位 φ", "φ", "phase_deg", "phase_deg"),
    ("coherence", "相干度 γ²", "γ²", "coherence", "coherence"),
)
_FRF_DELTA_ATTR = {
    "magnitude": "delta_magnitude",
    "phase": "delta_phase_deg",
    "coherence": "delta_coherence",
}
def _frf_title_sep():
    return f'<span style="color:{_plot_readout_sep()};">  &nbsp;│&nbsp;  </span>'

def _frf_delta_style():
    return theme_text("color:{{WORKSPACE_CURSOR_FRF_DELTA_TEXT}}; background-color:{{WORKSPACE_CURSOR_FRF_DELTA_BG}}; font-weight:700;")



def _format_frf_number(value, spec: str) -> str:
    if isinstance(value, bool) or value is None:
        return "—"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(number):
        return "—"
    return format(number, spec)


def _frf_frequency_spec(sample, pairs) -> str:
    """Make distinct actual frequencies distinguishable, even across grids."""
    values = {point.frequency_hz for pair in pairs
              for point in (pair.point, pair.b) if point is not None}
    if sample is not None:
        values.update(p.frequency_hz for p in (sample.a, sample.b) if p is not None)
        values.add(sample.frequency_hz)
    values = {value for value in values if value is not None and math.isfinite(value)}
    for digits in range(6, 17):
        spec = f".{digits}g"
        if len({format(value, spec) for value in values}) == len(values):
            return spec
    return ".17g"


def _frf_unit(sample: FrfCursorSample | FrfPairCursorReading, identity: str) -> str:
    if identity == "magnitude":
        return str(sample.magnitude_unit or "").strip()
    if identity == "phase":
        return "°"
    return ""


def _frf_metric_block(
    *,
    identity: str,
    label: str,
    metric_texts: tuple[str, ...],
    unit: str,
    cursor_mode: str,
    columns: tuple[str, ...],
) -> CursorDisplayBlock:
    if len(columns) == 1:
        role = "Δ" if cursor_mode == "dual" else "value"
        visible = (CursorDisplayRow(label, metric_texts[0], role=role),)
        tooltip = (CursorDisplayRow(label, metric_texts[0]),)
    else:
        visible = tuple(CursorDisplayRow(col, value) for col, value in zip(columns, metric_texts))
        tooltip = (CursorDisplayRow(label, ""),) + visible
    return CursorDisplayBlock(
        identity=identity,
        qualified_label=label,
        channel_label=label,
        color=_plot_readout_text(),
        visible_rows=visible,
        tooltip_rows=tooltip,
        metric_texts=metric_texts,
        unit_text=unit,
        table_rows=(CursorTableRow(metric_texts=metric_texts),),
    )


def _frf_presentation(
    blocks: tuple[CursorDisplayBlock, ...],
    *,
    cursor_mode: str,
    mini: bool,
    layout_category: str,
    columns: tuple[str, ...] = (),
    overlay: bool = False,
) -> CursorPresentation:
    projection = CursorPresentation(
        blocks=blocks,
        html="",
        tooltip="",
        layout_category=layout_category,
        cursor_mode=cursor_mode,
        x_mode="frf",
        mini=bool(mini),
        omit_visible_source_prefix=True,
        metric_labels=columns,
        retain_mini_labels=True,
        overflow_noun="个输出" if overlay else "项指标",
        branch_header="指标" if overlay else "方向",
    )
    return replace(projection, html=render_cursor_presentation(projection), tooltip=_tooltip(blocks))


def frf_live_primary_html(
    facts: FrfLiveCursorFacts | None, *, options: FrfCursorDisplayOptions | None = None,
) -> str:
    """Frequency title for one live FRF reading. Metrics stay in the table."""
    if facts is None or facts.mode == "off":
        return ""
    sample = facts.sample
    focus = next((pair for pair in facts.pairs if pair.focus), None)
    missing_a = focus is not None and focus.point is None
    missing_b = focus is not None and focus.b is None
    spec = _frf_frequency_spec(sample, facts.pairs)
    prefix = "参考 " if missing_a else ""
    if facts.awaiting_b:
        return (
            f"{prefix}A={_format_frf_number(facts.a_frequency_hz, spec)} Hz"
            f"{_frf_title_sep()}点击 B 选择第二点"
        )
    if sample is None:
        return ""
    if facts.mode == "single" or sample.a is None or sample.b is None:
        return f"{prefix}f={_format_frf_number(sample.frequency_hz, spec)} Hz"
    b_prefix = "参考 " if missing_b else ""
    parts = [
        f"{prefix}A={_format_frf_number(sample.a.frequency_hz, spec)} Hz",
        f"{b_prefix}B={_format_frf_number(sample.b.frequency_hz, spec)} Hz",
    ]
    if options is None or options.show_delta_frequency:
        delta = _format_frf_number(
            None if missing_a or missing_b else sample.delta_frequency_hz, "+g"
        )
        parts.append(f'<span style="{_frf_delta_style()}">Δf={delta} Hz</span>')
    return _frf_title_sep().join(parts)


def _frf_pair_frequency_note(reading, dual, frequency_spec, options) -> str:
    """The title covers the focus unless one side is a reference only."""
    if reading.focus and reading.point is not None and (not dual or reading.b is not None):
        return ""
    if dual:
        a = "—" if reading.point is None else _format_frf_number(reading.point.frequency_hz, frequency_spec)
        b = "—" if reading.b is None else _format_frf_number(reading.b.frequency_hz, frequency_spec)
        note = f"A {a} · B {b} Hz"
        if options.show_delta_frequency:
            note += f" · Δf={_format_frf_number(reading.delta_frequency_hz, '+g')} Hz"
        return note
    if reading.point is None:
        return "无数据"
    return f"@ {_format_frf_number(reading.point.frequency_hz, frequency_spec)} Hz"


def _frf_metric_texts(source, metric, columns, options):
    identity, _, _, sample_attr, point_attr = metric
    spec = _FRF_VALUE_SPEC[identity]
    if columns == ("Value",):
        return (_format_frf_number(getattr(source, sample_attr, None), spec),)
    texts = []
    for column in columns:
        if column == "Δ":
            texts.append(_format_frf_number(
                getattr(source, _FRF_DELTA_ATTR[identity]), _FRF_DELTA_SPEC[identity],
            ) if getattr(options, "show_delta_" + identity) else "")
        else:
            point = source.b if column == "B" else (
                source.a if isinstance(source, FrfCursorSample) else source.point
            )
            texts.append(_format_frf_number(getattr(point, point_attr, None), spec))
    return tuple(texts)


def _frf_pair_block(reading, *, dual, metrics, columns, frequency_spec, options):
    rows = []
    visible = []
    for metric in metrics:
        identity, _full, short_label, *_ = metric
        label = f"{short_label} {_frf_unit(reading, identity)}".strip()
        texts = _frf_metric_texts(reading if dual else reading.point, metric, columns, options)
        rows.append(CursorTableRow(branch_label=label, metric_texts=texts))
        visible.append(CursorDisplayRow(label, "  ".join(texts).strip()))
    note = _frf_pair_frequency_note(reading, dual, frequency_spec, options)
    name = ("（当前）" if reading.focus else "") + reading.label
    qualified = f"{name} {note}".strip()
    color = display_data_color(reading.color) if reading.color else _plot_readout_text()
    return CursorDisplayBlock(
        identity=("frf-pair",) + tuple(reading.output_key),
        qualified_label=qualified,
        channel_label=name,
        frequency_note=note,
        is_current_output=reading.focus,
        color=color,
        visible_rows=tuple(visible),
        tooltip_rows=(CursorDisplayRow(qualified, ""),) + tuple(visible),
        metric_texts=rows[0].metric_texts,
        table_rows=tuple(rows),
    )


def build_frf_cursor_presentation(
    sample: FrfCursorSample | None,
    *,
    mini: bool,
    layout_category: str = "natural",
    awaiting_b: bool = False,
    pairs: tuple = (),
    options: FrfCursorDisplayOptions | None = None,
) -> CursorPresentation:
    """Project visible metrics and columns from the cached FRF facts only."""
    if awaiting_b or sample is None:
        return _frf_presentation(
            (),
            cursor_mode="dual" if awaiting_b else "single",
            mini=mini,
            layout_category=layout_category,
        )
    options = options or FrfCursorDisplayOptions()
    dual = sample.a is not None and sample.b is not None
    cursor_mode = "dual" if dual else "single"
    metrics = tuple(m for m in _FRF_METRICS if getattr(options, "show_" + m[0]))
    metrics = metrics or (_FRF_METRICS[0],)
    deltas = tuple(m for m in metrics if getattr(options, "show_delta_" + m[0]))
    if not dual:
        columns = ("Value",)
    elif mini and deltas:
        metrics, columns = deltas, ("Δ",)
    else:
        columns = ("A", "B", "Δ") if deltas else ("A", "B")
    if pairs and not mini:
        frequency_spec = _frf_frequency_spec(sample, pairs)
        return _frf_presentation(
            tuple(_frf_pair_block(
                reading, dual=dual, metrics=metrics, columns=columns,
                frequency_spec=frequency_spec, options=options,
            ) for reading in pairs),
            cursor_mode=cursor_mode,
            mini=False,
            layout_category=layout_category,
            columns=columns,
            overlay=True,
        )
    blocks = []
    for metric in metrics:
        identity, full_label, short_label, *_ = metric
        blocks.append(_frf_metric_block(
            identity=identity,
            label=short_label if mini else full_label,
            metric_texts=_frf_metric_texts(sample, metric, columns, options),
            unit=_frf_unit(sample, identity),
            cursor_mode=cursor_mode,
            columns=columns,
        ))
    others = sum(1 for reading in pairs if not reading.focus)
    if pairs and others:
        # Compact: the current output's metrics plus a count of the rest;
        # it reads the same ``pairs`` facts as full mode.
        focus = next((reading for reading in pairs if reading.focus), None)
        label = f"另 {others} 个输出"
        blocks.append(CursorDisplayBlock(
            identity="frf-other-outputs",
            qualified_label=label,
            channel_label=label,
            color=_plot_readout_muted(),
            visible_rows=(CursorDisplayRow(label, ""),),
            tooltip_rows=(CursorDisplayRow(label, "完整模式查看各输出读数"),),
            table_rows=(CursorTableRow(diagnostic="完整模式查看"),),
        ))
        if focus is not None:
            blocks.insert(0, CursorDisplayBlock(
                identity="frf-current-output",
                qualified_label=focus.label,
                channel_label=focus.label,
                color=display_data_color(focus.color) if focus.color else _plot_readout_text(),
                visible_rows=(CursorDisplayRow(focus.label, ""),),
                tooltip_rows=(CursorDisplayRow(focus.label, ""),),
                table_rows=(CursorTableRow(diagnostic="当前输出"),),
            ))
    return _frf_presentation(
        tuple(blocks),
        cursor_mode=cursor_mode,
        mini=mini,
        layout_category=layout_category,
        columns=columns,
    )


class CursorPopoverFrame(QFrame):
    """Opaque rounded shell shared by time and FRF settings."""

    def __init__(self, parent):
        super().__init__(
            parent,
            Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint,
        )
        self.setObjectName("cursorDisplayPopover")
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setMinimumWidth(292)

    def _add_curve_hover_switch(self):
        name = hints.CURVE_HOVER_LABEL
        switch = self.curve_hover_switch = PillSwitch(self, accessible_name=name)
        switch.setFocusPolicy(Qt.StrongFocus)
        switch.setToolTip(hints.CURVE_HOVER_TIP)
        switch.setChecked(True)
        label = PillSwitchLabel(name, switch, self, object_name="cursorDisplayRingLabel")
        label.setToolTip(hints.CURVE_HOVER_TIP)
        row = QHBoxLayout()
        row.addWidget(label)
        row.addStretch()
        row.addWidget(switch)
        self.layout().addLayout(row)

    def show_curve_hover_preference(self, enabled):
        with QSignalBlocker(self.curve_hover_switch):
            self.curve_hover_switch.setChecked(enabled)

    def paintEvent(self, event):
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.Antialiasing, True)
            rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            painter.setBrush(_popover_bg())
            painter.setPen(QPen(_popover_border(), 1.0))
            painter.drawRoundedRect(rect, _POPOVER_RADIUS, _POPOVER_RADIUS)
        finally:
            painter.end()


class CursorDisplayPopover(CursorPopoverFrame):
    """Time cursor display controls anchored by :class:`TimeChartCard`."""

    options_changed = pyqtSignal(object)
    visibility_changed = pyqtSignal(object)
    sample_rings_changed = pyqtSignal(bool)
    curve_sample_points_changed = pyqtSignal(bool)
    hint_visibility_changed = pyqtSignal(bool)

    _LABELS = (
        ("show_max_point", "最大点", "显示最大值点"),
        ("show_min_point", "最小点", "显示最小值点"),
        ("show_max_value", "Max", "显示最大值"),
        ("show_min_value", "Min", "显示最小值"),
        ("show_avg_value", "Avg", "显示平均值"),
        ("show_delta_value", "Δ", "显示差值（B − A）"),
    )
    _MARKER_ICONS = {
        "show_max_point": ("mdi.rhombus", "max"),
        "show_min_point": ("mdi.circle", "min"),
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(7)
        header = QHBoxLayout()
        header.setSpacing(4)
        title = QLabel("游标设置", self)
        title.setObjectName("cursorDisplayPopoverTitle")
        header.addWidget(title)
        header.addStretch()
        self._restore_hint_btn = self._small_button(
            "ⓘ", "显示游标提示", "cursorDisplayHintRestore",
        )
        self._restore_hint_btn.clicked.connect(self._restore_hint)
        header.addWidget(self._restore_hint_btn)
        close = self._small_button("×", "关闭游标设置", "cursorDisplayClose")
        close.clicked.connect(self.hide)
        header.addWidget(close)
        layout.addLayout(header)
        layout.addWidget(self._separator())

        ring_row = QHBoxLayout()
        ring_row.setSpacing(6)
        ring = QLabel("○", self)
        ring.setObjectName("cursorDisplayRingIcon")
        ring_row.addWidget(ring)
        self._sample_rings = PillSwitch(
            self, object_name="cursorSampleRings",
            accessible_name=hints.CURSOR_SAMPLE_RING_LABEL,
        )
        self._sample_rings.setFocusPolicy(Qt.StrongFocus)
        self._sample_rings.setChecked(True)
        self._sample_rings.toggled.connect(self.sample_rings_changed)
        label = PillSwitchLabel(
            hints.CURSOR_SAMPLE_RING_LABEL, self._sample_rings, self,
            object_name="cursorDisplayRingLabel",
        )
        ring_row.addWidget(label)
        ring_row.addStretch()
        ring_row.addWidget(self._sample_rings)
        layout.addLayout(ring_row)
        points_row = QHBoxLayout()
        self._curve_sample_points = PillSwitch(
            self, object_name="cursorCurveSamplePoints", accessible_name=hints.CURSOR_CURVE_POINTS_LABEL,
        )
        self._curve_sample_points.setFocusPolicy(Qt.StrongFocus)
        self._curve_sample_points.toggled.connect(self.curve_sample_points_changed)
        self._curve_sample_points_label = PillSwitchLabel(
            hints.CURSOR_CURVE_POINTS_LABEL, self._curve_sample_points, self,
            object_name="cursorDisplayRingLabel",
        )
        points_row.addWidget(self._curve_sample_points_label)
        points_row.addStretch()
        points_row.addWidget(self._curve_sample_points)
        layout.addLayout(points_row)
        self._add_curve_hover_switch()
        self.set_curve_sample_points_available(False)
        layout.addWidget(self._separator())

        group = QLabel("双游标", self)
        group.setObjectName("cursorDisplayPopoverGroup")
        layout.addWidget(group)
        self._checks = {}
        layout.addLayout(self._option_row("极值标记", self._LABELS[:2]))
        layout.addLayout(self._option_row("统计读数", self._LABELS[2:]))

        self._hint_separator = self._separator()
        layout.addWidget(self._hint_separator)
        self._hint_frame = WrappedHintFrame(self)
        self._hint_frame.setObjectName("cursorDisplayHint")
        help_layout = QHBoxLayout(self._hint_frame)
        help_layout.setContentsMargins(0, 0, 0, 0)
        help_layout.setSpacing(4)
        self._note = QLabel(self._hint_frame)
        self._note.setObjectName("cursorDisplayPopoverNote")
        self._note.setWordWrap(True)
        help_layout.addWidget(self._note, 1)
        self._close_hint_btn = self._small_button(
            "×", "关闭游标提示", "cursorDisplayHintClose",
        )
        self._close_hint_btn.clicked.connect(self._dismiss_hint)
        help_layout.addWidget(self._close_hint_btn, 0, Qt.AlignTop)
        layout.addWidget(self._hint_frame)

        self._options = CursorDisplayOptions()
        self._refit_pending = False
        self._anchor_ref = None
        self._cursor_mode = "off"
        self._time_axis_available = True
        self._hint_visible = True
        self.set_options(self._options)
        self._update_hint()

    def _small_button(self, text, label, name):
        button = QToolButton(self)
        button.setObjectName(name)
        button.setProperty("role", "quiet")
        button.setText(text)
        button.setAccessibleName(label)
        button.setToolTip(label)
        button.setFocusPolicy(Qt.StrongFocus)
        button.setCursor(Qt.PointingHandCursor)
        button.setFixedSize(22, 22)
        return button

    def _separator(self):
        line = QFrame(self)
        line.setObjectName("cursorDisplayDivider")
        line.setFixedHeight(1)
        return line

    def _option_row(self, title, options):
        row = QHBoxLayout()
        row.setSpacing(4)
        heading = QLabel(title, self)
        heading.setObjectName("cursorDisplayOptionTitle")
        heading.setMinimumWidth(52)
        row.addWidget(heading)
        for name, label, description in options:
            check = QCheckBox(label, self)
            check.setObjectName("cursorDisplayOption")
            check.setProperty("optionName", name)
            check.setAccessibleName(description)
            check.setToolTip(description)
            marker = self._MARKER_ICONS.get(name)
            if marker is not None:
                icon, kind = marker
                check.setIcon(themed_qta(icon, partial(cursor_marker_color, kind)))
                check.setIconSize(QSize(11, 11))
            check.toggled.connect(self._on_toggle)
            self._checks[name] = check
            row.addWidget(check)
        row.addStretch()
        return row

    def options(self) -> CursorDisplayOptions:
        return self._options

    def checkbox(self, name: str) -> QCheckBox:
        return self._checks[name]

    def set_sample_rings_visible(self, visible: bool) -> None:
        check = self._sample_rings
        old = check.blockSignals(True)
        check.setChecked(bool(visible))
        check.blockSignals(old)

    def set_curve_sample_points_available(self, available: bool) -> None:
        self._curve_sample_points.setEnabled(available)
        note = "缩放到采样点间距可辨时显示原始记录" if available else hints.CURSOR_CURVE_POINTS_UNAVAILABLE
        self._curve_sample_points.setToolTip(note)
        self._curve_sample_points_label.setToolTip(note)

    def set_curve_sample_points_checked(self, checked: bool) -> None:
        switch = self._curve_sample_points
        blocked = switch.blockSignals(True)
        switch.setChecked(checked)
        switch.blockSignals(blocked)

    def set_hint_visible(self, visible: bool) -> None:
        self._hint_visible = bool(visible)
        self._update_hint()

    def set_time_axis_available(self, available: bool) -> None:
        self._time_axis_available = bool(available)
        self._sample_rings.setEnabled(self._time_axis_available)
        self._update_hint()

    def _dismiss_hint(self):
        self.set_hint_visible(False)
        self._restore_hint_btn.setFocus()
        self.hint_visibility_changed.emit(False)

    def _restore_hint(self):
        self.set_hint_visible(True)
        self._close_hint_btn.setFocus()
        self.hint_visibility_changed.emit(True)

    def _update_hint(self):
        detail = hints.CURSOR_SAMPLE_RING_HINTS.get(self._cursor_mode, "")
        available = self._time_axis_available and bool(detail)
        visible = available and self._hint_visible
        key = "Option" if sys.platform == "darwin" else "Alt"
        shortcut = hints.CURSOR_FREE_SNAP_HINT.format(key=key)
        self._note.setText(f"{shortcut}\n{detail}" if visible else "")
        self._hint_frame.setVisible(visible)
        self._hint_separator.setVisible(visible)
        self._restore_hint_btn.setVisible(available and not visible)
        self._schedule_refit()

    def context_note(self) -> str:
        return self._note.text()

    def set_options(self, options: CursorDisplayOptions) -> None:
        self._options = options
        for name, check in self._checks.items():
            old = check.blockSignals(True)
            check.setChecked(getattr(options, name))
            check.blockSignals(old)

    def set_cursor_mode(self, mode: str) -> None:
        self._cursor_mode = mode
        self._update_hint()

    def show_for(self, anchor, cursor_mode: str) -> None:
        self._bind_anchor(anchor)
        self.set_cursor_mode(cursor_mode)
        if not self._apply_final_geometry():
            return
        self.show()
        self.raise_()
        self.visibility_changed.emit(self.frameGeometry())
        self._schedule_refit()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.visibility_changed.emit(None)

    def _on_toggle(self, _checked):
        sender = self.sender()
        if sender not in self._checks.values():
            return
        self._options = CursorDisplayOptions(**{
            name: check.isChecked() for name, check in self._checks.items()
        })
        self.options_changed.emit(self._options)

    def _schedule_refit(self):
        if self._refit_pending:
            return
        self._refit_pending = True
        QTimer.singleShot(0, self._deferred_refit)

    def _deferred_refit(self):
        self._refit_pending = False
        try:
            if sip.isdeleted(self):
                return
            if not self._apply_final_geometry():
                return
            if self.isVisible():
                self.visibility_changed.emit(self.frameGeometry())
        except RuntimeError:
            return

    def _bind_anchor(self, anchor) -> None:
        self._release_anchor()
        if anchor is None:
            return
        try:
            if sip.isdeleted(anchor):
                return
        except RuntimeError:
            return
        self._anchor_ref = weakref.ref(anchor)
        anchor.destroyed.connect(self._on_anchor_destroyed)

    def _release_anchor(self) -> None:
        previous = None
        if self._anchor_ref is not None:
            try:
                previous = self._anchor_ref()
            except RuntimeError:
                previous = None
        self._anchor_ref = None
        if previous is None:
            return
        try:
            if sip.isdeleted(previous):
                return
            previous.destroyed.disconnect(self._on_anchor_destroyed)
        except (RuntimeError, TypeError):
            return

    def _live_anchor(self):
        if self._anchor_ref is None:
            return None
        try:
            anchor = self._anchor_ref()
        except RuntimeError:
            self._anchor_ref = None
            return None
        if anchor is None:
            return None
        try:
            if sip.isdeleted(anchor):
                self._anchor_ref = None
                return None
        except RuntimeError:
            self._anchor_ref = None
            return None
        return anchor

    def _on_anchor_destroyed(self, *_args):
        self._anchor_ref = None
        try:
            if sip.isdeleted(self):
                return
            self.hide()
        except RuntimeError:
            return

    def _apply_final_geometry(self) -> bool:
        """Layout to the final size, then place from the stored anchor."""
        if sip.isdeleted(self):
            return False
        if self.layout() is not None:
            self.layout().activate()
        hint = self.sizeHint().expandedTo(self.minimumSizeHint())
        preferred = (max(hint.width(), self.minimumWidth()), hint.height())
        if self._anchor_ref is None:
            self.resize(preferred[0], preferred[1])
            return True
        anchor = self._live_anchor()
        if anchor is None:
            self.hide()
            return False
        fit_popover(self, anchor, preferred=preferred, prefer_below=True)
        return True


__all__ = [
    "CURSOR_DISPLAY_SETTINGS_KEY",
    "CursorDisplayBranch",
    "CursorDisplayChannel",
    "CursorDisplayOptions",
    "CursorDisplayPopover",
    "CursorDisplaySettingsStore",
    "SAMPLE_POINTS_SETTINGS_KEY",
    "SamplePointSettingsStore",
    "CursorDisplayBlock",
    "CursorDisplayRow",
    "CursorTableRow",
    "CursorPresentation",
    "FrequencyCursorChannel",
    "build_cursor_presentation",
    "build_fft_cursor_presentation",
    "build_frf_cursor_presentation",
    "frf_live_primary_html",
    "enabled_value_fields",
    "render_cursor_presentation",
    "visible_block_label",
]
