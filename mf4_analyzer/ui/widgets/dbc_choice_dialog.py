"""「为 xxx.blf 选择 DBC」: one dialog for picking, building and managing DBC sets.

Review plan 2026-12-11 T3; prototype
``docs/analyzer/ui-prototypes/2026-12-11-dbc-memory-certainty.html``. It
replaces the old QMessageBox / QInputDialog / QFileDialog chain. The dialog
never probes a log itself: a set the user builds or edits comes back as a
``DbcChoice(action="probe")`` and the import workflow shows the dialog again
with the probe's evidence. Remembered sets are managed in a second page of the
same dialog; there is deliberately no other entry for them.
"""
from __future__ import annotations

from collections import Counter
from functools import partial
import os

from PyQt5.QtCore import QEvent, QPoint, Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QApplication, QCheckBox, QDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QLayout, QLineEdit,
    QMenu, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QStackedWidget,
    QToolButton, QVBoxLayout, QWidget,
)

from ...blf_dbc_choice import DbcChoice, short_folder, short_set_label
from ...blf_dbc_library import LIBRARY_MAX
from ..hints import DBC_CARD_SELECTION_HINT
from .elided_label import ElidedLabel


def _basename(path) -> str:
    return os.path.basename(os.fspath(path))


#: Conflict lines shown before 「展开」 (review plan T4).
CONFLICT_LINES_VISIBLE = 8


def _selectable(view) -> bool:
    """A card can be selected to open it, or (conflict) to read and skip its conflicts."""
    return view.usable or view.state == "conflict"


def _clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.hide()
            widget.deleteLater()
        elif item.layout() is not None:
            _clear_layout(item.layout())


def _show_layout_widgets(layout) -> None:
    """Make newly inserted widgets count toward size hints in this event turn."""
    for index in range(layout.count()):
        item = layout.itemAt(index)
        if item.widget() is not None:
            item.widget().show()
        elif item.layout() is not None:
            _show_layout_widgets(item.layout())


class _CandidateCard(QFrame):
    """One DBC set: name, one tag, status and a coverage bar."""

    picked = pyqtSignal(object)
    stepped = pyqtSignal(object, int)
    activated = pyqtSignal(object)

    def __init__(self, view, *, selected, label=None, folder="", parent=None):
        super().__init__(parent)
        self.view = view
        self.setObjectName("DbcChoiceCard")
        self.setProperty("selected", bool(selected))
        self.setProperty("state", view.state)
        self.setCursor(Qt.PointingHandCursor if _selectable(view) else Qt.ArrowCursor)
        self.setFocusPolicy(Qt.StrongFocus if _selectable(view) else Qt.NoFocus)
        self.setToolTip(f"{view.name}\n{view.tooltip}".rstrip())
        self.setAccessibleName(" ".join(part for part in (view.name, folder, view.status_text) if part))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 8, 8)
        lay.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(6)
        name = ElidedLabel(label if label is not None else view.name, self, tooltip=self.toolTip())
        name.setObjectName("DbcChoiceCardName")
        # Keep a duplicate's distinguishing folder visible when the wide name elides.
        name_row = QHBoxLayout()
        name_row.setSpacing(4)
        name_row.addWidget(name, 1)
        if folder:
            suffix = ElidedLabel(folder, self, tooltip=self.toolTip())
            suffix.setObjectName("DbcChoiceCardFolder")
            suffix.setFixedWidth(min(92, suffix.fontMetrics().horizontalAdvance(folder) + 4))
            name_row.addWidget(suffix)
        top.addLayout(name_row, 1)
        tag = QLabel(view.tag, self)
        tag.setObjectName("DbcChoiceTag")
        tag.setProperty("tag", view.tag)
        top.addWidget(tag)
        status = QLabel(view.status_text, self)
        status.setObjectName("DbcChoiceStatus")
        status.setProperty("state", view.state)
        top.addWidget(status)
        self.menu_button = QToolButton(self)
        self.menu_button.setObjectName("DbcChoiceCardMore")
        self.menu_button.setText("⋯")
        self.menu_button.setAutoRaise(True)
        self.menu_button.setPopupMode(QToolButton.InstantPopup)
        self.menu_button.setAccessibleName("更多")
        self.menu_button.setVisible(view.record_id is not None)
        top.addWidget(self.menu_button)
        lay.addLayout(top)
        if view.state == "missing":
            self.locate_button = QPushButton("定位…", self)
            self.locate_button.setObjectName("DbcChoiceLocate")
            self.locate_button.setToolTip("\n".join(view.missing))
            row = QHBoxLayout()
            row.addStretch(1)
            row.addWidget(self.locate_button)
            lay.addLayout(row)
        elif view.coverage is not None:
            meter = QProgressBar(self)
            meter.setObjectName("DbcChoiceMeter")
            meter.setTextVisible(False)
            meter.setRange(0, 100)
            meter.setFixedHeight(4)
            meter.setValue(int(round(view.coverage * 100)))
            meter.setAccessibleName(view.status_text)
            meter.setProperty("state", view.state)
            lay.addWidget(meter)
        if view.state != "missing":
            self.locate_button = None

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and _selectable(self.view):
            self.picked.emit(self.view.identity)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton and self.view.usable:
            self.activated.emit(self.view.identity)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
        if _selectable(self.view):
            key = event.key()
            if key in (Qt.Key_Up, Qt.Key_Down):
                self.stepped.emit(self.view.identity, -1 if key == Qt.Key_Up else 1)
                event.accept()
                return
            if key in (Qt.Key_Return, Qt.Key_Enter):
                self.activated.emit(self.view.identity)
                event.accept()
                return
        super().keyPressEvent(event)


