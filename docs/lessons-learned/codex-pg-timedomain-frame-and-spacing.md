---
id: codex-pg-timedomain-frame-and-spacing
status: active
owners: [codex]
keywords: [pyqtgraph, timedomain, subplot, ViewBox, AxisItem, frame, spacing]
paths:
  - mf4_analyzer/ui/pg_canvas/canvas.py
  - mf4_analyzer/ui/pg_canvas/time_frame.py
  - mf4_analyzer/ui/pg_canvas/overlay_axes.py
  - tests/ui/test_pg_timedomain_canvas.py
  - tests/ui/test_time_canvas_frame_pixels.py
checks:
  - rg -n "_unify_subplot_bottom_axis_heights|_TimeFrameViewBox" mf4_analyzer/ui/pg_canvas
tests:
  - .venv/bin/python -m pytest tests/ui/test_pg_timedomain_canvas.py::TestTimeDomainCanvasPGVisualStyleDefaults tests/ui/test_pg_timedomain_canvas.py::TestOverlayGridSingleAxis tests/ui/test_time_canvas_frame_pixels.py tests/ui/test_axis_frame_alignment.py -q
---

# Pyqtgraph TimeDomain Frame And Dense Spacing

Trigger: Touching time-domain subplot layout, retained rows or frame strokes.

Past failure: Equal PlotItem cells cost the last ViewBox its X label band.
Reserving the band everywhere opened a gap. Reapplying old minimum heights
after a channel change also brought back unequal heights. Axis coordinates
alone missed the extra half-pixel stroke from pyqtgraph 0.14 ViewBox.paint.

Rule: Give the visible ViewBoxes equal flexible space and keep the X labels
only on the last row. Release hidden-row clamps when reusing a plot. Keep
one neutral frame and let the axes touching it paint ticks, grids and labels.
Outer overlay axes still need their own strokes.

Verification: Measure ViewBox heights before the first paint, after resize
and when changing the last visible row. Inspect 2× rendered pixels on all
four sides and on the outer axes. See the [plan](../analyzer/plans/2026-12-15-time-canvas-equal-height-and-frame-plan.md).
