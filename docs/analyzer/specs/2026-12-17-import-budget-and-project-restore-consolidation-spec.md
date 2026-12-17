# 导入预算与 CAN/DBC 打开流程收敛

2026-12-17 · **待授权** · 基线 `8f580a0d` · [实施计划](../plans/2026-12-17-import-budget-and-project-restore-consolidation-plan.md)

行号以基线为准。增长数字以 `880abce5` 为起点。

## 结论

| 部分 | 裁决 | 理由 |
| --- | --- | --- |
| 读取进程的监督分支 | 合并 | 三套机制共用一段 312 行的主流程，差异散在二十多处判断里，可以在一处算好 |
| `run_import` 的一次性授权参数 | 合并 | 5 个参数只在两种组合下合法，现在靠运行时检查 |
| 协调器的两条重试路线 | 就地整理，不新建文件 | 问题只是用 `format_key is None` 表示 HEAD HDF，量小 |
| CAN/DBC 打开流程 | 迁出 mixin | 这是 mixin 增长的主要来源，归属边界也清楚 |
| 两个规划函数和两张校准表 | 保持分开 | 估算合同、资格条件和上限都不同，合并会改变谁能尝试 |
| BLF 自动扩额 | 保持分开 | 它不询问用户，也不突破 2 GiB，和一次性尝试不是同一件事 |
| 工程恢复事务 | 留在 mixin | 它写的是会话身份状态，搬走只会变成跨文件写 |
| 按行数拆分 `import_limits.py` | 不做 | 测试按模块名打桩，搬动成本高于收益 |

两半互不依赖，可以只授权其中一半。若只做一半，建议先做 CAN/DBC，它减少的重复理解成本更大。

## 现状

### 三套预算机制

| | BLF 自动扩额 | HEAD HDF 一次性尝试 | 常用格式一次性尝试 |
| --- | --- | --- | --- |
| 类型 | `BlfDecodeLimits`（`import_limits.py:771`） | `HeadHdfAttempt`（`:461`） | `ImportMemoryAttempt`（`:356`） |
| 入口 | 解码前自动计算 | `plan_head_hdf_attempt`（`:486`） | `plan_import_memory_attempt`（`:399`） |
| 需要用户同意 | 否 | 是 | 是 |
| 能否超过 2 GiB | 否 | 能 | 能，受各格式 `maximum_bytes` 限制 |
| 校准范围 | 固定预留 2 GiB（`:765`） | 按平台（`:454`） | 按平台、架构、源码或冻结、格式（`:329`） |
| 启动条件 | 取得槽位后重算 | 完整估算 | 完整估算；Windows x64 的 BLF 为分阶段底线 |
| 工作集采样 | Windows 只看直接子进程，macOS 用 `ps` | 同左 | Windows 看整个作业树，macOS 用 `proc_pidinfo` |
| 父进程接收 | 接收前检查一次 | 同左 | 分配中持续检查，完成前复核身份 |
| 资源类型前缀 | `blf_` | `head_hdf_` | `import_` |

后四行是实测行为差异，合并时必须原样保留。

`_run_import`（`import_process.py:777`，14 个参数）在八个阶段分别判断当前是哪种机制：选择预留量（`:811`–`:823`）、监测就绪（`:837`）、启动余量（`:850`–`:862`）、采样方式（`:902`–`:907`）、失败说明（`:986`）、接收（`:1009`–`:1031`）、内存错误（`:1041`）、完成日志（`:1047`–`:1069`）。新增一种机制要改全部八处，漏改不会报错。

`run_import`（`:723`）有 13 个参数，基线起点是 10 个。`head_hdf_attempt` 与 `import_attempt` 互斥，二者又都与 `limits` 互斥且都要求 `expected_snapshot`；`attempt_validate` 和 `attempt_transform` 只能配 `import_attempt`。生产代码里只有 `_Supervisor.run`（`import_coordinator.py:117`）传这些参数。

GUI 侧有两处重复：

- `allow_head_hdf_attempt` 与 `allow_import_attempt` 只在 `_open_data_paths` 传入，且总是同为真（`_project_io_mixin.py:685`）。
- `_advance`（`import_coordinator.py:405`）靠 `format_key is None and attempt is not None` 认出 HEAD HDF 路线，`_present_resource_dialog`（`:757`）又重新计算一次该路线的决定。

### CAN/DBC 打开流程

`_project_io_mixin.py` 从 3749 行增到 4227 行，增加 478 行。其中 12 月 15 日的 DBC 内容绑定与恢复系列占 390 行，一次性尝试占 78 行。

| 函数 | 行数 | 参数 | 问题 |
| --- | ---: | ---: | --- |
| `_import_one_steps`（`:1404`） | 220 | 16 | 10 个参数只服务 CAN，四种调用方式各用其中一部分 |
| `_import_dbc_choice_steps`（`:1771`） | 203（起点 84） | 16 | 工程恢复、自动匹配、弹窗循环混在一起，另用 `probes_out`、`choice_out` 带回结果 |

