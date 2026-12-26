"""Search and compare templates without holding a reference to the session."""
from functools import partial

from PyQt5.QtCore import QEvent, QPoint, QSize, Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QPushButton, QSizePolicy, QVBoxLayout,
)

from ...ui_kit.dialog_geometry import SCREEN_MARGIN, move_in_screen
from ...ui_kit.popup_shell import apply_popup_shell
from ...ui_kit.popup_trigger import bind_popup_trigger
from ...ui_kit.widgets import SearchField
from ...ui_kit.widgets.searchable_combo import SearchableComboBox
from .. import view_template as model
from .elided_label import ElidedLabel


class ReplacementCombo(SearchableComboBox):
    """Offer exact candidate names only. Typing or navigating never commits."""

    chosen = pyqtSignal(str)

    def __init__(self, template, missing, files, fids, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setProperty("popupMinWidth", 320)
        rows = model.alias_candidates(template, missing, files, fids)
        with self.candidate_batch():
            for name, unit in rows:
                suffix = f" [{unit}]" if unit else ""
                if missing.unit != unit:
                    suffix = f"  ·  {missing.unit or '无单位'} → {unit or '无单位'}"
                self.addItem(name + suffix, name)
        self.setCurrentIndex(-1)
        self.lineEdit().setPlaceholderText("搜索并选择替代通道" if rows else "无可用替代通道")
        self.setEnabled(bool(rows))
        self.activated.connect(self._chosen)

    def _chosen(self, index):
        if index >= 0 and self.currentText() == self.itemText(index):
            self.chosen.emit(self.itemData(index))


class _Popup(QFrame):
    def __init__(self, parent):
        super().__init__(parent, Qt.Popup)
        apply_popup_shell(self)
        self.setAttribute(Qt.WA_DeleteOnClose)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        surface = QFrame(self)
        surface.setObjectName("viewTemplatePopup")
        outer.addWidget(surface)
        self.body = QVBoxLayout(surface)
        self.body.setContentsMargins(12, 12, 12, 12)
        self.body.setSpacing(8)
        self.rows = QListWidget(self)
        self.rows.setObjectName("viewTemplateRows")
        self.rows.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.rows.setTextElideMode(Qt.ElideRight)
        self.rows.setMouseTracking(True)
        self.rows.setFrameShape(QFrame.NoFrame)
        self.rows.setUniformItemSizes(True)
        self._focus = self.rows

    def _button(self, label, signal):
        button = QPushButton(label, self)
        button.setProperty("role", "quiet")
        button.clicked.connect(partial(self._dispatch, signal))
        return button

    def _dispatch(self, signal, checked=False):
        self.close()
        signal.emit()

    def popup(self, anchor):
        if hasattr(anchor, "isDown"):
            bind_popup_trigger(self, anchor)
        point = anchor.mapToGlobal(anchor.rect().topLeft())
        screen = QApplication.screenAt(point) or QApplication.primaryScreen()
        margin = SCREEN_MARGIN
        area = screen.availableGeometry().adjusted(margin, margin, -margin, -margin)
        self.ensurePolished()
        width = min(max(376, self.minimumSizeHint().width()), area.width())
        chrome = self.sizeHint().height() - self.rows.sizeHint().height()
        height = min(chrome + max(1, min(6, self.rows.count())) * 52 + 12, area.height())
        self.setFixedSize(width, height)
        x = max(area.left(), min(point.x(), area.right() + 1 - width))
        y = point.y() - height - 4
        if y < area.top():
            y = min(point.y() + anchor.height() + 4, area.bottom() + 1 - height)
        pos = QPoint(x, max(area.top(), y))
        move_in_screen(self, pos)
        self.show()
        move_in_screen(self, pos)
        self._focus.setFocus(Qt.PopupFocusReason)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)


def _item(text, data=None):
    item = QListWidgetItem(text)
    item.setData(Qt.UserRole, data)
    item.setToolTip(text)
    item.setSizeHint(QSize(0, 52))
    if data is None:
        item.setFlags(Qt.NoItemFlags)
    return item


