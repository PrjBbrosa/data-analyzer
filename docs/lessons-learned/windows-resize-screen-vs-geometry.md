---
id: windows-resize-screen-vs-geometry
status: active
owners: [codex]
keywords: [Windows, WM_SIZING, SWP_NOCOPYBITS, resize, 双字, 拖动, 抖动]
paths: [mf4_analyzer/ui_kit/native_window.py, mf4_analyzer/ui/pg_canvas/subplot_viewport.py, mf4_analyzer/ui/pg_canvas/canvas.py]
checks: [windows-foreground-resize, viewport-paint, input-cadence]
tests: [tests/ui_kit/test_native_window.py, tests/ui/test_time_subplot_viewport.py]
---

# Windows 边框拖动要分开测控件位置、屏幕像素和响应

Trigger: 修改原生缩放、时域视口刷新，或排查拖动窗口时文字重影。

Past failure: 七路时域拖动时，Qt 标签相对底边位置恒定，Windows 桌面同一帧仍出现两份 View 标签。仅合并曲线绘制后仍有偏移。抓屏本身也会改变输入耗时。

Rule: 分开记录原生尺寸、每次视口绘制的几何和曲线变换、同帧桌面字形与边界。固定底边和移动底边各测一次。按时间发相同输入，再关掉屏幕采集复测，单独核对消息等待和实际尺寸变化次数。终态截图无法排除中途重影。

Verification: 运行所列测试，在 Windows 前台对照源码和同源打包程序，检查拖动中的重复字形、松手后像素、取消及下一次有效输入。分别报告有无抓屏的时间。
