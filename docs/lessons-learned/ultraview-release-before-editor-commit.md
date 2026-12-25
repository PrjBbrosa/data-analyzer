---
id: ultraview-release-before-editor-commit
status: active
owners: [codex]
keywords: [ultraview, draft, editor, lost-release, sticky, pointer]
paths:
  - mf4_analyzer/ui/chart_stack/ultraview/pointer_router.py
  - mf4_analyzer/ui/chart_stack/ultraview/board_pointer.py
  - mf4_analyzer/ui/chart_stack/ultraview/author_tools.py
  - mf4_analyzer/ui/chart_stack/ultraview/free_grid_author_controller.py
checks: []
tests:
  - TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q tests/ui/test_ultraview_viewport_router.py tests/ui/test_ultraview_author_text_slice.py tests/ui/test_ultraview_sticky_slice.py
---

# UltraView Release Before Editor Commit

Trigger: Changing pointer cancellation or text and sticky draft handling in UltraView.

Past failure: Moving the mouse during typing cancelled a released draft. The
editor then tried to update an object that did not exist, losing the input.
Allowing the movement through also resized the pending text box.

Rule: Check the initiating button mask only while the drag is open. The editor
opens after release and owns a fixed box until commit or cancel. Keep release
geometry and style on the transient session for recovery of a new object.

Verification: Type, move with no button or right-click, then click outside.
Check text, box and one-step undo/redo. Simulate draft loss and assert a logged
recovery. Shape, connector and pen drags must still cancel on missing release.
