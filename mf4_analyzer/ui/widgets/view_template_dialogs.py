"""Time View template creation and field selection."""
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout,
)

from ...ui_kit.dialog_button_defaults import set_unique_default_button
from ...ui_kit.dialog_geometry import fit_window
from .. import view_template as model


FIELDS = (("x", "横坐标"), ("filter", "滤波"), ("layout", "排布"), ("y", "纵轴范围"))


class ViewTemplateSaveDialog(QDialog):
    def __init__(self, templates, state, files, parent=None, *, name=""):
        super().__init__(parent)
        self.setWindowTitle("存为 View 模板")
        self._taken = {t.name.casefold() for t in templates}
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(10)
        self.name_edit = QLineEdit(self)
        self.name_edit.setPlaceholderText("模板名称")
        self.name_edit.setText(name)
        self.name_edit.selectAll()
        root.addWidget(self.name_edit)
        count = len({channel for _, channel in state.checked})
        note = f"保存 {count} 个通道，未勾选的设置在套用时保持原样。"
        if state.curve_bindings:
            note += " 不包含 WinWert 记录绑定曲线。"
        if state.checked and len(model.physical_groups(state.attached_file_ids, files)) > 1:
            channels = model.capture_template(
                state, files, model.CHANNELS_ONLY, name="预览", template_id="preview",
            )
            projection = model.project_template(channels, state.attached_file_ids, files)
            if set(projection.matched) != set(state.checked):
                note += "\n模板按通道名跨文件匹配，重新套用时无法保留各文件不同的勾选。"
        intro = QLabel(note, self)
        intro.setWordWrap(True)
        root.addWidget(intro)
        self.checks = {}
        for key, label in FIELDS:
            box = QCheckBox(self)
            try:
                flags = {k: k == key for k, _ in FIELDS}
                draft = model.capture_template(
                    state, files, model.KeepFlags(**flags), name="预览", template_id="preview",
                )
                value = model.describe(draft)[key]
                box.setChecked(getattr(model.KeepFlags(), key))
            except ValueError as exc:
                value = str(exc)
                box.setEnabled(False)
            text = f"{label}   {value}"
            box.setToolTip(text)
            box.setText(box.fontMetrics().elidedText(text, Qt.ElideRight, 368).replace("&", "&&"))
            root.addWidget(box)
            self.checks[key] = box
        self.hint = QLabel(self)
        self.hint.setWordWrap(True)
        root.addWidget(self.hint)
        actions = QHBoxLayout()
        actions.addStretch(1)
        cancel = QPushButton("取消", self)
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        self.save_button = QPushButton(self)
        self.save_button.setProperty("role", "primary")
        self.save_button.clicked.connect(self.accept)
        actions.addWidget(self.save_button)
        root.addLayout(actions)
        set_unique_default_button(self.save_button, self)
        self.name_edit.textChanged.connect(self._sync)
        self._sync()
        fit_window(self, (452, 360), parent=parent)

    def _sync(self):
        exists = self.name().casefold() in self._taken
        self.hint.setText("旧模板内容会被替换，已套用的图保持不变。" if exists else "")
        self.save_button.setText("覆盖同名模板" if exists else "保存")
        self.save_button.setEnabled(bool(self.name()))

    def name(self):
        return self.name_edit.text().strip()

    def keep(self):
        return model.KeepFlags(**{key: box.isChecked() for key, box in self.checks.items()})
