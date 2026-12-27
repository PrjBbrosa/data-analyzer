---
id: qss-item-padding-shrinks-cell-widgets
status: active
owners: [codex, claude]
keywords: [QTableWidget, setCellWidget, QSS, item, padding, updateEditorGeometry]
paths:
  - mf4_analyzer/ui/widgets/view_template_manager.py
checks:
  - "rg -n 'def updateEditorGeometry' mf4_analyzer/ui/widgets/view_template_manager.py"
tests:
  - tests/ui/test_view_template_editors.py::test_cell_editors_fill_their_cells
---

# 表格 `::item` 的内边距会缩小单元格控件

Trigger: 表格样式写了 `::item { padding }`，又用 `setCellWidget` 放按钮。

Past failure: 列宽 146 px，按钮只有 130 px，数值被提前省略，`-12000.5 ~ 12000.5` 显示成 `-12000.5 ~ 1200…`，按钮文字也和表头对不齐。当时先去调按钮自己的内边距，没有用。

Rule: Qt 用委托的 `updateEditorGeometry` 摆放单元格控件，默认取扣掉 `::item` 内边距后的文字区。控件要占满单元格时，给表格设一个覆盖 `updateEditorGeometry`、直接用 `option.rect` 的委托。先比较控件宽度和列宽，再调内边距。

Verification: 在应用样式表下跑上面的用例，并在真机截图里核对表头与单元格文字的左边缘。
