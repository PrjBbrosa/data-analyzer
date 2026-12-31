---
id: chart-color-override-provenance
status: active
owners: [codex]
keywords: [chart-options, line_colors, graphite, file-palette, FFT]
paths: [mf4_analyzer/ui/pg_canvas/line_canvas.py, mf4_analyzer/ui/data_color.py]
checks: []
tests: [tests/ui/test_chart_color_readback.py]
---

# 相同色值也要保留手动配色记录

Trigger: 修改文件默认色、FFT 图表选项、预览右轴选色或主题配色。

Past failure: 旧项目的手动色恰好等于新默认色时，首次绘制正确。只改标题后，
图表选项按 RGB 重建覆盖表，丢掉手动色和未列出的右轴颜色，重绘时夜曲主题变色。

Rule: 从原有覆盖表合并用户编辑，按文件和通道区分曲线。未改色时保留原记录。
显式从其他颜色改回默认值时恢复调色板来源。预览图编辑不能改写共享源数据。

Verification: 运行 `QT_QPA_PLATFORM=offscreen python -m pytest -q tests/ui/test_chart_color_readback.py`。
检查保存后的覆盖表和重新绘图的曲线、右轴颜色，覆盖直接确定、改标题、切换网格和改回默认色。
