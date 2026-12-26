---
id: qt-chart-export-bypass-screen-caches
status: active
owners: [codex]
keywords: [Qt, pyqtgraph, export, clipboard, DeviceCoordinateCache, dense_raster]
paths: [mf4_analyzer/ui/export_render.py, mf4_analyzer/ui/pg_canvas/renderer.py]
checks: []
tests: [tests/ui/test_chart_hd_export.py]
---

# Repaint chart strokes at the export density

Trigger: Changing chart copy, PNG export, render density or screen curve caches.

Past failure: A correctly sized high-DPI pixmap had sharp axes but pixelated lines. Qt reused the warm device cache for ordinary curves and the dense renderer displayed its screen pixmap.

Rule: Set the destination DPR before widget rendering. Bypass screen stroke caches and rebuild raster-backed curves from the displayed data for the requested width. Restore live pens, cache modes and visibility after painting. A pending range change may copy PlotDataItem options back onto its child curve.

Verification: Run tests/ui/test_chart_hd_export.py. Compare warm and uncached curve pixels, replace the dense screen pixmap with a marker color and check the far corner for one-pixel lines.
