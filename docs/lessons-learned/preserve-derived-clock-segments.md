---
id: preserve-derived-clock-segments
status: active
owners: [codex]
keywords: [MF4, 派生通道, 多时钟, 有效段, 缺口, 配方重放, 工程移动]
paths:
  - mf4_analyzer/io/channel_edit_log.py
  - mf4_analyzer/io/native_derive_alignment.py
checks:
  - "TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q tests/test_channel_edit_log.py tests/ui/test_project_session.py -k 'multi_gap_survives or moved_mixed_recipe or multi_expression_moved_project'"
tests:
  - tests/test_channel_edit_log.py
  - tests/ui/test_project_session.py
---

# 派生通道复用时保留上游断点和时钟身份

Trigger: 修改派生通道的逐点计算、独立时钟、跨钟配方或工程迁移。

Past failure: 对齐移除无效行后时间仍然递增。逐点子配方从时间重建分段会把缺口接起来。工程移动时，在对齐前预测输出轴也会使混合新旧配方的下游失配。

Rule: 逐点子配方沿用已知段，截取单段时换算索引。核实来源后，只用本代成功重放的上游结果映射旧轴，保留对错误身份的拒绝。

Verification: 在缺口内放置下游栅格点，核对再次对齐无插值、跨段累计被拒。双向混合新旧配方，连续移动工程并重存，核对数值、段、轴和错误轴拒绝。