四种调用方式是普通打开、多文件共用 DBC（`:900`）、文件卡片更换 DBC（`:2405`）和工程恢复（`:3385`）。参数组合是否合法没有任何地方检查。

与此相关的方法已有 29 个、约 750 行，它们只通过 `self` 共处，不拥有共享状态。候选排序、规则库和内容绑定早已是独立模块（`blf_dbc_choice.py`、`blf_dbc_discovery.py`、`blf_dbc_library.py`、`io/can_binding.py`），缺的只是 GUI 侧的归属者。

### 已经出现的漂移

- `_load_blf_batch`（`:2548`）和 `_ask_blf_dbc_mismatch_action`（`:2631`）没有调用方。`_new_dbc_candidate`、`_candidate_blf_dbc_paths` 以及多处 `discovery is None` 的回退只有测试会走到。
- `tests/ui/test_import_coordinator.py:764` 和 `tests/ui/test_batch_blf_dbc_context.py:531` 打桩的 `_candidate_blf_dbc_paths` 已不在生产路径上，打桩不起作用。
- `scripts/probe_can_log_open.py timing` 不能用。实测合成 BLF 加 DBC 会以 `unexpected modal dialog: DbcChoiceDialog` 失败，因为它替换的 `_candidate_blf_dbc_paths` 已失效，`_ask_blf_dbc_candidate_action` 也已删除（`:531`–`:532`）。
- `tests/acquisition_ui/test_review_handoff.py::test_analyzer_load_file_uses_the_ordinary_open_route` 在基线上失败。`3589485d` 新增了 `allow_import_attempt=True`，断言没有跟上。

## 为什么现在做

三套机制都刚稳定，行为有较全的测试，差异也还记得清。一次性尝试还缺 Windows 其他格式和冻结 macOS 的资格，见[验收记录](../verify/2026-12-16-import-attempt-once-validation.md)。补资格多半只改校准表，但一旦需要新的监测方式或启动条件，就要穿过上面的八处判断。`_import_dbc_choice_steps` 在 12 月 15 日一天内从 84 行长到 203 行，上面的漂移说明改动者已经难以看清哪些路径还在使用。

不做也不会立即出错。这是维护成本问题，没有已知的用户可见故障。

## 目标结构

### 监督参数

`import_process.py` 增加私有冻结类型 `_Supervision`，由一个构造函数从 `limits`、一次性授权和 `method` 得出，字段为：

- `kind`：`blf`、`head_hdf`、`import` 或空
- `reserve`、`receive`、`worker_budget`、`start_required`
- `sample_tree`：选择作业树采样还是直接子进程采样
- `peak_label`：失败详情里的峰值说明
- `guarded_receive`：接收阶段是否持续检查，并把内存错误转为本次尝试失败

`BlfDecodeLimits.before_start` 仍在取得槽位后调用，它返回的新额度用于生成新的 `_Supervision`。`estimate_import_memory` 没有 `kind`，但使用作业树采样。`_run_import` 的其余部分只读字段，不再判断类型。

类型留在 `import_process.py`，因为测试替换的 `_available_memory_bytes`、`_attempt_worker_rss` 等名字都在这个模块里。

### 一次性授权

`import_process.py` 增加公开冻结类型 `OneTimeGrant(attempt, snapshot, validate=None, transform=None)`，合法性检查在这里完成。`run_import` 以 `grant` 取代五个参数，降到 9 个，互斥关系只剩 `limits` 与 `grant`。

HEAD HDF 授权不接受 `validate` 和 `transform`。它的结果准备仍在槽位释放之后由 `_Supervisor` 执行，与现在一致。

`ImportRequest` 的两个开关合并为 `allow_one_time_attempt`。`_Supervisor` 和 `_RunRelay` 只携带一个授权。

### 重试路线

`ImportCoordinator` 内用一个小的冻结值表示路线（HEAD HDF 或带 `format_key` 的常用格式）和当时的决定。`_advance` 的资源分支移入一个方法。弹窗使用传入的决定，只在重查时更新。不新建文件，线程、队列、进度的归属不变。

### CAN/DBC 协调器

新建 `mf4_analyzer/ui/main_window/can_import_coordinator.py`，类 `CanImportCoordinator`，由 `window.py` 以 `self._can_import` 持有，写法与 `WwtImportCoordinator` 一致：普通 Python 对象，不建线程，不发信号。

它负责扫描、候选发现、探测、选择、文件夹规则、解码前预算检查、尝试前复核、记录选择、解码提示和批处理的 DBC 解析。它只返回步骤和结果，不写窗口的会话身份状态。关闭被替换来源时调用窗口已有方法。

