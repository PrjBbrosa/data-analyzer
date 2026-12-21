---
id: windows-resize-escape-final-geometry
status: active
owners: [codex]
keywords: [Windows, WM_CAPTURECHANGED, WM_EXITSIZEMOVE, WM_SIZE, Esc, resize, 结算]
paths: [mf4_analyzer/ui_kit/live_resize.py, mf4_analyzer/ui_kit/native_window.py, mf4_analyzer/ui/pg_canvas/canvas.py, mf4_analyzer/ui/pg_canvas/line_canvas.py]
checks: [windows-foreground-resize, escape-geometry, resize-settlement]
tests: [tests/ui_kit/test_live_resize.py, tests/test_live_resize_probe.py]
---

# Windows 边框拖动结束后要等最终几何再结算

Trigger: 修改 Windows 缩放结束信号、冻结解除或画布结算时。

Past failure: [Win11 原型实测](../analyzer/verify/2026-12-22-windows-live-resize-baseline.md)中，正常松手和 Esc 都先发 WM_CAPTURECHANGED。Esc 随后才有恢复尺寸的 WM_SIZE，Qt resize 甚至晚于 WM_EXITSIZEMOVE。立即重放几何导致时域刷新两次，FFT 也进入两次显示事务。最终图表仍与原图一致。

Rule: 分开处理原生状态结束和最终尺寸提交。取消标记无法判断窗口是否复位。把后续尺寸事件和同一轮待处理工作合并，校验当前绑定与拖动代次，防止旧回调污染下一轮。

Verification: 在 Windows 前台分别拖到新尺寸、按住超过 2 秒后 Esc、立即再次拖动。对时原生消息、Qt resize 和真实数据提交，检查每轮只按最终几何结算一次。另核对像素和下一次输入，不能只数结束信号。
