# 导入超预算时由用户选择「仅本次尝试打开」实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal**　普通导入预算不足时，让用户决定是否为当前文件尝试一次。即使可用内存低于完整峰值估算，也能在满足启动保护条件时尝试读取。实际内存压力过大或监测失效时自动停止。

**Architecture**　由 `io/import_limits.py` 计算可授予的一次性额度和分阶段所需余量。导入协调器负责弹窗、重新评估和消费一次授权。现有监督进程负责启动复核、实际工作集监控、停止、回收与结果接收。

**Tech Stack**　Python 3.12、PyQt5、独立导入子进程、Windows Job、macOS 工作集采样、pytest 和 pytest-qt。

**Spec**　承接[原规格](../specs/2026-12-16-import-attempt-once-spec.md)和[原计划](2026-12-16-import-attempt-once-plan.md)。本次用户决定取代原规格中把完整峰值作为启动硬门槛的条款及 A2 对应断言。本计划中的启动公式为拟实现方案，实测要求见 T4。参考[原验收记录](../verify/2026-12-16-import-attempt-once-validation.md)。

**执行记录**　参见[Windows 验收记录](../verify/2026-12-16-import-attempt-user-choice-validation.md)。已完成 Windows x64 BLF 分阶段启动。T2 传输组有两项符号链接权限错误，额外样式检查有一项既有重复选择器失败。macOS 本次未启用新门槛。

## Global Constraints

- 覆盖「打开」、拖放和交互多选中当前文件的自动预算拒绝。复用 `_IMPORT_MEMORY_CALIBRATIONS` 已验证的运行时与格式组合。优先验收 Windows x64 源码和冻结包的 BLF + DBC，macOS ARM64 源码按现有 BLF、CANoe ASC、MF4 两种模式、表格和 TDMS 路径验收。HEAD HDF 有独立决策器，项目恢复、后台 Batch、显式预算、原始帧模式和未校准组合沿用各自已有入口。
- 只处理可复核的内存预估超限。实际内存分配失败、监测故障、工作集越界、磁盘、通道、数据完整性、传输失败和超时按既有分类处理。缺少完整估算、文件或 DBC 身份、监测能力或超出已验证上限时说明具体原因。
- 每次授权绑定当前请求、会话代次、目标、文件快照、模式及参数。CAN 还绑定 DBC 内容和排除项。任何结束路径均消费授权。额度只传给本次调用，设置、项目、后续文件和重试均不得继承。
- 保留完整数据、通道身份、顺序、单位、时间轴、采样及对齐语义。失败时丢弃本次结果，保留已有工作区。所有判断用整数字节，用户看到的需求向上取整到 MiB。
- 按 T1 → T2 → T3 → T4 执行。实施前核对工作树中已有的 Windows 校准、测试和打包改动，先保留其差异。每步仅提交本任务的变更块。本文为计划交付，文档检查覆盖引用、公式、路径和空白字符，运行时验收属于后续实施。
- 下列命令中的 `python` 使用项目解释器，Windows 为 `.venv\Scripts\python.exe`。聚焦测试设置 `PYTHONPATH=.` 和 `QT_QPA_PLATFORM=offscreen`，前台验证使用原生平台插件。

## Review Focus

1. 普通预检与授权评估取到相同的低内存读数时，L034 仍出现可用的选择。见 T1、T3。
2. 用户释放内存后，重查与重新打开在同一余量下产生相同选择。见 T3。
3. 点击后、等待读取槽位时、接收前可能突然丢失余量或监测能力。见 T2。
4. 快速双击、弹窗期间替换 DBC、取消及多选队列不得产生重复启动或跨文件授权。见 T3。
5. 同版本的旧 EXE、仅源码验证、拼接两个不同余量读数都可能掩盖问题。见 T4。

## 复现与目标行为

使用 `{4x-CAN X13_SRA 12-step_LoggingBlock}_L034.blf` 与 `SBW_PPV_PCAN1_V5.0_250826_Filled.dbc`。普通预检需要 1,748,585,200 B。原一次性门槛为 4,627,879,823 B，普通 BLF 预算从 4,662,893,867 B 起已足够。两次采样相同时，原按钮出现区间只有约 33.39 MiB。原重查在普通额度不足时直接弹出仅可关闭的结果。

| 用户遇到的情况 | 本次目标行为 |
| --- | --- |
| 普通额度足够 | 走普通读取，省去确认 |
| 普通额度不足，具备监测和有效估算，达到启动底线 | 显示可点击的「仅本次尝试打开」「重新检查并重试」「关闭」。完整峰值高于可用量时明确提示中途可能停止 |
| 同上，但低于启动底线 | 保留可见的「仅本次尝试打开」，置灰并说明还差多少可用内存。允许重查恢复按钮 |
| 点击「重新检查并重试」 | 普通额度够就普通读取。仍超限时更新当前额度、余量和按钮状态，等待用户选择 |
| 点击「仅本次尝试打开」 | 复核通过后直接启动一次。复核失效时说明原因，结束本次授权 |
| 用户关闭、按 Esc 或默认焦点按 Enter | 关闭弹窗，跳过当前文件。队列取消沿用原有操作 |
| 读取、写出、接收或准备时触发保护 | 停止并清理，指出阶段和原因。失败弹窗提供详情、复制诊断和关闭 |

