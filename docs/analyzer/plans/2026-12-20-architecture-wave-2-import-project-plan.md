# 第二波实施计划 · 文件导入、来源注册与工程恢复

2026-12-20 · 二次复核修订版，待第一波观察通过后执行 · 对应[总规格](../specs/2026-12-20-architecture-optimization-spec.md)阶段 C、D。先看[第一波](../plans/2026-12-20-architecture-wave-1-time-plot-plan.md)交接，结束后单独评估[第三波](../plans/2026-12-20-architecture-wave-3-analysis-batch-plan.md)。

**本波最大的风险是保存目标或来源身份出错。** 先让单文件、批量和工程打开的选择流程可重放，再处理来源对应。C 和 D 分开验收。C 未稳定时保持工程恢复调用点不变。

**本波只搬 C1 和 D1 的代码。** C2 与 D2 只补行为测试，生产代码保持原位，基线已有缺陷单独登记，修复另行决定。建议顺序为 C0 → C2 测试 → C1 → D2 测试 → D1 → D3，先有故障测试，再动相邻代码。

## 1. 单元和退出条件

| 单元 | 预期收益 | 主要风险 | 交付证据 |
|---|---|---|---|
| C0 记录三条入口 | 发现相似路径中必要的差异 | 将一次扫描与实际解码混为重复读取 | 请求、探测、读取、注册及终止事件轨迹 |
| C1 DBC 决策 | 可单独定位候选选择、拒绝和重试 | 错用文件夹规则、丢排除项、错解码 | 单次、批量、工程对照表和解码样本 |
| C2 文件注册，只补测试 | 锁住现有准备、发布和回滚行为 | 半注册、误删其他请求、重复激活 | 故障注入与提交前后状态对照 |
| D1 来源恢复 | 文件重排或部分丢失时可解释每条引用 | 同名误绑、派生回放错位 | 旧新来源映射、跳过原因和逐通道对照 |
| D2 工程替换和退出，只补测试 | 锁住现有替换顺序，避免污染下一工程 | 旧文件被覆盖、状态误清、迟到回调 | 磁盘内容、保存路径、dirty、提示及任务状态 |
| D3 实际使用 | 验证连续操作下的恢复与取消 | 单次成功掩盖资源残留 | 连续打开、取消、重开记录及平台结论 |

## 2. C0 建立安全基线

- [ ] 核对当前 [ProjectIOMixin](../../../mf4_analyzer/ui/main_window/_project_io_mixin.py)、[ImportCoordinator](../../../mf4_analyzer/ui/main_window/import_coordinator.py)、io/import_process.py、io/import_transport.py、ui/project_io.py、ui/project_source_match.py、_state_holders.py 和 project_dirty.py 的调用顺序。记录第一波保留的时域入口与独立遗留问题。
- [ ] 从 _start_import_paths、resolve_blf_dbc_bindings_for_batch_async、open_project 分别记录 request_id、generation、使用的协调器、目标 View、发现与探测次数、读取方式、注册的逻辑来源、取消与资源释放。按请求对齐事件，忽略随机标识的字面值。扫描、摘要探测、完整解码、用户明确重试分别计数。
- [ ] 准备临时工程 A、B 和单独的另存目标 C。A 有未保存编辑，B 有一文件多来源、同名通道、跨时钟派生、时间偏移、分屏及分析引用。另备缺源、来源顺序改变、旧版本、更新版本、损坏 JSON 和保存失败副本。真实文件只读，使用隔离设置，保存前后比较原件字节。
- [ ] 保留一次普通表格、MF4、WWT、BLF、CANoe ASC 和表格 ASC 对照。优先复用测试生成器。对照来源顺序、通道及单位、实际时间、数据、无效值、解码绑定、内存与读盘次数。不能要求本机私有文件才能运行核心用例。

## 3. C1 分离 DBC 决策

