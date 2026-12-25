---
id: ultraview-test-overlap-on-card-child
status: active
owners: [codex]
keywords: [ultraview, FreeGridCard, classify_press, overlap, cursor]
paths: [mf4_analyzer/ui/chart_stack/ultraview/card_widgets.py, mf4_analyzer/ui/chart_stack/ultraview/free_grid_board.py]
checks: []
tests: [tests/ui/test_ultraview_board_hit_routing.py]
---

# Test UltraView Overlap Through the Card Image

Trigger: Changing component selection, hover, or drag over a free-grid card.

Past failure: A connector test clicked beyond the card. The board classified the
overlap correctly, but the card override selected the underlying View first.

Rule: Map a point inside both objects to the actual child returned by
`free.childAt`. Verify the card emits no selection, the component moves exactly
once, and the card stays put. Cover release at both the child and the board.

Verification: Run `tests/ui/test_ultraview_board_hit_routing.py` and check a
Cocoa window drag starting on `ultraViewCardImage`.
