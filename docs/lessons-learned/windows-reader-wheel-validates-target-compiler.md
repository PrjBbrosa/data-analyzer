---
id: windows-reader-wheel-validates-target-compiler
status: active
owners: [codex]
keywords: [Windows, asammdf, wheel, MSVC, CMake]
paths: [tools/dependency_patches/asammdf/build_wheel.py]
checks: []
tests: [tests/test_import_packaging.py, tests/test_mdf_reader_safety.py]
---

# Windows Reader Wheel Validates Target Compiler

Trigger: Changing the Windows source build of a Python extension or its packaging entry.

Past failure: An ordinary PowerShell launch reached CMake after downloading dependencies, then failed because the installed compiler was outside PATH. Activating MSVC exposed a second link failure against the missing debug CPython import library.

Rule: Derive the compiler target from the invoking interpreter, initialize the installed developer environment in the build process, and prove that it compiles and links against the SDK before downloading dependencies. Use the pinned generator and match the interpreter ABI.

Verification: Build the wheel from an ordinary Windows terminal. Inspect its platform tag, load the packaged extension, and verify known array values with an independent fixture. Exercise the missing-tool failure before network work.
