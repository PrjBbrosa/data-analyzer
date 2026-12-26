---
id: capture-skip-severity-follows-recovery-path
status: active
owners: [codex]
keywords: [ultraview, capture, warning, unstable, digest-changed, throttling]
paths:
  - mf4_analyzer/ui/main_window/ultraview_capture_coordinator.py
  - tests/ui/test_ultraview_capture.py
checks: []
tests:
  - TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest tests/ui/test_ultraview_capture.py -q
---

# Capture Skip Severity Follows Recovery Path

Trigger: Reducing UltraView capture warning noise or explaining a skipped preview.

Past failure: Expected digest retries and an unstable outgoing canvas were both reported as WARNING, obscuring actual capture failures. The outgoing synchronous capture has no guaranteed retry after the canvas is rebound.

Rule: Classify the exact reason and outcome. A best-effort leaving-bound-canvas/unstable skip may be DEBUG, while unsupported hosts, unavailable digests and exhausted retries remain WARNING. Leaving a View that was just deleted is expected (`view-deleted`, DEBUG); an unavailable digest for a View that still exists is a fault. On departure, flush pending content once and recheck readiness. If data geometry is incomplete or the native paint exceeds the ink budget, keep the last valid preview marked stale. If only AA remains, publish a provisional frame and replace it at the same digest once quality settles. Idle captures still require both ready content and settled quality. Keep DEBUG events out of the WARNING throttle budget.

Verification: Exercise the public leave/rebind path. Verify preservation of old pixels for unfinished content, same-digest sharpening for provisional frames, no cross-View publication, and preserved fault-level diagnostics. Measure high-ink departure cost on Cocoa.
