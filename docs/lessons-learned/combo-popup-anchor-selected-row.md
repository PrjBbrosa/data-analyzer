---
id: combo-popup-anchor-selected-row
status: active
owners: [codex]
keywords: [QComboBox, Cocoa, combobox-popup, 下拉框]
paths: [mf4_analyzer/ui_kit/resources/qss/controls/inputs.qss, mf4_analyzer/ui_kit/combo_popup_shell.py]
checks: []
tests: [tests/ui/test_combo_popup_shell.py, tests/ui/test_channel_config_bar.py]
---

# 普通下拉框要核对非首项的弹出位置

Trigger: 调整下拉列表的弹出方向、样式或窗口顶部的文件选择器。

Past failure: 通道编辑三栏的静态渲染正常，但 macOS 在选中第二项后按菜单方式对齐，列表顶部比文件框顶部高 25 个逻辑像素，遮住标题栏。

Rule: 在生产样式下展开列表，比较选中首项和后续项时的全局坐标。普通下拉框沿用 Qt 列表定位和屏幕边缘避让。底部通道配置栏有独立的向上展开约定。

Verification: 在 Cocoa 检查顶部、底部和搜索补全，再运行 tests/ui/test_combo_popup_shell.py 和 tests/ui/test_channel_config_bar.py。
