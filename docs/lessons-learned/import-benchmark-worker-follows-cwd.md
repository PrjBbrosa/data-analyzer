---
id: import-benchmark-worker-follows-cwd
status: active
owners: [codex, claude]
keywords: [benchmark, A/B, import_worker, cwd, PYTHONPATH, git archive, worktree]
paths: [mf4_analyzer/io/import_process.py, scripts/probe_format_open_speed.py]
checks: ["rg -n '\"-m\", \"mf4_analyzer.io.import_worker\"' mf4_analyzer/io/import_process.py"]
tests: []
---

# 对比两份代码的导入性能时，读取进程跟着当前目录走

Trigger: 用两份源码（工作树、`git archive` 副本）对比导入耗时、内存或结果。

Past failure: 对照脚本把基点副本放在 `sys.path` 最前，并断言 `mf4_analyzer.__file__`
来自该副本，断言通过；但读取进程用 `python -m mf4_analyzer.io.import_worker` 启动，
当前目录排在 `PYTHONPATH` 之前，于是子进程加载的是当前目录里改过的代码。
“基点”测出的写出耗时是 57 ms，实际约 125 ms，差点得出“没有收益”的结论。

Rule: 每份代码都要先切到它自己的根目录再测。主进程里的模块路径不能证明子进程用了
哪份代码；基点读数若和改后几乎相同，先核对子进程加载的路径。

Verification: 在对照脚本里 `os.chdir(该副本根目录)`，并确认基点与改后的
`worker_timings_ms` 分项按改动方向分开。
