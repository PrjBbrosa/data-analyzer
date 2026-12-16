---
id: blf-recheck-memory-floor
status: active
owners: [codex]
keywords: [BLF, import, memory, recheck, retry, budget, admission]
paths: [mf4_analyzer/io/import_limits.py, mf4_analyzer/ui/main_window/import_coordinator.py]
checks: [python -m pytest tests/ui/test_blf_open.py -k budget_recheck]
tests: [tests/ui/test_blf_open.py, tests/test_import_process.py]
---

# Preserve the BLF memory floor across retries

Trigger: Updating BLF memory estimates, retries or worker admission.

Past failure: A 1,200 MiB estimate survived recheck even after the decoder
had reported a 2,004 MiB lower bound. A queued retry could shrink its
allocation below the known cost.

Rule: Check both figures when retrying and carry their maximum through
queue admission. Keep the override local to that decode. Base retry advice
on the share actually available if the probe qualifies for ordinary limits.

Verification: Run the budget_recheck cases in tests/ui/test_blf_open.py
and the guarded_blf cases in tests/test_import_process.py.
