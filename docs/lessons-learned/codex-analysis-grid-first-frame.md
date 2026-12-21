---
id: codex-analysis-grid-first-frame
status: active
owners: [codex]
keywords: [pyqtgraph, AxisItem, LabelItem, ChartStack, analysis, cold, title]
paths: [mf4_analyzer/ui/pg_canvas/analysis_axes.py, mf4_analyzer/ui/pg_canvas/plot_title.py, mf4_analyzer/ui/pg_canvas/_split_mixin.py]
checks: []
tests: [tests/ui/test_analysis_grid_layout.py, tests/ui/test_analysis_plot_titles.py, tests/ui/test_analysis_axis_space.py]
---

# 分析图首帧轴宽与标题全文

Trigger: 修改频谱、时频、阶次的轴宽、标题、刻度或切页布局。

Past failure: 冷启动频谱首帧使用上次绘制前的默认数字宽度，左边框随后平移约 6 px。长标题的自然宽度还会把 610 px 窗格撑出屏幕。仅检查已经绘制过的页面会漏掉两者。

Rule: 首帧按最终刻度和字体测宽，跨页恢复时释放旧宽。由绘图区限定标题显示范围，图表选项和项目继续使用全文。保留显式清空与默认隐藏的区别。

Verification: 分别检查冷进入和往返后的首帧、稳定帧，比较真实刻度、轴名和数据矩形。用长标题、清空、并排及项目重开复测上述三个测试文件。
