---
id: selection-feedback-after-blocked-qt-paint
status: active
owners: [codex]
keywords: [QVariantAnimation, selection, paint, QButtonGroup, toggled]
paths:
  - mf4_analyzer/ui_kit/widgets/selection_indicator.py
  - mf4_analyzer/ui/chart_stack/cards.py
checks:
  - Compare the actual painted selection and content after a synchronous update.
tests:
  - tests/ui/test_chart_selection_slide.py
  - tests/ui_kit/test_selection_indicator.py
---

# Selection Feedback After Blocked Qt Paint

Trigger: Changing an exclusive selector that also triggers synchronous layout or plot work.

Past failure: The selected background first moved after the plot had changed. A repeated click left an apparently selected group with no checked button. A stopped Qt clock also published its next endpoint while being reconfigured.

Rule: Verify the effective checked button, presentation target and first paint separately. For a slide with a deadline, distinguish configuration from a running tick and test a second slide after normal completion. Preserve the latest confirmed target across reentrant changes.

Verification: Run the two owner tests. Compare foreground button and canvas pixels in both directions, including a repeated click on the same choice.
