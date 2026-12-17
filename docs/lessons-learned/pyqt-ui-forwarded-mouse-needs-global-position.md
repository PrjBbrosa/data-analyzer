---
id: pyqt-ui-forwarded-mouse-needs-global-position
status: active
owners: [codex, claude]
keywords: [QGraphicsScene, QMouseEvent, screenPos, hit test, forwarded event, subplot band]
paths:
  - mf4_analyzer/ui/pg_canvas/subplot_viewport.py
  - mf4_analyzer/ui/pg_canvas/canvas.py
checks: []
tests:
  - tests/ui/test_time_subplot_axis_band.py
---

# 转发鼠标事件时全局坐标也要一起平移

Trigger: 把一个位置的鼠标事件转给 QGraphicsView 里另一个位置的图元，例如固定轴带、缩略图或覆盖层。

Past failure: 分屏溢出时，X 轴带下面压着真实的子图行。转发时只改了局部坐标，从轴带开始的拖动仍抓住了后面那一行的标注。QGraphicsScene 按全局坐标找图元，局部坐标改了也没用。

Rule: 构造 `QMouseEvent` 时，`localPos`、`windowPos`、`screenPos` 用同一偏移。手势归属在第一个键按下时确定，保持到最后一个键松开。需要在指针处弹出菜单时，再把记录的屏幕坐标换回来。

Verification: 在被遮住的行上放一个可拖动的标注，从轴带开始拖动，标注不能动。`pytest tests/ui/test_time_subplot_axis_band.py`。
