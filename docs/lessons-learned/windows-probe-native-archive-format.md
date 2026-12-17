---
id: windows-probe-native-archive-format
status: active
owners: [codex]
keywords: [windows, modular, packaging, tar, 7zip, archive]
paths: [tools/build_windows_folder_lite.ps1, tools/windows_native_7z.py]
checks: [Run the default Modular builder on Windows without 7-Zip]
tests: [tests/test_windows_lite_modular_build_script.py]
---

# Probe Native Windows Archive Support

Trigger: Changing archive creation or tool discovery in Windows packaging.

Past failure: The split-media build required a separate 7-Zip install. Its first native fallback passed an ASCII probe, then Windows tar crashed on the bundled Chinese help filename.

Rule: Probe a round trip with a Unicode filename. Use wide paths for the Windows archive library and compare member names and decoded payloads before publishing the pair.

Verification: Hide 7-Zip from discovery, run the real PowerShell archive helpers, and extract both 7z files to verify their contents and layout.
