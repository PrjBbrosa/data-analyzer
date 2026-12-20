---
id: mf4-select-check-fragment-coverage
status: active
owners: [codex]
keywords: [asammdf, MDF.select, MF4, fragment, np.empty, data fidelity]
paths: [mf4_analyzer/io/loader.py]
checks: ["TMPDIR=/tmp PYTHONPATH=. .venv/bin/python -m pytest tests/test_mf4_loader.py -q -k fragment_coverage"]
tests: [tests/test_mf4_loader.py]
---

# MF4 批读须核对分片实际覆盖范围

Trigger: 变更 MDF.select、分片读取、批读回退或复核 asammdf 新版本时。

Past failure: asammdf 8.8.35 的 _yield_selected_signals 捕获取下一片时的异常并结束。_select_fallback 按声明记录数预分配数组，第二片中断后仍可返回长度正确、尾部未填充的结果。

Rule: 核对实际字节数、连续记录偏移和总记录数，保留原始异常。只对可恢复的读取错误清理临时主时钟后逐通道重读。静默短读、错位或程序错误须阻止发布。

Verification: 用 test_batch_checks_fragment_coverage 覆盖完整双片、重叠、提前结束、读取异常和程序错误，逐列比对时间与样本。