### 内存策略

复用原规格的 `A`（当前可用物理内存）、`R`（系统预留）、`L`（累计分配额度）、`W`（含进程基线和裕量的工作集上界）、`O`（输出上界）、`P`（父进程接收与准备增量）。`B` 和 `D` 分别取校准表的 `worker_baseline` 和 `worker_margin`。

| 阶段 | 判断规则 |
| --- | --- |
| 资格与额度 | `M = max(L, minimum_ledger, W, 2 × O)`，要求 `max(M, P) ≤ maximum_bytes`。保留输出额度 `O`、尺寸与溢出检查。原 `R + max(M, P)` 作为完整估算参考值 |
| 显示、点击、取得槽位后 | 拟采用启动底线 `S = R + B + D`，要求 `A ≥ S` 且监测可用。三个位置复用同一规则，每次取新读数 |
| 读取和写出 | 系统余量 `A < R`、所监测的实际工作集 `RSS > W`、监测失效或既有分配记账超限时停止。保留分配前检查，采样无法捕获每个瞬时峰值 |
| 子进程退出后 | 重新测量，接收前要求 `A ≥ R + P`。分配前检查剩余增量，准备前检查 `R + prepare_bytes`，发布前复核余量和身份 |

Windows x64 BLF 沿用 2 GiB 系统预留和 128 MiB 基线、128 MiB 裕量。拟议启动底线为 2,304 MiB。L034 的预计导入预算为 2,366 MiB，完整估算含预留约 4,414 MiB。接收前需重新测得至少 3,248,784,130 B（向上取整为 3,099 MiB）可用内存。启动底线只覆盖开始读取，最终能否打开取决于实际监测和后续各阶段检查。校准值须经 T4 验证，单次实测工作集峰值不能充当下一份文件的上限。

## T1　分开计算启动条件和完整估算

**文件**　`mf4_analyzer/io/import_limits.py`、`tests/test_import_limits.py`。实施时同步修订[原规格](../specs/2026-12-16-import-attempt-once-spec.md)的体验表、公式、生命周期及 A2。

**接口**　保留 `plan_import_memory_attempt(...)` 参数和 `ImportMemoryDecision.required` 的完整估算含义。在 `ImportMemoryCalibration` 尾部增加 `staged_start: bool = False`，逐个运行时和格式启用。测试显式注入候选校准，交付构建按 T4 验收。在 `ImportMemoryDecision` 与 `ImportMemoryAttempt` 尾部增加 `start_required_bytes: int | None = None`。决策中该值非空表示具备分阶段尝试资格，`attempt` 非空才允许启动。旧构造的授权对象和未启用组合沿用完整估算门槛。

- [x] 新增 `test_l034_same_available_controls_preflight_and_choice`，使用下列已采集的数值。在每个用例里给 `BlfDecodeLimits.current` 和 `plan_import_memory_attempt` 同一可用量。由实际预检生成普通额度和拒绝下界。

```python
estimate = dict(version=1, basis="blf", ledger_bytes=1_678_642_999,
                worker_bytes=2_211_960_719, output_bytes=883_079_490,
                receive_bytes=1_101_300_482, prepare_bytes=209_832_384)
decoded, decode_memory = 874_292_600, 1_538_756_295
assert decision.required == 4_627_879_823
assert decision.start_required_bytes == 2_304 * (1 << 20)
assert decision.attempt.limits.max_memory_bytes == 2_480_396_175
assert decision.attempt.limits.max_output_bytes == 883_079_490
```

- [x] 在 `A = 4_493_889_536` 和 `4_430 MiB` 断言上述授权。覆盖 `S−1`、`S`、原完整门槛前后各 1 B、普通放行门槛前后各 1 B。普通放行时跳过扩额评估。补充 `P > M`、缺字段、越界、监测缺失、架构不符、冻结与源码、其他已校准格式和 HEAD HDF 独立策略的断言。
- [x] 先运行 `python -m pytest -q tests/test_import_limits.py`，确认旧实现对 4,493,889,536 B 返回空授权。更新两处把完整门槛减 1 B 当成必拒条件的旧断言，保留校准上限和输出比例测试。
- [x] 在计划函数中先完成估算校验、校准及上限检查，再计算启动条件。低于 `S` 时返回具体缺口和启动底线。由 `ImportMemoryDecision.user_text()` 区分当前可用量、预计预算、系统预留和启动底线，避免将完整估算写成最低启动需求。
- [x] 重跑本任务测试，全部通过后提交 `feat: 分离一次导入的启动余量和完整内存估算`。

