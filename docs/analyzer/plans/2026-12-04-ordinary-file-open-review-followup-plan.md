# 普通文件打开与 Windows 读取器构建后续修复计划

审查日期 2026-12-04。基线为 `main@176cd5f3` 加本地未提交改动。范围为普通打开的六个实现文件、三个测试文件，以及打包测试所对应的 Windows 构建入口。本文记录复现和待实施任务。

## T1 · P1　读取进度暂时被锁时保住导入结果

**复现与影响。** 子进程写 `status.json` 已能跳过 Windows 共享冲突，主进程轮询同一文件时仍会传播 `PermissionError`，随后退出监督并回收读取器。在 macOS 的真实 CSV 子进程上，仅对父进程首次读取已存在的进度文件注入 WinError 32，`run_import` 即以 `PermissionError 32` 退出。同一个文件去掉注入后返回 `Time, V` 两列。这证明了失败路径，Windows 上读侧冲突的发生频率待测。[监督循环](../../../mf4_analyzer/io/import_process.py) · [子进程写进度](../../../mf4_analyzer/io/import_worker.py)

**修复。** 在父进程读取可选进度快照的调用点识别短暂共享冲突，该轮沿用上次状态，继续执行取消、超时、内存监督和子进程等待。区分共享类错误与普通权限故障。对 WinError 5 单列测试和诊断，依据 Windows 实测限定容错范围。保持最终结果、参数和载荷的严格校验，限定诊断频率。

**验收。** 在 `tests/test_import_process.py` 先加父读反例，覆盖一次及连续多次冲突后的完整数值、冲突中取消与回收、无关错误仍可见、最终结果损坏仍报错。保留已有子写冲突测试。在 Windows Lite 用限制共享访问的真实文件句柄触发父读失败，核对结果通道、数值、取消后再次打开。

## T2 · P2　让 Windows 安装和打包使用本次构建的读取器

**复现与影响。** Full、Lite、Lite Modular 会复用构建环境。脚本构建 wheel 后以 `--find-links` 和固定版本安装依赖，已安装同版本时 pip 可以保留旧文件，构建记录却会复制新 wheel 的报告。用两个版本号相同、模块内容分别为 old 和 new 的本地 wheel 在临时环境复现，第二次安装返回 `already satisfied`，导入值仍为 old。另行比对留存的 11 月 26 日 Lite Final，wheel、构建环境和冻结目录中 `cutils.pyd` 的 SHA-256 三者相同。本次发现涉及重复构建流程。[Lite 安装流程](../../../tools/build_windows_folder_lite.ps1) · [现有版本及标记检查](../../../mf4_analyzer/io/mdf_reader.py)

**修复。** 在三个正常安装入口明确选取构建器产出的唯一 wheel，校验报告哈希，按该文件安装或替换读取器，仅对该依赖执行强制重装。保留 `-SkipInstall` 的用途，该模式校验已有安装与选定报告的一致性，失配时提示重新安装。沿用现有数组安全标记和读值检查。

**验收。** 在 `tests/test_import_packaging.py` 覆盖同版本旧文件已经安装的场景，以及跳过安装时的匹配与失配。Windows 复用原构建环境连续构建，比较 wheel、已安装扩展和冻结目录中的扩展内容，运行现有 importer 冒烟和数组值校验。三个入口分别记录验证方式，冻结验收按实际构建的版本填写。

## T3 · P2　主窗口隐藏后及时回收候命读取器

**复现与影响。** 文件对话框打开、拖入和队列清空均可启动预热。`isVisible()` 只在启动前检查，已启动的候命进程缺少主窗口隐藏时的回收入口。离屏 Qt 探针显式接入真实读取器：可见时已就绪，隐藏窗口并处理事件 300 ms 后仍接受 CSV，调用关闭后正常退出。就绪后现有等待上限为 30 秒，隐藏期间会继续占用进程和已加载依赖。该行为与原规格的回收要求有差距。[预热协调器](../../../mf4_analyzer/ui/main_window/import_coordinator.py) · [候命进程](../../../mf4_analyzer/io/import_process.py) · [原规格第 4 节相关条款](../specs/2026-11-25-ordinary-file-open-spec.md)

**修复。** 在主窗口的隐藏事件通知协调器放弃准备中或就绪的候命进程，复用已有的 `discard()` 和原子领取机制。已被导入任务领取的子进程由该任务继续持有。重新显示或下一次打开时允许按当前策略预热，隐藏期间避免队列清空触发补位。

**验收。** 在 `tests/ui/test_import_coordinator.py` 验证准备中隐藏、就绪后隐藏、领取后隐藏、隐藏再显示四种顺序。配合 `tests/test_import_process.py` 检查闲置子进程和临时目录及时回收、已领取任务正常完成、同一时刻只准备一个候命进程。Cocoa 前台窗口补验一次隐藏再打开，Windows Lite 补验子进程退出。

## T4 · P3　识别非默认目录中的 Visual Studio 工具

