---
id: qobject-destroyed-on-worker-thread-deadlock
status: active
owners: [codex, claude]
keywords: [QThread, moveToThread, deleteLater, GIL, deadlock, 死锁, 卡死, disconnectNotify, sip.delete]
paths:
  - mf4_analyzer/ui/analysis_jobs.py
  - mf4_analyzer/ui/analysis_worker.py
checks:
  - "TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q tests/ui/test_analysis_jobs.py"
  - "grep -rn 'finished.connect(worker.deleteLater)' mf4_analyzer --include='*.py'"
tests:
  - tests/ui/test_analysis_jobs.py
---

# 不要让 Python 的 QObject 在工作线程里销毁

Trigger: 新增或修改后台任务的线程收尾，或遇到计算结束时界面偶发卡死、CPU 几乎为 0。

Past failure: 分析 worker 用 `moveToThread` 移到工作线程，再接 `thread.finished -> worker.deleteLater`，于是在工作线程里销毁。`~QObject` 持有 Qt 的信号锁，同时经 sip 回调 `disconnectNotify` 等 GIL。主线程正在画结果，持有 GIL，又在创建、断开或销毁控件时等同一把信号锁。两边互等，窗口永久卡死。频响随机操作约 2% 的运行会遇到。Python 栈只显示工作线程 `<no Python frame>`，要用 `sample <pid>` 看原生栈才能定位。

第一次修复改为主线程 `sip.delete(worker)`。死锁消失，但时频 40 组里出现 2 次段错误，崩在另一个 `QObject` 析构的 `disconnectNotify`。已撤回。

Rule: worker 留在创建它的线程，用 `thread.started.connect(worker.run, Qt.DirectConnection)` 只让 `run` 在新线程执行。`deleteLater` 因此在主线程生效。`run` 必须是 `@pyqtSlot`。worker 发出的信号由主线程的接收对象处理，连接保持默认的自动类型。不要用 `sip.delete` 代替 `deleteLater`。

Verification: `test_worker_is_destroyed_on_the_service_thread` 检查析构所在线程，改前必然失败。改动线程收尾后，再用 `tests/ui/test_multisource_operations.py` 的频响和时频子进程各重复 300 次，要求没有卡死和崩溃。
