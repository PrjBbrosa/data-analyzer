"""Physical-file picker with an isolated template draft and a checked preview."""
from functools import partial

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from ...ui_kit.control_style import set_control_role
from ...ui_kit.dialog_button_defaults import set_unique_default_button
from ...ui_kit.dialog_geometry import fit_window
from ...ui_kit.widgets.segmented_choice import SegmentedChoice
from ..view_template import add_alias, settings_summary
from .elided_label import ElidedLabel
from .view_template_popups import MissingRow
from .view_template_thumb import TemplateThumb


class ViewTemplateMultiDialog(QDialog):
    def __init__(self, parent, templates, template_id, files, planner, submitter, *, previews=None):
        super().__init__(parent)
        self.setWindowTitle("套用到多个文件")
        self._templates = templates
        self._previews = previews
        self._files = files
        self._planner = planner
        self._submitter = submitter
        self._plan = None
        self._again = frozenset()
        self._checks = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)
        top = QHBoxLayout()
        self.thumb = TemplateThumb(self)
        self.thumb.setFixedSize(92, 54)
        top.addWidget(self.thumb)
        info = QVBoxLayout()
        top.addLayout(info, 1)
        self.templates = QComboBox(self)
        self.templates.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.templates.currentIndexChanged.connect(self._pick)
        info.addWidget(self.templates)
        self.summary = ElidedLabel(parent=self)
        info.addWidget(self.summary)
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
        set_control_role(self.create, "primary", size="base")
        self.create.clicked.connect(self._submit)
        actions.addWidget(self.create)
        root.addLayout(actions)
        set_unique_default_button(self.create, self)
        self._load(template_id)
        fit_window(self, (640, 480), parent=parent)

    def _load(self, template_id):
        self.templates.blockSignals(True)
        self.templates.clear()
        for item in self._templates():
            self.templates.addItem(item.name, item.id)
            self.templates.setItemData(self.templates.count() - 1, item.name, Qt.ToolTipRole)
        self.templates.setCurrentIndex(max(0, self.templates.findData(template_id)))
        self.templates.blockSignals(False)
        self._pick()

    def _pick(self):
        previous = self._plan and self._plan.template.id
        if previous != self.templates.currentData():
            self._again = frozenset()
        self._original = self._draft = next(
            (t for t in self._templates() if t.id == self.templates.currentData()), None,
        )
        self.templates.setToolTip(self.templates.currentText())
        self.summary.setText(settings_summary(self._draft) if self._draft else "")
        preview = self._previews(self._draft.id) if self._previews and self._draft else None
        self.thumb.set_preview(self._draft, preview)
        self._replan()

    def _replan(self):
        selected = self._plan.selected if self._plan else None
        self._plan = self._ask(self._draft, selected) if self._draft else None
        self._render()

    def _ask(self, draft, selected):
        return self._planner(draft, selected, overlay=self.mode.currentIndex() == 1, again=self._again)

    def _render(self):
        plan = self._plan
        position = self.scroll.verticalScrollBar().value()
        focus = self.focusWidget()
        restore = None
        for key, check in self._checks.items():
            if focus is check:
                restore = key
                break
        self._checks = {}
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
            self._checks[row.key] = check
            check.setAccessibleName(row.name)
            check.setChecked(row.key in plan.selected and (row.again or not row.existing))
            check.toggled.connect(partial(self._toggle, row.key))
            line.addWidget(check)
            source = self._files[row.fids[0]]
            name = ElidedLabel(row.name, body, tooltip=str(source.filepath))
            line.addWidget(name, 3)
            status = "通道齐全" if not row.missing else f"缺 {len(row.missing)} 个"
            if row.existing:
                status = "已有，另建一个" if row.again else "已有这个 View"
            elif not row.matched:
                status = "没有匹配，跳过"
            label = QLabel(status, body)
            if not row.existing and (row.missing or not row.matched):
                label.setObjectName("viewTemplateSource")
            else:
                label.setObjectName("viewTemplateHtmlFileStatus")
            line.addWidget(label)
            layout.addLayout(line)
            if not check.isChecked():
                continue
            for missing in sorted(row.missing, key=lambda item: not item.is_x):
                indent = QHBoxLayout()
                indent.addSpacing(24)
                choice = MissingRow(self._draft, missing, self._files, row.fids, row.name, body)
                choice.combo.chosen.connect(partial(self._replace, missing))
                indent.addWidget(choice, 1)
                layout.addLayout(indent)
        layout.addStretch()
        self.scroll.setWidget(body)
        if restore in self._checks:
            self._checks[restore].setFocus(Qt.OtherFocusReason)
        self.scroll.verticalScrollBar().setValue(position)
        self.reset.setVisible(self._draft != self._original)
        self.create.setEnabled(bool(plan and not plan.error))
        self.create.setText(f"创建 {len(plan.targets) if plan else 0} 个 View")
        if not plan or not plan.rows:
            self.note.setText("请先打开文件并保存 View 模板")
        else:
            skipped = sum(row.key in plan.selected and not row.matched for row in plan.rows)
            parts = [plan.error] if plan.error else []
            if plan.capacity:
                parts.append(f"还能创建 {plan.capacity} 个 View")
            if skipped:
                parts.append(f"跳过 {skipped} 个文件")
            if self._draft != self._original:
                parts.append("创建时将替代名称保存到模板")
            if (plan.overlay and plan.template.keep.layout
                    and plan.template.layout.plot_mode != "overlay"):
                parts.append("叠加排布与模板不同")
            self.note.setText(" · ".join(parts))

    def _toggle(self, key, checked):
        selected = set(self._plan.selected)
        if any(row.key == key and row.existing for row in self._plan.rows):
            # Unticking only cancels the extra View. Merging still includes the file.
            self._again = self._again | {key} if checked else self._again - {key}
            selected.add(key)
        elif checked:
            selected.add(key)
        else:
            selected.discard(key)
        self._plan = self._ask(self._draft, selected)
        self._render()

    def _replace(self, missing, name):
        try:
            draft = add_alias(self._draft, missing, name)
        except ValueError as exc:
            self.note.setText(str(exc))
            return
        if missing.is_x:
            preview = self._ask(draft, self._plan.selected + (missing.group,))
            if not any(p.x and p.x.channel == name for _, p in preview.targets):
                self.note.setText("此名称无法改善横坐标覆盖，请另选通道")
                return
        self._draft = draft
        self._checks[missing.group].setFocus(Qt.OtherFocusReason)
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
