---
id: analysis-pane-focus-during-structural-changes
status: active
owners: [codex]
keywords: [pane, focus, comparison, detach, split]
paths: [mf4_analyzer/ui/main_window/_analysis_mixin.py, mf4_analyzer/ui/main_window/_channel_scope_mixin.py]
checks: []
tests: [tests/ui/test_heatmap_focus_ownership.py, tests/ui/test_heatmap_tree_selection.py]
---

# Preserve analysis pane ownership through structural changes

Trigger: Changing split removal, comparison focus routing, file membership or pane-local drafts.

Past failure: Closing the focused second pane emitted a focus event after removal. Clamping its old index to zero wrote its controls into the survivor. Local file operations also read the active tab when the comparison peer owned focus.

Rule: Flush the original owner before removal. Retire its drafts and jobs, suppress capture while the page changes structure, then project the survivor. Resolve attachment operations by focused View and recheck that identity after confirmation.

Verification: Exercise the tab bar and navigator signals with distinct sources, ranges and RPM. Verify surviving bindings and drafts, including removal followed by recreation at the same index.
