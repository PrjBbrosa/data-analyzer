"""Physical-file picker with an isolated template draft and a checked preview."""
from functools import partial

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from ...ui_kit.dialog_button_defaults import set_unique_default_button
from ...ui_kit.dialog_geometry import fit_window
from ...ui_kit.widgets.segmented_choice import SegmentedChoice
from ..view_template import add_alias
from .elided_label import ElidedLabel
from .view_template_popups import ReplacementCombo


class ViewTemplateMultiDialog(QDialog):
    def __init__(self, parent, templates, template_id, files, planner, submitter):
        super().__init__(parent)
        self.setWindowTitle("套用到多个文件")
        self._templates = templates
        self._files = files
        self._planner = planner
        self._submitter = submitter
        self._plan = None
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)
        top = QHBoxLayout()
        top.addWidget(QLabel("View 模板", self))
        self.templates = QComboBox(self)
        self.templates.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.templates.currentIndexChanged.connect(self._pick)
        top.addWidget(self.templates, 1)
        root.addLayout(top)
        mode = QComboBox(self)
        mode.addItems(["每个文件一个 View", "全部叠在一个 View"])
        self.mode = SegmentedChoice(self).bind(mode)
        self.mode.currentIndexChanged.connect(self._replan)
        root.addWidget(self.mode)
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        root.addWidget(self.scroll, 1)
        self.note = QLabel(self)
        self.note.setTextFormat(Qt.PlainText)
        self.note.setWordWrap(True)
        root.addWidget(self.note)
        actions = QHBoxLayout()
        self.reset = QPushButton("还原替代通道", self)
        self.reset.clicked.connect(self._pick)
        actions.addWidget(self.reset)
        actions.addStretch()
        cancel = QPushButton("取消", self)
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        self.create = QPushButton(self)
        self.create.setProperty("role", "primary")
        self.create.clicked.connect(self._submit)
        actions.addWidget(self.create)
        root.addLayout(actions)
        set_unique_default_button(self.create, self)
        self._load(template_id)
        fit_window(self, (720, 430), parent=parent)

    def _load(self, template_id):
        self.templates.blockSignals(True)
        self.templates.clear()
        for item in self._templates():
            self.templates.addItem(item.name, item.id)
        self.templates.setCurrentIndex(max(0, self.templates.findData(template_id)))
        self.templates.blockSignals(False)
        self._pick()

    def _pick(self):
        self._original = self._draft = next(
            (t for t in self._templates() if t.id == self.templates.currentData()), None,
        )
        self._replan()

    def _replan(self):
        selected = self._plan.selected if self._plan else None
        self._plan = self._planner(
            self._draft, selected, overlay=self.mode.currentIndex() == 1,
        ) if self._draft else None
        self._render()

    def _render(self):
        plan = self._plan
        position = self.scroll.verticalScrollBar().value()
        old = self.scroll.takeWidget()
        if old is not None:
            old.hide()
            old.deleteLater()
        body = QWidget(self.scroll)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(8, 8, 8, 8)
        for row in plan.rows if plan else ():
            line = QHBoxLayout()
            check = QCheckBox(body)
            check.setAccessibleName(row.name)
            check.setChecked(row.key in plan.selected)
            check.toggled.connect(partial(self._toggle, row.key))
            line.addWidget(check)
            source = self._files[row.fids[0]]
            name = ElidedLabel(row.name, body, tooltip=str(source.filepath))
            line.addWidget(name, 3)
            if not row.missing or row.existing:
                line.addWidget(QLabel(row.skip or "通道齐全", body))
            else:
                line.addWidget(QLabel(row.skip or f"缺 {len(row.missing)} 个", body))
                missing = QComboBox(body)
                missing.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
                for item in row.missing:
                    text = ("横轴 · " if item.is_x else "") + item.name
                    missing.addItem(text, item)
                    missing.setItemData(missing.count() - 1, text, Qt.ToolTipRole)
                line.addWidget(missing, 2)
                self._replacement(body, line, row, missing)
                missing.currentIndexChanged.connect(partial(self._replacement, body, line, row, missing))
            layout.addLayout(line)
        layout.addStretch()
        self.scroll.setWidget(body)
        self.scroll.verticalScrollBar().setValue(position)
        self.reset.setVisible(self._draft != self._original)
        self.create.setEnabled(bool(plan and not plan.error))
        self.create.setText(f"创建 {len(plan.targets)} 个 View" if plan and plan.targets else "创建 View")
        if not plan or not plan.rows:
            self.note.setText("请先打开文件并保存 View 模板")
        elif plan.error:
            self.note.setText(plan.error)
        else:
            skipped = sum(row.key in plan.selected and bool(row.skip) for row in plan.rows)
            summary = f"跳过 {skipped} 个文件" if skipped else f"剩余容量 {plan.capacity} 个 View"
            if self._draft != self._original:
                summary += " · 创建时将替代名称保存到模板"
            if (plan.overlay and plan.template.keep.layout
                    and plan.template.layout.plot_mode != "overlay"):
                summary += " · 叠加排布与模板不同"
            self.note.setText(summary)

    def _replacement(self, body, line, row, missing):
        if line.count() > 4:
            old = line.takeAt(4).widget()
            old.hide()
            old.deleteLater()
        key = missing.currentData()
        combo = ReplacementCombo(self._draft, key, self._files, row.fids, body)
        combo.chosen.connect(partial(self._replace, key))
        line.addWidget(combo, 3)

    def _toggle(self, key, checked):
        selected = set(self._plan.selected)
        if checked:
            selected.add(key)
        else:
            selected.discard(key)
        self._plan = self._planner(self._draft, selected, overlay=self.mode.currentIndex() == 1)
        self._render()

    def _replace(self, missing, name):
        try:
            draft = add_alias(self._draft, missing, name)
        except ValueError as exc:
            self.note.setText(str(exc))
            return
        if missing.is_x:
            preview = self._planner(draft, self._plan.selected + (missing.group,),
                                    overlay=self.mode.currentIndex() == 1)
            if not any(p.x and p.x.channel == name for _, p in preview.targets):
                self.note.setText("此名称无法改善横坐标覆盖，请另选通道")
                return
        self._draft = draft
        self._toggle(missing.group, True)

    def _submit(self):
        if self._plan is None:
            return
        if self._plan.original != self._original:
            error = "模板已变更，请核对刷新后的预览"
        else:
            error = self._submitter(self._plan)
        if error:
            self._load(self.templates.currentData())
            self.note.setText(error)
        else:
            self.accept()