class ViewTemplateMenu(_Popup):
    apply_requested = pyqtSignal(str)
    save_requested = pyqtSignal()
    multi_requested = pyqtSignal()
    manage_requested = pyqtSignal()

    def __init__(self, templates, default_id, state, files, parent=None):
        super().__init__(parent)
        self.search = SearchField("搜索 View 模板", self)
        self._focus = self.search
        self._composing = False
        self.search.installEventFilter(self)
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._apply)
        self.body.addWidget(self.search)
        self.body.addWidget(self.rows, 1)
        self.rows.itemClicked.connect(self._apply)
        self.rows.installEventFilter(self)
        self._templates = []
        self._can_apply = any(fid in files for fid in state.attached_file_ids)
        for template in templates:
            marker = "自动 · " if template.id == default_id else ""
            projection = None
            if self._can_apply:
                projection = model.project_template(template, state.attached_file_ids, files)
                if not projection.matched:
                    marker += "无匹配通道 · "
                if projection.missing:
                    marker += f"缺 {len(projection.missing)} 个 · "
            else:
                marker += "先打开文件 · "
            text = f"{marker}{template.name}\n{model.summary(template)}"
            self._templates.append((template, text, bool(projection and projection.matched)))
        self._filter("")
        self.save_button = self._button("把当前 View 存为新模板…", self.save_requested)
        self.save_button.setEnabled(bool(state.checked))
        self.body.addWidget(self.save_button)
        self.multi_button = self._button("套用到多个文件…", self.multi_requested)
        self.multi_button.setEnabled(bool(files and self._templates))
        self.body.addWidget(self.multi_button)
        self.body.addWidget(self._button("管理模板…", self.manage_requested))

    def _filter(self, text):
        self.rows.clear()
        for template, label, enabled in self._templates:
            if text.strip().casefold() in template.name.casefold():
                self.rows.addItem(_item(label, template.id if enabled else None))
        if not self.rows.count():
            self.rows.addItem(_item("没有匹配的模板" if self._templates else "还没有 View 模板"))
        elif self._can_apply:
            self._navigate(-1, 1)

    def _navigate(self, index, step):
        for row in range(index + step, self.rows.count() if step > 0 else -1, step):
            if self.rows.item(row).data(Qt.UserRole):
                self.rows.setCurrentRow(row)
                break

    def _apply(self, item=None):
        item = item or self.rows.currentItem()
        if self._composing:
            return
        if item is not None and item.data(Qt.UserRole) and self.isVisible():
            template_id = item.data(Qt.UserRole)
            self.close()
            self.apply_requested.emit(template_id)

    def eventFilter(self, obj, event):
        if obj is self.search and event.type() == QEvent.InputMethod:
            self._composing = bool(event.preeditString())
        if event.type() == QEvent.KeyPress and not self._composing:
            key = event.key()
            if key == Qt.Key_Escape:
                self.close()
                return True
            if obj is self.search and key in (Qt.Key_Up, Qt.Key_Down):
                self._navigate(self.rows.currentRow(), 1 if key == Qt.Key_Down else -1)
                return True
            if obj is self.rows and key in (Qt.Key_Return, Qt.Key_Enter):
                self._apply()
                return True
        return super().eventFilter(obj, event)


class ViewTemplateStatusPopup(_Popup):
    restore_requested = pyqtSignal()
    save_requested = pyqtSignal()
    update_requested = pyqtSignal()
    replace_requested = pyqtSignal(object, str)

    def __init__(self, template, status, state, files, parent=None):
        super().__init__(parent)
        self._template, self._state, self._files = template, state, dict(files)
        self.replacement = None
        heading = ElidedLabel(template.name, self, tooltip=template.name)
        heading.setObjectName("viewTemplateHeading")
        self.body.addWidget(heading)
        self.body.addWidget(self.rows, 1)
        groups = model.physical_groups(state.attached_file_ids, files)
        for missing in status.missing:
            fid = groups[missing.group][0]
            filename = getattr(files[fid], "filename", fid)
            label = "缺横坐标" if missing.is_x else "缺通道"
            unit = f" [{missing.unit}]" if missing.unit else ""
            self.rows.addItem(_item(f"{label} · {missing.name}{unit}\n{filename}", missing))
        for diff in status.differences:
            detail = f"{diff.label} · 模板 → 当前\n{diff.expected} → {diff.actual}"
            if diff.summary:
                item = _item(f"{diff.label}\n{diff.summary}", diff)
                item.setToolTip(f"{diff.summary}\n{detail}")
            else:
                item = _item(detail, diff)
            self.rows.addItem(item)
        if any(row.is_x for row in status.missing):
            has_x = model.project_template(template, state.attached_file_ids, files).x
            info = "替代横坐标会影响整个 View" if has_x else "横坐标没有换。替代横坐标会影响整个 View"
            self.body.addWidget(QLabel(info, self))
        self._choices = QHBoxLayout()
        self.body.addLayout(self._choices)
        self.rows.currentItemChanged.connect(self._select)
        self.rows.setCurrentRow(0)
        actions = QHBoxLayout()
        actions.addWidget(self._button("恢复成模板", self.restore_requested))
        save = self._button("另存…", self.save_requested)
        save.setEnabled(bool(state.checked))
        actions.addWidget(save)
        actions.addWidget(self._button("更新模板", self.update_requested))
        self.body.addLayout(actions)

    def popup(self, anchor):
        super().popup(anchor)
        # Keep both sides visible even when the first contains many curves.
        fm = self.rows.fontMetrics()
        room = max(0, self.rows.viewport().width() - 28 - fm.horizontalAdvance(" → "))
        for index in range(self.rows.count()):
            item = self.rows.item(index)
            diff = item.data(Qt.UserRole)
            if not isinstance(diff, model.TemplateDifference) or diff.summary:
                continue
            left = min(fm.horizontalAdvance(diff.expected),
                       max(room // 2, room - fm.horizontalAdvance(diff.actual)))
            expected = fm.elidedText(diff.expected, Qt.ElideMiddle, left)
            actual = fm.elidedText(diff.actual, Qt.ElideMiddle, room - left)
            item.setText(f"{diff.label} · 模板 → 当前\n{expected} → {actual}")

    def _select(self, item, previous):
        if self.replacement is not None:
            self._choices.removeWidget(self.replacement)
            self.replacement.hide()
            self.replacement.deleteLater()
            self.replacement = None
        row = item.data(Qt.UserRole) if item else None
        if isinstance(row, model.MissingChannel):
            self.replacement = ReplacementCombo(
                self._template, row, self._files, self._state.attached_file_ids, self,
            )
            self.replacement.chosen.connect(partial(self._replace, row))
            self._choices.addWidget(self.replacement)

    def _replace(self, row, name):
        self.close()
        self.replace_requested.emit(row, name)
