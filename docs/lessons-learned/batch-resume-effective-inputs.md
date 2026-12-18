---
id: batch-resume-effective-inputs
status: active
owners: [codex]
keywords: [batch, resume_manifest, channel_edit_fact, avg_overlap, rebuild_time_axis]
paths:
  - mf4_analyzer/batch.py
  - mf4_analyzer/batch_manifest.py
  - mf4_analyzer/batch_compute.py
checks: []
tests:
  - tests/test_batch_source_integration.py
  - tests/test_batch_manifest.py
---

# 批处理续跑要核对实际计算参数和派生通道时钟

Trigger: 修改批处理参数换算、派生通道采样或清单复用条件。

Past failure: 同一份 1% 配方在旧版按 95% 计算，升级后仍被续跑复用。表格派生列的数值不变时，重建采样率也会复用旧频谱。

Rule: 核对清单中的实际计算参数。已知有歧义的旧记录缺少证据时重算。表格派生列的摘要要包含实际时间轴和采样率，共用时钟每个来源每次运行只摘要一次。单任务和分组复用都要检查。

Verification: 用旧清单续跑，与新目录重新计算的 CSV 比对。再用新清单续跑，确认未变项可以复用。运行 `pytest tests/test_batch_source_integration.py tests/test_batch_manifest.py -k resume`。
