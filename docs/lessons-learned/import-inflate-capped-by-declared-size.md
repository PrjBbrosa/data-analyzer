---
id: import-inflate-capped-by-declared-size
status: active
owners: [codex, claude]
keywords: [blf, zlib, decompress, container, inflate, read-ahead, budget, transient]
paths: [mf4_analyzer/io/can_columns.py]
checks:
  - "grep -n 'decompress(data, declared + 1)' mf4_analyzer/io/can_columns.py"
  - "grep -n '_INFLIGHT_BYTES' mf4_analyzer/io/can_columns.py"
tests: [tests/test_can_columns.py]
---

# 解压与预读必须按可验证的声明大小封顶

Trigger: 改 BLF（或任何容器式格式）的解压、预读线程池、批大小，或新增一个先解压再解析的 reader。

Past failure: 2026-12-11 跨格式导入计划 T3b。`read_blf_columns` 用无上限的
`zlib.decompressobj().decompress(data)`，容器头里声明的解压大小读出来就丢了；预读按个数
（`64 × 线程数`）而不是字节限窗。一个声明 128 KiB、实际可解出数 GiB 的损坏容器，会在任何预算
检查之前就分配内存，且最多 256 个同时在途。正常文件的读帧峰值（约 200 MB）里也有约 70 MiB
固定瞬态不进账，大小取决于批和预读窗口而非文件。

Rule:
- 解压输出上限取容器声明大小 + 1 字节，超出即 `BlfFormatError`；声明值本身超过
  `_MAX_CONTAINER_BYTES` 也按损坏拒绝，且在解压前拒绝。短于声明照 python-can 接受。
- 预读按「压缩体 + 声明解压字节」限窗（`_INFLIGHT_BYTES`），至少放行一个。
- 改这类上限前先跑全部样本核对「声明 == 实际」（2026-12-11：50 个 BLF、10,411 个容器全部相等），
  再用逐列摘要对照改前改后。固定瞬态按项目先例压到常数上界并写明，不逐项记账。
- 写入程序覆盖面（2026-12-11 Windows 机复核）：本机 `testdoc/` 下 34 个 BLF 的文件头
  application id 全部是 247（v104.62，不在 python-can 的已知 id 表中），共 184,748 个容器，
  `declared == actual` 全部成立，没有 `declared == 0`。样本只覆盖**一个**写入程序，
  Kvaser / IPEmotion / 旧版 CANalyzer 写出的文件**仍未验证**；遇到 `declared == 0` 的
  反例前不改上限（复核计划 2026-12-11 T6）。

Verification:
- `.venv/bin/python -m pytest tests/test_can_columns.py -q -k "declared or declaring or read_ahead"`
- 本机读数：`.state/cross-format-import/blf_{before,after}.json`。
