---
id: qss-table-header-keeps-pre-name-rules
status: active
owners: [codex, claude]
keywords: [qss, QHeaderView, objectName, polish, QTableWidget, 表头, 选择器]
paths: [mf4_analyzer/ui_kit/resources/qss/, mf4_analyzer/ui/dialogs/heatmap_targets.py, mf4_analyzer/ui_kit/message_dialog.py]
checks: ["rg -n 'header.style\\(\\).polish' mf4_analyzer/ui/dialogs/heatmap_targets.py"]
tests: [tests/ui/test_heatmap_selection_dialog.py, tests/ui_kit/test_message_dialog.py]
---

# A Table Header Keeps The Rules It Had Before The Table Was Named

Trigger: Writing `QTableWidget#name QHeaderView::section`, giving an already
polished widget an object name, or moving a rule from a dialog ancestor to the
table's own id.

Past failure: The selection dialog's header rule moved from
`QDialog#heatmapSelectionDialog QHeaderView::section` to
`QTableWidget#heatmapSelectionTable QHeaderView::section`. Same specificity, all
QSS guards green, yet the header fell back to the global rule. The dialog was
named before the table existed. The table was named after its constructor, which
had already resolved the header's rules. Naming a dialog button after its
buttons were polished failed the same way.

Rule: After naming a table, unpolish and polish its header if a rule reaches the
header through that name. Repolish any widget named after its first polish. A
selector that parses and has a live name can still match nothing, so compare
rendered pixels before and after moving a rule.

Verification: `.venv/bin/python -m pytest
tests/ui/test_heatmap_selection_dialog.py tests/ui_kit/test_message_dialog.py -q`.
The header test reads a pixel and fails without the repolish.
