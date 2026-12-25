---
id: ultraview-author-text-scale
status: active
owners: [codex]
keywords: [ultraview, metrics.scale, sticky, BoardTextEditor, draw_author_objects]
paths:
  - mf4_analyzer/ui/chart_stack/ultraview/author_render.py
  - mf4_analyzer/ui/chart_stack/ultraview/author_widgets.py
  - mf4_analyzer/ui/chart_stack/ultraview/author_style.py
checks: []
tests:
  - TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q tests/ui/test_ultraview_author_render.py
---

# Match UltraView editor and painted text scaling

Trigger: Editing the placement or styling of text on a zoomable Board.

Past failure: The box shrank with the grid while committed text and padding stayed at 100%. At 40% a line nearly disappeared. Automatic sticky text also changed size on commit.

Rule: Project the box once. Use the same grid scale in the editor and painter for font sizes, insets and automatic size limits. Share the sticky size calculation. Apply the independent export factor once. Keep stored values at 100%, and preserve the separate stroke and hit-test contract.

Verification: Measure ink bounds and the first glyph before and after commit at 40%, 50%, 75%, 100% and 200%. Check that 1× and 2× export pixels stay unchanged for a screen-only fix.
