---
id: chart-controls-commit-together
status: active
owners: [codex]
keywords: [SectionDisplay, flicker, handoff, inspector, heatmap, FFT]
paths: [mf4_analyzer/ui/chart_stack/section_display.py, mf4_analyzer/ui/main_window/window.py, scripts/_switch_paint_metrics.py]
checks: [handoff_metrics]
tests: [tests/ui/test_time_section_entry.py, tests/test_switch_smoothness_metrics.py]
---

# Check the chart and its identifying controls in the same frame

Trigger: Changing View navigation, section screenshots or deferred plot mounting.

Past failure: New FFT parameters appeared next to the previous heatmap. Removing the snapshot still left old pixels when only chart updates were held across the layout turn. Terminal state and capture counters both looked correct.

Rule: When layout defers presentation, group the chart with the controls that identify the data. Keep toolbar feedback available. Release only updates owned by the current request. Keep post-paint quality independent of presentation.

Verification: Run the listed tests including redirect with a previously disabled panel. Record one window, compare Inspector or View tabs with plot pixels at each timestamp, and flag missing refreshes. Review quality changes against actual channel identity.
