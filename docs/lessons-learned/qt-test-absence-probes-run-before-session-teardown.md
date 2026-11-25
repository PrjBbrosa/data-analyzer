---
id: qt-test-absence-probes-run-before-session-teardown
status: active
owners: [codex]
keywords: [pytest, qapp, static_source, fixture, absence]
paths: [tests/ui/test_qt_fixture_lifecycle.py]
checks: [Observe QApplication during pytest_runtest_call after fixture setup.]
tests: [tests/ui/test_qt_fixture_lifecycle.py::test_static_source_ratchets_do_not_construct_qapplication]
---

# Qt Absence Probes Run Before Session Teardown

Trigger: Testing that static pytest nodes do not create QApplication or other session-owned resources.

Past failure: The probe checked QApplication.instance() only at pytest_sessionfinish. Session fixture finalization had already disposed the app, so adding an unmarked UI test still passed the absence check.

Rule: Record resource presence during each test call after fixture setup; use sessionfinish only to serialize those observations. An end-of-session absence check does not prove the resource was never created. Protect the probe with an unmarked-node negative control.

Verification: Adding test_view_appearance_boundary.py without static_source to the child now fails with present; marking it passes with none, retaining all original AST assertions.
