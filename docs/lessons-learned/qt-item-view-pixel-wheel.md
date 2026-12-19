---
id: qt-item-view-pixel-wheel
status: active
owners: [codex]
keywords: [pyqt, QListWidget, QTableWidget, pixelDelta, wheel, trackpad]
paths:
  - mf4_analyzer/ui/widgets/heatmap_selection_preview.py
  - mf4_analyzer/ui/dialogs/heatmap_targets.py
checks: [git diff --check]
tests:
  - tests/ui/test_heatmap_selection_preview.py
  - tests/ui/test_heatmap_selection_dialog.py
---

# Pixel scrolling in nested Qt item views

Trigger: Adding a scrollable list or table inside an Inspector or read-only dialog.

Past failure: Both Qt 5 item views passed mouse wheel checks with ScrollPerPixel, yet a viewport wheel event with pixelDelta.y() of -13 and zero angleDelta left the scrollbar at 0.

Rule: For pixel scrolling, apply the signed vertical pixel delta once and leave angle-only events to Qt. In a nested list, let the outer Inspector scroll when all rows fit and keep long-list gestures local at the ends.

Verification: Send both event types through the actual viewport. Check the scrollbar value, outer scroll position and return from a row-activated dialog with the focused tests above.
