---
id: pg-textitem-geometry-before-edit
status: active
owners: [codex]
keywords: [pyqtgraph, TextItem, prepareGeometryChange, BSP, paintEvent, SIGSEGV, _fit_subplot_badges]
paths: [mf4_analyzer/ui/pg_canvas/canvas.py, mf4_analyzer/ui/pg_canvas/subplot_viewport.py]
checks: []
tests: [tests/ui/test_time_subplot_viewport.py, tests/ui/test_time_view_random_operations.py]
---

# Notify the scene before changing a live TextItem's bounds

Trigger: Eliding scene-level pyqtgraph badges or diagnosing a native crash during pane repaint.

Past failure: A badge shrank while hidden. Qt's scene index retained the old parent bounds, then painting accessed the removed item on split re-entry.

Rule: When the parent's boundingRect depends on a child, call prepareGeometryChange on the parent while its old bounds are still available, before changing the child. A notification at removal is too late.

Verification: Run test_badge_elision_notifies_scene_with_old_bounds for plain and shared labels. Replay test_time_view_operations[19] in isolation on offscreen and Cocoa and check process exit.
