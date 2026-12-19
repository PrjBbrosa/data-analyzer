"""Selection summary and primary action shared by time-frequency and order."""
from __future__ import annotations

from math import isfinite

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QHBoxLayout, QLabel, QPushButton, QSizePolicy, QStackedLayout,
)

from ..widgets.elided_label import ElidedLabel

_EMPTY_SELECTION = "请在左侧勾选通道"


class HeatmapSelectionMixin:
    """Present the host's selection without writing to source or parameter controls."""

    def _build_heatmap_summary(self, layout):
        row = QHBoxLayout()
        row.setSpacing(6)
        self.selection_summary = ElidedLabel(parent=self)
        row.addWidget(self.selection_summary, 1)
        self.btn_selection_details = QPushButton("查看详情", self)
        self.btn_selection_details.setAccessibleName("查看勾选通道详情")
        self.btn_selection_details.setProperty("role", "link")
        self.btn_selection_details.setFlat(True)
        self.btn_selection_details.setCursor(Qt.PointingHandCursor)
        self.btn_selection_details.setFocusPolicy(Qt.StrongFocus)
        self.btn_selection_details.clicked.connect(self._show_selection_details)
        row.addWidget(self.btn_selection_details)
        layout.addLayout(row)

    def _show_selection_details(self):
        from ..dialogs.heatmap_targets import HeatmapSelectionDialog

        dialog = HeatmapSelectionDialog(self, self._selection_rows, self._selection_notes)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.open()

    def _heatmap_fs_field(self, field):
        self._fs_stack = QStackedLayout()
        self._fs_stack.addWidget(field)
        self.pending_fs_label = QLabel(self)
        self.pending_fs_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self._fs_stack.addWidget(self.pending_fs_label)
        return self._fs_stack

    def set_pending_preview(self, count, fs, nfft):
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
                              count: int, enabled: bool, *, notes=()):
        self._selection_rows = tuple(rows)
        self._selection_notes = tuple(notes)
        self.selection_summary.setText(summary)
        self.selection_summary.setAccessibleName(summary)
        self.btn_selection_details.setVisible(count > 0)
        self.selection_action.setText(action_text)
        self.selection_action.setVisible(bool(action_text))
        self._heatmap_primary.setText(
            self._heatmap_title + (f"（{count}）" if count > 1 else "")
        )
        self._heatmap_primary.setEnabled(enabled and count > 0)
