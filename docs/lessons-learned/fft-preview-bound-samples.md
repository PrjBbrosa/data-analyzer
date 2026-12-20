---
id: fft-preview-bound-samples
status: active
owners: [codex]
keywords: [fft, preview, remark, envelope, home]
paths: [mf4_analyzer/ui/pg_canvas/line_canvas.py, mf4_analyzer/ui/pg_canvas/hover_sampling.py]
checks: []
tests: [tests/ui/test_pg_line_canvas.py, tests/ui/test_hover_sampling.py]
---

# FFT 预览取点与复位跟随底图当前绑定

Trigger: 调整 FFT 预览换源、Home、命中、标注恢复或包络绘制时。

Past failure: 上图结果过期时，Home 把新预览重置到旧时间范围。按绘制包络恢复使 3.6002 s 的标注落到 3.6 s，同一时间的不同幅值也会混淆。

Rule: 预览跟随底图当前绑定的原始数组。只把包络用于显示。按来源、绑定、实际 X 和 Y 核对样本，原始值与对数轴绘制位置分别处理。换源后旧命中立即失效。

Verification: 在上述测试中覆盖过期频谱与新预览共存后按 Home、包络外取点、同 X 异 Y 的恢复和删除、对数坐标快照。