- [ ] 沿 _import_one_steps → _discover_dbc_steps → _scan_can_log_steps → _import_dbc_choice_steps → _probe_dbc_steps 记录每条分支。对比批处理的外部 coordinator、已验证组合和工程原始帧模式等短路路径。保留生成器 yield 与恢复顺序。
- [ ] 候选 ui/main_window/dbc_selection.py 负责把已有候选、摘要探测、用户选择和拒绝原因串起来。复用 blf_dbc_discovery.py、blf_dbc_candidates.py、blf_dbc_choice.py、blf_dbc_library.py 的已有规则。禁止重新实现排序、目录匹配或 DBC 解析。主要对象是 203 行的 _import_dbc_choice_steps，它只使用窗口的 11 个成员，逐个列为明确的参数或回调。_scan_can_log_steps、_discover_dbc_steps 和 _probe_dbc_steps 评审时不使用窗口成员，可先行单独迁移。
- [ ] 保留 _import_one_steps 中的读取方法表和原位置。`tests/ui/test_mf4_native_project_migration.py` 与 `tests/ui/test_mf4_native_product_path.py` 直接读取该文件的源码文本。
- [ ] 保持原返回和副作用契约，包含路径顺序、候选身份、排除键、实际绑定、已探测结果、记忆选项与文件夹规则。保留 _choose_dbc_for_log 的 GUI 线程、父对象、确认和取消。每次异步恢复沿用当前请求的有效性检查。
- [ ] 先切普通打开，再切批处理，最后检查工程复用。每次重跑对应 I 组，核对选择框次数和解码值。确认同一组判断只有一份实现，旧入口只做适配。

| 编号 | 操作 | 通过条件 |
|---|---|---|
| I1 | 自动匹配、手选多份 DBC、冲突排除、部分覆盖、无匹配 | 保持原确认策略。已随扫描获得的探测结果不重复探测。比较实际解码通道和值 |
| I2 | 批量首文件选择，后续完全匹配与部分不符，选择跳过或取消 | 沿用批量自己的请求上下文，不跨批次继承决定，不将不匹配文件按错误组合解码 |
| I3 | 工程保存的 DBC 缺失、路径歧义、内容变化、旧绑定或原始模式 | 遵循工程确认逻辑。文件夹规则不静默覆盖工程意图，必要时标明绑定更新及待保存 |
| I4 | 选择框中取消、探测中关闭父窗口、修改源文件后重试、超预算仅本次尝试 | 旧请求不发布，读取器可回收，尝试权限不泄漏，下一请求可成功 |
| I5 | 普通表格 ASC 与 CANoe ASC，另测非 CAN 文件 | 分类和采样率提示与基线一致。普通表格不进入 DBC 决策 |

### C2 锁住现有注册行为，不搬代码

评审时 _prepare_import_result 已在工作线程完成准备且不写窗口，_commit_prepared_files 已是唯一发布入口，失败时只撤销本次新增来源。再建 file_registration.py 只会多一层转发，**因此取消该候选模块**。

- [ ] 为现有边界补测试，包括 reserved_fids、mark_dirty、兼容单文件调用、导航器信号阻断、全部逻辑来源就绪后再激活、原生来源独立时钟、目标 View 校验和 WWT 选择顺序。批处理继续通过 BatchRunner.seed_source_channels() 传递逐来源可用通道。
- [ ] I6 在第二个逻辑来源注册、展示和激活阶段分别注入失败。逐项核对文件映射、导航顺序、活跃文件、时间范围、缓存和 dirty。仅撤销本次新增来源，不能覆盖前一请求的成功结果或用整个旧字典回滚。原异常维持可诊断。回滚本身再失败的情况单独记录，不在本波改变处理方式。
- [ ] I7 模拟请求 A 迟到、B 已开始、用户重排或删除目标 View。检查 A 的完成或取消不会清除 B 的进度、注册到复用 ID 或留下半个文件。处理事件队列后复核，不靠固定睡眠。
- [ ] C1、C2 通过后，独立做一次打开、取消、再次打开和关闭窗口的前台检查。若有卡死、重复读取或内存增长，先停在此处排查。

## 4. D1、D2 工程恢复的分段边界

### D1 提取来源对应关系

