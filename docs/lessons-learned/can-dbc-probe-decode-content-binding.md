---
id: can-dbc-probe-decode-content-binding
status: active
owners: [codex]
keywords: [DBC, BLF, CANoe ASC, cache, SHA-256, project restore, probe, binding, shared_binding, dbc_changed]
paths: [mf4_analyzer/io/can_binding.py, mf4_analyzer/io/dbc_cache.py, mf4_analyzer/io/blf_format.py, mf4_analyzer/ui/project_io.py, mf4_analyzer/ui/main_window/_project_io_mixin.py]
checks: [git diff --check]
tests: [tests/test_dbc_cache.py::test_same_size_and_mtime_dbc_replacement_changes_decoded_values, tests/test_import_process.py::test_can_binding_is_observed_in_child_and_verified_at_decode, tests/ui/test_blf_batch_import.py]
---

# CAN Probe and Decode Bind the DBC Bytes

Trigger: Changing DBC parsing, caching, CAN probe-to-load handoff or saved project bindings.

Past failure: Replacing a DBC with a same-size, same-mtime file preserved the cached parse and hid an engineering-scale change. A path-only probe result also could not detect different bytes read by a later decode child.

Rule: Hash the same byte snapshot used for parsing, include that hash and the parser version in the cache key, and verify the probe's observed binding in the decode child. Save the binding observed by the successful decode. Project save may happen after the file changes on disk.

For a shared DBC, compare configuration digests across logs before accepting a match. Remove per-log exclusions only from the comparison. Keep the last accepted binding on skip. Reset it on explicit reselection and at each new batch.

Verification: Replace the scale without changing file size or mtime. Confirm a fresh unbound parse sees the new scale and a real BLF or CANoe ASC decode using the earlier binding returns `dbc_changed` without publishing a frame. Across three logs, verify reselection, skip with another warning, stop and differing per-log exclusions.
