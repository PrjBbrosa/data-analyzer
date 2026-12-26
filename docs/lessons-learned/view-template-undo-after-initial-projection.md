---
id: view-template-undo-after-initial-projection
status: active
owners: [codex]
keywords: [view-template, undo, deferred-activation, overview]
paths:
  - mf4_analyzer/ui/main_window/view_template_creation.py
  - mf4_analyzer/ui/main_window/view_template_coordinator.py
checks: []
tests:
  - tests/ui/test_view_template_multi_apply.py::test_deferred_activation_can_be_undone_after_first_render
  - tests/ui/test_view_template_multi_apply.py::test_visit_without_edit_does_not_break_batch_undo
  - tests/ui/test_view_template_apply.py::test_apply_once_and_restore_snapshot
---

# 模板撤销要覆盖首次显示后的默认值

Trigger: 按 View 的前后快照决定能否撤销，尤其是懒绘制和 Windows 延迟激活。

Past failure: 批量建图后只访问一次新页，控件就会补齐横坐标和刻度默认值。全时段下概览条还会同步起止值。直接比较原始字典会把这些变化误判成编辑。

Rule: 新建时使用绘图链相同的默认值。对比时分清视口投影与指定范围，保留对真实编辑、备注、固定读数和来源身份的保护。

Verification: 覆盖复用和不复用空页的延迟激活、只访问未编辑的懒绘制页、编辑后拒绝覆盖、撤销后保存内容一致。