- [ ] 在 _restore_project_file_refs 中按现有路径解析与加载选项分组，不可仅按物理路径去重。复用 [match_project_sources](../../../mf4_analyzer/ui/project_source_match.py#L107) 和 ProjectFileRestoreResult，保留匹配依据、旧新 fid、缺失、未验证、时间基准通知、跳过的编辑和重新绑定 DBC 集合。
- [ ] 候选 ui/main_window/project_restore.py 接受工程引用及已加载来源事实。先提取逐组映射和恢复结果汇总，读取与等待仍由 ImportCoordinator 驱动。不捕获会在重开后失效的 files 字典。
- [ ] 只对原规则允许的来源恢复采样设置及编辑配方，沿用 _apply_verified_file_ref、_replay_saved_channel_edits。缺失与未确认分开记录。核对 _drop_skipped_channel_edit_refs 的时域和分析引用处理。
- [ ] P1 将同一物理文件的多个逻辑来源交换顺序，删去其中一个，并加入重名来源。验证没有按标签或旧位置错绑。P2 将跨时钟或平移派生通道按实际时间逐样本与原结果比较，核对游标、范围、分析输入和导出。无法恢复的项必须有明确提示。

### D2 保持工程替换边界，只补测试

**_open_project_restoring、open_project、close_project 和 close_all 的生产代码保持原位。** 这段流程依赖严格的先后顺序，出错会覆盖用户工程，而搬迁本身不带来可验证的新收益。

下表按现行 open_project、_open_project_restoring、close_project 和 close_all 的实际状态设计故障点。执行前复核当时版本。

| 编号 | 触发位置 | 必须保留的行为 |
|---|---|---|
| P3 | A 打开 B，用户取消离开，或 B 文档损坏、版本过新 | 尚未进入替换流程，保留 A 的有效会话及保存目标，显示相应反馈 |
| P4 | 文档通过，替换开始，首个来源前或部分来源后取消、失败 | 先作废旧分析任务并解绑 A，再进入可处理事件的阶段。中断后不能写回 A，保留的部分数据按既有规则标脏 |
| P5 | B 引用不全、DBC 重绑、编辑回放缺失 | ProjectRestoreHealth 记录准确，保存前保留降级确认。取消不写盘，另存只写 C。重新绑定不能被恢复基线误判为未修改 |
| P6 | B 数据就绪，最终活动 View 绘制失败 | 已打开会话仍指向 B，最近工程、dirty 基线和渲染失败提示与现有语义一致 |
| P7 | 正常往返，含旧工程、WWT、固定游标、分析对比、UltraView 和多输出频响 | 比较序列化语义、版本选择、来源、分屏、活动页及兼容提示。恢复分析意图不自动计算 |
| P8 | 保存失败、取消关闭、确认关闭、关闭最后一个来源、再打开新工程 | 保存失败不清 dirty。区分关闭工程、清空文件和部分关闭。清除旧任务后等待迟到事件，不能污染新工程 |

- [ ] P3–P8 逐项对应到现有测试，缺少的补齐，全部先在未改动的代码上通过。发现既有缺陷时单独登记并请用户决定，不混入 D1。
- [ ] 引用重映射和丢失项统计已由 ui/project_io.py 的 remap_view_fids、remap_analysis_view_fids 与 collect_dropped_time_refs 等函数承担，直接为这些函数补用例，不再包一层。
- [ ] 用测试确认 _restoring_project、_opening_project 和 dirty.begin_restore()/end_restore() 各自的有效区间，异常和取消路径对称退出。保留会话结束、进度令牌和成功回调各自唯一的责任方。
- [ ] 用调用轨迹固定 View、分析绑定、比较关系、UltraView 和工具栏模式的恢复顺序，以及旧 WWT 绑定迁移早于首次投影。继续使用 ui/project_io.py 的实际序列化及 canonical_project_digest，不另建近似摘要。
- [ ] D1 的新模块只返回对应结果，不写 files、_active、_fc、_project_path 等会话字段。第一波新增的协作模块写入检查必须覆盖 dbc_selection.py 和 project_restore.py。

## 5. 定向检查

使用[总规格](../specs/2026-12-20-architecture-optimization-spec.md) §6.1 的命令前缀和分层选测规则。每次只跑当前改动直接影响的用例及边界，用 scripts/select_test_gate.py 对照路由，按 I、P 编号补足缺失断言。C2、D2 补测试时先确认故障注入能检出错误，避免每步重复运行整组组合测试。

| 单元 | 现有文件或节点 |
|---|---|
| 状态边界 | C1、D1 迁移时运行 `tests/ui/test_main_window_state_ownership.py` 和第一波的协作模块写入检查。涉及目标 View 时补 `tests/ui/test_time_view_ownership.py` |
| 波末组合 | 按工程往返、时域和分析影响分别选 `tests/ui/test_view_interaction_roundtrip.py`、`tests/ui/test_time_view_random_operations.py`、`tests/ui/test_analysis_random_operations.py` 的默认用例。涉及跨会话状态、取消竞态或可疑失败时，提前扩大对应种子覆盖 |
| C1 | `tests/test_blf_dbc_discovery.py`、`tests/test_blf_dbc_candidates.py`、`tests/test_can_multi_dbc.py`、`tests/ui/test_blf_open.py`、`tests/ui/test_blf_batch_import.py`、`tests/ui/test_batch_blf_dbc_context.py` |
| C2 | `tests/ui/test_import_coordinator.py` 中注册、取消、关闭与过期请求，`tests/ui/test_import_recovery_followup.py`、`tests/ui/test_batch_dbc_parent_close_subprocess.py`、`tests/test_batch_source_integration.py` |
| D1 | `tests/test_project_source_match.py`、`tests/test_channel_edit_log.py`、`tests/ui/test_mf4_native_project_migration.py`、`tests/ui/test_native_derived_followup.py` |
| D2 中断 | `tests/ui/test_import_coordinator.py::test_cancelled_restore_drops_previous_save_target` 和 `tests/ui/test_import_coordinator.py::test_failed_restore_drops_previous_project_save_target` |
| D2 往返 | `tests/test_project_io.py`、`tests/ui/test_project_session.py` 按 P5–P8 选取，`tests/ui/test_project_dirty_guard.py`、`tests/ui/test_analysis_project_explicit_compute.py`、`tests/ui/test_multichannel_project_roundtrip.py` |
| 波末边界 | `tests/test_native_import_boundaries.py`、`tests/ui/test_main_window_state_ownership.py`、`tests/ui/test_import_boundaries.py`。涉及进程或打包路径时补 `tests/test_import_process.py`、`tests/test_import_packaging.py`、`tests/test_packaging_imports.py` |

## 6. D3 观察、回退和交接

用脚本在前台自动执行 I1、I4、P3–P8 并输出对照结论，系统文件对话框用测试替身。工程写入只针对临时副本。比较从选择文件到首次反馈、来源可用、取消到可再次打开的耗时，区分冷启动与已预热。大文件记录父子进程峰值和退出后的资源占用。必要时复用 scripts/probe_can_log_open.py、scripts/probe_format_open_speed.py，先检查参数并显式指定临时输出，不覆盖历史参照。

重复执行 A → B → 取消或关闭 → 再打开，记录每轮主进程和读取进程峰值、空闲内存及退出状态。待请求结束和延迟销毁完成后，检查旧 files 映射中的文件对象、准备结果和回调是否仍被不必要地持有。区分设计允许的预热读取器与未释放的旧会话。旧请求不得在新工程注册数据。

建议在独立候选上观察 3–5 个实际使用日，至少覆盖两轮独立启动、一次混合导入、一次中断后保存、一次完整工程往返。其他分支可继续开发，只有候选自身变化时才重验受影响场景。新旧工程副本分别留存。若疑似错绑或误覆盖，立即停止写入并保存路径和事件证据。按 D1 → C1 的逆序用独立差异或已授权的提交撤回相关改动，保留 C2、D2 的测试，使用新副本复验。禁止自动改写用户文件来“恢复”数据。

按总规格 §4.1 展示 C1 能否在无需真实选择窗口时重放一次冲突与取消，D1 能否只凭来源事实复现顺序变化和缺源。列出独立输入、减少的窗口依赖和仍需集成验证的提交点。C2、D2 只报告新增测试能检出的故障，不能计为生产代码解耦。交接附上 I1–I7、P1–P8 的状态、未恢复引用和原因、时间轴摘要、保存目标变化、资源趋势、平台证据及未验项。完成本波后停止。
