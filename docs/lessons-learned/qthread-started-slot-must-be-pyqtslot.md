---
id: qthread-started-slot-must-be-pyqtslot
status: active
owners: [codex, claude]
keywords: [qthread, moveToThread, worker, run, pyqtSlot, sender, segfault, Bus error, 段错误, parallel, 并行, last sender]
paths:
  - mf4_analyzer/ui/analysis_worker.py
  - mf4_analyzer/ui/analysis_jobs.py
checks:
  - "rg -n -B1 'def run\\(self\\)' mf4_analyzer/ui/analysis_worker.py"
  - "TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest tests/ui/test_analysis_worker.py tests/ui/test_analysis_jobs.py -q -k 'meta_slot or global_sender'"
tests:
  - tests/ui/test_analysis_worker.py::test_run_is_a_qt_meta_slot_so_thread_start_bypasses_pyqt_proxy
  - tests/ui/test_analysis_jobs.py::test_parallel_sections_leave_no_global_sender_in_bounded_child
---

# A Slot That Runs On A Worker QThread Must Be @pyqtSlot

Trigger: Connecting `QThread.started` (or any signal that fires on a worker
thread) to a Python method of an object moved with `moveToThread`, or a
segfault/Bus error inside a `QObject.sender()` call, especially after two
analysis sections ran in parallel.

Past failure: `AnalysisJobService` connected `thread.started` to
`AnalysisComputeWorker.run`, which had no `@pyqtSlot()`. PyQt5 invokes such a
method through its Python slot proxy, and that proxy keeps one process-wide
"last sender": it saves the old value, sets the new one, and restores the old
one when the slot returns. Two workers entering and leaving that proxy from
different threads restore each other's saved value, so the global is left
pointing at a worker QThread. `thread.finished -> deleteLater` then frees that
thread. In PyQt5, `QObject.sender()` returns the global, whichever object it is
called on. The next call outside a slot, here
`window._forget_tool_dialog_if_current` driven directly by
`test_ultraview_fast_close_reopen_keeps_single_sheet`, dereferenced the
dangling pointer. The main suite died at about 90%, also on a clean HEAD.
Minimal repro: run
`test_analysis_jobs.py::test_service_parallel_sections_do_not_block_each_other`
and then that UltraView test, in that order. A standalone two-QThread script
segfaulted in 4 of 13 runs without the decorator and in 0 of 13 with it.

Rule: Decorate every slot that executes on a non-GUI thread with
`@pyqtSlot(...)` and the exact signature, so Qt calls the meta-method directly
and the proxy never runs. `_RunRelay` in `analysis_jobs.py` already does this.
Do not add a new `moveToThread` worker whose entry point is a plain method.
See also `codex-qt-worker-callback-context.md`: do not use `sender()` in
worker callbacks; bind the run context instead.

Verification: The checks above. `run` keeps its decorator,
`staticMetaObject.indexOfSlot("run()") >= 0`, and the child-process test runs
eight rounds of two parallel sections, then asserts that a top-level
`QObject().sender()` returns `None` without crashing.
