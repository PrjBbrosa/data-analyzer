---
id: pyqtgraph-axis-wheel-hit-area
status: active
owners: [codex]
keywords: [pyqtgraph, AxisItem, wheel, Y轴, 滚轮, 分屏]
paths: [mf4_analyzer/ui/pg_canvas/time_wheel.py, mf4_analyzer/ui/pg_canvas/subplot_scrollbar.py]
checks: []
tests: [tests/ui/test_time_subplot_scroll_input.py, tests/ui/test_pg_line_canvas.py]
---

# 用实际轴栏判定滚轮位置

Trigger: 修改 pyqtgraph 轴栏命中区域或编写轴旁滚轮测试。

Past failure: 开启网格后，轴栏宽 57 像素，`sceneBoundingRect()` 却宽 818.5 像素。用它的中心模拟轴旁滚轮，实际命中了图面，两处都平移时测试仍能通过。

Rule: 用 `axis.mapRectToScene(axis.rect())` 取布局范围。只沿轴线朝图内增加容差，保留行间隙和固定横轴的边界。

Verification: 给真实 viewport 发送滚轮事件，检查轴栏、容差内外、裁剪行和相邻通道。运行 `test_time_subplot_scroll_input.py` 和 `test_pg_line_canvas.py -k wheel`。
