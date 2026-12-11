# CAN 日志多 DBC 兼容性与解码正确性优化计划

日期：2026-12-10。状态：首批 T1–T3 已实施（见文末执行记录）；T4–T6 待实施，T4 先补规格。依据[导入正确性横查 R1–R7](../reviews/2026-12-10-can-import-correctness-review.md)。关联 [CAN 打开提速 Spec](../specs/2026-12-10-can-log-open-speed-spec.md) 和 [提速后续计划](2026-12-10-can-log-open-speed-followup-plan.md)。

**目标**：BLF / CANoe ASC 可以用多份互补 DBC 一次导入全部信号。单个候选 DBC 无法读取时，其他候选仍可校验。手动选中的 DBC 有问题时，界面说明是哪份文件，并允许直接重选。

**交付顺序**：先恢复本批互补 DBC，并在无法可靠区分来源时明确报出冲突。随后让有歧义的输入可以按总线和信号身份正确导入，最后补齐匹配、缺失数据和时间精度。每阶段单独验收。继续使用 cantools 解析 DBC 语法，沿用两段式导入、列式解码和预热。

## 1. 以前为什么可能正常

| 层面 | 已查证的行为 |
|---|---|
| cantools 45.2.0 前 | 上游旧逻辑追加各 DBC 的报文，数据库级 DBC 元数据由后加入的文件覆盖。两份文件的同名属性类型不同，旧合并逻辑不会因此拒绝添加报文。 |
| cantools 45.2.0 起 | 上游 [PR #867](https://github.com/cantools/cantools/pull/867) 开始保留和合并这些元数据。共享属性的定义必须一致，否则拒绝整次添加。该改动进入 [45.2.0](https://github.com/cantools/cantools/releases/tag/45.2.0)。本机运行的是 45.3.1。 |
| TraceLab 旧版 | `27d65c84` 中已通过 `Database().add_dbc_file()` 合并多份 DBC，依赖也是 `cantools>=39`。因此旧 TraceLab 配上新 cantools，同样具备触发条件。现在没有当时的运行环境版本记录，不能判定哪次安装更新首次触发。 |
| 2026-12-10 的提速改动 | `5aaa15b2` 把自动候选和多文件共用 DBC 的校验移进 `scan_can_log`。之前独立探测失败也可中断异步流程。变化在于失败发生在扫描调用里，导致原本已读出的 CAN 摘要一并丢掉，界面显示「初始化读取器 / 内部错误」。 |

本机 `T1TP_2503.DBC` 的 `GenSigStartValue` 是 `INT`，`TestRunOutput(1).dbc` 的同名属性是 `FLOAT`。两份 DBC 的报文 ID 和报文名均无交集。单独解析都成功，按任意顺序用 `add_dbc_file` 连续加入同一数据库都失败。日志记录了 8 个 BLF 报同样的错。

在现有 45.3.1 上做了只读对照：用两份 DBC 分别产生的报文对象构建内存索引，再调用现有扫描和信号解码链。下列读数作为实施验收目标。对照没有替换产品代码，也没有运行历史安装包。

| 本地样本 | 仅车辆 DBC | 仅台架 DBC | 报文合并对照 |
|---|---:|---:|---:|
| `T1EJ Ramp/0kph-450-500.blf` | 155 个信号 | 3 个信号 | 158 个信号，58,743 / 58,743 帧 ID 匹配 |
| `T1EJ Sine/0kph-100-2.blf` | 143 个信号 | 3 个信号 | 146 个信号，96,856 / 96,856 帧 ID 匹配 |

## 2. 首批交付边界

| 场景 | 首批用户行为 | 后续完整支持 |
|---|---|---|
| 两份 DBC 各自有效，实际使用的报文互补 | 正常导入，换序后信号值和单位一致 | 保持 |
| 日志中同一总线、帧格式和 ID 对应多份定义 | 自动候选报告歧义，手选列出总线、帧格式、ID、DBC 和报文；允许重选。单份 DBC 内有多条命中定义也按此处理 | 通过明确绑定选择唯一来源 |
| 两条总线重号、标准与扩展同号、低 ID 扩展帧或两个信号会占用同一输出列 | 对当前实现无法可靠区分的实际输入提前提示，不返回部分成功或覆盖数据。无关、未出现的重号不阻断其他信号 | T4 区分各自来源，稳定输出独立原生序列 |
| 某一候选组不可读 | 自动流程继续探测其他组。显式选择整组给出文件和原因，允许重选；未经确认不丢弃组员 | T2 覆盖项目恢复、共用 DBC 和 Batch |

## T1　互补 DBC 与歧义保护（原报错、R1–R3 首批保护）

- [ ] 在 `mf4_analyzer/io/blf_format.py` 的共用 DBC 装载入口逐文件独立解析，保留现有编码、严格校验和原始 Message/Signal 定义。建索引前枚举各库完整 messages，保存 DBC 来源、帧格式和数值 ID 对应的**全部**定义。候选、正式 decode 都走同一套判断。不能先丢掉重复定义再检查冲突。
- [ ] 在 `can_columns.py` 与 `asc_can_format.py` 保留原始总线、帧格式与 ID，BLF、ASC 快速及兼容路径均能给出所见键。使用全文件键集合与实际参与输出的报文检查上表冲突；同一报文名下信号可区分的场景单独测。探测与直接 load 都执行保护，覆盖保存绑定直达解码的入口。缓存可复用解析索引，日志冲突判断须绑定当前文件。
- [ ] 对已知的 DBC 语法、文件不存在、无权限、误选目录给出可定位的 `DbcInputError`。资源、超时、取消、缺失依赖和程序错误沿原路径传播。`blf_dbc_candidates.load_dbc_frame_ids` 共用解析入口并保留既有调用契约；需识别帧格式的调用方使用带帧格式的索引。更新 `dbc_cache.CACHE_SCHEMA`，测冷读、命中、旧缓存失效与坏组合不落盘。
- [ ] 红测先复现 INT/FLOAT 属性冲突，再沿 scan/probe/load 核对互补 DBC 换序后两个信号均正确。将同一总线重号、跨总线重号、同号标准/扩展、单独低 ID 扩展、不同 ID 同名信号分别测；实测键有歧义时两种顺序给出相同结论，无关键的重号不影响成功。冲突诊断限制明细条数并显示总数。验证文件级属性相容时重复报文也不能绕过保护。

聚焦门禁：`tests/test_blf_loader.py`、`tests/test_asc_can_loader.py`、`tests/test_can_columns.py`、`tests/test_can_decode.py`、`tests/test_dbc_cache.py`、`tests/test_blf_dbc_candidates.py`，再跑 T2 真实子进程与 UI 入口。

## T2：把候选 DBC 错误限制在当前候选

**负责文件**：`mf4_analyzer/io/loader.py`、`mf4_analyzer/io/import_worker.py`、`mf4_analyzer/ui/main_window/_project_io_mixin.py`。候选失败沿现有字典传输，保留现有成功结果类型。

- [ ] 先在 `tests/test_import_process.py` 添加真实子进程回归。让扫描依次探测坏 DBC、好 DBC，断言摘要有效且后者有正确命中结果。另测手动校验坏 DBC 返回明确的错误类型，坏 BLF、依赖缺失和取消沿原错误类型上报。
- [ ] `DataLoader.scan_can_log` 只在单组 `probe_can_summary` 周围捕获 `DbcInputError`，在 `probes` 对应位置返回 `{"dbc_input_error": str(exc)}` 并继续。正常项仍是 `BlfDbcProbe`，长度与顺序保持一一对应。该组失败后，进度仍进入下一候选的区间。
- [ ] `import_worker` 将未被候选扫描吸收的 `DbcInputError` 上报为 `dbc_input_error`，保留异常详情。UI 把扫描中的该类结果与独立探测的该类错误送入同一处理逻辑。自动候选只过滤失败的组合，并记录一次可定位诊断。只在自动探测的前 `AUTO_PROBE_LIMIT` 个候选内执行这一流程，保留超出上限的未校验候选。候选列表去重仍按路径集合，复用探测结果时确认路径顺序一致。DBC 歧义单列状态，界面展示冲突来源；自动与手选分别依上表处理。
- [ ] 单文件手动选择、多文件共用和 BatchSheet intake 接入既有重选流程。DBC 文件读失败时显示具体文件和原因。共用 DBC 触发重选时复用当前文件摘要，成功的新组合对后续文件生效。项目恢复及 Batch 显式绑定维持当前结果归属，显示真实失败原因。增加用户可见的提示时，同步 `mf4_analyzer/ui/hints.py` 和 `mf4_analyzer/ui/quickref.py` 中对应入口。
- [ ] 在 `tests/ui/test_blf_open.py`、`tests/ui/test_blf_batch_import.py`、`tests/ui/test_import_coordinator.py` 覆盖：坏历史组合不触发通用导入错误、手选坏文件后重选成功、共用 DBC 重选后只读一次当前摘要、取消后不登记来源、BatchSheet 重选有效。用 `tests/ui/test_project_session.py` 的 DBC 绑定回归确认保存恢复仍按顺序使用绑定。使用真实窗口检查消息正文和按钮可见。

验证：

```bash
TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q tests/test_import_process.py tests/test_import_transport.py tests/test_source_adapters.py
TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q tests/ui/test_blf_open.py tests/ui/test_blf_batch_import.py tests/ui/test_import_coordinator.py tests/ui/test_project_session.py -k 'blf or dbc or can_open or can_candidate'
TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q tests/ui/test_import_boundaries.py tests/test_native_import_boundaries.py tests/test_packaging_imports.py tests/ui/test_main_window_state_ownership.py tests/ui/test_no_lambda_signal_connections.py
```

## T3　首批放行：真实样本和打开性能验收

- [ ] 用正常导入入口重跑第 1 节的两份 BLF，分别导入、并选两份 DBC 导入、批量共用 DBC 导入。核对 158 / 146 个信号、对应帧 ID 覆盖，并按信号名分别比较独立导入与合用时的**原生事件时间、数值和单位**。多信号共用的展示时间轴可以不同，比较不使用对齐后的表格。真实样本留在本机，合成回归可在其他环境运行。
- [ ] 用 `scripts/probe_can_log_open.py` 在同一机器对比改前和改后的一份既有单 DBC 样本，核对信号及时间摘要等价、冷/热路径扫描和解码调用次数与原流程一致。记录各 5 次的中位数与最慢值，并核对能否满足原提速 Spec 在该环境下可测的门槛。兼容路径以真实信号正确为验收条件，避免为本次修改把扫描与解码合并回 GUI 线程。
- [ ] 完成 macOS 真实窗口单文件、批量、重选走查。Windows 冻结包若无法实测，单独列为未验收。运行 `git diff --check`。至此可单独交付互补 DBC 修复；此阶段只对存在歧义的输入提供保护，不计作 R1–R3 完整支持。

## T4　完整区分报文来源和信号（R1、R2、R3、R4）

- [ ] 先写 D4 的后续规格补充，列出日志总线与 DBC 的绑定、直接打开、Batch、项目恢复的行为。旧项目绑定只有在结果唯一时自动迁移；有多个解释时要求重选，保留原项目供重试。相同总线/帧格式/ID 同时有多个定义时保留 T1 的冲突保护，用户绑定仍不能唯一确定定义时给出诊断。
- [ ] 帧读取、全文件计数、抽样、候选查找、正式解码及 raw 共用（总线、标准/扩展、ID）。DBC 侧帧格式取 Message 的扩展标志。两条总线可明确复用同一份 DBC，输出仍按总线分开。R1 样本得到标准 3 和扩展 70，只有低 ID 扩展帧时命中 1/1。R2 双总线绑定分别得到 3 Nm 和 70 mm，调换文件顺序不改变结果。
- [ ] `blf_format.py`、`can_decode.py` 按逻辑来源、报文键和信号标识组装原生序列，绑定记录保留 DBC 来源。名称只负责展示。保持无碰撞场景的既有列名，处理 Time 保留名和同名限定后仍冲突的情况。普通和复用两种 R3 同名样本都应产生两条曲线，各一个原生时间和一个值，单位分别为 Nm、mm；检查真实子进程往返。替换原测试中要求保留错误合并的断言，保留预算、取消、未冲突报文的向量化断言。
- [ ] `source_adapters.py` 与加载端共享可寻址通道和单位规则。对 R4 从 Batch 枚举、选中 B.Torque 到实际加载验证数值、单位和来源，同时核对 A.Torque 独立。描述符注明仅由定义发现、尚无实测点的复用信号。项目往返保留身份，旧显示名唯一时解析，歧义时报告。变更摘要/传输结构时同步生产、消费和缓存版本，测空输入、旧绑定、跨进程和预算边界。
- [ ] 聚焦 T1 的读帧与解码测试，加 `tests/test_source_adapters.py`、`tests/test_batch_source_integration.py`、`tests/test_import_transport.py`、`tests/test_import_process.py`、`tests/ui/test_batch_blf_dbc_context.py`、`tests/ui/test_project_session.py`。新增绑定交互时更新 hints / quickref，走真实窗口保存、重开与重选，执行 T2 的状态所有权及导入边界门禁。

## T5　匹配证据与稀有复用分支（R5）

- [ ] `can_columns.py`、`blf_format.py` 分别记录全文件可匹配键的帧数、实际抽样数、成功解码数。完整键集合无交集可报不匹配。有交集但样本解出零帧时提示证据不足，允许用户明确选择后完整解码。自动候选、Batch 和旧项目走各自的显式绑定或可解释失败路径。多个结构等价候选不可只靠分数或顺序确认物理量。
- [ ] 用 12,000 帧、仅第 4 帧复用选择有效的样本验证手选可得到 X=32；无交集、全量仍无有效值、两份布局相同比例不同、取消四种情况分别断言状态。维持自动探测上限及已有摘要复用，不为每个候选全量解码。门禁为 `tests/test_can_columns.py`、`tests/test_blf_loader.py`、`tests/test_import_process.py`、`tests/ui/test_blf_open.py` 及 T4 的 Batch 入口。

## T6　文件缺字节与时间精度（R6、R7）

| 项目 | 实施与独立期望 | 聚焦门禁 |
|---|---|---|
| R6：FD64 缺字节 | 读帧保留声明长度与实存长度。按信号及其复用选择器实际需要的位判定可用性。声明 12、实存 8 时，前 8 字节内完整的信号照常产生原生点，第 11 字节、跨过边界及依赖缺失选择器的信号均无实测点。另测真实全零与完整 12 字节对照，保留丢点诊断；明确显示层保持前值时的标识。 | `tests/test_can_columns.py`、`tests/test_can_decode.py`、`tests/test_blf_loader.py`、`tests/test_import_transport.py` |
| R7：BLF 相对时间 | 读帧与装载在整数域统一 10 µs/ns tick，先相对化再生成供分析的浮点秒。保留文件起始元数据及既有时间原点约定。带日期样本的相对序列应为 0、100、200、300 ns；混合 tick、相同时间、乱序、超大 tick 都验证，避免无符号回绕。 | `tests/test_can_columns.py`、`tests/test_blf_loader.py`、`tests/test_import_process.py`，含 raw 与解码后原生事件往返 |

T4–T6 收口时重用 T3 两份样本和冷／热性能测量，关注新字段的内存、传输成本及取消响应。依赖升级时在当前部署和拟升级的 cantools 版本分别跑位解析差分，记录哪些走 NumPy、哪些回退，同时对上述身份、单位、缺失值、时间使用独立期望。Windows 冻结包、前台窗口、离屏 Qt 分别记录。本文仅更新计划，各阶段产品门禁待实施后执行。

## 执行记录（2026-12-10，首批 T1–T3）

基于 `7df425c8`。新模块 `mf4_analyzer/io/dbc_set.py`：每份 DBC 用 `parse_dbc_file` 单独解析，`DbcSet` 按帧键（29 位 ID 加扩展位）保存所有定义。读帧、摘要直方图、抽样、探测和解码都改用帧键；ASC 快速与兼容两条路径都带出 `123x` 扩展标志。日志中实际出现的键若有多个不同定义，或两条报文会产出同一个输出名，探测和解码前抛 `DbcConflictError`，列出文件、报文和通道（最多 8 条，另计总数）。原来对同名报文的逐帧合并已删除。`dbc_cache.CACHE_SCHEMA` 升到 2，改为每个文件一条缓存；扫描摘要 `_SUMMARY_SCHEMA` 升到 2。

T2：`scan_can_log` 对单组候选的 `DbcInputError` 返回 `{"dbc_input_error", "code", "path"}`，摘要与其他候选照常返回。子进程把 `DbcInputError` / `DbcConflictError` 分别报成 `dbc_input_error` / `dbc_conflict`。GUI 的自动候选会过滤失败组合并记一条 warning；单文件手选、多文件共用 DBC 和 BatchSheet 选 DBC 都提示具体文件与原因，并允许重选。共用 DBC 重选时复用当前摘要。项目恢复直达解码时，错误框标题为「DBC 无法读取 / DBC 定义有歧义」，正文是原因。

**与计划的两处偏离（需要时再收紧）：**

1. **完全相同的重复定义**按一种解释处理，不算冲突。判定依据：报文名、长度、帧键，以及每个信号的位置、字节序、符号、比例、偏移、单位和复用关系都一致。整车 DBC 加子集 DBC 是常见用法，换序结果不变。文件级属性是否相容不参与判断。
2. **同一定义出现在两条总线上**继续沿用 D4：合并解码，并给出一行跨通道提示。若改为阻断，常见的网关镜像日志会从「能打开」退回「打不开」；本机样本没有这种情况。两条总线上存在**不同定义**的情况，按第 1 项照常报冲突。

**验证（工作区态，未提交）：**

- 真实样本（第 1 节两份 BLF）：车辆 DBC 155 / 143 个信号，台架 DBC 3 / 3，两份合用 158 / 146，帧 ID 全部匹配（58,743 / 58,743；96,856 / 96,856）。逐信号比较独立导入与合用时的原生时间、数值和单位，结果相同；交换 DBC 顺序后也相同。
- 合成回归：`tests/test_can_multi_dbc.py`（INT/FLOAT 属性、R1 标准/扩展与单独低 ID 扩展帧、ASC 两条路径、R2 同总线/跨总线换序、R3 普通/复用同名、未出现的重号、相同重复定义、跨总线单定义、冲突条数上限、语法/缺失/目录/无权限、缺 cantools 不被包装）。`tests/test_import_process.py` 新增真实子进程往返：互补 DBC 换序、扫描中坏候选和歧义候选、两种错误码。`tests/ui/test_blf_open.py` 新增：坏的附近候选被过滤，手选坏文件后重选（含子进程错误码形态），取消后不登记，歧义不当作不匹配，共用 DBC 重选，BatchSheet 重选。
- 门禁结果与 T3 计时读数见下方补记。


**补记（2026-12-11）：**

- 门禁：`scripts/run_test_gate.py` 聚焦段 PASS（`.state/test-runs/20261210T160021-pid99784`，1338 passed / 21 skipped，172 s），覆盖 io owner 用例、CAN 相关 UI 用例与 `ui/test_project_session.py`；`test_help_content` + `test_test_gate_selection` 71 passed。采样的是工作区态，未跑全量。
- T3 计时：真实子进程，只用车辆 DBC `T1TP_2503.DBC`。基线 `7df425c8`（独立 worktree）与当前工作区交替跑，每侧 5 次。

  | 样本 | 阶段 | 基线中位 / 最慢 | 改后中位 / 最慢 |
  |---|---|---|---|
  | T1EJ Ramp `0kph-450-500.blf` | scan + load | 0.506 / 0.541 s | 0.387 / 0.388 s |
  | T1EJ Sine `0kph-100-2.blf` | scan + load | 0.528 / 0.529 s | 0.427 / 0.430 s |

  两侧结果摘要（逐信号时间、数值、单位的哈希）完全一致，均为 155 个信号。没有变慢；变快多半来自每文件一条的 DBC 缓存与按键查找，没有单独归因。
- 未验证：X13 / L014 样本本机没有，原打开速度 spec 的阈值在这里记 UNVERIFIED；macOS 真窗口里的错误框与重选流程只有 offscreen 用例，未做真机走查；Windows 冻结包未验。

**补记（2026-12-11，复查后续）：** 两日提交复查与后续计划见[2026-12-11-can-import-review-followup-plan.md](2026-12-11-can-import-review-followup-plan.md)。其中 R4 的「探测给出的信号名与解码通道名一致」一项已提前到该计划 T2；冲突时「跳过冲突报文继续导入」（用户 2026-12-11 同意）在该计划 T4 实施，是本计划 T4 落地前的过渡。
