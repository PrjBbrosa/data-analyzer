---
id: fft-preview-y-tick-resize
status: active
owners: [codex]
keywords: [pyqtgraph, FFT, preview, sigResized, tick, overlap]
paths: [mf4_analyzer/ui/pg_canvas/line_canvas.py, mf4_analyzer/qt_plot_helpers.py]
checks: [git diff --check]
tests: [tests/ui/test_axis_frame_alignment.py::test_fft_preview_resizes_without_stacked_y_labels]
---

# 频谱预览缩放后按最终文字位置检查 Y 轴重叠

Trigger: 调整频谱预览分隔条、共享 Y 轴刻度或端点文字位置。

Past failure: 分隔条只改变 ViewBox 高度。预览缩到 55 px 时仍绘制原先 7 个标签，端点向内移动后 1.2 和 0.8 的中心仅相距 4.2 px。只检查计算出的刻度数量会漏掉这类错误。

Rule: 监听 ViewBox 的 sigResized，按现有范围同步左右轴和网格。端点移入轴内后再检查文字间距，保留网格，不用自动缩放消除冲突。

Verification: 运行 tests/ui/test_axis_frame_alignment.py::test_fft_preview_resizes_without_stacked_y_labels，检查压缩、最小高度和重新展开时 drawPicture 收到的文字框及左右轴范围。
