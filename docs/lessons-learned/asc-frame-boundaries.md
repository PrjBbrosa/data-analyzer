---
id: asc-frame-boundaries
status: active
owners: [codex]
keywords: [ASC, CANFD, DLC, TxRq, python-can]
paths: [mf4_analyzer/io/_asc_records.py, mf4_analyzer/io/asc_can_format.py, tests/test_asc_records.py]
checks: [".venv/bin/python -m pytest -q tests/test_asc_records.py tests/test_asc_can_loader.py tests/test_asc_fd_decode.py"]
tests: [tests/test_asc_records.py, tests/test_asc_can_loader.py, tests/test_asc_fd_decode.py]
---

# ASC 兼容要核对原始字节和尾字段

Trigger: 调整 ASC 报文字段顺序、长度、截断、事件判定或兼容性时。

Past failure: ID 前置的 FD 行仅交换 ID 和方向后，16 字节被静默读成 10 字节。另一个样本缺失末字节，读取器用尾部时长字段的 0 补齐，长度看似正确。

Rule: 先确认文件头，拒绝用默认进制解释新布局。按固定位置选布局，缺 ID 或方向的候选行不得归入未知事件。同时核对该布局的进制、DLC、声明长度、字段数量与字节宽度。用人工预期核对头、中、尾的信号。尾部只接受确实可补全的无换行残段，普通与有界扫描都必须提示。方向前置 FD 的数字尾字段可能与数据同形，保留这个已知限制。

Verification: 检查半转换、ASCWriter 缺字节、真实子进程行号和两种方向的合成 DBC 信号。完整样本另对照独立脚本的列计数及原序负载摘要。
