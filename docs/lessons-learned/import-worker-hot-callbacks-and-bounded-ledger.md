---
id: import-worker-hot-callbacks-and-bounded-ledger
status: active
owners: [codex, claude]
keywords: [import, cancel_check, progress, stat, budget, reserve, components, outcome.json, asc, resource_limit]
paths: [mf4_analyzer/io/import_worker.py, mf4_analyzer/io/import_limits.py, mf4_analyzer/io/asc_can_format.py]
checks:
  - "grep -n 'CANCEL_POLL_SECONDS' mf4_analyzer/io/import_worker.py"
  - "grep -n '_refusal_components' mf4_analyzer/io/import_limits.py"
tests: [tests/test_import_process.py, tests/test_import_limits.py]
---

# worker 回调会被逐行调用，预算明细必须有界

Trigger: 改 `import_worker` 交给 reader 的 `cancel_check` / `progress`，给 reader 加逐行或逐帧的回调，
改 `ImportBudget.reserve` 的明细，或导入时子进程报「导入结果描述超过上限」/`internal_error`
而实际是预算拒绝。

Past failure: 2026-12-11 跨格式导入计划 T1/T2a。① worker 的两个闭包每次调用都 `stat` 一次
`cancel` 文件（约 2.9 µs）；ASC 逐行调用 `cancel_check`，`datalog485.asc`（279 万行）扫描与
解码各被拖到 16 s，其中约 8 s 是 stat，进程内直接跑只要 7.4 s。② `reserve` 每次调用追加一条
明细，ASC 每帧一次，子进程留下 257 万个元组（约 180 MiB，不计入预算）；拒绝时这份明细进了
`outcome.json`（约 15 MB > 8 MiB 读取上限），父进程只看到 `internal_error`。即使没超上限，
父进程 `_parsed_components` 只取前 32 项，追加在最后的拒绝项也会被截掉。

Rule:
- 交给 reader 的回调按「会被调用上百万次」设计：文件系统探测按单调时钟节流
  （`CANCEL_POLL_SECONDS`），各阶段边界的一次性检查不节流。不要靠各格式自己调块大小来规避。
- 预算明细按标签累加、内存里有上限；拒绝时外发 ≤ 32 项，放不下的折成一项合计，
  拒绝项与调用方分项永远在 32 项以内。`used_bytes` 仍逐次精确，拒绝阈值不变。
- 想数「调用了几次」用 `reserve_calls` 或包一层 `reserve`，不要再拿 `_components` 的条数当批次数。

Verification:
- `.venv/bin/python -m pytest tests/test_import_process.py -q -k "cancel_poll or hot_loop or many_charges"`
- `.venv/bin/python -m pytest tests/test_import_limits.py -q -k "ledger or refused_item"`
- 真机读数：`.state/cross-format-import/{before,after}_{broker,peak,cancel}.json`。
