---
id: mdf-fragments-consume-before-advance
status: active
owners: [codex]
keywords: [MF4, asammdf, fragmentation, reused buffer, native, data fidelity]
paths: [mf4_analyzer/io/mdf_reader.py]
checks: ["TMPDIR=/tmp PYTHONPATH=. .venv/bin/python -m pytest tests/test_mdf_reader_safety.py -q -k buffer_reuse"]
tests: [tests/test_mdf_reader_safety.py]
---

# Consume each borrowed MDF fragment before advancing

Trigger: Assembling records across fragments from asammdf or another native reader with reusable decode buffers.

Past failure: asammdf 8.8.35 reused one bytearray across MDF4 fragment yields. Collecting those fragments into a list before assembly silently repeated later data in early records, changing clock and raw values while preserving the record count.

Rule: Consume borrowed bytes while each fragment is current. Retain owned data before advancing the producer, including separate invalidation bytes. Budget the accumulator and overlapping decode buffers.

Verification: Force multiple small native fragments and compare the clock, raw values and invalidation against the written data through the production reader. Cover inline invalidation and compressed MDF4 blocks.