**复现与影响。** wheel 构建器先把 Windows 环境复制为普通字典，随后以混合大小写的 `ProgramFiles(x86)` 查找安装器目录。Windows 的 Python 环境键通常已转为大写，普通字典区分大小写。用大写 `PROGRAMFILES(X86)` 指向临时非默认目录，并放入 `vswhere.exe` 占位文件后，构建器跳过工具发现，直接提示安装 C++ 工具。触发条件为当前终端没有可用编译器，且实际工具安装器位于非默认目录。[构建器](../../../tools/dependency_patches/asammdf/build_wheel.py)

**修复与验收。** 统一构建器读取 Windows 环境键的大小写规则，保留默认目录回退。在 `tests/test_import_packaging.py` 用大写环境键与非默认路径断言实际调用该目录内的 `vswhere.exe`，并覆盖工具确实缺失时的错误提示。Windows 普通终端复验编译与链接探针。

## 执行顺序与完成条件

1. 优先完成 T1，再做 T3，分别运行受影响的导入进程与 UI 测试。保留旧请求结束后新请求可取消、同名文件显示完整路径、MDF 与 CSV 使用候命读取器的回归。
2. 在 Windows 构建验证前完成 T2、T4，共用一次候选包构建完成对应实机检查。记录版本、wheel 和冻结扩展哈希、构建模式及实测结果。
3. 性能单独验收。11 月 26 日历史 Cocoa 记录为小 WWT 重复打开中位数 70 ms、12 MiB 共享轴 MF4 为 586 ms，原目标分别为 50 ms 和约 295 ms。沿用同机、同样本、同模式各至少五次，区分预热命中、快速连开、可选和首帧。Windows 使用同机旧包对照，单列资源预算拒绝与文件选择到可用的端到端结果。[既有测量与未完成项](2026-11-25-windows-lite-build-and-file-open-recovery-plan.md)

本轮审查运行了候命 CSV/MDF、进度写冲突、旧取消回调、完整路径和打包入口定向测试，结果为 **9 passed, 1 skipped**。跳过项要求 Windows PowerShell。本轮的故障注入、离屏 Qt 和历史产物核对分别记录在对应任务中；Windows 现场复现和新冻结包验收留待实施时执行。

## 实施记录（2026-12-04，macOS 本机）

基线同上（`main@176cd5f3` + 本地未提交改动）。四个任务的代码与本机可验部分已完成；Windows 实机、Cocoa 前台和性能验收**未做**，仍按上文各节执行。

- **T1。** `import_process._StatusSnapshotReader` 只包住进度文件 `status.json` 的读取：WinError 32/33 沿用上次状态；WinError 5 只吸收连续 2 秒（`_STATUS_DENIED_GRACE_SECONDS`），超过即照旧抛出；无 `winerror` 的权限错误照旧抛出。每次导入只记一条 warning，冲突次数进计时日志 `status_read_conflicts`。参数、`outcome.json`、结果仍严格读取。WinError 5 的 2 秒窗口是推断值，待 Windows Lite 实测后定。新用例在去掉修复后 7 红。
- **T3。** `MainWindow.hideEvent` → `ImportCoordinator.release_idle_reader()`：停预热计时器并 `discard()`；已领取的子进程不受影响。`enable_prewarm` 改为只创建一次、每次显示都重新布防；`_start_prewarm` 额外排除最小化。用例用真实候命子进程跑在离屏 MainWindow 里，去掉 hideEvent 钩子后 3 红。离屏只证明进程与目录回收，Cocoa 前台补验仍待做。
- **T2。** 新增 `tools/dependency_patches/asammdf/install_wheel.py`：从目录中选唯一的 wheel，校验报告哈希，`--force-reinstall --no-deps --no-index` 只重装这一个依赖，再把每个已安装文件和 wheel RECORD 逐一比对。三个入口在 `--find-links` 安装后调用 `--install`；所有模式（含 `-SkipInstall`）在 `_require_fixed_arrays` 前不带 `--install` 再跑一次比对，失配就停，并提示去掉 `-SkipInstall` 重跑。证据改为只复制选中的报告，另写 `asammdf-installed-wheel.json`（扩展模块的 SHA-256 hex）。用例在临时 venv 里先复现了「already satisfied 仍为 old」，然后验证安装后为 new，`-SkipInstall` 匹配和失配两种情况也都覆盖。
- **T4。** `build_wheel._env_value` 按大小写不敏感读取 `ProgramFiles(x86)`、`COMSPEC` 和 `PATH`，并保留默认目录回退。恢复旧的 `env.get` 后，新用例变红。

本机聚焦验证：owner 用例（`test_import_process` / `test_import_packaging` / `ui/test_import_coordinator`）加护栏（状态所有权、lambda 棘轮、UI import 边界、原生依赖惰性、Windows 构建脚本、打包 import），结果 **191 passed, 14 skipped**。跳过项需要 Windows/PowerShell 或其他平台条件。时序敏感的 17 条连跑 3 次，全部通过。未跑全量。`scripts/select_test_gate.py` 文本输出在 `format_ledger` 处 `KeyError: 'kind'`，本轮改为手工选测，选测器本身未修。
