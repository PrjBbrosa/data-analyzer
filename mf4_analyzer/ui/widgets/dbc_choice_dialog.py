"""「为 xxx.blf 选择 DBC」: one dialog for picking, building and managing DBC sets.

Review plan 2026-12-11 T3; prototype
``docs/analyzer/ui-prototypes/2026-12-11-dbc-memory-certainty.html``. It
replaces the old QMessageBox / QInputDialog / QFileDialog chain. The dialog
never probes a log itself: a set the user builds or edits comes back as a
``DbcChoice(action="probe")`` and the import workflow shows the dialog again
with the probe's evidence. Remembered sets are managed in a second page of the
same dialog; there is deliberately no other entry for them.

Layout (polish prototype
``docs/analyzer/ui-prototypes/2026-12-12-dbc-choice-polish-demo.html``): a
white header, a tray-coloured list of white cards and a white footer. The
selected card opens in place to show its files (and conflicts), so the list is
the dialog's only scroll area.
"""
from __future__ import annotations

from collections import Counter
from datetime import date
from functools import partial
import os

from PyQt5.QtCore import QPoint, Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QApplication, QCheckBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLabel,
    QLayout, QLineEdit, QMenu, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea,
    QSizePolicy, QStackedWidget, QToolButton, QVBoxLayout, QWidget,
)

from ...blf_dbc_choice import DbcChoice, short_folder, short_set_label
from ...blf_dbc_library import LIBRARY_MAX
from ...ui_kit.control_style import set_control_role
from ...ui_kit.menu_button import attach_menu
from ..hints import DBC_CARD_SELECTION_HINT, DBC_FOLDER_RULE_HINT
from .elided_label import ElidedLabel


def _basename(path) -> str:
    return os.path.basename(os.fspath(path))


#: Conflict lines shown before 「展开」 (review plan T4).
CONFLICT_LINES_VISIBLE = 8

#: Card head geometry: the radio column and the gap after it; file rows line
#: up with the name, so the details indent is their sum plus the head margin.
_HEAD_MARGIN_LEFT = 12
_RADIO_SIZE = 16
_HEAD_COLUMN_GAP = 10
_DETAILS_INDENT = _HEAD_MARGIN_LEFT + _RADIO_SIZE + _HEAD_COLUMN_GAP
#: Text-link buttons inside a card (添加文件 / 展开 / 复制); a fixed height
#: keeps a squeezed row from clipping their text.
_LINK_HEIGHT = 22


def _selectable(view) -> bool:
    """A card can be selected to open it, or (conflict) to read and skip its conflicts."""
    return view.usable or view.state == "conflict"


def _short_day(stamp: str, today: date | None = None) -> str:
    """``2026-12-10T09:15`` → 「12-10」 (「今天」, or the full date in another year)."""
    try:
        day = date.fromisoformat(str(stamp)[:10])
    except ValueError:
        return ""
    today = today or date.today()
    if day == today:
        return "今天"
    return f"{day.month:02}-{day.day:02}" if day.year == today.year else day.isoformat()


def _meta_text(view) -> str:
    """Second card line: how many files, and when the set was last used."""
    if view.missing:
        parts = [f"缺 {len(view.missing)}/{len(view.paths)} 个文件"]
    else:
        parts = [f"{len(view.paths)} 个文件"]
    day = _short_day(view.last_used) if view.last_used else ""
    if day:
        parts.append(f"上次 {day}")
    return " · ".join(parts)


def _footer_warning(view):
    """(text, level) said next to 打开 about what opening the selection means."""
    if view is None:
        return "", ""
    if view.state == "weak":
        return f"{view.status_text}，确认后打开", "warn"
    if view.state == "incomplete":
        return "探测未完成，匹配程度未知", "warn"
    if not view.usable:
        return f"{view.status_text}，不能直接打开", "error"
    return "", ""


def _repolish(widget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)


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


def _panel(parent, name, margins, spacing):
    """A styled full-width band of the dialog (header, body or footer)."""
    frame = QFrame(parent)
    frame.setObjectName(name)
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(*margins)
    lay.setSpacing(spacing)
    return frame, lay


