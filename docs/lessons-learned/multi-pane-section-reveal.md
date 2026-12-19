---
id: multi-pane-section-reveal
status: active
owners: [codex]
keywords: [section, comparison, split, page_transition, FFT, AA, Windows]
paths: [mf4_analyzer/ui/chart_stack/section_display.py, mf4_analyzer/ui/main_window/window.py, mf4_analyzer/ui/pg_canvas/line_canvas.py]
checks: [section-admission, discrete-quality]
tests: [tests/ui/test_side_by_side_section_switch.py, tests/ui/test_discrete_quality_hold.py]
---

# Check both layouts and every live pane on section return

Trigger: Changing section navigation, retained comparisons, transition masks or post-paint quality.

Past failure: A hidden split Time page admitted a single-page animation that timed out. On FFT the overlay covered only the host. Reopening the same AA session as a first frame repeatedly hid expensive steady paints. Comparison teardown re-showed detached status bars as top-level windows and blocked Windows exit.

Rule: Resolve both endpoints including remembered peers before capture. Commit all visible cards together and release input before waiting for natural paints. Preserve the 150 ms gesture timer. Carry measured AA history only for an unchanged retained picture, viewport and DPR. Keep inactive hints under a hidden owner.

Verification: Run the two listed tests including B focus and rapid retargeting. Check actual AA and each viewport paint in the Windows probe. Verify synchronized presentation and first input separately on foreground hardware. Check lastWindowClosed and process exit, even when the main window is already hidden.
