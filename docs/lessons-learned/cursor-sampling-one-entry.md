---
id: cursor-sampling-one-entry
status: active
owners: [codex, claude]
keywords: [游标, 取点, 吸附, 步进, nearest, interpolation, cursor, measured]
paths: [mf4_analyzer/ui/pg_canvas/cursor.py, mf4_analyzer/ui/pg_canvas/cursor_sampling.py]
checks: [".venv/bin/python -m pytest tests/ui/test_cursor_sampling_single_entry.py"]
tests: [tests/ui/test_cursor_sampling.py, tests/ui/test_cursor_sampling_single_entry.py]
---

# 时域游标复用同一取点入口

Trigger: 改时域游标读数、吸附、键盘步进、A/B 空心圆或 Pin 求值。

Past failure: 吸附取最近点，单游标取右邻点，双游标另判插值。不同采样率叠加时，慢通道读数和空心圆偏到了右邻测量点。普通通道的插值差值也遗漏了 ≈。

Rule: 按[游标取点合同 §2.1](../analyzer/plans/2026-12-05-cursor-sampling-followup-plan.md#21-一个取点入口)使用统一采样入口。消费者显式选最近、精确或插值策略，读数和圆使用该次取点事实。每次数据修订都清除采样轴缓存。

Verification: `.venv/bin/python -m pytest tests/ui/test_cursor_sampling_single_entry.py` 守住零个本地搜索或插值调用。
