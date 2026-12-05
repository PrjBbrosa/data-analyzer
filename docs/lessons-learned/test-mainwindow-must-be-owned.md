---
id: test-mainwindow-must-be-owned
status: active
owners: [codex, claude]
keywords: [pytest, MainWindow, qtbot, addWidget, leak, 泄漏, 全量, full suite, slow, 慢, setStyle, setStyleSheet, QSS, repolish, teardown]
paths:
  - tests/ui/**
  - tests/ui/conftest.py
checks:
  - "TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest tests/ui/test_qt_fixture_lifecycle.py -q -k main_window"
tests:
  - tests/ui/test_qt_fixture_lifecycle.py::test_main_window_leak_guard_reaps_and_reports_in_bounded_child
  - tests/ui/test_qt_fixture_lifecycle.py::test_main_window_registry_is_installed_for_ui_items
---

# A Test-Built MainWindow Must Be Handed To qtbot

Trigger: Writing or editing a UI test that constructs `MainWindow()`
(including save → reopen tests that build a second window), or investigating
a main suite that gets slower the further it runs, especially when a native
sample sits in `QApplication::setStyle` / `setStyleSheet`.

Past failure: 131 test functions in 14 files built `MainWindow()` without
`qtbot.addWidget` or `deleteLater`. A MainWindow is never reclaimed by Python
GC: C++-owned children such as `StartupCoordinator` / `CommandCoordinator`
hold strong references back to it, and so do many `functools.partial` bound
methods. Clearing those two back-references was not enough. Each such test
therefore left a 1,000–2,700-widget tree alive for the rest of the session,
179 windows by the end of the main suite. Every later app-wide QSS or style
change then repolished all of them, and per-item teardown scans grew with the
leak. The main suite took 2 h 59 min to reach about 90%. The 83–86% segment
spent 42 min there and runs in 56 s on its own; after the fix the main suite
reached 90% in 48 min instead of 2 h 59 min. In a controlled A/B run on the
same files, reaping each item's own windows took 77 s and not reaping took
796 s. The slowdown was in the tests, not in the product: the product builds
one analyzer window and the Cockpit hand-off reuses it.

Rule: Call `qtbot.addWidget(window)` on the line right after every
`MainWindow()` a test or function-scoped fixture builds, and register both
windows in save/reopen pairs. Do not rely on `del`, `close()` or GC.
`tests/ui/conftest.py` wraps `MainWindow.__init__`. After teardown it deletes
any window the item built that is still alive and fails that item with its
nodeid, so the leak cannot reach later items. Do not weaken that guard, and
do not widen it to sweep windows that earlier items or session-scoped
fixtures built. When the suite gets slow again, count live widgets per item
first; do not start by optimizing the style-restore hooks.

Verification: The checks above stay green. A new unregistered `MainWindow()`
turns its own item red in a focused run of that file. The diagnosis probes
are in `.state/full-suite-leak/` (`styleprobe.py`, `leakaudit.py`) and in
`docs/analyzer/plans/2026-12-05-full-suite-mainwindow-leak-plan.md`.
