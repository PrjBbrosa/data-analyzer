---
id: ultraview-retired-library-group-queued-show
status: active
owners: [codex]
keywords: [ultraview, Windows, 闪窗, setParent, deleteLater, MetaCall]
paths: [mf4_analyzer/ui/chart_stack/ultraview/library_widgets.py, mf4_analyzer/ui/chart_stack/ultraview/page.py]
checks: [Windows Lite EXE]
tests: [tests/ui/test_ultraview_page.py]
---

# UltraView 刷新时保留旧分组的父控件

Trigger: View 库增删卡片、连续搜索，或同一轮事件内重复替换布局中的控件。

Past failure: 一次添加重建了三次分组。两个中间容器在布局排队的显示事件送达前执行了 `setParent(None)`，在延迟删除前短暂成为顶层窗口。Windows 打包版连续两次失去焦点，事后枚举窗口看不到它们。

Rule: 将行数据与当前 Board 的归属状态一起投影。移出布局后隐藏旧分组，保留父控件直至 `deleteLater()` 生效。拖放结束前仍须保留拖拽源。

Verification: 运行 `tests/ui/test_ultraview_page.py -k "library_queued_show or library_add_rebuilds_once or library_rebuild_is_deferred"`。对打包版记录增删期间的窗口显示与前台切换事件，同时核对加减按钮状态。
