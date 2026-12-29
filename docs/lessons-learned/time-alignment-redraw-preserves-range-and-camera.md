---
id: time-alignment-redraw-preserves-range-and-camera
status: active
owners: [codex]
keywords: [time_alignment, range_filter, xlim, ylims, 指定范围, 取消]
paths: [mf4_analyzer/ui/main_window/time_align_coordinator.py, mf4_analyzer/ui/main_window/_view_mixin.py]
checks: []
tests: [tests/ui/test_time_align_flow.py]
---

# 平移曲线时分别保留指定范围和相机范围

Trigger: 时域图因对齐、微调或撤销而重建坐标轴。

Past failure: 指定 0.5–4 s 后把图放大到 1–3.5 s，微调一次就把起止时间覆盖成了 1–3.5 s。只恢复 X 时，自动缩放还会改写 Y，导致取消后保存内容变化。

Rule: 重画属于 View 投影。用 `_time_render_scope(projecting=True)` 挡住临时范围信号。按 X、Y、settle 的顺序恢复相机，保留原游标位置。

Verification: 在 `test_time_align_flow.py` 分别断言指定范围与缩放不同、连续编辑只重画一次、取消后 `to_dict()` 全等。