## T2　让实际读取服从同一个启动条件和分阶段保护

**文件**　`mf4_analyzer/io/import_process.py`、`tests/test_import_process.py`、`tests/test_import_transport.py`。沿用 `mf4_analyzer/io/import_transport.py` 的 `memory_check`。

**接口**　`assess_import_memory_attempt` 返回 T1 决策，`run_import(..., import_attempt=..., expected_snapshot=..., attempt_validate=..., attempt_transform=...)` 消费一次授权。真实进程采样和系统余量检查分别归 `_attempt_worker_rss` 与 `_require_headroom`。

- [x] 新增 `test_guarded_attempt_starts_below_full_estimate`，构造 `S ≤ A < required` 且接收余量足够的合法调用，断言进入一次真实子进程并注册前完成转换。新增 `test_attempt_loses_headroom_waiting_for_slot`，点击时满足条件、槽位释放后降到 `S−1`，断言启动数为零。先运行 `python -m pytest -q tests/test_import_process.py -k "guarded_attempt or loses_headroom"`，确认旧启动检查仍按完整估算拒绝。
- [x] 只在 `_run_import` 的通用一次性授权分支使用 T1 的启动值。取得槽位、校验文件及 DBC 后重读实际余量，保留新进程、禁用预热复用和 Windows Job 归属。普通 BLF 和 HEAD HDF 继续使用各自的启动规则。授权元数据留在父进程。测试旧构造回退和非法启动值，拒绝布尔值、非正数及低于预留的阈值。
- [x] 验证已有 250 ms 监督轮询、Windows Job 后代工作集、macOS 解析进程采样及正常退出竞争。参数化注入 `A = R−1`、`RSS = W+1`、活进程采样失败，分别断言 `import_memory_pressure`、`worker_memory`、`import_monitor_unavailable`。覆盖等号可继续、主动取消、超时和子进程分配拒绝。
- [x] 在接收前注入 `A = R+P−1`，断言未调用大块接收。覆盖分块接收、准备和发布前的余量下降。所有失败用例核对无残留子进程、临时目录或槽位占用，下一份小文件可正常读取。
- [ ] 运行 `python -m pytest -q tests/test_import_process.py tests/test_import_transport.py tests/test_import_resource_preflight.py`。再运行 `python -m pytest -q tests/test_native_import_boundaries.py tests/test_packaging_imports.py`。按平台记录跳过项，通过后提交 `feat: 按实时余量启动并监督单次导入`。

## T3　显示用户选择，重查时更新同一个决策

**文件**　`mf4_analyzer/ui/main_window/import_coordinator.py`、`mf4_analyzer/ui_kit/message_dialog.py`、`mf4_analyzer/ui/hints.py`、`mf4_analyzer/ui/quickref.py`、`mf4_analyzer/help/TraceLab-使用说明.html`、`docs/analyzer/user-guide/user-guide.html`。复用 `mf4_analyzer/ui/main_window/_project_io_mixin.py` 的预检和 `_validate_can_attempt`。

**接口**　`ImportCoordinator._advance` 负责唯一启动分支。扩展 `build_import_resource_dialog(..., attempt_enabled: bool = True)`，现有调用默认启用已传入的动作。动作身份沿用 `attempt_once`、`recheck_retry`、`close`。复用 `_memory_attempt_format` 和 `_can_retry_source`。扩展 `_memory_attempt_decision(self, call, error, request, format_key, *, refreshed_limits=None)`，重查及后续点击优先使用这份最新普通额度，首次才从 `error.resource.limit` 还原预检额度。

