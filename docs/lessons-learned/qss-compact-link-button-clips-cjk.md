---
id: qss-compact-link-button-clips-cjk
status: active
owners: [codex, claude]
keywords: [qss, QPushButton, padding, min-height, clipping, cjk, link button, layout stretch]
paths: [mf4_analyzer/ui/widgets/dbc_choice_dialog.py, mf4_analyzer/ui_kit/style.qss]
checks:
  - "rg -n 'DbcChoiceConflictAction' -A3 mf4_analyzer/ui_kit/style.qss  # padding must be 0px 6px"
  - "rg -n '_LINK_HEIGHT' mf4_analyzer/ui/widgets/dbc_choice_dialog.py"
tests: [tests/ui/test_dbc_choice_dialog.py::test_long_dbc_candidates_and_conflict_details_fit_viewport]
---

# A Compact QSS Link Button Must Leave Room For CJK Ink

Trigger: Making a borderless "link" QPushButton (`min-height: 0px`) for an
inline action (复制 / 展开 / 添加文件) inside a card or panel row.

Past failure: 2026-12-12 DBC dialog polish. The conflict panel's 「复制」 was
styled `min-height: 0px; padding: 3px 6px` and given a fixed 22 px height.
22 − 2×3 padding − 2×1 border left 14 px of content, less than the line
height of an 11 px Microsoft YaHei glyph, so the top of the characters was
cut off. Offscreen tests could not see it (this machine's offscreen Qt has no
fonts); only the native Windows `dialog.grab()` showed it. In the same change,
a name label + tag row ended with `addStretch(1)`: the spacer split spare width
50/50 with the stretch-1 elided name, so names elided far earlier than needed.

Rule: For compact text buttons, put the height in the widget (`setFixedHeight`)
and keep QSS vertical padding at 0 (`padding: 0px 6px`), so all of the
height is available for ink. When an elided label must sit next to a trailing
chip, cap the label at its full text width and end the row with
`addStretch(0)`, not `addStretch(1)`, so spare width goes to the label first.

Verification: Render the dialog on the native platform (not offscreen), save
`grab()` PNGs, and zoom into the inline buttons; a cropped glyph top is the
symptom. Then run the dialog geometry test listed above.
