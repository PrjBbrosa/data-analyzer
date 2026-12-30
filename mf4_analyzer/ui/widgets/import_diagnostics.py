"""Read-only import details, owned by the file card that opened them."""
from __future__ import annotations

import json

import qtawesome as qta
from PyQt5.QtCore import QSize, Qt
from PyQt5.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

from ...io.import_diagnostics import (
    get_import_diagnostics, summarize_import_notice, uncovered_legacy_metadata,
)
from ...io.loader import (
    format_dropped_channels_notice, format_renamed_channels_notice,
    format_skipped_channels_notice, format_skipped_vars_notice,
)
from ...ui_kit.themed_icon import themed_qta
from ...ui_kit.themes.active import WORKSPACE_COLORS


def _disclosure_ink():
    return WORKSPACE_COLORS["WORKSPACE_IMPORT_DIAGNOSTICS_DISCLOSURE_ICON"]


_STATE_LABELS = {"complete": "正常导入", "warning": "导入提示", "partial": "部分导入"}
_COUNT_LABELS = {
    "imported_channels": "已导入通道", "declared_channels": "声明通道",
    "skipped_channels": "未导入通道", "parsed_records": "已解析记录",
    "declared_records": "声明记录",
    "sample_count": "采样点数", "count_scope": "计数范围",
}


def _asc_report(payload):
    """Use the same reader totals on screen and in the copied report."""
    counts = payload.get("counts", {}) if payload else {}
    records = counts.get("asc_counts")
    if records is None:
        return ()
    return (
        f"读入 {counts['asc_frames']:,} 帧（含未匹配 DBC 的帧）",
        f"普通 CAN {records['classic']:,} · CAN FD 方向前置 {records['fd_direction_first']:,}"
        f" · CAN FD ID 前置 {records['fd_id_first']:,}",
        f"跳过记录  ·  LIN {records['lin']:,}（含错误事件） · 错误帧 {records['error']:,}"
        f" · 远程帧 {records['remote']:,} · 其他事件 {records['other']:,}"
        f" · 未知记录 {records['unknown']:,}",
        f"忽略不完整末行 {int(counts['asc_truncated'])} · 跨总线重复 ID {counts['asc_overlaps']:,}",
    )


def import_details_text(sources):
    """Keep group identities visible while deduplicating shared file issues."""
    lines = []
    issues = {}
    for identity, label, metadata in sources:
        source_label = f"{label} [{identity}]"
        lines.append(source_label)
        payload = get_import_diagnostics(metadata)
        legacy = uncovered_legacy_metadata(metadata)
        notices = [
            *(str(warning) for warning in legacy.get("warnings") or ()),
            format_dropped_channels_notice(legacy.get("dropped_channels") or []),
            format_skipped_channels_notice(legacy.get("skipped_channels") or []),
            format_skipped_vars_notice(legacy.get("skipped_vars") or []),
            format_renamed_channels_notice(legacy.get("renamed_channels") or []),
        ]
        if payload is None:
            lines.append("  导入诊断未记录；不代表已确认无异常。")
            # Existing formats can still have useful facts before adoption of
            # the structured schema. Do not label them complete.
            for notice in notices:
                if notice:
                    lines.append(f"  {notice}")
            lines.append("")
            continue
        lines.append(f"  状态：{_STATE_LABELS[payload['state']]}")
        for notice in notices:
            if notice:
                lines.append(f"  {notice}")
        report = _asc_report(payload)
        lines.extend(f"  {line}" for line in report)
        for key, value in payload.get("counts", {}).items():
            if report and key.startswith("asc_"):
                continue
            if key == "count_scope":
                value = {"file": "整个文件", "group": "当前来源"}.get(value, value)
            lines.append(f"  {_COUNT_LABELS.get(key, key)}：{value}")
        lines.append("")
        for issue in payload["issues"]:
            key = (str(metadata.get("source_path") or metadata.get("source_filename") or ""),
                   json.dumps(issue, ensure_ascii=False, sort_keys=True))
            if key not in issues:
                issues[key] = (issue, [])
            issues[key][1].append(source_label)
    if issues:
        lines.append("异常与处理")
    for index, (issue, owners) in enumerate(issues.values(), 1):
        lines.append(f"{index}. {issue.get('message') or issue['code']}")
        lines.append("   来源：" + "、".join(dict.fromkeys(owners)))
        where = []
        if issue.get("record_index") is not None:
            where.append(f"记录 {int(issue['record_index']) + 1}")
        if issue.get("channel"):
            where.append(f"通道 {issue['channel']}")
        if issue.get("offset") is not None:
            where.append(f"偏移 0x{int(issue['offset']):x}")
        source_rows = issue.get("source_rows") or issue.get("rows")
        if source_rows:
            where.append("原始行 " + ", ".join(map(str, source_rows)))
        if where:
            lines.append("   " + " · ".join(where))
        lines.append("")
    return "\n".join(lines).strip()