class _NameLabel(ElidedLabel):
    """An elided name never wider than its whole text, so the tag can follow it."""

    def _apply_elided(self):
        self.setMaximumWidth(self.fontMetrics().horizontalAdvance(self.full_text()) + 2)
        super()._apply_elided()


class _CandidateCard(QFrame):
    """One DBC set: a radio, name + tag, file count, status and a coverage bar.

    The selected card also shows ``details`` (its files and conflicts), which
    the dialog fills; the head alone is the card's collapsed height.
    """

    picked = pyqtSignal(object)
    stepped = pyqtSignal(object, int)
    activated = pyqtSignal(object)

    def __init__(self, view, *, selected, label=None, folder="", parent=None):
        super().__init__(parent)
        self.view = view
        self.setObjectName("DbcChoiceCard")
        self.setAttribute(Qt.WA_Hover, True)
        self.setProperty("state", view.state)
        self.setProperty("blocked", not view.usable)
        self.setCursor(Qt.PointingHandCursor if _selectable(view) else Qt.ArrowCursor)
        self.setFocusPolicy(Qt.StrongFocus if _selectable(view) else Qt.NoFocus)
        self.setToolTip(f"{view.name}\n{view.tooltip}".rstrip())
        self.setAccessibleName(" ".join(part for part in (view.name, folder, view.status_text) if part))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.head = QWidget(self)
        self.head.setObjectName("DbcChoiceCardHead")
        grid = QGridLayout(self.head)
        grid.setContentsMargins(_HEAD_MARGIN_LEFT, 9, 6, 9)
        grid.setHorizontalSpacing(_HEAD_COLUMN_GAP)
        grid.setVerticalSpacing(2)
        grid.setColumnStretch(1, 1)
        self.radio = QLabel(self.head)
        self.radio.setObjectName("DbcChoiceRadio")
        self.radio.setFixedSize(_RADIO_SIZE, _RADIO_SIZE)
        self.radio.setProperty("blocked", not view.usable)
        grid.addWidget(self.radio, 0, 0, 2, 1, Qt.AlignLeft | Qt.AlignTop)

        name_row = QHBoxLayout()
        name_row.setSpacing(6)
        name = _NameLabel(label if label is not None else view.name, self.head, tooltip=self.toolTip())
        name.setObjectName("DbcChoiceCardName")
        name_row.addWidget(name, 1)
        # Keep a duplicate's distinguishing folder visible when the wide name elides.
        if folder:
            suffix = ElidedLabel(folder, self.head, tooltip=self.toolTip())
            suffix.setObjectName("DbcChoiceCardFolder")
            suffix.setFixedWidth(min(92, suffix.fontMetrics().horizontalAdvance(folder) + 4))
            name_row.addWidget(suffix)
        tag = QLabel(view.tag, self.head)
        tag.setObjectName("DbcChoiceTag")
        tag.setProperty("tag", view.tag)
        tag.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        name_row.addWidget(tag)
        # Stretch 0: the name takes the spare width first (up to its whole text).
        name_row.addStretch(0)
        grid.addLayout(name_row, 0, 1)
        meta = ElidedLabel(_meta_text(view), self.head)
        meta.setObjectName("DbcChoiceCardMeta")
        grid.addWidget(meta, 1, 1)

        status = QLabel(view.status_text, self.head)
        status.setObjectName("DbcChoiceStatus")
        status.setProperty("state", view.state)
        if view.state == "missing" or view.project_relocate:
            grid.addWidget(status, 0, 2, Qt.AlignRight | Qt.AlignVCenter)
            self.locate_button = QPushButton("定位…", self.head)
            self.locate_button.setObjectName("DbcChoiceLocate")
            self.locate_button.setToolTip("\n".join(view.project_relocate or view.missing))
            set_control_role(self.locate_button, "secondary", size="compact")
            grid.addWidget(self.locate_button, 1, 2, Qt.AlignRight | Qt.AlignVCenter)
        else:
            self.locate_button = None
            grid.addWidget(status, 0, 2, 2, 1, Qt.AlignRight | Qt.AlignVCenter)

        self.menu_button = QToolButton(self.head)
        self.menu_button.setObjectName("DbcChoiceCardMore")
        self.menu_button.setText("⋯")
        self.menu_button.setAutoRaise(True)
        attach_menu(self.menu_button, None, caret=False)
        self.menu_button.setAccessibleName("更多")
        self.menu_button.setToolTip("改名 / 固定 / 移除")
        set_control_role(self.menu_button, "icon", size="compact")
        self.menu_button.setFixedSize(26, 26)
        keep = self.menu_button.sizePolicy()
        keep.setRetainSizeWhenHidden(True)  # status pills line up whether or not a set is remembered
        self.menu_button.setSizePolicy(keep)
        self.menu_button.setVisible(view.record_id is not None)
        grid.addWidget(self.menu_button, 0, 3, 2, 1, Qt.AlignVCenter)

        if view.state != "missing" and view.coverage is not None:
            meter = QProgressBar(self.head)
            meter.setObjectName("DbcChoiceMeter")
            meter.setTextVisible(False)
            meter.setRange(0, 100)
            meter.setFixedHeight(3)
            meter.setValue(int(view.coverage * 100))
            meter.setAccessibleName(view.status_text)
            meter.setProperty("state", view.state)
            grid.setRowMinimumHeight(2, 4)
            grid.addWidget(meter, 3, 1, 1, 2)
        outer.addWidget(self.head)

        self.details_host = QWidget(self)
        self.details_host.setObjectName("DbcChoiceDetailsHost")
        host_lay = QVBoxLayout(self.details_host)
        host_lay.setContentsMargins(_DETAILS_INDENT, 0, 10, 10)
        host_lay.setSpacing(0)
        self.details = QFrame(self.details_host)
        self.details.setObjectName("DbcChoiceDetails")
        self.details_layout = QVBoxLayout(self.details)
        self.details_layout.setSizeConstraint(QLayout.SetMinimumSize)
        self.details_layout.setContentsMargins(0, 6, 0, 0)
        self.details_layout.setSpacing(0)
        host_lay.addWidget(self.details)
        self.details_host.setVisible(False)
        outer.addWidget(self.details_host)
        self.set_selected(selected)

    def set_selected(self, selected):
        for widget in (self, self.radio):
            widget.setProperty("selected", bool(selected))
            _repolish(widget)

    def collapsed_height(self):
        """Height of the card without its details (frame border included)."""
        return self.head.sizeHint().height() + 2 * self.frameWidth() + 2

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
                 note="", selected=None, pick_files=None, restoring=False,
                 missing_for_record=None, parent=None):
        super().__init__(parent)
        self.setObjectName("DbcChoiceDialog")
        self.setWindowTitle("选择 DBC")
        self.setModal(True)
        self.choice = None
        self._views_factory = views_factory
        self._library = library
        self._missing_for_record = missing_for_record
        self._folder = folder
        self._pick_files = pick_files
        self._restoring = restoring
        self._selected = selected
        self._views = []
        self._cards = {}
        self._name_drafts = {}
        self._editor = None
        self._editor_layout = None
        self._expand_button = None
        self._choice_scroll_restore = None
        self._conflict_reveal_pending = False
        self._selection_reveal_pending = False
        self._restore_card_scroll = QTimer(self)
        self._restore_card_scroll.setSingleShot(True)
        self._restore_card_scroll.timeout.connect(self._restore_choice_scroll)
        self._reveal_conflicts = QTimer(self)
        self._reveal_conflicts.setSingleShot(True)
        self._reveal_conflicts.timeout.connect(self._scroll_to_conflicts)
        self._reveal_selection = QTimer(self)
        self._reveal_selection.setSingleShot(True)
        self._reveal_selection.timeout.connect(self._reveal_selected_card)
        self._fit_work_area = QTimer(self)
        self._fit_work_area.setSingleShot(True)
        self._fit_work_area.timeout.connect(self._keep_in_work_area)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        header, head_lay = _panel(self, "DbcChoiceHeader", (18, 14, 18, 12), 3)
        title = ElidedLabel(f"为 {log_name} 选择 DBC", header)
        title.setObjectName("DbcChoiceTitle")
        head_lay.addWidget(title)
        self._facts = QLabel(facts, header)
        self._facts.setObjectName("DbcChoiceFacts")
        self._facts.setVisible(bool(facts))
        head_lay.addWidget(self._facts)
        self._note = QLabel(note, header)
        self._note.setObjectName("DbcChoiceNote")
        self._note.setWordWrap(True)
        self._note.setVisible(bool(note))
        head_lay.addWidget(self._note)
        root.addWidget(header)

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
        lay.setSpacing(0)

        body, body_lay = _panel(page, "DbcChoiceBody", (18, 8, 18, 10), 6)
        section = QHBoxLayout()
        section.setSpacing(6)
        self._section = QLabel("", body)
        self._section.setObjectName("DbcChoiceSection")
        section.addWidget(self._section)
        section.addStretch(1)
        self._manage_button = QPushButton("管理", body)
        self._manage_button.setObjectName("DbcChoiceManage")
        self._manage_button.setToolTip("改名、固定或移除记住的组合")
        set_control_role(self._manage_button, "quiet", size="compact")
        self._manage_button.clicked.connect(self._show_manage)
        section.addWidget(self._manage_button)
        body_lay.addLayout(section)

        scroll = QScrollArea(body)
        scroll.setObjectName("DbcChoiceScroll")
        scroll.setAccessibleDescription(DBC_CARD_SELECTION_HINT)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.viewport().setAutoFillBackground(False)
        host = QWidget(scroll)
        host.setObjectName("DbcChoiceCards")
        self._cards_layout = QVBoxLayout(host)
        self._cards_layout.setSizeConstraint(QLayout.SetMinimumSize)
        self._cards_layout.setContentsMargins(0, 0, 0, 0)
        self._cards_layout.setSpacing(6)
        scroll.setWidget(host)
        self._candidate_scroll = scroll
        bar = scroll.verticalScrollBar()
        bar.rangeChanged.connect(self._schedule_choice_scroll_restore)
        bar.rangeChanged.connect(self._schedule_selection_reveal)
        bar.rangeChanged.connect(self._schedule_conflict_reveal)
        body_lay.addWidget(scroll, 1)
        self._capacity = QLabel("", body)
        self._capacity.setObjectName("DbcChoiceCapacity")
        body_lay.addWidget(self._capacity)
        lay.addWidget(body, 1)

        footer, foot_lay = _panel(page, "DbcChoiceFooter", (18, 10, 18, 12), 6)
        remember_row = QHBoxLayout()
        remember_row.setSpacing(10)
        self._remember = QCheckBox("记住为", footer)
        self._remember.setChecked(True)
        self._remember.toggled.connect(self._on_remember_toggled)
        self._remember.setVisible(not self._restoring)
        remember_row.addWidget(self._remember)
        self._name = QLineEdit(footer)
        self._name.setObjectName("DbcChoiceName")
        self._name.setPlaceholderText("名称")
        self._name.textEdited.connect(self._remember_name_draft)
        self._name.setVisible(not self._restoring)
        remember_row.addWidget(self._name, 1)
        foot_lay.addLayout(remember_row)
        rule_row = QHBoxLayout()
        rule_row.setSpacing(10)
        self._rule = QCheckBox("此文件夹以后自动使用", footer)
        self._rule.setToolTip("" if self._folder is None else str(self._folder))
        self._rule.toggled.connect(self._on_rule_toggled)
        self._rule.setVisible(not self._restoring)
        rule_row.addWidget(self._rule)
        self._rule_why = QLabel(DBC_FOLDER_RULE_HINT, footer)
        self._rule_why.setObjectName("DbcChoiceRuleWhy")
        rule_row.addWidget(self._rule_why)
        rule_row.addStretch(1)
        foot_lay.addLayout(rule_row)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self._warning = ElidedLabel("", footer)
        self._warning.setObjectName("DbcChoiceWarning")
        buttons.addWidget(self._warning, 1)
        if self._restoring:
            skip = QPushButton("跳过此来源", footer)
            skip.setObjectName("DbcChoiceSkipSource")
            skip.setAutoDefault(False)
            skip.clicked.connect(partial(self._finish, "skip_source", ()))
            buttons.addWidget(skip)
        cancel = QPushButton("取消恢复" if self._restoring else "取消", footer)
        cancel.setObjectName("DbcChoiceCancel")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self._open = QPushButton("打开", footer)
        self._open.setObjectName("DbcChoiceOpen")
        set_control_role(self._open, "primary", size="base")
        self._open.setDefault(True)
        self._open.clicked.connect(self._on_open)
        buttons.addWidget(self._open)
        foot_lay.addSpacing(2)
        foot_lay.addLayout(buttons)
        lay.addWidget(footer)
        return page

    def _new_set_button(self):
        button = QPushButton("＋  新建组合", self)
        button.setObjectName("DbcChoiceNew")
        button.setToolTip("从任意文件夹选择一个或多个 DBC")
        button.setAutoDefault(False)
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(self._on_new_set)
        return button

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
        self._editor = self._editor_layout = None
        if not self._views:
            empty = QLabel("没有找到 DBC", self)
            empty.setObjectName("DbcChoiceEmpty")
            empty.setAlignment(Qt.AlignCenter)
            self._cards_layout.addWidget(empty)
        blocked_count = len(self._views) - len(usable)
        blocked_header = False
        for view, label, folder in zip(self._views, labels, folders):
            if not view.usable and not blocked_header:
                header = QLabel(f"不能直接使用 · {blocked_count}", self)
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
            if view.record_id is not None and not self._restoring:
                attach_menu(card.menu_button, self._card_menu(card, view), caret=False)
            elif self._restoring:
                card.menu_button.hide()
            if card.locate_button is not None:
                card.locate_button.clicked.connect(partial(self._on_locate, view))
            self._cards_layout.addWidget(card)
        self._new_button = self._new_set_button()
        self._cards_layout.addWidget(self._new_button)
        self._cards_layout.addStretch(1)
        self._section.setText(f"候选组合 · {len(usable)}" if self._views else "候选组合")
        count = 0 if self._library is None else len(self._library.records)
        self._manage_button.setText(f"管理（{count}）")
        self._manage_button.setVisible(count > 0 and not self._restoring)
        self._capacity.setText(f"已记住 {count}/{LIBRARY_MAX} · 新组合会替换最久未用的")
        self._capacity.setVisible(not self._restoring and self._library is not None
                                  and self._library.near_capacity())
        _show_layout_widgets(self._cards_layout)
        self._cards_layout.activate()
        self._sync_selection()
        # Room for at least one whole card head; the open card's details scroll with the list.
        self._candidate_scroll.setMinimumHeight(
            max((card.collapsed_height() for card in self._cards.values()), default=0)
        )
        if restore_focus and self._selected in self._cards:
            self._cards[self._selected].setFocus(Qt.OtherFocusReason)
        self._choice_scroll_restore = position
        self._schedule_choice_scroll_restore()

    def _layout_settled(self):
        """True once the list's scroll range reflects the rebuilt cards."""
        scrollbar = self._candidate_scroll.verticalScrollBar()
        viewport = self._candidate_scroll.viewport()
        expected_range = self._cards_layout.minimumSize().height() - viewport.height()
        return scrollbar.maximum() >= expected_range

    def _schedule_choice_scroll_restore(self):
        if self._choice_scroll_restore is not None:
            self._restore_card_scroll.start(0)

    def _restore_choice_scroll(self):
        if not self._layout_settled():
            return
        position = self._choice_scroll_restore
        self._choice_scroll_restore = None
        self._candidate_scroll.verticalScrollBar().setValue(position)
        self._ensure_selected_visible()

    def _schedule_selection_reveal(self):
        if self._selection_reveal_pending:
            self._reveal_selection.start(0)

    def _reveal_selected_card(self):
        if not self._selection_reveal_pending or not self._layout_settled():
            return
        self._selection_reveal_pending = False
        self._ensure_selected_visible()

    def _ensure_selected_visible(self):
        """Scroll the open card into view; a card taller than the list shows its head."""
        card = self._cards.get(self._selected)
        if card is None:
            return
        scrollbar = self._candidate_scroll.verticalScrollBar()
        height = self._candidate_scroll.viewport().height()
        top = card.y()
        bottom = top + card.height()
        if bottom - top > height or top < scrollbar.value():
            scrollbar.setValue(top)
        elif bottom > scrollbar.value() + height:
            scrollbar.setValue(bottom - height)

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
        for card in self._cards.values():
            card.set_selected(card.view.identity == self._selected)
        view = self._selected_view()
        self._rebuild_editor(view)
        self._open.setEnabled(view is not None and view.usable)
        self._open.setText("仍然打开" if view is not None and view.state in ("weak", "incomplete")
                           else "打开")
        warning, level = _footer_warning(view)
        self._warning.setText(warning)
        self._warning.setProperty("level", level)
        _repolish(self._warning)
        self._name.setText("" if view is None else self._name_drafts.get(view.identity, view.name))
        self._name.setEnabled(view is not None and self._remember.isChecked())
        strong = (not self._restoring and view is not None and view.auto_eligible
                  and self._folder is not None)
        self._rule.setEnabled(strong)
        self._rule.setChecked(bool(strong and view.has_rule))
        self._rule_why.setVisible(not self._restoring and self._folder is not None
                                  and view is not None and not strong)
        folder = "" if self._folder is None else self._rule.fontMetrics().elidedText(
            short_folder(self._folder), Qt.ElideMiddle, 160
        )
        self._rule.setText(f"「{folder}」文件夹以后自动使用" if folder else "此文件夹以后自动使用")

    def _rebuild_editor(self, view):
        """Fill the selected card's details with its files (and conflicts)."""
        self._reveal_conflicts.stop()
        self._conflict_reveal_pending = False
        self._expand_button = None
        for card in self._cards.values():
            if card.details_host.isVisibleTo(card) or card.details_layout.count():
                _clear_layout(card.details_layout)
                card.details_host.setVisible(False)
        card = None if view is None else self._cards.get(view.identity)
        if card is None:
            self._editor = self._editor_layout = None
            return
        self._editor = card.details
        self._editor_layout = card.details_layout
        for path in view.paths:
            self._editor_layout.addWidget(self._file_row(view, path))
        add = QPushButton("＋ 添加文件", self._editor)
        add.setObjectName("DbcChoiceAddFile")
        add.setAutoDefault(False)
        add.setFixedHeight(_LINK_HEIGHT)
        add.clicked.connect(partial(self._on_add_files, view))
        self._editor_layout.addWidget(add, 0, Qt.AlignLeft)
        if view.state == "conflict" and view.conflict_lines:
            self._add_conflict_panel(view)
        card.details_host.setVisible(True)
        _show_layout_widgets(self._editor_layout)
        self._editor_layout.activate()

    def _file_row(self, view, path):
        row = QWidget(self._editor)
        row.setObjectName("DbcChoiceFileRow")
        row.setAttribute(Qt.WA_StyledBackground, True)
        row.setAttribute(Qt.WA_Hover, True)
        row.setFixedHeight(26)
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 2, 0)
        lay.setSpacing(8)
        glyph = QLabel("DBC", row)
        glyph.setObjectName("DbcChoiceFileIcon")
        glyph.setAlignment(Qt.AlignCenter)
        glyph.setFixedSize(24, 16)
        lay.addWidget(glyph)
        name = ElidedLabel(_basename(path), row, tooltip=path)
        name.setObjectName("DbcChoiceFile")
        name.setToolTip(path)
        lay.addWidget(name, 1)
        state = ""
        if path in view.missing:
            state = "找不到"
        elif view.failure_path and os.path.normcase(view.failure_path) == os.path.normcase(path):
            state = "有冲突" if view.state == "conflict" else "无法读取"
        if state:
            label = QLabel(state, row)
            label.setObjectName("DbcChoiceFileState")
            label.setToolTip(view.failure_text)
            lay.addWidget(label)
        if len(view.paths) > 1:
            remove = QToolButton(row)
            remove.setObjectName("DbcChoiceFileRemove")
            remove.setText("×")
            remove.setAutoRaise(True)
            remove.setToolTip("从组合中移除")
            remove.setAccessibleName(f"移除 {_basename(path)}")
            set_control_role(remove, "icon", size="compact")
            remove.setFixedSize(22, 22)
            remove.clicked.connect(partial(self._on_remove_file, view, path))
            lay.addWidget(remove)
        return row

    def _add_conflict_panel(self, view):
        """The conflicts of the selected set: first lines, 展开, 复制, and the skip offer."""
        panel = QFrame(self._editor)
        panel.setObjectName("DbcChoiceConflictPanel")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(10, 4, 6, 6)
        lay.setSpacing(2)
        head = QHBoxLayout()
        head.setSpacing(4)
        header = QLabel(f"{view.conflict_total} 处冲突", panel)
        header.setObjectName("DbcChoiceConflictHeader")
        head.addWidget(header)
        head.addStretch(1)
        self._conflict_heading = header
        self._conflict_lines = list(view.conflict_lines)
        more = view.conflict_total - len(self._conflict_lines)
        if more > 0:
            self._conflict_lines.append(f"另有 {more} 处未列出")
        hidden = len(self._conflict_lines) - CONFLICT_LINES_VISIBLE
        if hidden > 0:
            self._expand_button = QPushButton(f"展开其余 {hidden} 条", panel)
            self._expand_button.setObjectName("DbcChoiceConflictAction")
            self._expand_button.setAutoDefault(False)
            self._expand_button.setFixedHeight(_LINK_HEIGHT)
            self._expand_button.clicked.connect(self._on_expand_conflicts)
            head.addWidget(self._expand_button)
        copy = QPushButton("复制", panel)
        copy.setObjectName("DbcChoiceConflictAction")
        copy.setAutoDefault(False)
        copy.setFixedHeight(_LINK_HEIGHT)
        copy.clicked.connect(self._on_copy_conflicts)
        head.addWidget(copy)
        lay.addLayout(head)
        self._conflict_text = QPlainTextEdit(panel)
        self._conflict_text.setObjectName("DbcChoiceConflicts")
        self._conflict_text.setReadOnly(True)
        self._conflict_text.setFrameShape(QFrame.NoFrame)
        self._conflict_text.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self._set_conflict_text(self._conflict_lines[:CONFLICT_LINES_VISIBLE])
        lay.addWidget(self._conflict_text)
        if view.skip_count:
            row = QHBoxLayout()
            row.addStretch(1)
            skip = QPushButton(f"跳过这 {view.skip_count} 条报文并打开", panel)
            skip.setObjectName("DbcChoiceSkip")
            skip.setToolTip("其余报文照常解码；跳过的报文写进导入详情")
            skip.setAutoDefault(False)
            set_control_role(skip, "secondary", size="compact")
            skip.clicked.connect(partial(self._on_skip_conflicts, view))
            row.addWidget(skip)
            lay.addLayout(row)
        self._editor_layout.addSpacing(4)
        self._editor_layout.addWidget(panel)

    def _set_conflict_text(self, lines):
        """Show ``lines`` at their own height (up to 140 px): the list, not the box, scrolls."""
        self._conflict_text.setPlainText("\n".join(lines))
        document = self._conflict_text.document()
        margins = 2 * (int(document.documentMargin()) + self._conflict_text.frameWidth())
        wrapped = max(len(lines), 1) + 1  # one spare line for a wrapped long entry
        self._conflict_text.setFixedHeight(
            min(140, self._conflict_text.fontMetrics().lineSpacing() * wrapped + margins)
        )

    def _on_expand_conflicts(self):
        self._set_conflict_text(self._conflict_lines)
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
            # The open card grows once its details are laid out: reveal it then.
            self._selection_reveal_pending = True
            self._reveal_selection.start(0)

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
            self._selection_reveal_pending = False
            self._conflict_reveal_pending = True
            self._schedule_conflict_reveal()

    def _schedule_conflict_reveal(self):
        if self._conflict_reveal_pending:
            self._reveal_conflicts.start(0)

    def _scroll_to_conflicts(self):
        if not self._conflict_reveal_pending:
            return
        # The expanded conflict text invalidates nested layouts. Settle them
        # from the inside out before comparing the scroll area's range.
        card = self._cards[self._selected]
        self._conflict_text.parentWidget().layout().activate()
        card.details_layout.activate()
        card.details_host.layout().activate()
        card.layout().activate()
        self._cards_layout.activate()
        if not self._layout_settled():
            return
        self._conflict_reveal_pending = False
        host = self._candidate_scroll.widget()
        top = self._conflict_heading.mapTo(host, QPoint()).y()
        self._candidate_scroll.verticalScrollBar().setValue(max(0, top - 6))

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

    def _finish(self, action, paths, *, skip_conflicts=False, relocate_record_id=None):
        self.choice = DbcChoice(
            action=action, paths=tuple(paths), remember=self._remember.isChecked(),
            name=self._name.text().strip(),
            # A switch the user could not use says nothing about the rule.
            rule=self._rule.isChecked() if self._rule.isEnabled() else None,
            skip_conflicts=skip_conflicts,
            relocate_record_id=relocate_record_id,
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
        targets = view.project_relocate or view.missing
        if not targets:
            return
        if not self._restoring and (self._library is None or view.record_id is None):
            return
        picked = self._picked_paths()
        if not picked:
            return
        if self._restoring:
            paths = tuple(picked[0] if path == targets[0] else path for path in view.paths)
            self._finish("relocate" if view.project_relocate else "probe", paths)
            return
        if self._missing_for_record is not None:
            paths = (picked[0] if path == targets[0] else path for path in view.paths)
            self._finish("probe", paths, relocate_record_id=view.record_id)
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
        lay.setSpacing(0)
        body, body_lay = _panel(page, "DbcChoiceBody", (18, 8, 18, 10), 6)
        hint = QLabel(f"记住的组合 · 最多 {LIBRARY_MAX} 个 · 固定的不会被替换", body)
        hint.setObjectName("DbcChoiceSection")
        body_lay.addWidget(hint)
        scroll = QScrollArea(body)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.viewport().setAutoFillBackground(False)
        host = QWidget(scroll)
        host.setObjectName("DbcChoiceCards")
        self._manage_layout = QVBoxLayout(host)
        self._manage_layout.setContentsMargins(0, 0, 0, 0)
        self._manage_layout.setSpacing(6)
        scroll.setWidget(host)
        body_lay.addWidget(scroll, 1)
        lay.addWidget(body, 1)
        footer, foot_lay = _panel(page, "DbcChoiceFooter", (18, 10, 18, 12), 0)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        clear = QPushButton("清除未固定的", footer)
        clear.setAutoDefault(False)
        clear.clicked.connect(self._on_clear_unpinned)
        buttons.addWidget(clear)
        buttons.addStretch(1)
        back = QPushButton("返回", footer)
        back.setAutoDefault(False)
        set_control_role(back, "primary", size="base")
        back.clicked.connect(self._show_choose)
        buttons.addWidget(back)
        foot_lay.addLayout(buttons)
        lay.addWidget(footer)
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
            pin.setProperty("pinned", bool(record.pinned))
            set_control_role(pin, "icon", size="compact")
            pin.setFixedSize(26, 26)
            pin.clicked.connect(partial(self._on_manage_pin, record.id, not record.pinned))
            lay.addWidget(pin)
            name = QLineEdit(record.name, row)
            name.setObjectName("DbcLibraryName")
            name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            name.setCursorPosition(0)
            name.setToolTip(record.name)
            name.editingFinished.connect(partial(self._on_manage_rename, record.id, name))
            lay.addWidget(name, 1)
            missing = (record.missing_files() if self._missing_for_record is None
                       else self._missing_for_record(record))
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
                menu = QMenu(rules)
                menu.setToolTipsVisible(True)
                for rule in record.folder_rules:
                    label = menu.fontMetrics().elidedText(short_folder(rule), Qt.ElideMiddle, 320)
                    action = menu.addAction(f"撤销自动 · {label}",
                                            partial(self._on_manage_drop_rule, record.id, rule))
                    action.setToolTip(rule)
                attach_menu(rules, menu, caret=True)
                lay.addWidget(rules)
            remove = QToolButton(row)
            remove.setObjectName("DbcLibraryRemove")
            remove.setText("移除")
            remove.setAutoRaise(True)
            set_control_role(remove, "quiet", size="compact")
            remove.clicked.connect(partial(self._on_manage_forget, record.id))
            lay.addWidget(remove)
            self._manage_layout.addWidget(row)
        if not records:
            empty = QLabel("没有记住的组合", self)
            empty.setObjectName("DbcChoiceEmpty")
            empty.setAlignment(Qt.AlignCenter)
            self._manage_layout.addWidget(empty)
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
