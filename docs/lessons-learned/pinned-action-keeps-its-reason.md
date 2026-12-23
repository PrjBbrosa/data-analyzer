---
id: pinned-action-keeps-its-reason
status: active
owners: [codex, claude]
keywords: [inspector, pinned button, scroll, validation message, setFocus, action card, overlap]
paths: [mf4_analyzer/ui/inspector.py, mf4_analyzer/ui/inspector_sections]
checks:
  - "grep -n 'field_rejected' mf4_analyzer/ui/inspector.py mf4_analyzer/ui/inspector_sections/contextual_fft.py"
tests:
  - tests/ui/test_inspector_action_card.py
  - tests/ui/test_fft_overlap_input.py
---

# A Pinned Button Must Keep Its Reason Beside It

Trigger: Load when a button moves out of a scroll area, or when a click can be refused because of a field elsewhere.

Past failure: 2026-12-23 the Inspector compute buttons were pinned below the scroll area. The FFT overlap message stayed with its field. With the page scrolled down, a click on 计算 FFT with an invalid overlap did nothing visible: the message and the field were both off screen, and the keyboard focus sat in the hidden field. All existing tests passed, because they checked `isVisible()` and `hasFocus()`, which are true for a widget scrolled out of view.

Rule: Put whatever refuses a click in the same pinned card as the button. `setFocus()` does not scroll a `QScrollArea`; ask the scroll area to show the field as well. If the field is inside a folded section, do it again after the section has finished unfolding.

Verification: Scroll to the end, enter an invalid value, click, then compare the field's rectangle with the viewport's. Do not use `isVisible()` as proof.
