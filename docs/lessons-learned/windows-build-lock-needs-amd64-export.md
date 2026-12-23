---
id: windows-build-lock-needs-amd64-export
status: active
owners: [codex, claude]
keywords: [build lock, check-lock, platform_machine, AMD64, ARM64, deflate, isal, greenlet, 复用环境]
paths: [requirements-windows-build.lock, tools/windows_runtime_dependencies.py]
checks: ["rg -n '^(deflate|greenlet|isal)==' requirements-windows-build.lock"]
tests: [tests/test_import_packaging.py]
---

# ARM 虚拟机上导出的锁文件会漏掉 AMD64 专有依赖

Trigger: 重新导出 `requirements-windows-build.lock`，或 Windows 打包停在版本锁检查。

Past failure: 锁文件缺 `deflate`、`isal`、`greenlet`。它们在 asammdf 和 SQLAlchemy 里
带 `platform_machine == "AMD64"` 条件，AMD64 机器一定会装，版本锁检查因此必然失败，
重建环境也没用。同一次报错里还混着复用环境的旧包（matplotlib、Pillow 等），
容易误判成只需清理环境。

Rule: 锁文件要能覆盖 AMD64 的解析结果。报错写“lock has no entry”时，先查该包是不是
当前依赖需要的：需要就补锁，没有依赖方才从构建环境卸载。

Verification: 在 AMD64 机器上用 `pip install --dry-run --ignore-installed --report`
加 `-c` 锁文件做一次全新解析，逐个与锁文件比较应无差异；再跑
`tests/test_import_packaging.py`。
