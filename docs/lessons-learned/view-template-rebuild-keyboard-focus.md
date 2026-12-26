---
id: view-template-rebuild-keyboard-focus
status: active
owners: [codex]
keywords: [Qt, focusWidget, Delete, QScrollArea, 列表重建]
paths:
  - mf4_analyzer/ui/widgets/view_template_manager.py
checks: []
tests:
  - tests/ui/test_view_template_manager.py::test_select_then_delete_targets_template_and_undo_restores_channels
  - tests/ui/test_view_template_manager.py::test_delete_follows_visible_neighbour_across_search_threshold
---

# 列表重建后把键盘焦点还给原操作对象

Trigger: 点击或按键会重建列表，且同一窗口内多个控件都处理 Delete。

Past failure: 选中模板后旧行隐藏，Qt 将焦点移到通道表。下一次 Delete 删除了通道。给尚未显示的新行调用 setFocus 仍可能丢失焦点。

Rule: 拆行前记录焦点所在行的稳定 ID。重建后让对应新行可见再聚焦，删除走可见邻行，空列表转到可用操作。保留原本在其他控件的焦点。

Verification: 分别用鼠标、回车和空格选中一行，处理 Qt 事件后向 QApplication.focusWidget() 发 Delete，核对删除对象、下一焦点和撤销后的完整内容。另查带筛选的列表跨过搜索框显示阈值。
