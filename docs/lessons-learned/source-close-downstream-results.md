---
id: source-close-downstream-results
status: active
owners: [codex]
keywords: [partial close, source removal, sampling rate, export, split, plot risk]
paths: [mf4_analyzer/ui/main_window/_project_io_mixin.py, mf4_analyzer/ui/main_window/_analysis_mixin.py, mf4_analyzer/ui/main_window/window.py]
checks: []
tests: [tests/ui/test_source_rate_lifecycle.py, tests/ui/test_analysis_partial_close.py, tests/ui/test_main_window_overlay_risk.py, tests/ui/test_time_view_ownership.py]
---

# Verify the next calculation and export after closing a source

Trigger: Changing source removal, automatic file activation, or shared plot reset.

Past failure: Closing unrelated C overwrote B's order rate with A's, moving a 5th-order peak to 2.5. A revoked pane could still export its old plot. Resetting one heatmap also changed its linked peer's range.

Rule: Resolve dependencies before removing the group. Revoke accepted results and their pixels together. Preserve independent pictures and parameter intent through automatic focus changes.

Verification: Compute B, close C, recompute and reopen the project. Compare actual peaks, frame times and saved Fs. Then close one side of a split and check immediate export pixels and the surviving viewport. Close the project and check the status bar after queued events.
