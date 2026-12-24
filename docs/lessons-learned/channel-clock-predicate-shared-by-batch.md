---
id: channel-clock-predicate-shared-by-batch
status: active
owners: [codex, claude]
keywords: [time_shift, is_native, has_independent_time, batch, rpm, order]
paths:
  - mf4_analyzer/batch.py
  - mf4_analyzer/batch_compute.py
  - mf4_analyzer/io/signal_access.py
checks:
  - grep -n "is_native" mf4_analyzer/batch.py mf4_analyzer/batch_compute.py mf4_analyzer/batch_export_size.py
tests:
  - tests/test_batch_source_integration.py
---

# 批处理判断通道时间轴要用通道级判据

Trigger: 新增带独立时间轴的派生通道，或在批处理里按行号配对两条通道。

Past failure: 时间平移让 CSV 来源的通道也有了自己的时间轴。GUI 改用了 `has_independent_time()`，批处理阶次仍用「同一来源且不是 native」推断共用时间轴，直接按行号配对。平移被忽略，任务显示完成且无警告。

Rule: 是否共用时间轴由通道决定，用 `has_independent_time(fd, channel)`，不用文件级的 `is_native`。平移过的通道用 `has_shifted_clock()` 识别，两条通道首尾错开时，不论是否平移，都按 [[common-period-instead-of-refusal]] 取共同时段，不延长端点。新增一种通道时间轴时，GUI 和批处理各补一条用例。

Verification: `pytest tests/test_batch_source_integration.py -k "shift or overlap"`。上面的 grep 每一处都要能说明为什么只需区分 native。FRF 的配对规则与 GUI 共用 `prepare_native_frf_pair`，不要在批处理里另写一套。
