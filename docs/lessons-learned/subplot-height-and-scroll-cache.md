---
id: subplot-height-and-scroll-cache
status: active
owners: [codex]
keywords: [subplot, QPixmapCache, DeviceCoordinateCache, scroll, ink, rows_per_screen]
paths: [mf4_analyzer/app.py, mf4_analyzer/ui/pg_canvas/subplot_viewport.py, mf4_analyzer/ui/pg_canvas/quality.py, mf4_analyzer/ui/pg_canvas/renderer.py]
checks: [git diff --check]
tests: [tests/ui/test_time_subplot_viewport.py, tests/ui/test_time_tiled_aa.py]
---

# 时域分屏行高变化与滚动缓存

Trigger: 调整每屏张数、预览回滚或排查高分屏纵向滚动慢帧。

Past failure: 仅改变行高时，已有 X/Y 和宽度仍能命中旧缓存，导致画质判断沿用旧描边量。Windows 2× 下两张图滚到交界会同时露出三行，设备位图超过共享限额时，同一曲线会反复栅格化。

Rule: 在最终行高和自动 Y 留白生效后重新判断画质。预览不能把临时几何写入持久的渲染状态。纯滚动复用已稳定的位图，缩放、重绘和画质切换必须让旧位图失效。

Verification: 对比先设张数和绘图后再改、缩放后立即预览再取消。用真实窗口分别记录冷、热滚动的绘制次数和帧间隔，固定画质比对缓存前后像素。运行上列两组测试。
