---
id: heatmap-session-and-queued-work
status: active
owners: [codex]
keywords: [heatmap, order, queue, project, cancellation]
paths: [mf4_analyzer/ui/main_window/heatmap_multichannel.py, mf4_analyzer/ui/main_window/_order_mixin.py]
checks: []
tests: [tests/ui/test_heatmap_run_lifecycle.py, tests/ui/test_heatmap_order_queue.py]
---

# Heatmap job ownership during queueing and project close

Trigger: Changing queued heatmap admission, progress ownership or session teardown.

Past failure: A display-only edit skipped a queued order plot. Project close cancelled registered batches but a single job repopulated the cache and overwrote the closed-project message.

Rule: Compare computation inputs and source revisions at admission. On confirmed session exit retire progress and invalidate all jobs in each affected section, including work without a batch ID, before callbacks can publish.

Verification: Change display settings and actual compute inputs separately while a second job waits. Exercise cancel-close and confirmed close for real single and multi-target actions. Check tokens immediately, then verify the cache, pending records and status again after idle.
