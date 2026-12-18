---
id: analysis-job-prepare-failure-settles-one-item
status: active
owners: [codex, claude]
keywords: [DeferredAnalysisJob, prepare, AnalysisJobSkipped, _start_next, queue, 队列, 卡死, 分区, stalled, 进度不收, idle, submit_batch, 队首物化]
paths:
  - mf4_analyzer/ui/analysis_jobs.py
checks:
  - "rg -n -A16 'queued.job, release = queued.job.prepare\\(\\)' mf4_analyzer/ui/analysis_jobs.py"
  - "TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest tests/ui/test_analysis_jobs.py -q -k 'prepare_programming_error or prepare'"
tests:
  - tests/ui/test_analysis_jobs.py::test_prepare_programming_error_fails_one_item_and_queue_continues
---

# A Deferred Job's Prepare Failure Settles One Item, Never The Queue

Trigger: Adding or changing a `DeferredAnalysisJob` builder (queue-head
materialization, budget admission, snapshot re-check), or touching
`AnalysisJobService._start_next`; symptom is a section whose progress bar never
closes and whose later items never run after one bad item.

Past failure: `_start_next` ran `queued.job.prepare()` and only caught
`AnalysisJobSkipped`. Any other exception from a builder (a programming error,
an unexpected `KeyError` from a changed source) escaped `_start_next` from a
signal/timer turn. The popped item was never settled, no thread was started,
and `_start_next` was never called again for that section, so every item
queued behind it stalled with no failure, no `idle`, and a progress token that
was never cleared. Multi-target heatmaps and FRF groups queue many deferred
items per run, so one bad builder froze the whole run (fixed in the 2026-12-18
multi-channel plan, T1).

Rule: Treat `prepare()` like the worker's `run`: `AnalysisJobSkipped` is the
expected refusal (`skipped`, settle `skipped`); any other exception is logged
with its traceback (`logger.exception`), reported to the owner through
`failed`, the item is settled `failed`, and the loop continues with the next
queued item. `prepare()` only hands back `release` on success, so a builder
that raises after taking a budget reservation must release it itself before
raising. Never let a
builder exception leave `_start_next` with a popped-but-unsettled item, and do
not swallow it silently either -- the owner (coordinator / run ledger) must
receive exactly one terminal per item.

Verification: the `checks` grep shows both `except AnalysisJobSkipped` and the
logged generic branch that emits `failed` and settles before `continue`; the
pytest node submits a deferred job that raises followed by a normal job and
asserts `failed` for the first, `finished` for the second, `idle` once, and
the traceback text in the log.
