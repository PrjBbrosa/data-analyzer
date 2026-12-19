---
id: fft-preview-zoom-no-auto-arm-time-range
status: active
owners: [codex]
keywords: [fft, time-range, preview, checkbox, set_range_from_span, focused-pane]
paths:
  - mf4_analyzer/ui/main_window/window.py
  - mf4_analyzer/ui/inspector_sections/persistent_top.py
  - mf4_analyzer/ui/pg_canvas/line_canvas.py
checks: []
tests:
  - tests/ui/test_inspector.py
  - tests/ui/test_analysis_time_range_intent.py
  - tests/ui/test_analysis_multiview_integration.py
---

# FFT Preview Only Refines an Armed Range

Trigger: Changing FFT time-preview gestures, shared `chk_range` behavior,
or `_on_fft_preview_range_changed`.

Past failure: Preview zoom once armed an unintended computation or created
a draft in full mode. Blocking all zoom writes then left an explicitly
enabled range unchanged even after the user selected a new time window.

Rule: In full mode, never arm a range or create a draft from the preview.
With 指定范围 already enabled, commit only user X changes from the focused
preview in physical seconds. Preserve pending or invalid manual edits.
Ignore Y-only gestures, Home, restores and nonfocused or retired canvases.
Mark existing results stale and defer computation to the compute button.

Verification: Run these tests with the project Qt environment.

```bash
TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. \
  .venv/bin/python -m pytest -q \
  tests/ui/test_inspector.py::test_main_window_fft_preview_path_does_not_auto_check \
  tests/ui/test_analysis_multiview_integration.py::test_fft_time_preview_drag_updates_analysis_time_range \
  tests/ui/test_analysis_multiview_integration.py::test_fft_preview_wheel_only_commits_focused_canvas \
  tests/ui/test_analysis_time_range_intent.py::test_fft_preview_protects_manual_edits_and_restore
```
