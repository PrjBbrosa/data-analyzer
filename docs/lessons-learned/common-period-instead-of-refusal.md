---
id: common-period-instead-of-refusal
status: active
owners: [codex, claude]
keywords: [coverage, overlap, rpm, order, custom x, time range, multirate]
paths:
  - mf4_analyzer/analysis_signal_prepare.py
  - mf4_analyzer/batch.py
  - mf4_analyzer/ui/main_window/_order_mixin.py
  - mf4_analyzer/ui/main_window/heatmap_selection.py
checks:
  - grep -rn "common_time_span(" mf4_analyzer --include=*.py
tests:
  - tests/test_common_time_span.py
  - tests/ui/test_order_common_period.py
  - tests/ui/test_default_range_common_period.py
---

# 首尾错开的通道按共同时段计算

Trigger: 给异步采样的通道配对加覆盖检查，或给多个通道填默认时间范围。

Past failure: 多采样率 MF4 的转速约 10 Hz，两头各比扭矩短约 20 ms。规则「不外推」被写成「有一个点没盖住就整张拒绝」，阶次、批处理阶次和自定义横坐标全部不能算。12-16 已遇到同样问题，当时只给平移过的通道取重叠段。测试夹具的转速都完整盖住信号，所以没有暴露。勾选「指定范围」也是同一问题：默认值取并集，校验却要求每个通道都盖住。

Rule: 不外推等于只算共同时段并写明时段，不等于拒绝。判定只用 `common_time_span`，裁剪后重新求采样率。严格检查留作最后一道保护。程序自动填入的范围取交集，用户自己填的范围不改。异步通道的测试夹具要让较慢的一方两头各短一截。

Verification: 上面三个测试文件，加 `pytest tests/test_batch_source_integration.py`。
