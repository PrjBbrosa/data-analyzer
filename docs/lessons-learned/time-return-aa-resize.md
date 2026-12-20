---
id: time-return-aa-resize
status: active
owners: [codex]
keywords: [Windows, time, resize, AA, drawPath, frame, latency]
paths: [mf4_analyzer/ui/chart_stack/stack.py, mf4_analyzer/ui/pg_canvas/canvas.py, mf4_analyzer/ui/pg_canvas/quality.py]
checks: [real-viewport-paint, event-loop-gap]
tests: [tests/ui/test_discrete_quality_hold.py, tests/ui/test_time_section_entry.py, tests/ui/test_pg_timedomain_canvas.py, tests/ui/test_time_tiled_aa.py]
---

# 回时域要查短暂尺寸变化和抗锯齿重复绘制

Trigger: 修改时域底栏、页面挂载顺序、尺寸收敛或画质恢复。

Past failure: 返回时域时，底栏稍晚显示让画布先增高 30 像素再缩回。即使首尾尺寸一致，延迟的 resize 回调仍会关闭刚恢复的 AA，三条曲线可能在一次切页中触发两次约半秒的描边。移除多余 resize 后，首绘自动量程可通过 PlotDataItem.updateItems 把旧 AA 写回子曲线，出现管理器已开启而曲线实际未开启的情况。

Rule: 分别记录尺寸序列、定时器、真实曲线绘制和首绘后排队延迟。只在归属和几何可证时合并中间布局，保留真实拖动的静置计时。同步 PlotDataItem 和曲线的持久 AA 选项，检查首绘后的真实画笔和调用次数。比较同一显示数组的端点、接缝和缺口像素。

Verification: 运行所列聚焦测试，尤其是 TestAutoIdleAA 的 prepaint_refresh。Windows 上分开对照提前布局和曲线绘制，按同一绘制区间嵌套核对 drawPath 与 viewport 耗时。只记录心跳无法归因到某一帧。
