---
id: qss-type-rule-owns-native-subcontrols
status: active
owners: [codex, claude]
keywords: [qss, subcontrol, menu-indicator, QToolButton, QSpinBox, QTabBar, scroller, up-button, caret, 箭头, 大V]
paths: [mf4_analyzer/ui_kit/style.qss, mf4_analyzer/ui_kit/menu_button.py]
checks:
  - "rg -n 'setPopupMode|\\.setMenu\\(' mf4_analyzer/ui mf4_analyzer/acquisition_ui mf4_analyzer/ui_kit"
tests: [tests/ui_kit/test_qss_subcontrol_coverage.py, tests/ui_kit/test_menu_button.py, tests/ui/test_menu_button_contract.py]
---

# A QSS Type Rule Owns The Control's Native Subcontrols

Trigger: Adding or changing a bare type rule with box-model properties in
`style.qss` (`QToolButton {border…}`, `QSpinBox {padding…}`), giving a button
a menu, or seeing a stray glyph / missing arrow / clipped arrow on a styled
control.

Past failure: 2026-12-12. The global `QPushButton, QToolButton {border;
padding…}` rule handed those types to Qt's stylesheet engine, which then
draws every subcontrol the sheet does not declare with the base style's
default at a default position. Three defects shipped from one cause:
a large "V" in the bottom-right of every menu button (`::menu-indicator`,
the config manager's 「导出 ▾」 showed both its text caret and the stray V),
32 px pill scroll arrows clipped by the 24 px UltraView Board tab bar
(`QTabBar QToolButton`), and spin boxes in the Cockpit settings with a
gutter line but no arrows (`::up-button` / `::down-button`). Two buttons
had been patched one objectName at a time, which hid the cause.

Rule: When a bare type rule takes a control over, declare all of that
type's subcontrols in the same sheet, or record in
`FALLBACK_ACCEPTED` why the base-style default is fine. Menu buttons go
through `ui_kit.menu_button` (`make_menu_button` / `attach_menu`): the base
`::menu-indicator` paints nothing, `caret=True` opts in to the one themed
caret with room reserved, and the caret never lives in the button text.
No per-objectName indicator patches.

Verification: `tests/ui_kit/test_qss_subcontrol_coverage.py` (reports the
missing subcontrol rules on the pre-fix sheet), `tests/ui/test_menu_button_contract.py`
(no `setPopupMode`/`setMenu` outside the factory; typed-caret ratchet),
and on Cocoa `scripts/probe_ui_chrome.py menu-buttons subcontrols` before
and after — offscreen is not visual acceptance.