#: tone -> (icon, color) for the dialog header; matches the file-card badge.
def _tone_icons():
    return {
        "warn": ("mdi6.alert-circle", WORKSPACE_COLORS["WORKSPACE_IMPORT_DIAGNOSTICS_TONE_ICONS_WARN"]),
        "info": ("mdi6.information", WORKSPACE_COLORS["WORKSPACE_IMPORT_DIAGNOSTICS_TONE_ICONS_INFO"]),
        "none": ("mdi6.information-outline", WORKSPACE_COLORS["WORKSPACE_IMPORT_DIAGNOSTICS_TONE_ICONS_NONE"]),
    }



class _ExampleDisclosure(QWidget):
    """Heading-less toggle that shows a group's example names on demand."""

    def __init__(self, group, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 0)
        lay.setSpacing(4)
        self.toggle = QToolButton(self)
        self.toggle.setObjectName("importDetailsDisclosure")
        self.toggle.setCheckable(True)
        self.toggle.setAutoRaise(True)
        self.toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.toggle.setIconSize(QSize(14, 14))
        self.toggle.setText(f"查看示例（{len(group.examples)} 个）")
        self.toggle.toggled.connect(self._set_open)
        lay.addWidget(self.toggle, 0, Qt.AlignLeft)
        lines = list(group.examples)
        if group.total > len(group.examples):
            lines.append(f"……共 {group.total:,} 项，完整列表可用「复制全部」导出")
        self.body = QLabel("\n".join(lines), self)
        self.body.setObjectName("importDetailsExamples")
        self.body.setTextFormat(Qt.PlainText)
        self.body.setWordWrap(True)
        self.body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.body)
        self._set_open(False)

    def _set_open(self, opened):
        self.toggle.setIcon(themed_qta(
            "mdi6.chevron-down" if opened else "mdi6.chevron-right",
            _disclosure_ink,
        ))
        self.body.setVisible(bool(opened))


class ImportDiagnosticsDialog(QDialog):
    """Grouped import details for one file card.

    Groups come from :func:`summarize_import_notice` (counted by kind, examples
    behind a disclosure). The per-source plain text stays available through
    「复制全部」 for bug reports.
    """

    def __init__(self, sources, parent=None):
        super().__init__(parent)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setWindowTitle("导入详情")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.resize(560, 460)
        self._plain_text = import_details_text(sources)
        self.notice = summarize_import_notice(metadata for _, _, metadata in sources)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 14)
        layout.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(10)
        icon = QLabel(self)
        name, color = _tone_icons()[self.notice.tone]
        icon.setPixmap(qta.icon(name, color=color).pixmap(22, 22))
        header.addWidget(icon, 0, Qt.AlignTop)
        title = QLabel(self.notice.title or "导入详情", self)
        title.setObjectName("importDetailsTitle")
        header.addWidget(title, 1)
        layout.addLayout(header)

        labels = list(dict.fromkeys(label for _, label, _ in sources))
        source = QLabel("、".join(labels), self)
        source.setObjectName("importDetailsSource")
        source.setWordWrap(True)
        source.setTextFormat(Qt.PlainText)
        layout.addWidget(source)
        rule = QFrame(self)
        rule.setFrameShape(QFrame.HLine)
        rule.setObjectName("importDetailsRule")
        layout.addWidget(rule)

        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 6, 0)
        body.setSpacing(4)
        self._group_headings = []
        for _, label, metadata in sources:
            report = _asc_report(get_import_diagnostics(metadata))
            if not report:
                continue
            if len(sources) > 1:
                body.addWidget(self._paragraph(label, content))
            for line in report:
                body.addWidget(self._paragraph(line, content))
            body.addSpacing(8)
        if self.notice.unknown:
            body.addWidget(self._paragraph("部分来源未记录导入诊断，不代表已确认无异常。", content))
        if not self.notice.groups and not self.notice.unknown:
            body.addWidget(self._paragraph("本次读取没有发现需要注意的问题。", content))
        for group in self.notice.groups:
            heading = QLabel(group.heading, content)
            heading.setObjectName("importDetailsHeading")
            heading.setWordWrap(True)
            heading.setTextFormat(Qt.PlainText)
            body.addSpacing(8)
            body.addWidget(heading)
            self._group_headings.append(heading)
            if group.explanation:
                body.addWidget(self._paragraph(group.explanation, content))
            if group.examples:
                body.addWidget(_ExampleDisclosure(group, content))
        body.addStretch(1)
        scroll = QScrollArea(self)
        scroll.setObjectName("importDetailsScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Close, self)
        buttons.button(QDialogButtonBox.Close).setText("关闭")
        self._copy = QPushButton("复制全部", self)
        self._copy.setToolTip("复制各来源的完整导入记录，便于反馈问题")
        self._copy.clicked.connect(self._copy_all)
        buttons.addButton(self._copy, QDialogButtonBox.ActionRole)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @staticmethod
    def _paragraph(text, parent):
        label = QLabel(text, parent)
        label.setObjectName("importDetailsText")
        label.setWordWrap(True)
        label.setTextFormat(Qt.PlainText)
        label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        return label

    def plain_text(self):
        """Per-source plain record (what 「复制全部」 puts on the clipboard)."""
        return self._plain_text

    def group_headings(self):
        return [label.text() for label in self._group_headings]

    def _copy_all(self, _checked=False):
        QApplication.clipboard().setText(self._plain_text)
        self._copy.setText("已复制")
