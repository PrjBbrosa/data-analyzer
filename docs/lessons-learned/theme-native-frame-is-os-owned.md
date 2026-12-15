---
id: theme-native-frame-is-os-owned
status: active
owners: [codex, claude]
keywords: [标题栏, title bar, 窗口边框, dark mode, DWM, NSAppearance, 石墨, graphite]
paths: [mf4_analyzer/ui_kit/native_window.py, mf4_analyzer/ui_kit/themes/]
checks:
  - ".venv/bin/python -m pytest tests/ui_kit/test_native_window.py -q"
tests: [tests/ui_kit/test_native_window.py]
---

# 标题栏和窗口边框归操作系统，不归 QSS

Trigger: 深色主题下标题栏、对话框外框仍是白的；新增顶层窗口类型；改主题的明暗；
在 Windows 或 macOS 上验收外观。

Past failure: 石墨主题上线后，Windows 主窗口和所有对话框的标题栏都是白条（Qt 5.15 在
Windows 不跟深色模式）；macOS 的标题栏跟系统深浅色走、不跟软件主题，系统深色时
Precision Light 反而是黑标题栏。offscreen 截图矩阵完全看不到外框，所以 T9/H8 都没发现。

Rule: 主题模块用 `NATIVE_FRAME` 声明外框明暗和颜色，经 `ui_kit/native_window.py` 施加：
Windows 逐窗口设置 DWM 属性（`Show` 时设置，在原生窗口出现之前），macOS 设置一次
`NSApp.appearance`。热切换时放在样式表装完、控件钩子跑完之后再施加：DWM 立刻重画标题栏，
而客户区要等切换函数返回才重绘。新的顶层窗口不需要单独处理；无边框窗口和弹出层不在其列。外框验收只能
在真机上做。

Verification: `pytest tests/ui_kit/test_native_window.py`；真机运行
`scripts/probe_native_frame.py --out .state/native-frame/<label>`（Windows 判标题栏亮度，
macOS 读 effectiveAppearance）。
