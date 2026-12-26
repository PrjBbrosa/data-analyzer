"""Time View template creation and field selection."""
from dataclasses import replace

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QScrollArea, QVBoxLayout, QWidget,
)

from ...ui_kit.control_style import set_control_role
from ...ui_kit.dialog_button_defaults import set_unique_default_button
from ...ui_kit.dialog_geometry import fit_window
from .. import view_template as model
from .elided_label import ElidedLabel
from .view_template_thumb import TemplateLegend, TemplateThumb


FIELDS = (("x", "横坐标"), ("filter", "滤波"), ("layout", "排布"), ("y", "纵轴范围"))


def preview_template(state, files):
    """Record fields independently so one unavailable field cannot hide the rest."""
    draft = model.capture_template(
        state, files, model.CHANNELS_ONLY, name="预览", template_id="preview",
    )
    unavailable = {}
    for key, _ in FIELDS:
        try:
            draft = model.enable_field(draft, key, state, files)
        except ValueError as exc:
            unavailable[key] = str(exc)
    return draft, unavailable


class ViewTemplateSaveDialog(QDialog):
    def __init__(self, templates, state, files, parent=None, *, name="", previews=None, fields=None):
        super().__init__(parent)
        self.setWindowTitle("存为 View 模板")
        self._taken = {t.name.casefold(): t.name for t in templates}
        self._draft, unavailable = fields or preview_template(state, files)
        self._previews = previews or (None, None, {})
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 12)
        scroll = QScrollArea(self)
        scroll.setFocusPolicy(Qt.NoFocus)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        body = QWidget()
        scroll.setWidget(body)
        root.addWidget(scroll, 1)
        columns = QHBoxLayout(body)
        columns.setContentsMargins(0, 0, 0, 0)
        columns.setSpacing(16)
        left = QVBoxLayout()
        columns.addLayout(left)
        self.thumb = TemplateThumb(body, current=True)
        self.thumb.setFixedSize(270, 176)
        left.addWidget(self.thumb)
        self.legend = TemplateLegend(body)
        self.legend.set_channels((row.name for row in self._draft.channels), self._previews[2])
        left.addWidget(self.legend)
        left.addStretch()
        right = QVBoxLayout()
        columns.addLayout(right, 1)
        self.name_edit = QLineEdit(body)
        self.name_edit.setPlaceholderText("模板名称")
        self.name_edit.setText(name)
        self.name_edit.selectAll()
        right.addWidget(self.name_edit)
        self.hint = ElidedLabel(parent=body)
        self.hint.setObjectName("viewTemplateSource")
        right.addWidget(self.hint)
        values = model.describe(self._draft)
        self.checks = {}
        for key, label in FIELDS:
            line = QHBoxLayout()
            box = QCheckBox(label, body)
            box.setMinimumWidth(84)
            box.setEnabled(key not in unavailable)
            box.setChecked(box.isEnabled() and getattr(model.KeepFlags(), key))
            value = unavailable.get(key, values[key])
            box.setToolTip(f"{label}   {value}")
            line.addWidget(box)
            brief = value.split(" · ")[0] if key in ("filter", "layout") else value
            if key in unavailable:
                brief = {"x": "多文件不能固定来源", "layout": "同名通道共轴组不同",
                         "y": "没有匹配的纵轴范围"}.get(key, value)
            line.addWidget(ElidedLabel(brief, body, tooltip=value), 1)
            right.addLayout(line)
            self.checks[key] = box
            box.toggled.connect(self._redraw)
        right.addStretch()
        notes = []
        if state.curve_bindings:
            notes.append("不包含 WinWert 记录绑定曲线。")
        if len(model.physical_groups(state.attached_file_ids, files)) > 1:
            projection = model.project_template(self._draft, state.attached_file_ids, files)
            if set(projection.matched) != set(state.checked):
                notes.append("模板按通道名跨文件匹配，重新套用时无法保留各文件不同的勾选。")
        if notes:
            intro = QLabel(" ".join(notes), self)
            intro.setWordWrap(True)
            root.addWidget(intro)
        actions = QHBoxLayout()
        actions.addStretch(1)
        cancel = QPushButton("取消", self)
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        self.save_button = QPushButton(self)
        set_control_role(self.save_button, "primary", size="base")
        self.save_button.clicked.connect(self.accept)
        actions.addWidget(self.save_button)
        root.addLayout(actions)
        set_unique_default_button(self.save_button, self)
        self.name_edit.textChanged.connect(self._sync)
        self._sync()
        self._redraw()
        self.ensurePolished()
        # Reserve a line even before a duplicate is typed and let all three
        # legend rows fit, subject to the normal work-area cap.
        self.hint.setFixedHeight(self.hint.fontMetrics().height())
        width = 560
        content_width = width - root.contentsMargins().left() - root.contentsMargins().right()
        height = root.sizeHint().height() - scroll.sizeHint().height() + columns.heightForWidth(content_width)
        fit_window(self, (width, max(324 if notes else 300, height)), parent=parent)

    def showEvent(self, event):
        super().showEvent(event)
        self.name_edit.setFocus(Qt.OtherFocusReason)

    def _redraw(self):
        draft = replace(self._draft, keep=self.keep())
        self.thumb.set_preview(draft, self._previews[int(draft.keep.y)], self._previews[2])

    def _sync(self):
        old = self._taken.get(self.name().casefold())
        self.hint.setText(f"会替换原来的“{old}”，已套用的图不变" if old else "")
        self.save_button.setText("替换" if old else "保存")
        self.save_button.setEnabled(bool(self.name()))

    def name(self):
        return self.name_edit.text().strip()

    def keep(self):
        return model.KeepFlags(**{key: box.isChecked() for key, box in self.checks.items()})
