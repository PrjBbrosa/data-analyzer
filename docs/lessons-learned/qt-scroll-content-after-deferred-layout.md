---
id: qt-scroll-content-after-deferred-layout
status: active
owners: [codex]
keywords: [qt, qscrollarea, layout, clipping, dbc]
paths: [mf4_analyzer/ui/widgets/dbc_choice_dialog.py]
checks: [Windows foreground screenshot of single-file and expanded multi-file details]
tests: [tests/ui/test_dbc_choice_dialog.py::test_long_dbc_candidates_and_conflict_details_fit_viewport]
---

# Size Qt Scroll Content After Deferred Layout

Trigger: A Qt scroll panel rebuilds its children and caps its height.

Past failure: The DBC details viewport was set to the layout's size hint
immediately after replacing its children. In Windows the pending child show
events left a 12-pixel viewport, clipping even a single file name. Testing
only the candidate viewport height missed the defect.

Rule: Show layout-managed children before sizing a rebuilt panel, then
recalculate on the content's layout requests. Restore scrolling after the
range reflects the rebuilt content.

Verification: Show a single-file candidate and check the entire details
panel fits. Open a long conflicting set with Enter and check the conflict
heading and text are visible. Confirm the candidate and footer stay usable.
Inspect native Windows renderings.
