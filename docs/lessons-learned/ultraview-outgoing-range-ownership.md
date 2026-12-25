---
id: ultraview-outgoing-range-ownership
status: active
owners: [codex]
keywords: [ultraview, time, split, ylims, capture]
paths:
  - mf4_analyzer/ui/main_window/_view_mixin.py
  - mf4_analyzer/ui/main_window/ultraview_coordinator.py
checks: []
tests:
  - TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q tests/ui/test_ultraview_split_restore.py
---

# Protect View Ranges During Outgoing Capture

Trigger: Flushing an outgoing time canvas or temporarily visiting a View to capture a preview.

Past failure: The pane owner had already changed when the old curves emitted a range signal. This replaced the incoming View's Y limits with another channel's limits. Returning to the original tab also lost secondary focus.

Rule: Flush within the existing projection guard, before applying the incoming controls. Restore focus and pane widths only while the original View objects still own those slots. A user switch takes priority.

Verification: Compare the complete source state of three Views with distinct axes before and after sync. Cover single pane, unequal split, secondary focus, and user interruption.
