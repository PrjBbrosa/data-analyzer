---
id: qt-drag-roundtrip-geometry
status: active
owners: [codex]
keywords: [QSplitterHandle, contentsRect, 分隔条, 往返, 滚动, 累计偏移]
paths: [mf4_analyzer/ui_kit/pane_splitter.py, mf4_analyzer/ui/pg_canvas/subplot_viewport.py]
checks: [drag-roundtrip, windows-foreground-resize]
tests: [tests/ui_kit/test_pane_splitter.py, tests/ui/test_time_subplot_viewport.py]
---

# 拖动往返要核对起点坐标和实际内容位置

Trigger: 排查分隔条、分屏滚动或边框缩放后的位置漂移。

Past failure: Qt 5 把 3 px 手柄的命中区扩到 5 px，直接沿用按下偏移会让相邻面板每轮少 1 px。分屏从顶部测不出问题，滚动到中间再缩放时，逐帧取整的滚动值会累积误差。

Rule: 分别检查手柄命中区、内容边界和面板尺寸。用同一次拖动的原始位置计算变换，实测时同时核对按下、返回和释放的屏幕坐标。鼠标被宿主机移走或客户区未实际变高的样本单独记录。

Verification: 运行所列测试。Windows 前台先滚到分屏中间，再从上、下边框分别往返。核对同一高度的波形像素，并检查松手后行数和滚动位置。
