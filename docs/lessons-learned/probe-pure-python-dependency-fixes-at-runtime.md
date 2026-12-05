---
id: probe-pure-python-dependency-fixes-at-runtime
status: active
owners: [codex, claude]
keywords: [asammdf, dependency, wheel, runtime-probe, array-strides, pip]
paths: [mf4_analyzer/io/asammdf_compat.py, tools/review_asammdf_release.py, requirements.txt]
checks: ['! grep -n "tracelab.1" requirements.txt']
tests: [tests/test_asammdf_compat.py]
---

# Probe pure-Python dependency fixes at runtime

Trigger: Shipping a small pure-Python dependency correction after verifying the official wheel contains the necessary native fixes.

Past failure: A locally suffixed asammdf wheel required source downloads and native compilation for Windows builds. A bulk pip upgrade silently replaced it with a public wheel and disabled all array imports.

Rule: Pin the reviewed official wheel and guard a narrow Python runtime correction with a behavior probe. Keep independent layout checks and review native and Python source changes before upgrading. Reinstall from requirements and run pip check when updating the environment.

Verification: Confirm requirements.txt contains no tracelab.1 pin, then run pytest tests/test_asammdf_compat.py to prove correct upstream behavior, safe fallback and idempotence.
