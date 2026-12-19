---
id: time-view-ownership-follows-object
status: active
owners: [codex]
keywords: [ViewFocusState, ViewManager, reorder, split, capture_controls_into, tick_density]
paths: [mf4_analyzer/ui/main_window/_view_mixin.py, mf4_analyzer/ui/main_window/_state_holders.py, mf4_analyzer/ui/main_window/_channel_scope_mixin.py, mf4_analyzer/ui/main_window/window.py]
checks: []
tests: [tests/ui/test_time_view_ownership.py, tests/ui/test_time_view_capture_gate.py, tests/ui/test_time_view_random_operations.py]
---

# Time panes follow the displayed View object

Trigger: Changing time pane binding, shared control capture, file close or tab mutations.

Past failure: Reorder left the old index pointing to another View, so saving persisted duplicate channels. An analysis page hid split focus and routed a density change to the primary pane.

Rule: Resolve the displayed object by identity. Skip retired owners even when an ID survives. Explicitly transfer a visible slot on partial file close. Route shared writes through `_capture_time_view`. In analysis, update only the requested field on the last valid time focus.

Verification: Drag and save, read back both Views, delete a focused peer without an active change, reset with reused IDs, close one file and recheck, and adjust density from all four analysis pages with secondary focus.
