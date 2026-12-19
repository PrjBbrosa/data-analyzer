---
id: analysis-empty-pane-preview
status: active
owners: [codex]
keywords: []
paths: [mf4_analyzer/ui/main_window/_analysis_mixin.py, mf4_analyzer/ui/main_window/window.py]
checks: []
tests: [tests/ui/test_analysis_multiview_integration.py, tests/ui/test_view_interaction_roundtrip.py]
---

# 空窗格清除所有可能写回的来源

Trigger: 修改频谱来源选择、窗格投射或工程重存。

Past failure: 频谱切到时域再返回时，候选刷新给隐藏的预览框选中了主栏信号。聚焦空副栏或取消最后勾选后，保存又从预览框回填。

Rule: 在空投射和用户取消最后勾选时静默清空备用控件，保留用户主动选择预览的入口。冷启动和部分关闭后也要确认控件已投射持久化意图，不能用空控件覆盖未访问页的游标和备注。

Verification: 核对空副栏的控件、工程 JSON 和重开结果，追加冷启动重存、关闭无关文件和关闭来源文件对照。
