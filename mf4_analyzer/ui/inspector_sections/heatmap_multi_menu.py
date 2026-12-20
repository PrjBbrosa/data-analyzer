"""Selection summary and primary action shared by time-frequency and order."""
from __future__ import annotations

from math import isfinite

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QHBoxLayout, QLabel, QPushButton, QSizePolicy,
)

from ..widgets.elided_label import ElidedLabel
from ..widgets.heatmap_selection_preview import HeatmapSelectionPreview, SelectionTitle
from ._helpers import _make_group_header, _stacked_field

_EMPTY_SELECTION = "请在左侧勾选通道"


class HeatmapSelectionMixin:
    """Present the host's selection without writing to source or parameter controls."""

    def _build_heatmap_summary(self, layout):
        self.target_view = ElidedLabel(parent=self)
        self.target_view.setObjectName("heatmapTargetView")
        self.target_view.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.target_pane = QLabel(self)
        self.target_pane.setObjectName("heatmapTargetPane")
        layout.addWidget(_make_group_header("信号与时间", self.target_pane, detail=self.target_view))

        row = QHBoxLayout()
        row.setSpacing(6)
        self.selection_summary = SelectionTitle(self)
        self.selection_summary.setObjectName("heatmapSelectionTitle")
        self.selection_count = QLabel(self)
        self.selection_count.setObjectName("heatmapSelectionCount")
        self.selection_hidden = QLabel(self)
        self.selection_hidden.setObjectName("heatmapSelectionHidden")
        row.addWidget(self.selection_summary)
        row.addWidget(self.selection_count)
        row.addWidget(self.selection_hidden)
        row.addStretch(1)
        self.btn_selection_details = QPushButton("核对清单 ↗", self)
        self.btn_selection_details.setObjectName("heatmapSelectionDetails")
        self.btn_selection_details.setAccessibleName("核对清单")
        self.btn_selection_details.setProperty("role", "link")
        self.btn_selection_details.setFlat(True)
        self.btn_selection_details.setCursor(Qt.PointingHandCursor)
        self.btn_selection_details.setFocusPolicy(Qt.StrongFocus)
        self.btn_selection_details.clicked.connect(self._open_selection_list)
        row.addWidget(self.btn_selection_details)
        layout.addLayout(row)

        self.selection_preview = HeatmapSelectionPreview(self)
        self.selection_preview.inspect_row.connect(self._show_selection_details)
        layout.addWidget(self.selection_preview)
        self.preview_overflow = QLabel(self)
        self.preview_overflow.setObjectName("heatmapSelectionOverflow")
        self.preview_overflow.setWordWrap(True)
        self.preview_overflow.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout.addWidget(self.preview_overflow)

    def _open_selection_list(self):
        self._show_selection_details()

    def _show_selection_details(self, initial_row=None):
        from ..dialogs.heatmap_targets import HeatmapSelectionDialog

        dialog = HeatmapSelectionDialog(
            self, self._selection_rows, self._selection_notes,
            initial_row=initial_row, count=self._selection_count,
            hidden_count=self._hidden_count, action_text=self.selection_action.text(),
        )
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.open()

    def _heatmap_fs_field(self, field):
        self.pending_fs_label = QLabel(self)
        self.pending_fs_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        host = _stacked_field(field, self.pending_fs_label)
        self._fs_stack = host.layout()
        return host

    def set_pending_preview(self, count, fs, nfft, *, clock=None):
        """Overlay pending metadata without sampling, changing Fs or emitting edits."""
        if not count:
            if self._pending_summary is not None:
                self._pending_summary = None
                self._fs_stack.setCurrentIndex(0)
                self._preview_section.set_summary(self._committed_summary)
            return
        if count > 1:
            fs_text = preview = "按通道计算"
        else:
            fs_text = f"{fs:.9g} Hz" if fs and isfinite(fs) and fs > 0 else "计算前检查"
            preview = str(nfft) if nfft else "计算前检查"
        if clock is not None:
            from ._sampling_rate import clock_text
            fs_text = clock_text(clock)
        self.pending_fs_label.setToolTip(
            ("按该通道时间戳计算" if clock.fs is not None else clock.reason) if clock else ""
        )
        self.pending_fs_label.setText(fs_text)
        self._fs_stack.setCurrentIndex(1)
        self._pending_summary = f"NFFT · {preview}"
        self._preview_section.set_summary(self._pending_summary)

    def _set_committed_preview(self, summary):
        self._committed_summary = summary
        self._preview_section.set_summary(self._pending_summary or summary)

    def _build_heatmap_actions(self, layout, primary, section):
        self._preview_section = section
        self._pending_summary = None
        self._committed_summary = ""
        self.selection_action = QLabel(self)
        self.selection_action.setTextFormat(Qt.PlainText)
        self.selection_action.setWordWrap(True)
        self.selection_action.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout.addWidget(self.selection_action)
        self._heatmap_primary = primary
        self._heatmap_title = primary.text()
        layout.addWidget(primary)
        self.btn_run_details = QPushButton("查看计算进度", self)
        self.btn_run_details.setProperty("role", "quiet")
        self.btn_run_details.hide()
        layout.addWidget(self.btn_run_details)
        self.set_heatmap_selection(_EMPTY_SELECTION, (), "", 0, False)

    def set_heatmap_selection(self, summary: str, rows, action_text: str,
                              count: int, enabled: bool, *, notes=(), hidden_count=0):
        self._selection_rows = tuple(rows)
        self._selection_notes = tuple(notes)
        self._selection_count = count
        self._hidden_count = hidden_count
        self.selection_summary.setText("已选通道" if count else summary)
        self.selection_summary.setToolTip(summary)
        self.selection_count.setText(str(count))
        self.selection_count.setVisible(count > 0)
        self.selection_preview.set_rows(self._selection_rows)
        omitted = count - len(self._selection_rows)
        limited = bool(self._selection_rows) and omitted > 0
        self.selection_hidden.setText(f"筛选外 {hidden_count}")
        self.selection_hidden.setVisible(hidden_count > 0 and not limited)
        if limited:
            # Large counts can exceed the header width alongside the action.
            hidden = f"筛选外 {hidden_count} · " if hidden_count else ""
            self.preview_overflow.setText(f"{hidden}另有 {omitted} 项，见左侧「已选」")
        self.preview_overflow.setVisible(limited)
        self.selection_summary.setAccessibleName(summary)
        self.btn_selection_details.setVisible(count > 0)
        self.selection_action.setText(action_text)
        self.selection_action.setVisible(bool(action_text))
        self._heatmap_primary.setText(
            self._heatmap_title + (f"（{count}）" if count > 1 else "")
        )
        self._heatmap_primary.setEnabled(enabled and count > 0)
