---
id: time-plot-axis-frame
status: active
owners: [codex]
keywords: [time, cursor, progress, applied_x, new_view, QTimer]
paths: [mf4_analyzer/ui/main_window/window.py, mf4_analyzer/ui/main_window/_view_mixin.py]
checks: [scripts/probe_time_axis_consistency.py]
tests: [tests/ui/test_time_plot_axis_consistency.py]
---

# 时域曲线、游标与重绘依据须共享一次横轴决策

Trigger: 修改绘图进度、横轴应用、延迟激活 View 或时域数据组装。

Past failure: 开始进度时派发了定时器。曲线用了组装时的角度，游标和缓存仍用之前的时间。延迟激活的空 View 还可能收到旧曲线。

Rule: 以组装结果携带的横轴为准。延迟激活同样经过绘图重入保护，核对目标对象。只在投影稳定时捕获控件状态。

Verification: 运行 tests/ui/test_time_plot_axis_consistency.py 和 scripts/probe_time_axis_consistency.py。核对回调是否实际命中、首帧和稳定帧，以及再次绘图的增量结果。离屏模拟 Windows 分支与实包证据分别记录。
