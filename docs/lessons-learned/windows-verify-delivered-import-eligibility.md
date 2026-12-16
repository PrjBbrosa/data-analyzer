---
id: windows-verify-delivered-import-eligibility
status: active
owners: [codex]
keywords: [windows, packaging, frozen, BLF, DBC, import, memory, attempt once]
paths: [mf4_analyzer/io/import_limits.py, tools/build_windows_folder_lite.ps1, tools/build_windows_folder_lite_modular.ps1]
checks: [Replay the over-budget import with the executable extracted from the exact handoff archive]
tests: [tests/test_import_limits.py, tests/ui/test_blf_open.py]
---

# Verify Import Eligibility in the Delivered Windows Archive

Trigger: Handing off a Windows build after enabling guarded import for a format.

Past failure: Two Lite archives labeled 8.6.0 carried different Windows BLF retry eligibility. The earlier Modular archive continued to suppress the action after a fresh Lite executable passed the foreground check.

Rule: Give the replacement archive a distinct filename and verify the executable inside the archive being handed off. Keep the format, runtime, and current memory checks in the replay.

Verification: Use an over-budget input with a complete estimate. Check the action at adequate headroom and the reason at inadequate headroom. Verify each archive flavor being handed off.
