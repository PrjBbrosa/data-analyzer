---
id: windows-open-access-denied-has-no-winerror
status: active
owners: [codex, claude]
keywords: [Windows, PermissionError, winerror, errno, EACCES, os.replace, status.json, ready.json, import broker]
paths: [mf4_analyzer/io/import_process.py, mf4_analyzer/io/import_worker.py]
checks:
  - "grep -n '_is_transient_denial' mf4_analyzer/io/import_process.py"
tests:
  - "tests/test_import_process.py::test_parent_progress_crt_access_denied_keeps_import_result"
  - "tests/test_import_process.py::test_prewarm_ready_read_absorbs_crt_access_denied"
---

# Windows 上 open() 的拒绝访问没有 winerror

Trigger: 读另一个进程用 `os.replace` 发布的文件（导入 broker 的 `status.json` /
`ready.json`，或任何「写临时文件再替换」的握手文件），并且要把短暂的文件冲突和真正的
错误分开处理。

Past failure: `_StatusSnapshotReader` 只认 `winerror` 等于 5、32、33。但 Python 的
`open()` 在 Windows 上走 C 运行库，撞上正在被替换（delete-pending）的文件时抛的是
`PermissionError(errno=13)`，**`winerror` 是 `None`**。于是这个本该被吸收的竞争
照旧抛出，导入被判失败；`test_preloaded_worker_accepts_one_mdf…` 偶发红、BLF 打开速度
基准时好时坏，都是它（2026-12-10，`docs/analyzer/specs/2026-12-10-can-log-open-speed-spec.md` §7 R4）。
已有的用例用 `error.winerror = 5` 手工注入，形态和真实异常不同，所以一直是绿的。

Rule: 判断 Windows 文件冲突时，`winerror is None and errno == EACCES` 与 WinError 5
同等对待：只在有界宽限内吸收，超时照旧抛出（真正的 ACL 错误长得一模一样）。
其他 errno（如 `EPERM`）立即抛出。注入用例要用真实形态
`PermissionError(13, "Permission denied")`，不要设 `winerror`。

Verification: 运行 `tests/test_import_process.py -k "crt_access or unrelated_permission"`；
连跑 10 次 `test_preloaded_worker_accepts_one_mdf_and_leaves_no_task_directory` 全绿；
`.state/blf-open-speed-20261210/formats.py` 一轮 `PermissionError` 失败数为 0。
