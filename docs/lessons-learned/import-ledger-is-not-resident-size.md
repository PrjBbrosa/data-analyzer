---
id: import-ledger-is-not-resident-size
status: active
owners: [codex, claude]
keywords: [import, budget, ledger, RSS, BLF, chunks, mmap, resident reader]
paths: [mf4_analyzer/io/can_columns.py, mf4_analyzer/io/blf_format.py, mf4_analyzer/io/import_limits.py, mf4_analyzer/io/import_process.py]
checks: ["grep -n _own_pages mf4_analyzer/io/can_columns.py", "grep -n _decode_process_bytes mf4_analyzer/io/blf_format.py"]
tests: [tests/test_can_columns.py, tests/test_import_limits.py, tests/test_blf_loader.py, tests/ui/test_blf_open.py]
---

# 导入账本变小，不等于进程占用变小

Trigger: 降低某种格式的导入记账或预估；改分块读取再拼接的代码；改预检放行条件；给常驻读取进程加会跨请求保留的数据。

Past failure: 2026-12-29 把 CAN 解码结果改存原始整数后，162 MB BLF 的账本从 780 降到 421 MiB，但进程仍占约 780 MiB。预算约 625～700 MiB 时，预检放行，读到一半又因进程占用超限停止；这种停止按设计不提供“仅此次尝试”，比改前直接提示更差。占用高的一个主因是分块拼接：小块虽然释放了，macOS 分配器不归还系统，同一份帧等于驻留两次。另外，扫描后进程占用超过 128 MiB 增长上限会被淘汰，下一步变成等 0.25 s 再冷启动，单看解析耗时看不出来。

Rule: 预算同时限制账本、输出和进程工作集，预检要对三者都成立。减少记账时，同时量真实峰值。大量中间块用完要归还系统时，放进独立内存映射（`_own_pages`）。有意跨请求保留的数据要告诉父进程（`reader_held_bytes`），否则会被当成泄漏淘汰。

Verification: `tests/test_can_columns.py -k pages`、`tests/test_import_limits.py -k whole_process`、`tests/ui/test_blf_open.py -k outgrow`。真实大文件在略高于预估的预算下跑一次扫描加解码，必须一次成功，日志里没有 `hit a resource limit in the resident reader`。
