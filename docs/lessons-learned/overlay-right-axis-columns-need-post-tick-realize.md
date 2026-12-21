---
id: overlay-right-axis-columns-need-post-tick-realize
status: active
owners: [codex, claude]
keywords: [subplot, overlay, axisitem, view-restore, setWidth, plotitem, layout, textWidth]
paths:
  - mf4_analyzer/ui/pg_canvas/overlay_axes.py
  - mf4_analyzer/ui/pg_canvas/canvas.py
  - mf4_analyzer/ui/pg_canvas/tick_density.py
  - mf4_analyzer/ui_kit/axis_metrics.py
checks:
  - git diff --check
tests:
  - TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest tests/ui/test_subplot_left_axis_metrics.py tests/ui/test_timedomain_mode_switch_empty_frame.py tests/ui/test_overlay_grid_ticks.py::TestOverlaySwitchGeometry tests/ui/test_pg_timedomain_canvas.py::TestOverlayAxisLabelGeometry::test_overlay_right_axes_do_not_overlap_with_wide_numbers tests/ui/test_pg_timedomain_canvas.py::TestViewRestoreSettlement -q
---

# Time Axis Widths Must Settle Before First Paint

Trigger: Changing TimeDomain single or overlay axes, View restore, `_settle_layout()`, overlay `setWidth`, or PlotItem extra columns.

Past failure: Switching an overlay View stacked coloured right-axis numbers until the user dragged. `_settle_layout()` only activated `glw.ci.layout`, not the PlotItem cells that own columns 3+. `AxisItem.textWidth` is only refreshed during paint, and View switch does not resize the widget, so `_on_resize_settled()` never ran. `setWidth(w)` as a "floor" jammed wide tick strings.

A rebuilt single axis also moved the target waveform after the first frame. In pyqtgraph 0.14, AxisItem starts at textWidth 30. Paint grows it immediately or shrinks it after a 10 px difference. A font measuring 20–30 px can hide the defect. Vertical-only geometry tests missed it.

Rule: After final ticks land, seed `AxisItem.textWidth` from the current tick strings, release with `setWidth(None)`, activate the PlotItem layout AND `glw.ci`, then sync aux ViewBoxes. Run this from plot closeout, `settle_view_restore()`, overlay `set_tick_density()`, and `_on_resize_settled()`. Do not wait for a drag. Never pin `setWidth` as a floor. Assert adjacent right-axis `sceneBoundingRect`s are separated without a resize.

Use `ui_kit.axis_metrics.seed_axis_auto_width` on automatic axes, including a plain single axis without subplot specs and a retained last row. For log labels, apply the actual crowding rules at the realized height. Check pre-paint width and all four edges across every nonempty paint.

The left axis width also contributes to the AA memo key. In a deferred restore, realize overlay columns after Y is applied so a cheap memo and the first frame use the same width.

Verification: `tests/ui/test_subplot_left_axis_metrics.py`, `tests/ui/test_timedomain_mode_switch_empty_frame.py`, `tests/ui/test_overlay_grid_ticks.py::TestOverlaySwitchGeometry::test_view_restore_right_axes_stay_separated_without_resize` plus `test_overlay_right_axes_do_not_overlap_with_wide_numbers`, `TestViewRestoreSettlement`, and `TestDiscreteSettle::test_view_restore_with_cheap_memo_lands_aa_on_the_first_frame`, offscreen Qt, `git diff --check`.
