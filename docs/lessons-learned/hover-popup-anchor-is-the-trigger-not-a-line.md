---
id: hover-popup-anchor-is-the-trigger-not-a-line
status: active
owners: [codex, claude]
keywords: [tooltip, glass tooltip, hover, status bar, cursor, flicker, 盖住光标, plan_hover]
paths: [mf4_analyzer/ui_kit/hover_placement.py, mf4_analyzer/ui_kit/glass_tooltip.py, mf4_analyzer/ui/inspector_sections/presets.py]
checks:
  - "rg -n 'plan_geometry' mf4_analyzer/ui_kit/glass_tooltip.py mf4_analyzer/ui/inspector_sections/presets.py"
tests: [tests/ui_kit/test_hover_placement.py, tests/ui/test_glass_tooltip.py, tests/ui/test_hover_card_screen_fit.py]
---

# A Hover Popup's Anchor Is The Whole Trigger, Not A Line Under It

Trigger: Writing or changing a tooltip / hover card / any popup shown on
hover, or a report that a tooltip covers the button or the cursor (often
near the bottom status bar or in a maximized window).

Past failure: 2026-12-12 on Cocoa. The glass tooltip anchored on a 1 px
line 5 px *below* the hovered widget and asked for "below". On the status
bar there was no room below, so the generic flip put the popup just above
that line — on the help / version buttons, over the cursor — and the popup
took mouse input, so Leave/hide/Enter could loop. The preset hover card had
already solved this (lesson `codex-hover-popup-horizontal-clamp-before-flip`)
but the tooltip did not share its code.

Rule: Place hover popups with `ui_kit.hover_placement.plan_hover`: anchor on
the whole trigger rectangle (on the cursor for tall triggers), clamp X
first, preferred side then the other, then beside the rectangle that must
stay clear, and never over the cursor point. Hover popups are
display-only: `make_input_transparent` (`WindowTransparentForInput` +
`WA_TransparentForMouseEvents`). Don't pass a synthetic point or line as
the anchor.

Verification: `tests/ui_kit/test_hover_placement.py` (measured status-bar
cases; its sensitivity case shows the old 1 px path covering button and
cursor), `tests/ui/test_glass_tooltip.py`, and on Cocoa
`scripts/probe_ui_chrome.py tooltip` (real maximized MainWindow, popup must
not contain the cursor and must pass input through).
