---
id: pandas-attrs-time-view-column-reads
status: active
owners: [codex]
keywords: [pandas, DataFrame, attrs, source_metadata, UltraView, deepcopy]
paths:
  - mf4_analyzer/io/channel_frame.py
  - mf4_analyzer/ui/main_window/window.py
  - mf4_analyzer/ui/main_window/ultraview_capture_coordinator.py
tests:
  - tests/test_channel_frame.py::test_column_reads_share_numeric_buffers_without_copying_source_metadata
  - tests/ui/test_view_switch_integration.py::test_switch_view_does_not_deepcopy_file_metadata_per_channel
  - tests/ui/test_ultraview_capture.py::test_time_digest_reads_live_columns_without_copying_frame_attrs
---

# 时域切换时避免逐列复制文件元数据

Trigger: 修改共享时间轴的批量取列、时域绘图或 UltraView 数据签名。

Past failure: pandas 3.1.2 在构造 Series 时深拷贝整张表的 attrs。调用 to_numpy(copy=False) 前已发生复制，切换 View 时旧图预览和新图绘制都会放大这项开销。

Rule: 只需即时读取列值时用 frame_for_column_reads，保留原表的来源、对齐诊断与采样信息。不要跨编辑缓存表视图。独立时间轴和懒加载表沿用各自的数据访问约定。

Verification: 运行上列测试，检查深拷贝次数、样本共享及修改列后的签名变化。用带真实元数据的文件测量首次重建和复用切换。
