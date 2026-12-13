---
id: heatmap-slice-readout-measures-content
status: active
owners: [codex]
keywords: [heatmap, slice, readout, qss, font, split]
paths: [mf4_analyzer/ui/pg_canvas/slice_panel.py, mf4_analyzer/ui/pg_canvas/heatmap_canvas.py, tests/ui/test_slice_panel.py]
checks: [Compare production QSS rich-text dimensions with the visible label and parent bounds]
tests: [tests/ui/test_slice_panel.py, tests/ui/test_split_layout_alignment.py]
---

# Heatmap Slice Readout Must Fit Its Visible Column

Trigger: Changing the FFT-vs-Time or Order fixed-coordinate readout, its font, or the shared colorbar column.

Past failure: The direction buttons fitted a 59-pixel content column while the frequency value and unit needed about 95 pixels, so correct label text still produced clipped glyphs.

Rule: Measure the rich text against the actual visible label under production QSS. Choose the layout from the axis range so moving the marker does not resize the column. Reserve any extra width on both plotted rows and propagate it across split panes.

Verification: Assert document width and height, parent bounds, and matching ViewBox edges. Inspect the Cocoa widget and the full-view copy at 1× and 2×.
