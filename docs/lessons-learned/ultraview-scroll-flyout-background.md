---
id: ultraview-scroll-flyout-background
status: active
owners: [codex]
keywords: [ultraview, QScrollArea, setWidget, autoFillBackground, rounded, flyout]
paths:
  - mf4_analyzer/ui/chart_stack/ultraview/author_chrome.py
checks: []
tests:
  - TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q tests/ui/test_ultraview_author_chrome.py -k 'first_draw_flyout or replaced_picker_content'
---

# Keep Scrollable Flyout Backgrounds Visible

Trigger: Installing or replacing transparent scroll content over a painted rounded surface.

Past failure: QScrollArea.setWidget enabled auto-fill after the child was configured. Qt skipped painting the shell underneath. Charts showed through the brush panel and the replacement format picker. Reapplying the theme masked the issue.

Rule: Reset autoFillBackground on the child after setWidget in both paths. Keep the scroll viewport transparent.

Verification: Grab the containing page on first open and after replacing picker content. Compare interior pixels to the current panel color and corner pixels to the unobstructed canvas. Check both themes on Cocoa.
