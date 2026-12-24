---
id: curve-reduction-keeps-recorded-gaps
status: active
owners: [codex, claude]
keywords: [envelope, NaN, gap, decimation, build_envelope, positions_envelope, 断点, 降采样]
paths: [mf4_analyzer/signal/envelope.py, mf4_analyzer/signal/_envelope_cutils.py, mf4_analyzer/ui/pg_canvas/renderer.py, mf4_analyzer/ui/pg_canvas/overlay_axes.py, mf4_analyzer/batch_render_qt/_builder.py]
checks: ["grep -n '_wide_gap_runs' mf4_analyzer/signal/envelope.py"]
tests: [tests/test_signal_envelope.py, tests/ui/test_pg_timedomain_canvas.py, tests/test_batch_render_qt_display_envelope.py, tests/ui/test_pg_line_canvas.py, tests/ui/test_time_overview_sources.py]
---

# Curve Reduction Keeps Recorded Gaps

Trigger: Changing how a curve is reduced for display, adding a consumer of
`build_envelope`, or a report that a chart draws a slope across missing data.

Past failure: One blank row followed by a 95 s pause was drawn as a straight
climb in the time chart, the FFT preview, the batch export and the overview
strip. Buckets hold equal sample counts, and a bucket with both valid samples
and NaN kept only its min and max, so the break was gone before any drawing
code saw it. Long blank stretches at a constant rate filled whole buckets and
did break, which hid the fault in the existing NaN tests.

Rule: Decide on a gap by the time between its valid neighbours, not by how many
samples are blank. Wider than one pixel column of the requested window: keep one
NaN and reduce each side on its own. Narrower: leave it, which bounds the breaks
by the columns. Never infer a gap from a time jump without an invalid sample.
Fix it in the reducer, not per chart, and test with few blank rows over a long
time as well as with long blank runs. A piece reduced to one vertex paints
nothing, so keep both ends of a constant burst.

Verification: `.venv/bin/python -m pytest tests/test_signal_envelope.py
tests/test_batch_render_qt_display_envelope.py tests/ui/test_time_overview_sources.py -q`
and `.venv/bin/python -m pytest tests/ui/test_pg_timedomain_canvas.py
tests/ui/test_pg_line_canvas.py -q -k "pause or blank"`. The canvas tests read
the stroked segments and the pixels, not only the bound arrays.