两个冻结值取代长参数表：

- `CanOpenIntent`：四个构造入口对应四种调用方式，非法组合无法构造。
- `CanOpenPlan`：`method`、`kwargs`、`metadata`、`blf_limits`、`preflight_error`、`memory_estimate`、`validate_attempt` 和用户选择。用户取消时为空。

工程恢复独有的 DBC 状态（成员、摘要、待定位项、提示语）收进同文件的 `ProjectDbcChoice`。

### 留在窗口上的部分

| 内容 | 原因 |
| --- | --- |
| `open_project`、`_open_project_restoring`、`_restore_project_file_refs` | 它们拥有项目路径、文件登记和保存目标。恢复事务的先后顺序就是合同 |
| `_import_one_steps` 中的格式表、WWT 排版和提交 | 各格式共用；`test_mf4_native_product_path.py` 与 `test_mf4_native_project_migration.py` 直接读取这段源码 |
| 九个弹窗与取值方法，如 `_choose_dbc_for_log`、`_prompt_blf_dbc` | 父窗口相关，测试大量按窗口属性打桩 |
| `_change_can_log_dbc`、`_drop_dbc_folder_rule`、两个 `resolve_blf_dbc_*_for_batch_async` | `window.py:1484` 和 `ui/drawers/batch/sheet.py:872`、`:922` 按名字使用，保留一行转发 |

## 不得改变的行为

1. 各机制的额度、预留、估算公式、2 GiB 封顶、校准表内容及其平台范围。没有资格的组合继续没有资格。
2. 采样范围、采样间隔、缺少读数时的宽限，以及各自的启动条件。
3. 用户可见文案、按钮、默认焦点、资源类型名称和可复制诊断。日志行的字段不变。
4. 一次性尝试只作用于一个文件和一份快照，后续文件恢复默认额度。项目恢复和批处理仍不提供一次性尝试。
5. HEAD HDF 尝试超时后仍提供延长时间重试；常用格式尝试超时后直接结束。两者不同，原样保留。
6. BLF 重查沿用已知下界，见 [blf-recheck-memory-floor](../../lessons-learned/blf-recheck-memory-floor.md)。
7. 常用格式尝试不复用预热进程。HEAD HDF 与 BLF 仍会先向预热读取器领取。
8. DBC 探测、解码和工程记录使用同一份内容绑定，见 [can-dbc-probe-decode-content-binding](../../lessons-learned/can-dbc-probe-decode-content-binding.md)。
9. 工程恢复先解除保存目标；取消或失败后不留保存目标。恢复时取消 DBC 选择会取消整个恢复。更换过 DBC 的工程恢复后为未保存状态。
10. 项目文件格式、版本号和字段不变。

## 非目标

- 不新增格式、平台资格或校准数据，不给 HEAD HDF 增加分阶段启动或接收期持续检查。
- 不统一采样范围。见计划中的决定 D2。
- 不改 DBC 排序、匹配判定、规则库和弹窗外观。
- 不拆分项目恢复或 `_project_io_mixin.py` 的其他职责。
- 不为减少行数搬动 `import_limits.py` 的文案或记账代码。

## 可衡量的收益

| 指标 | 现在 | 目标 |
| --- | ---: | ---: |
| `run_import` 参数 | 13 | 9 |
| `_run_import` 参数 | 14 | ≤ 10 |
| 新增一种机制要改的 `_run_import` 判断点 | 8 | 1 |
| `_import_one_steps` 参数（含 `self`） | 16 | ≤ 8 |
| CAN/DBC 步骤函数的最大参数数 | 16 | ≤ 8 |
| `_import_dbc_choice_steps` 行数 | 203 | 拆分后单个 ≤ 90 |
| `_project_io_mixin.py` 行数 | 4227 | ≤ 3500 |

最后一项多数是搬移，不代表代码总量减少。总量的净减少只来自无调用方代码和重复分支，预计不足 150 行。没有性能收益。

## 风险

| 风险 | 应对 |
| --- | --- |
| Windows 专有分支（作业树、进程句柄）在 macOS 上测不到 | 监督任务单独提交。在 Windows 上跑完 `test_import_process.py` 之前标为未验证，不进入发版 |
| 搬移后测试仍给旧名字打桩，用例照过但不再测到东西 | 搬移提交内迁移全部打桩点，并用 `grep` 确认旧名字不再出现 |
| 持有授权或 `transform` 过久，导致窗口或大数组不释放 | 保留 `test_completed_call_releases_bound_transform_and_large_kwargs`，协调器不缓存请求 |
| 搬移与改写混在一起，难以评审 | 先逐字搬移，再单独改参数 |
| 其他会话同时改导入文件 | 每个任务开工前核对锚点和工作区；有冲突先停 |
