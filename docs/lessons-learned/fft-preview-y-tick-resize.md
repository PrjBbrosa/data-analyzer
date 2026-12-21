---
id: fft-preview-y-tick-resize
status: active
owners: [codex]
keywords: [pyqtgraph, FFT, preview, slice, sigResized, tick, overlap]
paths: [mf4_analyzer/ui/pg_canvas/line_canvas.py, mf4_analyzer/ui/pg_canvas/heatmap_canvas.py, mf4_analyzer/ui/pg_canvas/analysis_axes.py, mf4_analyzer/qt_plot_helpers.py]
checks: [git diff --check]
tests: [tests/ui/test_axis_frame_alignment.py::test_fft_preview_resizes_without_stacked_y_labels, tests/ui/test_axis_frame_alignment.py::test_fft_empty_preview_coarsens_the_whole_y_grid, tests/ui/test_pg_heatmap_canvas.py::test_slice_major_ticks_are_complete_after_resize_and_zoom]
---

# 频谱预览缩放后按最终文字位置检查 Y 轴重叠

Trigger: 调整频谱预览分隔条、共享 Y 轴刻度或端点文字位置。

Past failure: 分隔条只改变 ViewBox 高度。预览缩到 55 px 时仍绘制原先 7 个标签，端点向内移动后 1.2 和 0.8 的中心仅相距 4.2 px。后续只筛掉相撞的文字，又让 0～1.2 的轴缺失 0.15、1.05，网格仍在。只看候选数量或文字间距都漏检。

Rule: 监听 ViewBox 的 sigResized，按现有范围同步左右轴和网格。频谱预览与时频、阶次切片要先给移入轴内的端点留空间，过密时整组降低主刻度和网格密度，保持用户缩放范围。

Verification: 运行上列测试，压缩、放大和复位时把 drawPicture 的实际文字与预期主刻度逐一对照，同时检查间距、两侧范围和网格。额外测量只够两个端点的高度，确认仍能读出上下限。
