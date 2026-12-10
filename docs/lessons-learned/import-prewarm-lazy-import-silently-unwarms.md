---
id: import-prewarm-lazy-import-silently-unwarms
status: active
owners: [codex]
keywords: [import, prewarm, lazy, pandas]
paths: [mf4_analyzer/io/import_worker.py, mf4_analyzer/io/import_process.py]
checks: []
tests: [tests/test_import_process.py]
---

# 候命读取器显式预载解析依赖

Trigger: 把导入器模块顶层依赖改成惰性导入，或修改候命进程的预热范围。

Past failure: b646990f 移除了 transport 间接导入 pandas 的副作用。轻量候命进程仍然报就绪，但 Windows 后续打开非 MF4 文件时多付 0.3–0.65 秒。

Rule: 在 _warm_once 的运行时初始化之后显式加载约定的解析依赖。CAN 专用候命保持轻量，普通格式的可选族加载失败必须留诊断。

Verification: 运行 tests/test_import_process.py，核对真实子进程的 ready.json、候命与冷启动的结果等价，以及 CAN 未加载 pandas。
