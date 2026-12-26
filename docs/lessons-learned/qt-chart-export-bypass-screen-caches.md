---
id: qt-chart-export-bypass-screen-caches
status: active
owners: [codex, claude]
keywords: [Qt, pyqtgraph, export, clipboard, DeviceCoordinateCache, dense_raster, aa_latch, tiled stroke]
paths: [mf4_analyzer/ui/export_render.py, mf4_analyzer/ui/pg_canvas/renderer.py, mf4_analyzer/ui/pg_canvas/quality.py, mf4_analyzer/ui/pg_canvas/time_tiled_aa.py, mf4_analyzer/ui/chart_stack/ultraview/compositor.py]
checks: []
tests: [tests/ui/test_chart_hd_export.py, tests/ui/test_ultraview_export.py]
---

# Repaint chart strokes at the export density

Trigger: Changing chart copy, PNG export, render density or screen curve caches.

Past failure: A correctly sized high-DPI pixmap had sharp axes but pixelated lines. Qt reused the warm device cache for ordinary curves and the dense renderer displayed its screen pixmap.

The first repaint-at-density version had two side effects. QWidget.render goes through the same paintEvent as a screen frame, so the slower export frame fed the screen AA latch: one FFT copy (394 ms CPU on Cocoa) turned the live curve jagged and could show "实测帧超时". On an UltraView board, the live View's redraw enlarged the whole board while cached cards stayed at native size, so equal charts came out at different sizes.

Rule: Set the destination DPR before widget rendering. Bypass screen stroke caches and rebuild raster-backed curves from the displayed data for the requested width. Restore live pens, cache modes and visibility after painting. A pending range change may copy PlotDataItem options back onto its child curve.

Off-screen frames must not feed screen measurements: check render_density() before recording one. A redirected QWidget still reports the monitor DPR, so stroke tiling must use render_density() for its columns, limits and pen margin. On a composed board, scale every image from its 1× layout share. Do not mix a scaled frame with unscaled content.

Verification: Run tests/ui/test_chart_hd_export.py. Set the latch ceilings to zero and confirm a copy does not trip it while the next screen frame does. Compare tiled and whole-path exports byte for byte at 1.5×, 2× and 4×. Compose equal charts from one live and one cached image. Compare warm and uncached curve pixels, replace the dense screen pixmap with a marker color and check the far corner for one-pixel lines.
