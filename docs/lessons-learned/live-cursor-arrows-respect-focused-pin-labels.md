---
id: live-cursor-arrows-respect-focused-pin-labels
status: active
owners: [codex]
keywords: [cursor, pin, shortcut, keyboard, focus]
paths: [mf4_analyzer/ui/chart_stack/pinning/key_router.py, mf4_analyzer/ui/pg_canvas/pinned_cursor_overlay.py]
checks: []
tests: [tests/ui/test_pinned_cursor_interaction.py]
---

# Live Cursor Arrows Respect Focused Pin Labels

Trigger: Adding application-level shortcuts that share keys with controls on a chart.

Past failure: Live cursor routing intercepted a right arrow while a pinned axis label held focus and the pointer was over the plot. The existing one-millisecond Pin nudge never received the event.

Rule: Preserve focused axis-label editing before testing pointer ownership for live arrows. Exercise the same pointer position with focus in the channel tree so the live action still works.

Verification: Run the pinned-cursor interaction cases for the bottom-label nudge, live arrows and Pin at the keyboard position.
