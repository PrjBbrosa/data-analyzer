---
id: curve-hover-real-mouse-path
status: active
owners: [codex]
keywords: [pyqtgraph, MouseMove, drag, hover, mouseRateLimit]
paths: [mf4_analyzer/ui/pg_canvas/curve_hover.py]
checks: [git diff --check]
tests: [tests/ui/test_curve_hover_remark.py]
---

# 曲线标注要按实际鼠标路径和事件限流验证

Trigger: 调整悬停预览、单击与拖动判定、场景事件优先级时。

Past failure: 测试直接把鼠标移到文字中心，漏掉了移向文字边缘途中切到邻点的情况。关闭 pyqtgraph 移动限流后，拖动测试通过，默认 100 Hz 下快速拖动 8 px 却产生了单击。

Rule: 分步移向读数左右两端，检查落下的采样点身份。保留默认限流的短拖与正常平移对照，验证待确认单击期间的另一次点击和失焦。窗口内事件测试要同时检查标注数量和 FFT 选源副作用。

Verification: 运行 tests/ui/test_curve_hover_remark.py，再用 Windows Qt 真实定时器核对边缘、连续点击和短拖。
