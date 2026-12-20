from __future__ import annotations

from dataclasses import dataclass

from PyQt5.QtCore import QSize, Qt, pyqtSignal
from PyQt5.QtGui import QFontMetrics, QRegion
from PyQt5.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QWidget,
)

from .widgets.task_preview import TaskPreview


@dataclass(frozen=True)
class ProgressTask:
    """Optional details for an ordinary import or a multi-output FRF group."""

    title: str
    name: str
    path: str = ""
    show_percent: bool = False
    cancel_label: str = "取消"
    cancel_enabled: bool = True


class _ClippedProgressLabel(QLabel):
    """QLabel whose paint is masked to its contents rect (no overflow into the bar)."""

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        # Clip only in X so '%' descent is not shaved by a contents-rect mask.
        # The original mask matched contentsRect() exactly and cut ~1px off
        # the bottom of the glyph in the 32px status pill.
        cr = self.contentsRect()
        self.setMask(QRegion(cr.adjusted(0, -2, 0, 3)))
        parent = self.parentWidget()
        refresh = getattr(parent, "_refresh_label_elision", None)
        if callable(refresh):
            refresh()


class _StatusCancelButton(QPushButton):
    """Focusable status-bar cancel. Escape activates it only while it is armed."""

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        parent = self.parentWidget()
        armed = bool(getattr(parent, "_cancel_shown", False))
        if event.key() == Qt.Key_Escape and armed and self.isEnabled():
            self.click()
            event.accept()
            return
        super().keyPressEvent(event)


