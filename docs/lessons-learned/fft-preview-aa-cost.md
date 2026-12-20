---
id: fft-preview-aa-cost
status: active
owners: [codex, claude]
keywords: [FFT, preview, AA, drawPath, DeviceCoordinateCache, backstop, pen, opacity]
paths: [mf4_analyzer/ui/pg_canvas/line_canvas.py, mf4_analyzer/ui/pg_canvas/time_tiled_aa.py]
checks: [per-row-aa-isolation, real-window-paint]
tests: [tests/ui/test_time_tiled_aa.py, tests/ui/test_pg_line_canvas.py]
---

# 频谱页卡顿先按行拆开量，慢的可能是预览行

Trigger: 频谱页首次计算或切入时卡顿，或要把时域的绘制优化搬到别的画布。

Past failure: 首次 FFT 单帧 837 ms 被记成“频谱长绘制”。实际频谱行约 26 ms，下方原始信号预览约 675 ms。预览没有设备缓存，每帧重新描边，慢帧保护在卡一两帧后又关掉抗锯齿。时域已有分带绘制，但预览的画笔是平头加尖角，宽 1.35/1.9，未选中曲线还有 0.42 透明度，直接复用会被资格检查静默拒绝，看上去接好了却没有加速。

Rule: 先逐行单独开关抗锯齿计时，再决定改哪一行。复用分带绘制时打印每条曲线是否真正命中，并按实际画笔的端帽、接头、宽度重新计算裁剪余量。透明度交给设备缓存合成，不混进描边。开启抗锯齿与设备缓存必须成对设置和清除。不为通过而改画笔外观、墨水量阈值或慢帧上限。

Verification: 运行所列测试，重点是 `test_fft_preview_tiles_once_then_reuses_its_cache`（两条曲线都命中，重画不再描边）和 `test_fft_preview_screen_and_copy_match_whole_path`（逐字节一致）。再在真实窗口确认首次 FFT 后质量点仍为绿色，没有 `aa-backstop`。