class DbcChoiceDialog(QDialog):
    """Pick a DBC set for one CAN log; ``choice`` holds the answer after ``exec_``.

    ``views_factory`` returns the current :class:`CandidateView` list; it is
    called again after every change to the library made here. ``pick_files``
    opens the file picker and returns a list of paths (the window's
    ``_prompt_blf_dbc`` seam).
    """

    def __init__(self, log_name, facts, views_factory, *, library=None, folder=None,
                 note="", selected=None, pick_files=None, parent=None):
        super().__init__(parent)
        self.setObjectName("DbcChoiceDialog")
        self.setWindowTitle("选择 DBC")
        self.setModal(True)
        self.choice = None
        self._views_factory = views_factory
        self._library = library
        self._folder = folder
        self._pick_files = pick_files
        self._selected = selected
        self._views = []
        self._cards = {}
        self._name_drafts = {}
        self._choice_scroll_restore = None
        self._conflict_reveal_pending = False
        self._restore_card_scroll = QTimer(self)
        self._restore_card_scroll.setSingleShot(True)
        self._restore_card_scroll.timeout.connect(self._restore_choice_scroll)
        self._reveal_conflicts = QTimer(self)
        self._reveal_conflicts.setSingleShot(True)
        self._reveal_conflicts.timeout.connect(self._scroll_to_conflicts)
        self._fit_work_area = QTimer(self)
        self._fit_work_area.setSingleShot(True)
        self._fit_work_area.timeout.connect(self._keep_in_work_area)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(8)
        title = ElidedLabel(f"为 {log_name} 选择 DBC", self)
        title.setObjectName("DbcChoiceTitle")
        root.addWidget(title)
        self._facts = QLabel(facts, self)
        self._facts.setObjectName("DbcChoiceFacts")
        self._facts.setVisible(bool(facts))
        root.addWidget(self._facts)
        self._note = QLabel(note, self)
        self._note.setObjectName("DbcChoiceNote")
        self._note.setWordWrap(True)
        self._note.setVisible(bool(note))
        root.addWidget(self._note)

        self._stack = QStackedWidget(self)
        root.addWidget(self._stack, 1)
        self._stack.addWidget(self._build_choose_page())
        self._stack.addWidget(self._build_manage_page())
        desktop = (parent.screen() if parent is not None else self.screen()).availableGeometry()
        self.resize(min(520, desktop.width() - 24), min(520, desktop.height() - 48))
        self._refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self._fit_work_area.start(0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.isVisible():
            self._fit_work_area.start(0)

    def _keep_in_work_area(self):
        desktop = self.screen().availableGeometry()
        frame = self.frameGeometry()
        x = max(desktop.x(), min(frame.x(), desktop.right() + 1 - frame.width()))
        y = max(desktop.y(), min(frame.y(), desktop.bottom() + 1 - frame.height()))
        target = QPoint(x, y)
        if target != frame.topLeft():
            self.move(target)

    # -- choose page -------------------------------------------------------
    def _build_choose_page(self):
        page = QWidget(self)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        scroll = QScrollArea(page)
        scroll.setObjectName("DbcChoiceScroll")
        scroll.setAccessibleDescription(DBC_CARD_SELECTION_HINT)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        host = QWidget(scroll)
        host.setObjectName("DbcChoiceCards")
        self._cards_layout = QVBoxLayout(host)
        self._cards_layout.setSizeConstraint(QLayout.SetMinimumSize)
        self._cards_layout.setContentsMargins(0, 0, 0, 0)
        self._cards_layout.setSpacing(6)
        scroll.setWidget(host)
        self._candidate_scroll = scroll
        scroll.verticalScrollBar().rangeChanged.connect(self._schedule_choice_scroll_restore)
        lay.addWidget(scroll, 1)

        self._editor_scroll = QScrollArea(page)
        self._editor_scroll.setFrameShape(QFrame.NoFrame)
        self._editor_scroll.setWidgetResizable(True)
        self._editor = QFrame()
        self._editor.setObjectName("DbcChoiceEditor")
        self._editor_layout = QVBoxLayout(self._editor)
        self._editor_layout.setSizeConstraint(QLayout.SetMinimumSize)
        self._editor_layout.setContentsMargins(10, 6, 10, 6)
        self._editor_layout.setSpacing(2)
        self._editor_scroll.setWidget(self._editor)
        self._editor_scroll.verticalScrollBar().rangeChanged.connect(self._schedule_conflict_reveal)
        self._editor.installEventFilter(self)
        lay.addWidget(self._editor_scroll)

        links = QHBoxLayout()
        self._new_button = QPushButton("＋ 新建组合", page)
        self._new_button.setObjectName("DbcChoiceLink")
        self._new_button.setToolTip("从任意文件夹选择一个或多个 DBC")
        self._new_button.clicked.connect(self._on_new_set)
        links.addWidget(self._new_button)
        links.addStretch(1)
        self._manage_button = QPushButton("管理", page)
        self._manage_button.setObjectName("DbcChoiceLink")
        self._manage_button.clicked.connect(self._show_manage)
        links.addWidget(self._manage_button)
        lay.addLayout(links)
        self._capacity = QLabel("", page)
        self._capacity.setObjectName("DbcChoiceCapacity")
        lay.addWidget(self._capacity)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self._remember = QCheckBox("记住", page)
        self._remember.setChecked(True)
        self._remember.toggled.connect(self._on_remember_toggled)
        footer.addWidget(self._remember)
        self._name = QLineEdit(page)
        self._name.setObjectName("DbcChoiceName")
        self._name.setPlaceholderText("名称")
        self._name.textEdited.connect(self._remember_name_draft)
        footer.addWidget(self._name, 1)
        lay.addLayout(footer)
        self._rule = QCheckBox("此文件夹以后自动使用", page)
        self._rule.setToolTip("" if self._folder is None else str(self._folder))
        self._rule.toggled.connect(self._on_rule_toggled)
        lay.addWidget(self._rule)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("取消", page)
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self._open = QPushButton("打开", page)
        self._open.setObjectName("DbcChoiceOpen")
        self._open.setDefault(True)
        self._open.clicked.connect(self._on_open)
        buttons.addWidget(self._open)
        lay.addLayout(buttons)
        return page

    def _refresh(self):
        position = self._candidate_scroll.verticalScrollBar().value()
        focused = self.focusWidget()
        restore_focus = isinstance(focused, _CandidateCard)
        self._views = list(self._views_factory())
        labels = [short_set_label(view.name, view.paths) for view in self._views]
        counts = Counter(labels)
        folders = [short_folder(os.path.dirname(view.paths[0])) if counts[label] > 1 else ""
                   for view, label in zip(self._views, labels)]
        folder_counts = Counter(zip(labels, folders))
        seen_folders = Counter()
        usable = [view for view in self._views if view.usable]
        if self._selected not in {view.identity for view in self._views if _selectable(view)}:
            self._selected = usable[0].identity if usable else None
        _clear_layout(self._cards_layout)
        self._cards.clear()
        if not self._views:
            empty = QLabel("没有找到 DBC", self)
            empty.setObjectName("DbcChoiceEmpty")
            empty.setAlignment(Qt.AlignCenter)
            self._cards_layout.addWidget(empty)
            pick = QPushButton("选择文件…", self)
            pick.setObjectName("DbcChoicePick")
            pick.clicked.connect(self._on_new_set)
            self._cards_layout.addWidget(pick, 0, Qt.AlignHCenter)
        blocked_header = False
        for view, label, folder in zip(self._views, labels, folders):
            if not view.usable and not blocked_header:
                header = QLabel("不能直接使用", self)
                header.setObjectName("DbcChoiceGroup")
                self._cards_layout.addWidget(header)
                blocked_header = True
            key = (label, folder)
            if folder_counts[key] > 1:
                seen_folders[key] += 1
                folder = f"{folder} · {seen_folders[key]}"
            card = _CandidateCard(view, selected=view.identity == self._selected,
                                  label=label, folder=folder, parent=self)
            self._cards[view.identity] = card
            card.picked.connect(self._on_card_picked)
            card.stepped.connect(self._on_card_step)
            card.activated.connect(self._on_card_activate)
            if view.record_id is not None:
                card.menu_button.setMenu(self._card_menu(card, view))
            if card.locate_button is not None:
                card.locate_button.clicked.connect(partial(self._on_locate, view))
            self._cards_layout.addWidget(card)
        self._cards_layout.addStretch(1)
        count = 0 if self._library is None else len(self._library.records)
        self._manage_button.setText(f"管理（{count}）")
        self._manage_button.setVisible(count > 0)
        self._capacity.setText(f"已记住 {count}/{LIBRARY_MAX} · 新组合会替换最久未用的")
        self._capacity.setVisible(self._library is not None and self._library.near_capacity())
        _show_layout_widgets(self._cards_layout)
        self._cards_layout.activate()
        self._sync_selection()
        self._candidate_scroll.setMinimumHeight(
            max((card.sizeHint().height() for card in self._cards.values()), default=0)
        )
        if restore_focus and self._selected in self._cards:
            self._cards[self._selected].setFocus(Qt.OtherFocusReason)
        self._choice_scroll_restore = position
        self._schedule_choice_scroll_restore()

    def _schedule_choice_scroll_restore(self):
        if self._choice_scroll_restore is not None:
            self._restore_card_scroll.start(0)

    def _restore_choice_scroll(self):
        scrollbar = self._candidate_scroll.verticalScrollBar()
        viewport = self._candidate_scroll.viewport()
        expected_range = self._cards_layout.minimumSize().height() - viewport.height()
        if scrollbar.maximum() < expected_range:
            return
        position = self._choice_scroll_restore
        self._choice_scroll_restore = None
        scrollbar.setValue(position)
        self._ensure_selected_visible()

    def _ensure_selected_visible(self):
        card = self._cards.get(self._selected)
        if card is not None:
            self._candidate_scroll.ensureWidgetVisible(card, 0, 0)

    def _card_menu(self, card, view):
        menu = QMenu(card)
        menu.addAction("改名…", partial(self._on_rename, view))
        menu.addAction("取消固定" if view.pinned else "固定", partial(self._on_pin, view))
        if view.has_rule:
            menu.addAction("取消自动", partial(self._on_drop_rule, view))
        menu.addAction("移除", partial(self._on_forget, view))
        return menu

    def _selected_view(self):
        return next((view for view in self._views if view.identity == self._selected), None)

    def _sync_selection(self):
        for index in range(self._cards_layout.count()):
            card = self._cards_layout.itemAt(index).widget()
            if isinstance(card, _CandidateCard):
                card.setProperty("selected", card.view.identity == self._selected)
                card.style().unpolish(card)
                card.style().polish(card)
        view = self._selected_view()
        self._rebuild_editor(view)
        self._open.setEnabled(view is not None and view.usable)
        self._open.setText("仍然打开" if view is not None and view.state in ("weak", "incomplete")
                           else "打开")
        self._name.setText("" if view is None else self._name_drafts.get(view.identity, view.name))
        self._name.setEnabled(view is not None and self._remember.isChecked())
        strong = view is not None and view.state == "strong" and self._folder is not None
        self._rule.setEnabled(strong)
        self._rule.setChecked(bool(strong and view.has_rule))
        folder = "" if self._folder is None else self._rule.fontMetrics().elidedText(
            short_folder(self._folder), Qt.ElideMiddle, 160
        )
        self._rule.setText(f"「{folder}」文件夹以后自动使用" if folder else "此文件夹以后自动使用")

    def _rebuild_editor(self, view):
        self._reveal_conflicts.stop()
        self._conflict_reveal_pending = False
        _clear_layout(self._editor_layout)
        self._editor_scroll.setVisible(view is not None)
        if view is None:
            return
        for path in view.paths:
            row = QHBoxLayout()
            row.setSpacing(6)
            name = ElidedLabel(_basename(path), self._editor, tooltip=path)
            name.setObjectName("DbcChoiceFile")
            name.setToolTip(path)
            row.addWidget(name, 1)
            state = ""
            if path in view.missing:
                state = "找不到"
            elif view.failure_path and os.path.normcase(view.failure_path) == os.path.normcase(path):
                state = "有冲突" if view.state == "conflict" else "无法读取"
            if state:
                label = QLabel(state, self._editor)
                label.setObjectName("DbcChoiceFileState")
                label.setToolTip(view.failure_text)
                row.addWidget(label)
            if len(view.paths) > 1:
                remove = QToolButton(self._editor)
                remove.setObjectName("DbcChoiceFileRemove")
                remove.setText("×")
                remove.setAutoRaise(True)
                remove.setToolTip("从组合中移除")
                remove.setAccessibleName(f"移除 {_basename(path)}")
                remove.clicked.connect(partial(self._on_remove_file, view, path))
                row.addWidget(remove)
            self._editor_layout.addLayout(row)
        add = QPushButton("＋ 添加文件", self._editor)
        add.setObjectName("DbcChoiceLink")
        add.clicked.connect(partial(self._on_add_files, view))
        self._editor_layout.addWidget(add, 0, Qt.AlignLeft)
        if view.state == "conflict" and view.conflict_lines:
            self._add_conflict_panel(view)
        _show_layout_widgets(self._editor_layout)
        self._editor_layout.activate()
        self._update_editor_height()
        self._editor_scroll.verticalScrollBar().setValue(0)

    def eventFilter(self, watched, event):
        if watched is self._editor and event.type() == QEvent.LayoutRequest:
            self._update_editor_height()
        return super().eventFilter(watched, event)

    def _update_editor_height(self):
        limit = min(156, self.screen().availableGeometry().height() // 4)
        self._editor_scroll.setFixedHeight(min(limit, self._editor_layout.sizeHint().height()))

    def _add_conflict_panel(self, view):
        """The conflicts of the selected set: first lines, 展开, 复制, and the skip offer."""
        self._expand_button = None
        header = QLabel(f"{view.conflict_total} 处冲突", self._editor)
        header.setObjectName("DbcChoiceConflictHeader")
        self._editor_layout.addWidget(header)
        self._conflict_heading = header
        self._conflict_text = QPlainTextEdit(self._editor)
        self._conflict_text.setObjectName("DbcChoiceConflicts")
        self._conflict_text.setReadOnly(True)
        self._conflict_text.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self._conflict_text.setMaximumHeight(140)
        self._conflict_lines = list(view.conflict_lines)
        more = view.conflict_total - len(self._conflict_lines)
        if more > 0:
            self._conflict_lines.append(f"另有 {more} 处未列出")
        self._conflict_text.setPlainText("\n".join(self._conflict_lines[:CONFLICT_LINES_VISIBLE]))
        self._editor_layout.addWidget(self._conflict_text)
        row = QHBoxLayout()
        hidden = len(self._conflict_lines) - CONFLICT_LINES_VISIBLE
        if hidden > 0:
            self._expand_button = QPushButton(f"展开其余 {hidden} 条", self._editor)
            self._expand_button.setObjectName("DbcChoiceLink")
            self._expand_button.clicked.connect(self._on_expand_conflicts)
            row.addWidget(self._expand_button)
        copy = QPushButton("复制", self._editor)
        copy.setObjectName("DbcChoiceLink")
        copy.clicked.connect(self._on_copy_conflicts)
        row.addWidget(copy)
        row.addStretch(1)
        if view.skip_count:
            skip = QPushButton(f"跳过这 {view.skip_count} 条报文并打开", self._editor)
            skip.setObjectName("DbcChoiceSkip")
            skip.setToolTip("其余报文照常解码；跳过的报文写进导入详情")
            skip.clicked.connect(partial(self._on_skip_conflicts, view))
            row.addWidget(skip)
        self._editor_layout.addLayout(row)

    def _on_expand_conflicts(self):
        self._conflict_text.setPlainText("\n".join(self._conflict_lines))
        self._expand_button.hide()

    def _on_copy_conflicts(self):
        QApplication.clipboard().setText("\n".join(self._conflict_lines))

    def _on_skip_conflicts(self, view):
        self._finish("open", view.paths, skip_conflicts=True)

    # -- choose page actions -------------------------------------------------
    def _on_card_picked(self, identity):
        if any(view.identity == identity and _selectable(view) for view in self._views):
            if identity != self._selected:
                self._selected = identity
                self._sync_selection()
            self._ensure_selected_visible()

    def _on_card_step(self, identity, step):
        selectable = [view.identity for view in self._views if _selectable(view)]
        index = selectable.index(identity) + step
        if 0 <= index < len(selectable):
            target = selectable[index]
            self._on_card_picked(target)
            self._cards[target].setFocus(Qt.OtherFocusReason)

    def _on_card_activate(self, identity):
        self._on_card_picked(identity)
        view = self._selected_view()
        if view.usable:
            self._on_open()
        elif view.conflict_lines:
            if self._expand_button is not None:
                self._on_expand_conflicts()
            self._conflict_reveal_pending = True
            self._schedule_conflict_reveal()

    def _schedule_conflict_reveal(self):
        if self._conflict_reveal_pending:
            self._reveal_conflicts.start(0)

    def _scroll_to_conflicts(self):
        scroll = self._editor_scroll
        scrollbar = scroll.verticalScrollBar()
        expected_range = self._editor_layout.minimumSize().height() - scroll.viewport().height()
        if scrollbar.maximum() < expected_range:
            return
        self._conflict_reveal_pending = False
        scrollbar.setValue(self._conflict_heading.y())

    def _remember_name_draft(self, text):
        if self._selected is not None:
            self._name_drafts[self._selected] = text

    def _on_remember_toggled(self, checked):
        self._name.setEnabled(bool(checked) and self._selected_view() is not None)
        if not checked and self._rule.isChecked():
            # A folder rule belongs to a remembered set: forgetting it drops the rule.
            self._rule.setChecked(False)

    def _on_rule_toggled(self, checked):
        if checked and not self._remember.isChecked():
            self._remember.setChecked(True)

    def _finish(self, action, paths, *, skip_conflicts=False):
        self.choice = DbcChoice(
            action=action, paths=tuple(paths), remember=self._remember.isChecked(),
            name=self._name.text().strip(),
            # A switch the user could not use says nothing about the rule.
            rule=self._rule.isChecked() if self._rule.isEnabled() else None,
            skip_conflicts=skip_conflicts,
        )
        self.accept()

    def _on_open(self):
        view = self._selected_view()
        if view is not None and view.usable:
            self._finish("open", view.paths)

    def _picked_paths(self):
        if self._pick_files is None:
            return []
        return [str(path) for path in (self._pick_files() or ()) if path]

    def _on_new_set(self):
        paths = self._picked_paths()
        if paths:
            self._name.setText("")
            self._finish("probe", paths)

    def _on_add_files(self, view):
        added = self._picked_paths()
        if added:
            self._finish("probe", (*view.paths, *added))

    def _on_remove_file(self, view, path):
        kept = [item for item in view.paths if item != path]
        if kept:
            self._name.setText("")
            self._finish("probe", kept)

    def _on_locate(self, view):
        if self._library is None or view.record_id is None or not view.missing:
            return
        picked = self._picked_paths()
        if not picked:
            return
        self._library.relocate(view.record_id, view.missing[0], picked[0])
        record = self._library.get(view.record_id)
        if record is not None:
            self._finish("probe", record.files)

    def _on_rename(self, view):
        text, ok = QInputDialog.getText(self, "改名", "名称", QLineEdit.Normal, view.name)
        if ok and text.strip() and self._library is not None:
            self._library.rename(view.record_id, text)
            self._name_drafts.pop(view.identity, None)
            self._refresh()

    def _on_pin(self, view):
        if self._library is not None:
            self._library.set_pinned(view.record_id, not view.pinned)
            self._refresh()

    def _on_drop_rule(self, view):
        if self._library is not None and self._folder is not None:
            self._library.remove_rule(view.record_id, self._folder)
            self._refresh()

    def _on_forget(self, view):
        if self._library is not None:
            self._library.forget(view.record_id)
            self._refresh()

    # -- manage page ---------------------------------------------------------
    def _build_manage_page(self):
        page = QWidget(self)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        hint = QLabel(f"最多 {LIBRARY_MAX} 个 · 固定的不会被替换", page)
        hint.setObjectName("DbcChoiceFacts")
        lay.addWidget(hint)
        scroll = QScrollArea(page)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        host = QWidget(scroll)
        self._manage_layout = QVBoxLayout(host)
        self._manage_layout.setContentsMargins(0, 0, 0, 0)
        self._manage_layout.setSpacing(4)
        scroll.setWidget(host)
        lay.addWidget(scroll, 1)
        buttons = QHBoxLayout()
        clear = QPushButton("清除未固定的", page)
        clear.clicked.connect(self._on_clear_unpinned)
        buttons.addWidget(clear)
        buttons.addStretch(1)
        back = QPushButton("返回", page)
        back.clicked.connect(self._show_choose)
        buttons.addWidget(back)
        lay.addLayout(buttons)
        return page

    def _show_manage(self):
        self._rebuild_manage()
        self._stack.setCurrentIndex(1)

    def _show_choose(self):
        self._refresh()
        self._stack.setCurrentIndex(0)

    def _rebuild_manage(self):
        _clear_layout(self._manage_layout)
        records = [] if self._library is None else list(self._library.records)
        for record in records:
            row = QFrame(self)
            row.setObjectName("DbcLibraryRow")
            lay = QHBoxLayout(row)
            lay.setContentsMargins(6, 4, 6, 4)
            lay.setSpacing(6)
            pin = QToolButton(row)
            pin.setObjectName("DbcLibraryPin")
            pin.setText("★" if record.pinned else "☆")
            pin.setAutoRaise(True)
            pin.setToolTip("取消固定" if record.pinned else "固定")
            pin.clicked.connect(partial(self._on_manage_pin, record.id, not record.pinned))
            lay.addWidget(pin)
            name = QLineEdit(record.name, row)
            name.setObjectName("DbcLibraryName")
            name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            name.setToolTip(record.name)
            name.editingFinished.connect(partial(self._on_manage_rename, record.id, name))
            lay.addWidget(name, 1)
            missing = record.missing_files()
            files = QLabel(f"缺 {len(missing)} 个文件" if missing else f"{len(record.files)} 个文件", row)
            files.setObjectName("DbcLibraryFiles")
            files.setProperty("missing", bool(missing))
            files.setToolTip("\n".join(record.files))
            lay.addWidget(files)
            if record.folder_rules:
                rules = QToolButton(row)
                rules.setObjectName("DbcLibraryRule")
                rules.setText(f"{len(record.folder_rules)} 个文件夹")
                rules.setAccessibleName("管理自动使用的文件夹")
                rules.setPopupMode(QToolButton.InstantPopup)
                menu = QMenu(rules)
                menu.setToolTipsVisible(True)
                for rule in record.folder_rules:
                    label = menu.fontMetrics().elidedText(short_folder(rule), Qt.ElideMiddle, 320)
                    action = menu.addAction(f"撤销自动 · {label}",
                                            partial(self._on_manage_drop_rule, record.id, rule))
                    action.setToolTip(rule)
                rules.setMenu(menu)
                lay.addWidget(rules)
            remove = QToolButton(row)
            remove.setObjectName("DbcLibraryRemove")
            remove.setText("移除")
            remove.setAutoRaise(True)
            remove.clicked.connect(partial(self._on_manage_forget, record.id))
            lay.addWidget(remove)
            self._manage_layout.addWidget(row)
        if not records:
            self._manage_layout.addWidget(QLabel("没有记住的组合", self))
        self._manage_layout.addStretch(1)

    def _on_manage_pin(self, record_id, pinned):
        self._library.set_pinned(record_id, pinned)
        self._rebuild_manage()

    def _on_manage_rename(self, record_id, editor):
        self._library.rename(record_id, editor.text())
        record = self._library.get(record_id)
        if record is not None:
            editor.setText(record.name)
            editor.setToolTip(record.name)

    def _on_manage_drop_rule(self, record_id, rule):
        self._library.remove_rule(record_id, rule)
        self._rebuild_manage()

    def _on_manage_forget(self, record_id):
        self._library.forget(record_id)
        self._rebuild_manage()

    def _on_clear_unpinned(self):
        self._library.clear_unpinned()
        self._rebuild_manage()

