---
id: analysis-linked-view-restoration
status: active
owners: [codex]
keywords: [pyqtgraph, ViewBox, comparison, viewport, split, linkedViewChanged]
paths: [mf4_analyzer/ui/main_window/_analysis_mixin.py, mf4_analyzer/ui/analysis_section_page.py, mf4_analyzer/ui/pg_canvas/viewbox.py]
checks: []
tests: [tests/ui/test_analysis_linked_view_restore.py, tests/ui/test_analysis_link_combinations.py, tests/ui/test_analysis_viewbox_link.py]
---

# Preserve physical coordinates when restoring linked analysis panes

Trigger: Changing analysis split or comparison axis links, tab restoration, or viewport capture.

Past failure: During remount a 9 px peer overlapped a 1710 px host. Pixel alignment turned 307 s into nearly 60,000 s and save captured that range. Even exact coordinate copying let the last pane's automatic limits erase a manual zoom when linked before painting.

Rule: Restore panes independently, then connect populated primary plots by numeric range. Derive groups from both local and cross-view switches. A committed gesture on either side must survive restoration of the whole linked group. Keep same-canvas alignment separate.

Verification: Exercise the listed tests with tab round trips, both zoom directions, empty panes, saved physical Hz and 2+2 link toggles. Compare ranges after layout on Cocoa as well as offscreen.
