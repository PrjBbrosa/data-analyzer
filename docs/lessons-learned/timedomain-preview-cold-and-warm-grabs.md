---
id: timedomain-preview-cold-and-warm-grabs
status: active
owners: [codex]
keywords: [pyqtgraph, DeviceCoordinateCache, setPen, UltraView, drawPath, preview]
paths:
  - mf4_analyzer/ui/pg_canvas/dense_raster.py
  - mf4_analyzer/ui/main_window/ultraview_capture_coordinator.py
  - mf4_analyzer/ui/chart_stack/page_transition.py
checks:
  - Compare the first departure, a repeated grab and the full synchronous switch.
tests:
  - tests/ui/test_pg_dense_raster.py::test_idle_preview_keeps_native_curve_cache_but_repairs_missing_pen
---

# Time-domain preview measurements must include the first grab

Trigger: Changing preview, transition capture, or native pen restoration on time plots.

Past failure: Reassigning an identical pen during an idle raster flush invalidated cached
curve pixels. Eliminating the redundant call sped up a repeated grab, but a first
departure still paid for drawPath. Reordering two captures moved the cost to the other caller.

Rule: Measure the first departure without an earlier diagnostic grab. Time repeated
grabs separately. Preserve repairs for missing or changed pens and for real raster
removal. Check full input-to-frame time before attributing a local win to a page switch.

Verification: Run the targeted regression above, compare automatic and explicit images
at both display scales, and profile drawPath in the whole section change.
