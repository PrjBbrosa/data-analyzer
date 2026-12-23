---
id: import-prewarm-lazy-import-silently-unwarms
status: active
owners: [codex]
keywords: [import, prewarm, lazy, pandas]
paths: [mf4_analyzer/io/import_worker.py, mf4_analyzer/io/import_process.py]
checks: []
tests: [tests/test_import_process.py, tests/test_resident_reader.py]
---

# 候命读取器显式预载解析依赖

Trigger: 把导入器模块顶层依赖改成惰性导入，或修改候命进程的预热范围。

Past failure: b646990f 移除了 transport 间接导入 pandas 的副作用。轻量候命进程仍然报就绪，但 Windows 后续打开非 MF4 文件时多付 0.3–0.65 秒。

Rule:
- 读取进程要提前准备的库都要显式导入：pandas 和 asammdf 在 `import_worker._warm` 里、报就绪之前；其余格式的库列在 `_LATER_LIBRARIES`，就绪之后逐个加载。新增格式或把顶层依赖改成惰性导入时，同步这张表。
- 可选库缺失只留诊断（`loaded.json` 的 `missing`，主程序日志 `Import reader libraries`），其他格式照常可用。
- CAN 排在最后：`cantools` 会经 python-can 导入 asammdf。常驻进程已载入 asammdf，不能再把它标成缺失；为单个 CAN 请求新启动的进程仍跳过它。

Verification: 运行 `pytest tests/test_import_process.py tests/test_resident_reader.py -q`，核对真实子进程的 ready.json 与 loaded.json、常驻与新进程的结果等价，以及缺库时仍能就绪。
