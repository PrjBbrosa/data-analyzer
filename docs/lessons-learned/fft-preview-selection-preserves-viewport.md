---
id: fft-preview-selection-preserves-viewport
status: active
owners: [codex]
keywords: [FFT, PgLineCanvas, ViewBox, setXLink, DeviceCoordinateCache, preview]
paths: [mf4_analyzer/ui/pg_canvas/line_canvas.py, mf4_analyzer/ui/main_window/window.py]
checks: []
tests: [tests/ui/test_curve_hover_remark.py, tests/ui/test_pg_line_canvas.py, tests/ui/test_analysis_multiview_integration.py]
---

# 频谱选源要保留实时预览和视窗

Trigger: 改频谱点击、时域预览叠加轴、换左轴或高亮缓存。

Past failure: 点空白也会选源，重建预览会把旧谱信号带回来。主轴范围相同时，新副轴自动留白通过双向链接反写主轴，连续点击才显出交替跳动。只改画笔还可能留下设备缓存的旧笔画。

Rule: 按实际绘出线段命中，按实时对象或唯一复合身份高亮。只让主轴决定预览 X。只对笔宽变化的曲线刷新缓存。换轴从当前窗格的预览取数据。

Verification: 用真实视口事件反复点空白和曲线，记录 X 信号及对象身份。放大后切换高亮再切回，比较像素。覆盖同范围重绘、旧谱新源、分屏及并排同名通道。