- [x] 在 `tests/ui/test_blf_open.py` 新增 `test_blf_recheck_matches_fresh_open`，从低于启动底线恢复至 4,430 MiB，重查后的操作与重新打开一致。再测 4,286 MiB 首次可尝试、4,506 MiB 普通读取、重查后仍低时可再次检查。记录调用序列，单次尝试只解码一次，关闭只完成扫描及选库。
- [x] 在 `tests/ui/test_import_coordinator.py` 覆盖双击、确认后监测失效、源文件或目标变化、普通重试、共享 DBC 和后续文件。扩展 BLF 已有同尺寸同时间戳替换 DBC 测试。沿用 `tests/ui/test_asc_can_open.py` 和 MF4 用例检查模式、估算调用次数和授权隔离。
- [x] 在 `tests/ui_kit/test_message_dialog.py` 验证按钮存在、启用和禁用、默认关闭、Esc、详情展开与复制诊断。先运行 `python -m pytest -q tests/ui/test_blf_open.py tests/ui/test_import_coordinator.py tests/ui/test_asc_can_open.py tests/ui_kit/test_message_dialog.py`，确认旧重查会返回仅可关闭的弹窗。
- [x] 弹窗按 T1 资格显示按钮，按实际授权决定能否点击。可尝试时说明「仅对当前文件临时提高额度。读取期间电脑可能变慢，内存不足时会停止导入。」低于完整估算时加「当前可用内存低于完整估算，尝试可能中途停止。」低于启动底线时给出缺口和重查入口。移除同一弹窗里与可尝试状态矛盾的普通拒绝结论。
- [x] 在协调器内用迭代处理具备分阶段资格的重查，逐次复核请求、目标、源快照及模式，重算普通额度和 BLF 文件额度。保留原拒绝下界及队列收缩保护。普通额度够时清掉待处理预检错误，走普通重试，否则用同一份有效估算和最新普通额度重建决策，避免重复扫描和选库。普通重查不能代替用户确认。关闭、取消、身份失效或终止性错误结束当前选择。无资格和已消费授权的路径保留原重试次数限制。
- [x] 点击尝试时复查最新余量及监测能力，通过后向 `_start_call` 传递一次授权。保留排队后和发布前的 DBC 内容校验。停止或失败只报告一次，工作区、最近文件和 DBC 历史仅登记完整成功结果。详情和复制诊断带请求标识、当前余量、启动底线、完整估算及此次判断原因。
- [x] 同步提示、速查、主帮助和用户指南，说明一次性范围、重查、置灰原因和自动停止。重跑本任务 UI 组，再运行 `python -m pytest -q tests/ui/test_hints.py tests/ui/test_quickref.py tests/test_help_content.py -k "every_registry_hint or import_progress or import_resource_recheck or open_row"`。
- [x] 运行 `python -m pytest -q tests/ui/test_import_boundaries.py tests/ui/test_main_window_state_ownership.py tests/ui/test_no_lambda_signal_connections.py tests/ui_kit/test_qss_border_shorthand.py`。通过后提交 `feat: 导入超预算时允许用户选择一次尝试并刷新重查结果`。

## T4　验证可交付程序与保护效果

**文件**　新增 `docs/analyzer/verify/2026-12-16-import-attempt-user-choice-validation.md` 记录实际结果。原始日志、截图、数值摘要和压力探针存入 `.state/import-attempt-user-choice/`。Windows 构建复用 `tools/build_windows_folder.ps1`、`tools/build_windows_folder_lite.ps1`、`tools/build_windows_folder_lite_modular.ps1`。

- [x] 在 `mf4_analyzer/io/import_limits.py` 只为本轮待测组合设 `staged_start=True`，在 `tests/test_import_limits.py` 增加真实表项测试，确认候选包使用同一策略。分别记录源码、离屏、真实前台、冻结包结果。平台缺失或进程异常退出标为 `UNVERIFIED`。
- [x] 先以同一受控余量贯穿普通预检、点击、实际启动，复现约 4,286 MiB 和 4,430 MiB。再让读数随阶段变化，覆盖低于启动底线后重查恢复、监测丢失和接收前压力。记录注入点，避免用低预检读数和高启动读数拼成一次成功验收。
- [x] Windows x64 用 L034 + Filled DBC 走「打开」和拖放，确认单次尝试可完成。以足额普通导入为对照，逐通道核对名称、顺序、单位、原始时间和值摘要、显示对齐及排除项。检查 49 个通道与 2,185,754 个参考时间点。另用真实超过普通 2 GiB 上限的样本验证无需改预算就能出现选择。
- [x] 在可控 Windows 环境实测低于完整估算时的启动、峰值、最低可用内存、停止阶段和回收。测量冷启动和首次有效采样间的额外内存，核实基线与裕量能覆盖启动。若不能覆盖，按实测上调该组合的启动要求并重跑边界。实际保护失败的组合维持原准入条件，记录缺口。
- [x] 全新构建 Full、Lite 和此次交付的 Lite Modular。逐一从最终交付物解压运行，记录归档与 EXE 的 SHA-256、启动路径、架构、版本、实际解析进程。以前台截图核对 100% 和 150% 缩放下按钮、置灰说明、折叠详情及关闭行为。每包至少验证一次成功、一次停止、一次后续小文件导入。
- [ ] 对启用新策略的 macOS ARM64 源码组合，在真实 Cocoa 前台按格式验证同一读数下的选择、确认、停止和后续读取。对照原规格 A3–A6 记录结果，未满足运行时验收的组合保留原门槛。
- [x] 最终校准表仅启用通过验收的组合。表项有调整时重跑 T1 与对应 T2、T3 用例，重新构建受影响的交付包并验证最终归档。检查最终差异和引用，运行 `git diff --check`。验收记录逐项区分实测与注入、通过与未验证，提交 `feat: 启用已验收的单次导入策略并记录保护效果`。