class ComputeProgressWidget(QWidget):
    """Compact status-bar progress indicator for chart compute / file load work.

    Label and bar sit side-by-side without overlapping.  The widget grows with
    the label up to ``_MAX_WIDTH``; longer text is elided so the fixed-width
    bar stays fully visible. The cancel control stays hidden for ordinary
    compute. An import arms it for one request and disconnects that request
    when the import ends.
    """

    cancel_requested = pyqtSignal()
    started = pyqtSignal()
    stopped = pyqtSignal()

    _BAR_WIDTH = 160
    # QSS ``border: 1px`` on #computeProgressBar inflates the laid-out slot.
    _BAR_FRAME = 2
    _H_MARGIN = 8
    # Keep a clear gap so '%' ink cannot kiss the rounded bar tip.
    _SPACING = 12
    # Extra slack inside the sizeHint for QSS padding / ClearType overhang.
    # Elision uses the label contentsRect, which already excludes padding —
    # do not subtract this again or the design string elides by 1–2px.
    _TEXT_PAD = 6
    # Wide enough for "加载 1/1 · 读取 CAN 帧 · 100%" at the status-bar font.
    _MAX_WIDTH = 520
    _MIN_LABEL_WIDTH = 72

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("computeProgressWidget")
        self._label_prefix = ""
        self._full_label = ""
        self._eliding = False
        self._cancel_shown = False
        self._reserved_label = ""
        self._task_frame = None

        self.label = _ClippedProgressLabel(self)
        self.label.setObjectName("computeProgressLabel")
        self.label.setTextFormat(Qt.PlainText)
        self.label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.label.setMinimumWidth(self._MIN_LABEL_WIDTH)
        self.label.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        # QSS padding gives QLabel a nonzero frameWidth. Its default indent=-1
        # then shifts text by half an 'x', outside our measured text budget and
        # into the mask at the trailing '%'. Layout/QSS already own spacing.
        self.label.setIndent(0)

        self.bar = QProgressBar(self)
        self.bar.setObjectName("computeProgressBar")
        self.bar.setTextVisible(False)
        self.bar.setFixedWidth(self._BAR_WIDTH)
        self.bar.setFixedHeight(8)
        self.bar.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._preview = TaskPreview(self)

        self.cancel_button = _StatusCancelButton("取消导入", self)
        self.cancel_button.setObjectName("computeProgressCancel")
        self.cancel_button.setAccessibleName("取消导入")
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.setDefault(False)
        self.cancel_button.setFocusPolicy(Qt.StrongFocus)
        self.cancel_button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.cancel_button.setVisible(False)
        self.cancel_button.clicked.connect(self._emit_cancel)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(self._H_MARGIN, 0, self._H_MARGIN, 0)
        layout.setSpacing(self._SPACING)
        layout.addWidget(self.label, 1)
        layout.addWidget(self.bar, 0)
        layout.addWidget(self.cancel_button, 0)
        layout.setAlignment(self.bar, Qt.AlignVCenter)
        layout.setAlignment(self.cancel_button, Qt.AlignVCenter)

        self.setMaximumWidth(self._MAX_WIDTH)
        # Preferred (not Maximum): status-bar permanent widgets with stretch-0
        # neighbours honor sizeHint only when the policy asks for it. Maximum
        # lets the bar keep us at minimumSizeHint while we paint full text.
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.setVisible(False)

    def _bar_slot_width(self) -> int:
        """Painted progress-bar slot, including QSS border inflation.

        ``setFixedWidth(_BAR_WIDTH)`` is the inner width. A 1px QSS border on
        each side makes the laid-out bar 162px; sizeHint must match or the
        label is 2px short and elides ``32%`` to ``3…``.
        """
        return max(
            self._BAR_WIDTH + self._BAR_FRAME,
            int(self.bar.width() or 0),
        )

    def _cancel_slot_width(self) -> int:
        """Laid-out cancel width from the button's own hint, or zero when hidden."""
        if not self._cancel_shown:
            return 0
        return max(
            1,
            int(self.cancel_button.sizeHint().width()),
            int(self.cancel_button.minimumWidth()),
        )

    def _chrome_width(self) -> int:
        cancel = self._cancel_slot_width()
        extra = (self._SPACING + cancel) if cancel else 0
        return (2 * self._H_MARGIN) + self._SPACING + self._bar_slot_width() + extra

    def _text_width(self, text: str) -> int:
        """Advance width for ``text``, with a CJK-safe fallback.

        Some offscreen / substitute-font setups report ``horizontalAdvance`` 0
        for Chinese phase labels; without a fallback Preferred sizeHint
        collapses to the minimum slot and the status bar never grows.
        """
        metrics = QFontMetrics(self.label.font())
        width = metrics.horizontalAdvance(text)
        if width <= 0 and text:
            width = max(
                len(text) * max(1, metrics.averageCharWidth()),
                self._MIN_LABEL_WIDTH,
            )
        return width + self._TEXT_PAD

    def sizeHint(self) -> QSize:
        text = self._reserved_label or self._full_label or self.label.text() or " "
        label_w = self._text_width(text)
        width = min(
            self._MAX_WIDTH,
            max(
                self._chrome_width() + self._MIN_LABEL_WIDTH,
                self._chrome_width() + label_w,
            ),
        )
        height = max(24, self.label.sizeHint().height(), self.bar.sizeHint().height())
        if self._cancel_shown:
            height = max(height, self.cancel_button.sizeHint().height())
        return QSize(width, height)

    def minimumSizeHint(self) -> QSize:
        return QSize(self._chrome_width() + self._MIN_LABEL_WIDTH, 24)

    def _label_text_budget(self) -> int:
        """Pixels available for painted label copy in the current layout."""
        max_budget = self._MAX_WIDTH - self._chrome_width()
        if self.width() <= self._chrome_width():
            return max_budget
        layout_budget = self.width() - self._chrome_width()
        contents = self.label.contentsRect().width()
        # contentsRect already excludes QSS padding-right. Prefer it once the
        # label has a real slot; ignore stub widths that would force "F…".
        if contents >= self._MIN_LABEL_WIDTH:
            layout_budget = min(layout_budget, contents)
        return max(self._MIN_LABEL_WIDTH, min(max_budget, layout_budget))

    def _realize_internal_slot(self) -> None:
        """Commit this widget's layout without pumping the Qt event loop."""
        layout = self.layout()
        if layout is not None:
            layout.activate()

    def commit_host_slot(self) -> None:
        """Re-elide after the host has applied our sizeHint to geometry.

        ``updateGeometry()`` only queues a LayoutRequest. Plot-phase updates
        repaint without ``processEvents``, so the status-bar owner must
        ``layout().activate()`` first, then call this. Own-layout activate
        covers the case where the outer width is unchanged but the label
        contentsRect moved.
        """
        self._realize_internal_slot()
        self._refresh_label_elision()

    def _apply_label_text(self, text: str) -> None:
        # Order: full copy → request/realize the slot we can own → elide to
        # the resulting contentsRect. A layout-managed parent (QStatusBar)
        # still has to activate *its* layout; we never resize those siblings.
        self._full_label = str(text)
        self.label.setToolTip(self._full_label)
        self.updateGeometry()
        # setVisible(True) adjustSize()'s to the *previous* sizeHint. When the
        # label grows (phase · percent) under no parent layout, grow ourselves
        # so unit tests / free hosts keep the full string. A layout-managed
        # parent (QStatusBar) owns geometry — we only elide to the slot it
        # gave us. Never leave full un-elided text on a narrow label: QLabel
        # paints past its rect and the '%' lands under the bar chunk.
        parent = self.parentWidget()
        managed = parent is not None and parent.layout() is not None
        if not managed:
            hint = self.sizeHint()
            if self.width() < hint.width():
                self.resize(hint.width(), max(self.height(), hint.height()))
        self._realize_internal_slot()
        self._refresh_label_elision()

    def _refresh_label_elision(self) -> None:
        if not self._full_label or self._eliding:
            return
        self._eliding = True
        try:
            metrics = QFontMetrics(self.label.font())
            budget = max(1, self._label_text_budget())
            full_w = metrics.horizontalAdvance(self._full_label)
            if full_w <= 0 and self._full_label:
                full_w = max(
                    len(self._full_label) * max(1, metrics.averageCharWidth()),
                    self._MIN_LABEL_WIDTH,
                )
            if full_w <= budget:
                self.label.setText(self._full_label)
            else:
                self.label.setText(
                    metrics.elidedText(self._full_label, Qt.ElideRight, budget)
                )
        finally:
            self._eliding = False

    def show_cancel_action(self, label: str, *, enabled: bool) -> None:
        """Show the measured cancel control. Ordinary compute never calls this."""
        text = str(label or "取消导入")
        self._cancel_shown = True
        self.cancel_button.setText(text)
        self.cancel_button.setAccessibleName(text)
        metrics = QFontMetrics(self.cancel_button.font())
        text_width = metrics.horizontalAdvance(text)
        if text_width <= 0 and text:
            text_width = len(text) * max(1, metrics.averageCharWidth())
        self.cancel_button.setMinimumWidth(max(1, text_width + 18))
        self.cancel_button.setEnabled(bool(enabled))
        self.cancel_button.setVisible(True)
        self.updateGeometry()
        if self._full_label:
            self._apply_label_text(self._full_label)
        else:
            self._realize_internal_slot()

    def clear_cancel_action(self) -> None:
        if not self._cancel_shown:
            return
        self._cancel_shown = False
        self.cancel_button.setEnabled(False)
        self.cancel_button.setVisible(False)
        self.cancel_button.setMinimumWidth(0)
        self.updateGeometry()
        if self._full_label:
            self._apply_label_text(self._full_label)

    def _emit_cancel(self) -> None:
        if not self._cancel_shown or not self.cancel_button.isEnabled():
            return
        self.cancel_requested.emit()

    def _reset_task(self) -> None:
        self._task_frame = None
        self._reserved_label = ""
        self._preview.clear()
        self.bar.setToolTip("")
        # A press on a previous task must never cancel its successor.
        self.cancel_button.setDown(False)
        self.clear_cancel_action()

    def begin(self, label: str, total: int | None = None) -> None:
        self._reset_task()
        self.started.emit()
        self._label_prefix = str(label)
        self._apply_label_text(self._label_prefix)
        if total is None or total <= 0:
            self.bar.setRange(0, 0)
        else:
            self.bar.setRange(0, int(total))
            self.bar.setValue(0)
        self.setVisible(True)

    def set_task_progress(
        self, current: int, total: int, label: str, task: ProgressTask,
    ) -> bool:
        """Apply a token-checked frame. Return whether the host needs new geometry."""
        current = max(0, min(current, total))
        frame = (current, total, label, task)
        if frame == self._task_frame:
            return False
        self._task_frame = frame
        percent = task.show_percent and total > 0
        reserved = f"{label} · 100%" if percent else label
        text = f"{label} · {round(100 * current / total)}%" if percent else label
        relayout = self._reserved_label != reserved
        self._reserved_label = reserved

        if not task.cancel_label:
            relayout |= self._cancel_shown
            self.clear_cancel_action()
        elif not self._cancel_shown or self.cancel_button.text() != task.cancel_label:
            self.show_cancel_action(task.cancel_label, enabled=task.cancel_enabled)
            relayout = True
        elif self.cancel_button.isEnabled() != task.cancel_enabled:
            self.cancel_button.setEnabled(task.cancel_enabled)

        if self.bar.maximum() != total:
            self.bar.setRange(0, total)
        if total > 0 and self.bar.value() != current:
            self.bar.setValue(current)
        if relayout:
            self._apply_label_text(text)
        elif text != self._full_label:
            self._full_label = text
            self._refresh_label_elision()
        if task.name:
            self._preview.set_content(task.title, task.name, task.path)
        else:
            self._preview.clear()
        tooltip = task.path or text
        if self.label.toolTip() != tooltip:
            self.label.setToolTip(tooltip)
        if self.bar.toolTip() != tooltip:
            self.bar.setToolTip(tooltip)
        return relayout

    def set_progress(
        self,
        current: int,
        total: int,
        label: str | None = None,
        *,
        show_percent: bool = True,
    ) -> None:
        if label is not None:
            self._label_prefix = str(label)
        if total <= 0:
            self.bar.setRange(0, 0)
            self._apply_label_text(self._label_prefix)
            self.setVisible(True)
            return

        total_value = int(total)
        current_value = max(0, min(int(current), total_value))
        self.bar.setRange(0, total_value)
        self.bar.setValue(current_value)
        percentage = int(round(100 * current_value / total_value))
        self._apply_label_text(
            f"{self._label_prefix} · {percentage}%" if show_percent else self._label_prefix
        )
        self.setVisible(True)

    def finish(self, label: str | None = None) -> None:
        self._reset_task()
        if label is not None:
            self._apply_label_text(label)
        self.label.setToolTip("")
        self.setVisible(False)
        self.stopped.emit()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        # Parent may give less than sizeHint; re-elide so the bar stays
        # fully visible without the label ink overlapping it.
        self._refresh_label_elision()
