---
id: windows-shared-build-env-check-matches-flavor
status: active
owners: [codex, claude]
keywords: [build lock, check-lock, Lite, PyAV, av, 复用环境, .venv-build-win, flavor]
paths: [tools/windows_runtime_dependencies.py, tools/build_windows_folder_lite.ps1]
checks: ["rg -n 'check-lock.*flavor.*lite' tools/build_windows_folder_lite.ps1"]
tests: [tests/test_import_packaging.py]
---

# 共用构建环境的检查范围要跟着打包版本走

Trigger: 某个 Windows 包不再安装某个依赖，或 Lite 停在版本锁检查。

Past failure: Lite 不再安装 PyAV 后，`.venv-build-win` 里仍有 Full 以前装的 av 18.1.0。
锁文件已改成 18.1.1，但 Lite 的 pip 步骤跳过 av，不会更新它；锁检查却比对环境里的
所有包，因此每次都失败。从零建的环境没有这个残留，测不出来。

Rule: 从某个版本去掉依赖时，安装、锁检查、打包排除三处要一起改。锁检查只忽略该版本
明确不装、且打包时已排除的包，其他包继续严格比对。

Verification: 跑 `tests/test_import_packaging.py`；再用留有旧 av 的共用环境实际打一次 Lite。
