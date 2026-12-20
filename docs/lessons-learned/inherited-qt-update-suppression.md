---
id: inherited-qt-update-suppression
status: active
owners: [codex]
keywords: [Qt, updatesEnabled, paintEvent, split, section]
paths: [mf4_analyzer/ui/pg_canvas/canvas.py, mf4_analyzer/ui/chart_stack/section_display.py]
checks: []
tests: [tests/ui/test_timedomain_mode_switch_empty_frame.py, tests/ui/test_side_by_side_section_switch.py]
---

# Qt 子控件只恢复自己暂停的更新

Trigger: 在父页面暂停更新期间重绘、复用或重新挂载子画布。

Past failure: 子画布把继承的 updatesEnabled() == False 显式写回。父页面恢复后重绘侧仍禁止刷新，grab() 却能截出完整曲线。

Rule: 仅在本作用域实际暂停更新时恢复。嵌套和异常退出同样保留外层所有权。

Verification: 分别覆盖父级暂停和画布自行暂停。切回并排页面时记录重绘侧自然 paintEvent，再平移并检查新范围确实绘制。
