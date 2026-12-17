---
id: import-display-metadata-covers-published-channels
status: active
owners: [codex, claude]
keywords: [mf4_source_labels, import_transport, text-to-value, TTAB, source path]
paths:
  - mf4_analyzer/io/mdf_reader.py
  - mf4_analyzer/io/import_transport.py
  - mf4_analyzer/io/loader.py
checks: []
tests:
  - tests/test_mf4_source_transport.py
  - tests/test_mf4_source_labels.py
---

# 导入附带的显示信息要覆盖所有已发布通道

Trigger: 给导入结果增加按通道的附加信息，且父进程会校验它。

Past failure: MF4 来源编号按原始数据类型挑选候选通道，共轴读取按换算后的类型决定发布。文本经换算表转成 0/1 的通道有来源路径却没有编号，父进程判定不一致，整份文件打不开，提示还写成「读取结果不完整或超过预算」。

Rule: 生成端要保证每条已发布且有记录的通道都满足父进程的校验条件，不能假设两处筛选口径相同。父进程的严格校验保留，用来发现传输损坏。两种读取模式共用同一份候选规则，避免切换模式后编号变化。

Verification: 用真实子进程跑 `run_import()`，只测进程内 `DataLoader` 发现不了这类问题。`pytest tests/test_mf4_source_transport.py tests/test_mf4_source_labels.py`。
