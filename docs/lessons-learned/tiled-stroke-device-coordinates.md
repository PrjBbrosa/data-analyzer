---
id: tiled-stroke-device-coordinates
status: active
owners: [codex]
keywords: [AA, QPainter, DPR, QWidget, viewport, 分带描边]
paths: [mf4_analyzer/ui/pg_canvas/time_tiled_aa.py]
checks: [nested-viewport-pixels]
tests: [tests/ui/test_time_tiled_aa.py]
---

# 分带裁剪要使用控件内的设备像素

Trigger: 将缓存位图的分带描边用于嵌套视口、无缓存曲线或不同 DPR。

Past failure: DPR 2 的 QWidget 逻辑高度直接用作裁剪高度，底部切片会被截断。显式设置 viewport 还会让偏移计算两次。单测只画原点处的 QImage 会漏掉两类问题。

Rule: QWidget 的宽高换算到设备像素，QPixmap 和 QImage 用原值。用 combinedTransform 确定控件内的分带位置。去除世界变换与 DPR 后，若本地变换仍非单位矩阵，或后备缓冲偏移不是整数设备像素，在写入任何像素前回退整条路径。

Verification: 跑 test_time_tiled_aa.py 的 test_slice_tiles_cover_nested_viewport_to_bottom_right 和 test_rejected_geometry_and_pens_do_not_write_partial_pixels。确认实际命中、全图逐字节相等、拒绝时零写入，并覆盖局部重绘及 1 / 1.25 / 1.5 / 2 倍。
