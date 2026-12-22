---
id: windows-vendored-packages-hide-stdlib-imports
status: active
owners: [codex, claude]
keywords: [PyInstaller, hidden import, vendored, colorsys, rich, pyxcp, pya2l, Pillow, 锁文件, 干净环境]
paths:
  - tools/build_windows_folder.ps1
  - requirements-windows-build.lock
checks:
  - "grep -n '\"colorsys\"' tools/build_windows_folder.ps1"
tests: []
---

# 整目录随包的组件，会让打包工具漏掉标准库模块

Trigger: 升级 `pyxcp`、`pya2l` 或它们的依赖，重建构建环境，或从构建环境里删包。

Past failure: 采集组件整目录随包携带，并从打包分析中排除，PyInstaller 看不到它们引用了哪些标准库，
只能靠 `$HiddenImports` 手写清单补齐。清单一直缺 `colorsys`（`rich` 要用），但旧构建环境里残留着
Pillow，它也引用 `colorsys`，顺带把模块带进了包里。2026-12-23 改用锁文件从零建环境后没有了 Pillow，
Full 包启动采集组件时报 `No module named 'colorsys'`，被构建脚本的包内自检拦下。

Rule: 旧环境能打包，不说明清单完整。随包组件变动后，要在按锁文件新建的环境里构建一次。缺一个模块时
不要只补报错的那个：扫描 `_vendor_*` 下全部 `.py` 的顶层引用，与 `PYZ-00.toc`、`base_library.zip`
和 `.pyd` 对比，一次找全。只在 Unix 上使用的模块（`fcntl`、`pty`、`termios`）不用补。

Verification: Full 构建脚本结尾的包内自检输出 `"ok": true`。
