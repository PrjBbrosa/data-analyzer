---
id: cocoa-proxy-style-after-qss
status: active
owners: [codex]
keywords: [Cocoa, Fusion, QProxyStyle, QFormLayout, QCheckBox, tooltip, QSS]
paths: [mf4_analyzer/app.py, mf4_analyzer/ui_kit/glass_tooltip.py, mf4_analyzer/ui/drawers/batch/input_panel.py]
checks: [scripts/probe_ui_chrome.py]
tests: [tests/ui/test_glass_tooltip.py, tests/ui/test_batch_input_panel.py]
---

# Cocoa 上按实际启动顺序核对 Qt 底层样式与布局

Trigger: 改动全局 QSS、提示样式代理、紧凑复选框或可收缩表单字段。

Past failure: 启动时选定 Fusion，加载 QSS 后又对当前样式安装提示代理。Cocoa 上实测代理底层变成 QMacStyle，游标复选框重叠 7 px，批处理目标策略及 RPM 选择器宽度为零。只装 QSS 的测试没有覆盖该顺序。

Rule: 代理应包装明确的基础样式。按生产顺序检查代理底层、布局项和控件实框。可收缩表单显式指定字段增长策略，不能用 isVisible() 代替可操作面积。

Verification: 在新 Cocoa 进程分别冷启两主题并往返切换。检查代理、单次提示、游标与批处理间距、目标策略及 RPM 可见宽度与点击。见 [实测记录](../analyzer/verify/2026-12-18-macos-style-impact.md)。
