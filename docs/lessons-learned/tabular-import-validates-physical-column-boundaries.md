---
id: tabular-import-validates-physical-column-boundaries
status: active
owners: [codex]
keywords: [asc, winwert, csv, fdc, columns, fixed-width, units, data-fidelity]
paths: [mf4_analyzer/io/ascii_format.py, mf4_analyzer/io/csv_format.py, mf4_analyzer/io/loader.py]
checks: [git diff --check]
tests: [tests/test_ascii_loader.py, tests/test_tabular_asc_integration.py, tests/ui/test_tabular_asc_project.py]
---

# Table Imports Validate Physical Column Boundaries

Trigger: Changing table layout detection, header slicing, unit mapping, or partial-import recovery.

Past failure: WinWert count rows and sample rows used different padding widths. Slicing both at the same offsets shortened names, removed a column and changed a finite sample from 20 to 0. In delimited tables, duplicate names caused the second unit to overwrite the first.

Rule: Verify inferred boundaries against whole fields before numeric conversion. Check subsequent records for layout conflicts during the bounded import scan. Pair units by physical occurrence before exposing final public names.

Verification: Use different widths, duplicate names with distinct units, a sparse column with later valid samples, and a conflicting field beyond the sniff window. Compare full names, units, time and values against independent fixtures through the loader and normal import entry points.
