# 时频与阶次左侧勾选实施计划

2026-12-19 · 交叉评审修复及定向复验完成 · [定向验收与缺口](../verify/2026-12-19-heatmap-channel-tree-selection.md) · TraceLab v8.6.1 · 基线 `7aefe0af` · [交互规格与 A1–A19](../specs/2026-12-19-heatmap-channel-tree-selection-spec.md)

## 首轮实现后的交叉评审与修复

以下 R 编号仅对应本次交叉评审。原基线问题保留在下文。优先用真实主窗口复现，固定提交前后的配置、任务及结果。先验证全部 P1，再开始 P2。每组只修改对应职责，由协调者整合共享入口。

| 编号 | 修复和回归条件 | 验收 |
| --- | --- | --- |
| R-P1-1 | 阶次双窗格使用不同信号和转速，往返聚焦并捕获后，两侧 RPM 各自不变 | A5、A10 |
| R-P1-2 | 跨页对比右页聚焦，关闭无关第三文件后检查附件、勾选和区间，保存捕获不串页 | A11 |
| R-P1-3 | 原生 12 秒信号请求 2–15 秒时，单算、新建与已有页重算不得将交集报为成功。检查有效范围及混合任务 | A6、A12 |
| R-P1-4 | 原生结果绑定后刷新有效事实，使用信号时钟，缺少文件级 Fs 时无异常 | A6 |
| R-P1-5 | 等待中的阶次页只改自动色阶仍完成并保留显示设置，真实输入变化仍拦截 | A7、A15 |
| R-P1-6 | 信号和 RPM 采样率不同，切页、保存捕获及排队均保留信号 Fs | A5、A8 |
| R-P1-7 | 两区单算后立即关工程，旧回调不得写回缓存、进度和状态。检查取消关闭、空闲释放和多项任务 | A16 |
| R-P1-8 | 全不后再设置独立参数须保留原页。仅系统填入 Fs 可复用。勾选后无法完整转移的设置不得丢失 | A3、A4 |
| R-P2-1 | 无树草稿时单算只确认焦点区间，另一窗格的未启用草稿原样保留 | A5 |
| R-P2-2 | 勾选后新增窗格立即更新摘要、容量和目标，首次点击即可执行 | A3、A5、A9 |
| R-P2-3 | 已有页选择及范围确认前后核对会话、分析区和焦点身份。变更后零写入、零任务 | A7、A14 |
| R-P2-4 | 已配置阶次页无树草稿时，同 ID 替换 RPM 实例也须重新核对，手动模式独立 | A17 |
| R-P2-5 | 已有页的范围草稿签名失效时明确提示并拦截或重新确认，不静默退回全段 | A12、A14 |

**交叉复审补充**　已执行以下回归，并由其他模块的负责人复核。

- R-P1-4 延伸到局部常值信号。使用已显示结果绑定的区间计算健康信息，后续编辑不得改变原图事实。
- R-P2-1 仅忽略非焦点窗格未启用的草稿。已启用区间越界时，整页单算和单选换源均需在写入前停止，提示核对对应窗格。
- R-P2-4 在区间确认返回时复核整页输入，阶次任务完成时再次核对信号和转速实例。失效结果不得入缓存、绑定或绘图。兼容直接传入数据表的计算入口。

**当前入口**　工作树已将已有页操作移至 View 标签右键菜单的「批量重算 View…」。本轮复验从该菜单和主按钮进入，以下 T0–T6 保留首轮实施时的入口说明。

**收尾**　按 T6 合并相关专项与边界检查，交换模块只读复审。发现遗漏则修复并复测受影响路径。将本轮实测与此前平台证据分开记录，保留未验证项。

## 范围与评审依据

先修复写错窗格和 View 的问题，再统一选择、范围编辑、计算和反馈。保留单窗格单信号、既有数值算法、工程格式和分析区队列策略。共享代码的修复要验证其他工作区原有行为，不扩展为全局面板或调度系统改造。

下表记录基线评审证据。原入口和多通道计算两个专项文件当时合计 `38 passed`，额外探针发现以下缺口。P1-3 属于新交互与现有范围管理的冲突。RPM 使用受控来源替换，性能观察没有大文件耗时结论。各项均需重新建立可重复的验收证据。

| 编号 | 评审发现与修复目标 | 步骤 | 验收 |
| --- | --- | --- | --- |
| P1-1 | 焦点在第二窗格时关闭，X 被 Y 覆盖，阶次原 RPM 丢失。关闭只移除第二窗格 | T0 | A10 |
| P1-2 | 对侧持有焦点，移出文件改到活动标签，树与候选不一致。统一读写目标 | T0、T2 | A11 |
| P1-3 | 空页有 3 个候选但未提交来源时无法启用指定范围。补齐勾选后的编辑和预览 | T3 | A12 |
| P2-1 | 重算列表打开前先提交 1–3 s 草稿，取消后范围已改变。先选页再检查 | T4 | A14 |
| P2-2 | 关闭工程后旧窗口仍可见，旧任务覆盖“已关闭项目”。详情可重开，关闭工程后彻底解绑 | T4、T5 | A15、A16 |
| P2-3 | 两轮各取消 3 项，服务空闲后时频待处理记录由 3 增至 6。按任务清理 | T4 | A15 |
| P2-4 | 保持文件 ID 替换转速来源后，原通道不存在仍创建 2 页并全部跳过。提交前核实 RPM | T3、T4 | A17 |
| P2-5 | 新页窗格来源为 Y，参数仍记录模板 X。统一来源及兼容回显 | T1、T4 | A3、A8 |
| 性能风险 | 两项阶次任务在主线程构建 4 次，时频原生通道预检也可能读样本。区分预览和执行，测量后消除不必要的重复工作 | T3、T4、T6 | A19 |

按 T0 → T6 顺序实施。每步先补失败用例或确定性探针，再改对应代码。T0 可独立验证。T1–T5 一起交付，避免出现树已能勾选、计算仍读取旧下拉框的中间版本。以下未写目录的测试文件均位于 `tests/ui/`。

## T0 · 修复关闭窗格和跨页来源归属（A5、A10、A11）

1. **关闭第二窗格。** 沿 [关闭请求](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py#L1526) → [页面移除](../../../mf4_analyzer/ui/analysis_section_page.py#L1111) → [焦点变化](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py#L2400) 复现。原窗格仍存在时收齐其合法编辑，停止对即将移除目标的回写，清理该窗格的范围、固定结果和在途请求，再移除并显式回显第一窗格。禁止将已删除的旧索引截到 0 后捕获控件。结构变化期间只进行一次有效投射，不吞掉正常焦点切换。
2. **对侧加入和移出。** 对齐 [附件操作](../../../mf4_analyzer/ui/main_window/_channel_scope_mixin.py#L102)、[局部移出](../../../mf4_analyzer/ui/main_window/_channel_scope_mixin.py#L257)、[候选范围](../../../mf4_analyzer/ui/main_window/window.py#L3934) 和 [对比焦点](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py#L1006)。文件卡片、拖放、明确加入当前页及移出操作都用同一实际目标。确认前后校验身份，移出只撤销相应引用。不可把异步导入完成时碰巧获得焦点的页当作原发起页。全局关闭与普通新建的跟随偏好保持原规则。
3. 从真实标签栏信号和文件导航器信号进入。两个窗格使用不同信号、区间和 RPM，两个 View 分别设来源不同、部分重叠。覆盖取消移出、删除对侧、结束对比、关闭其他和同索引再建。对比前后来源、结果键、标注、区间、RPM、树及提示。接入 T1 后复测草稿。

**检查**　`test_analysis_multiview_integration.py`、`test_analysis_time_isolation.py`、`test_analysis_view_comparison_regressions.py`、`test_analysis_source_scope.py` 的相关用例。共享切换路径另查频谱及频响来源隔离。

## T1 · 隔离待选信号与当前图（A1、A2、A3、A5、A8、A10）

**先固定原图。** 在 [入口测试](../../../tests/ui/test_heatmap_multichannel_entry.py) 用真实窗口构造有结果和标注的 X、空窗格、双窗格和跨 View 对比。保存原来源、结果键、色阶、标注、区间、工程脏状态与任务数。覆盖 X → X/Y → Y → 空选、切走再返回、仅保存、换工程、同索引重建窗格。用真实事件验证勾选与结果彼此隔离，保留既有计算结果测试。

1. 由 [HeatmapMultichannelController](../../../mf4_analyzer/ui/main_window/heatmap_multichannel.py#L113) 管理临时勾选。在同一处初始化、更新、消费与清理。按分析区、稳定 View ID 和窗格实例定位，索引只用于查找，使用不会因对象地址重用而误认的实例标识。区分无草稿、明确空选、有序选择和来源失效待核对。首次勾选前记录空页复用所需的初始配置依据，提交时复核。仅持有复合身份及必要版本信息，不持有数组、控件或旧 View 强引用。
2. 读取焦点统一走 `template_state`、`_analysis_state_for_dispatch`、`_dispatch_focus_index`。无草稿从当前 pane 的已提交信号投射，禁止从其他模式的树或候选第一项补选。选回原信号可结束未提交草稿。成功提交只消费本次快照，发布前失败和取消保留草稿。
3. 检查 [_capture_active_analysis_view](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py#L1821)、[_capture_analysis_sources](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py#L3704)、[参数捕获](../../../mf4_analyzer/ui/analysis_view_bridge.py#L45)、[阶次参数修改](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py#L2051)。普通捕获只读已提交信号，RPM 和参数仍按原约定更新。避免清空下拉框后把原来源改为空，或经时频 `display_params()["signal"]` 把待选项带入保存、恢复、预设或新目标。修复 [目标参数复制](../../../mf4_analyzer/ui/main_window/heatmap_targets.py#L262) 携带模板信号的问题。以窗格来源为准，旧工程中冲突的参数不反向覆盖来源。兼容字段若保留，创建、复制、切页、请求快照和重开后都要与目标一致。
4. 在关闭、清空、项目替换、窗格移除及来源变化的已有生命周期中释放或校验草稿。两项失去一项时保留可见警示，明确要求用户重新勾选或清空后再提交。覆盖移出、全局关闭、编辑通道、同名重新载入、重排及保存重开。

**通过条件**　仅勾选前后的原图快照一致，切页和重开无计算。主动编辑参数或 RPM 仍可独立保存。用 `test_project_dirty_guard.py`、`test_multichannel_project_roundtrip.py`、`test_analysis_project_explicit_compute.py` 相关用例核对。

## T2 · 接入左侧树与焦点恢复（A1、A2、A5、A7、A11、A13）

1. 在 [通道树角色](../../../mf4_analyzer/ui/widgets/channel_tree.py#L2537) 增加热图勾选角色。复用频谱复选框几何、键鼠、父节点、过滤及批量勾选，保留热图移出列。检查行重建、候选资格、文件附加范围、键盘焦点和全不清空隐藏项。沿用 [FileNavigator](../../../mf4_analyzer/ui/file_navigator.py#L1340) 转发，蓝色高亮不改变草稿。
2. 在 [模式切换](../../../mf4_analyzer/ui/main_window/window.py#L2398) 和 [_ch_changed](../../../mf4_analyzer/ui/main_window/window.py#L4158) 显式处理两个热图区。读取 `get_checked_channels()` 的完整有序列表，去掉颜色后交给 T1。禁止落入时域重绘或频谱提交、预览、工程置脏分支。程序化回显不发用户选择事件。
3. 在 [_project_analysis_attachments](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py#L2364)、[_apply_analysis_sources](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py#L3779) 与 [候选刷新](../../../mf4_analyzer/ui/main_window/window.py#L3990) 统一顺序。先设置焦点来源范围，再按 T1 回显勾选，最后刷新摘要和操作状态。覆盖同页聚焦、跨页对比、模式切换和工程恢复。保留频响候选角色与独立 RPM 候选。非当前区刷新不得写共享树。
4. 复用 `source_infos` 的逻辑来源和信号范围，按身份核对树和可计算集合。筛选外计数以完整勾选和筛选匹配集合计算，不能把临时不可见行排除出提交。仅元数据预览，大量全选且已超额时先显示数量和缺额，不为每项构建新 View 或读取样本。

**通过条件**　从真实树操作到草稿可追踪，切换五区无串选或误计算。扩展 `test_channel_widget.py`、`test_file_navigator.py`、`test_analysis_scope_and_xframe.py`，保留频谱、时域、频响断言。

## T3 · 待计算目标的范围、RPM 与参数预览（A2、A6、A7、A12、A13、A17、A19）

1. **先验证能编辑，再验证能提交。** 现有 [范围来源](../../../mf4_analyzer/ui/main_window/analysis_context.py#L272)、[启用指定范围](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py#L3436) 和 [计算快照](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py#L2908) 依赖已提交窗格。增加显式待选目标输入，覆盖空页首次启用、编辑、确认、切页恢复与取消全过程。不得先改写 pane 再回滚。原生时钟预览不能直接调用会读取样本的时间数组路径。
2. 在 T1 草稿中关联待选范围与来源版本，沿用 [物理秒范围校验](../../../mf4_analyzer/ui/main_window/analysis_time_range.py#L169)。目标改变时保留明确输入并重验，清空时恢复原页意图。复用 [只确认不写回的流程](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py#L3163)，在所有目标检查完毕前不提交。禁止把空窗格跳过后静默改算全段。
3. 审查 [时频 NFFT 预览](../../../mf4_analyzer/ui/main_window/_fft_time_mixin.py#L306)、[阶次转数预览](../../../mf4_analyzer/ui/main_window/_order_mixin.py#L254)、Fs、加权、单位、自动 dB 参考和有效事实的读取者。勾选路径只用已有元数据，明确标记暂不可得的值。单选与多选都不把下一次计算的数值写上旧图。
4. 在 [模板创建](../../../mf4_analyzer/ui/main_window/heatmap_multichannel.py#L220)、[RPM 校验](../../../mf4_analyzer/ui/main_window/heatmap_targets.py#L230)、[提交前比对](../../../mf4_analyzer/ui/main_window/heatmap_targets.py#L375) 和已有页检查中核对 RPM 的 `(fid, channel)`、附加范围、实际通道存在性、来源实例和可得的时间轴版本。即使同名同 ID，实例更换也需重新核对。手动模式只检查有效手动值，不携带原转速通道。

**检查**　扩展 `test_analysis_time_range_intent.py`、`test_analysis_time_range_confirm.py` 和 `test_heatmap_multichannel_views.py`。覆盖未按回车的编辑、空页、长换短、混合时钟、失效剩一项、RPM 缺失或替换、手动模式。对读取样本和派发任务的入口计数。

## T4 · 计算分发、发布与生命周期（A2–A8、A13–A17、A19）

### T4.1 · 三条提交路径

在 [阶次按钮](../../../mf4_analyzer/ui/main_window/window.py#L1575)、[时频按钮](../../../mf4_analyzer/ui/main_window/window.py#L1766) 和 [显式重算](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py#L3975) 核对调用方。主按钮与等效显式操作只分发一次。后台恢复、已有页重算及按 ID 计算不读取左侧草稿。

1. **公共检查。** 刷新编辑器、冻结工程会话、分析区、焦点 View 与窗格、选项顺序、数据及 RPM 实例、参数、范围、复用资格和容量。确认返回和提交前复核。零选、失效、重复点击、忙碌或快照已变时不写入，刷新提示。提交保护覆盖同步命中和延迟激活期间。
2. **单选。** 确认后一次提交焦点窗格的来源与范围，同步自动参考、色阶失效和工程状态。复用 [时频](../../../mf4_analyzer/ui/main_window/_fft_time_mixin.py#L420) 和 [阶次](../../../mf4_analyzer/ui/main_window/_order_mixin.py#L509) 单页执行。双窗格只读取另一窗格的已提交意图，不消费其草稿，不二次确认或从旧控件回写。
3. **多选。** 扩展 [目标规划](../../../mf4_analyzer/ui/main_window/heatmap_targets.py#L285)、[提交复核](../../../mf4_analyzer/ui/main_window/heatmap_multichannel.py#L303) 和 [发布](../../../mf4_analyzer/ui/main_window/heatmap_multichannel.py#L335)。按 T4.2 一次发布后再登记全部目标、派发和反馈。只清理原发起者本次草稿，不清理可能已切换到的新焦点。
4. **计算已有 View…。** 移走 [_open_existing](../../../mf4_analyzer/ui/main_window/heatmap_multichannel.py#L429) 在选择前调用的 [写入式范围确认](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py#L3117)。[列表规划](../../../mf4_analyzer/ui/main_window/heatmap_targets.py#L444) 只读，未决区间可提示待确认，不影响其他合格页。用户提交所选 ID 后，重新校验单窗格、信号、RPM、来源实例、区间与参数。只暂存所选页需要的确认决定，全部通过再统一写入并调用 [compute_targets](../../../mf4_analyzer/ui/main_window/heatmap_multichannel.py#L544)。取消、变为双窗格、删除或身份失效时零写入、零派发。不得直接取第一个窗格继续算。

### T4.2 · 空页复用与一次发布

- 依据规格 S5，在 [View 配置](../../../mf4_analyzer/ui/analysis_view_state.py#L719) 与 [窗格状态](../../../mf4_analyzer/ui/analysis_view_state.py#L472) 外核对对比关系、总览引用及在途任务。记录本轮勾选前的状态，区分系统默认值、仅附加文件、本轮模板输入和已有用户配置。不能只判断没有图、参数字典为空或名称形似默认值。资格不明保留原页。
- 规划中分开记录有序计算目标、复用 ID、实际新增 ID。N 项时新增量为 N 减复用数。预览、超额提示、提交复核、命名、返回值、进度总数及首项激活均用对应数量。进度和派发必须含复用首项，不能只遍历新增 ID。
- [append_states_atomic](../../../mf4_analyzer/ui/view_state.py#L701) 目前只追加。保留原调用契约，在 ViewManager 内支持校验完成后一次完成首项更新和其余追加。先构造独立候选，检查版本、ID、容量和全部状态，拒绝时原页与列表无变化。成功仅发一次列表变化，通知时整组已就绪。复用保留 S5 规定的身份与附件，更新窗格绑定并使旧回调失效。当前索引相同也显式刷新一次，避免依赖不会发生的 active_changed。
- 普通新增走 [安全激活](../../../mf4_analyzer/ui/main_window/heatmap_multichannel.py#L361)。检查会话、分析区、原焦点和待激活请求，跨区任务互不覆盖。用户主动切页、换焦点、关页或关工程后放弃该次激活。

### T4.3 · 准备、结算与释放

- 分开测量 [时频预检](../../../mf4_analyzer/ui/main_window/_fft_time_mixin.py#L204)、[阶次预检](../../../mf4_analyzer/ui/main_window/_order_mixin.py#L658) 和 [阶次队首准备](../../../mf4_analyzer/ui/main_window/_order_mixin.py#L636)。先提供可见反馈和取消能力。优先使用廉价元数据，需样本的昂贵工作按项延迟，保留自动 NFFT、实际缓存键、RPM 对齐、峰值预算与逐值等价。避免主线程连续为整批读取和对齐后再逐项重复。不得让等待队列持有全量数组。
- 让 [时频协调器](../../../mf4_analyzer/ui/main_window/fft_time_coordinator.py#L78) 处理 [服务取消结算](../../../mf4_analyzer/ui/analysis_jobs.py#L511)。按任务 ID 与代次移除对应 pending，覆盖排队项、执行项和关闭单个目标。完成、失败、跳过、取消、失效各结算一次，保留已完成绑定。检查同步拒绝导致批次登记晚于结算的情况，不遗留批次记录。等待线程退出后再验证余量和释放。
- 在 [会话失效](../../../mf4_analyzer/ui/main_window/_project_io_mixin.py#L4090)、[清空工作区](../../../mf4_analyzer/ui/main_window/_project_io_mixin.py#L2781) 与替换工程路径统一结束旧会话。先撤销旧回调的界面写入权限，再取消对应任务，清理延迟激活、草稿、运行记录、批次、原因、名称、详情和进度绑定。处理零文件、保留 ID 的重置及旧线程迟到。用户取消关闭时不得提前清理。

**检查**　扩展 `test_view_manager.py`、`test_heatmap_multichannel_entry.py`、`test_heatmap_multichannel_views.py`，检查复用、容量边界、原子拒绝、重算取消、缓存命中和逐值等价。用 `test_fft_time_coordinator.py`、`test_analysis_jobs.py`、`test_analysis_run_ledger.py`、`test_multichannel_project_roundtrip.py` 验证两轮取消、关工程、同 ID 重开与迟到回调。断言服务空闲、对应 pending 和预留归零，并检查其他运行未被取消。

## T5 · 面板、计算入口与状态栏（A1、A3、A4、A9、A13、A15、A16、A18）

1. [时频](../../../mf4_analyzer/ui/inspector_sections/contextual_fft_time.py#L152) 与 [阶次](../../../mf4_analyzer/ui/inspector_sections/contextual_order.py#L103) 共用只读摘要和按钮行。保留时间、采样、参数、预设与 RPM 控件。摘要常驻一行，详情按需展开并限高。紧邻按钮显示更新、换源、新建或复用及实际页数。手动减为 1 项时立即展示替换目标。原图有效事实与待选信息分开。单选预览不得经 `signal_changed` 触发已提交来源变更。多选不将第一项的 Fs 或单位套用到所有目标。
2. 改造 [原菜单组件](../../../mf4_analyzer/ui/inspector_sections/heatmap_multi_menu.py#L26) 与 [Inspector 转发](../../../mf4_analyzer/ui/inspector.py#L302)。保持 `btn_compute`、`btn_ot` 主操作语义，移除“存在候选即可计算”的启用逻辑。组合行总宽与其他分析区一致。复用菜单工厂和现有主题，箭头可独立聚焦并在主操作禁用时打开，Esc 只关闭菜单。
3. 保留 [两侧面板机制](../../../mf4_analyzer/ui/side_panels.py#L336)。新菜单与摘要详情必须归属正确面板，悬停收起和重新挂载时不提交、不丢勾选、不重复接线。检查 [Inspector 布局](../../../mf4_analyzer/ui/inspector.py#L346) 的滚动范围、共享时间控件和首帧几何。
4. 复用 [底部进度组件](../../../mf4_analyzer/ui/main_window/window.py#L830) 和 [取消按钮](../../../mf4_analyzer/ui/compute_progress.py#L258)。核对 [导入取消接线](../../../mf4_analyzer/ui/main_window/_project_io_mixin.py#L711)，确保一次点击只调用当前可见任务的取消操作。导入或恢复占用进度位置时保留原优先级，在所属区计算按钮旁显示本轮详情入口，允许从详情取消。切区不串用进度令牌。
5. 修改 [_after_dispatch](../../../mf4_analyzer/ui/main_window/heatmap_multichannel.py#L486) 与完成提示。主路径显示进度、查看详情和取消，普通提交及成功不自动打开详情。用本区本轮身份打开或恢复 [状态窗口](../../../mf4_analyzer/ui/dialogs/heatmap_targets.py#L461)，关闭窗口不中断任务。旧窗口及信号不能按“最近一轮”误取消新任务。结束时解除信号和定时器，缓存的 Qt 对象在 `destroyed` 时清空，复用前检查 `sip.isdeleted()`。
6. 全仓查找 `combo_sig`、`current_signal`、`set_signal_candidates`、`btn_multi`、`MULTI_NEW`、`NEW_ACTION_TEXT`、`HeatmapNewTargetsDialog`、`_open_new` 与旧文案，逐个区分热图、频谱及其他调用方。迁移有效消费者和脚本，保留必要兼容接口。移除只服务旧入口的控件、信号和分支。[对话框模块](../../../mf4_analyzer/ui/dialogs/heatmap_targets.py) 仍承载已有页窗口及运行状态，不能整文件删除。
7. 迁移原弹窗筛选、取消、列宽和容量测试到真实树、摘要及组合行，保留已有页窗口用例，替换默认弹出状态窗的旧断言，补上主动打开、关闭、重开和取消。更新 `mf4_analyzer/ui/hints.py`、`mf4_analyzer/ui/quickref.py`、`mf4_analyzer/help/ffttime-guide.html`、`mf4_analyzer/help/order-analysis-guide.html`、[用户指南](../user-guide/user-guide.html) 中的单选、多选、分屏、重算、空页复用、运行状态及示意图。核对主帮助与截图生成脚本，按实际引用同步。保留历史规格、验收记录和发行历史。

**通过条件**　`test_inspector.py` 覆盖组合行宽、数量文本、禁用态与触发次数。用 `test_side_panel_interaction.py`、`test_compute_progress.py`、`test_compute_progress_integration.py`、`test_import_coordinator.py` 相关用例检查悬停和取消归属。同步 `test_quickref.py`、`test_hints.py`、`tests/test_help_content.py` 及实际受影响的帮助检查。当前用户可达路径均不再引导进入旧选择窗口。

## T6 · 集成验收与交付（A1–A19）

- **按风险分组运行。** 开发阶段按步骤选用例，稳定后合并受影响的用例，复用未变化的结果。以下示例只覆盖主路径，其余按 T0–T5 的变更与风险选取。

  ```bash
  TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. \
    .venv/bin/python -m pytest -q \
    tests/ui/test_heatmap_multichannel_entry.py \
    tests/ui/test_heatmap_multichannel_views.py \
    tests/ui/test_multichannel_project_roundtrip.py \
    tests/ui/test_analysis_project_explicit_compute.py
  ```

- **边界。** 聚焦 `test_analysis_view_comparison.py`、`test_section_page_transition.py`、`test_heatmap_color_state_integration.py`、`test_frf_inspector_outputs.py` 涉及的切页、回显和颜色用例。运行 `test_main_window_state_ownership.py`、`test_import_boundaries.py`、`test_no_lambda_signal_connections.py`、`test_menu_button_contract.py`、`tests/ui_kit/test_qss_border_shorthand.py`。若变更导入或打包入口，加跑 `tests/test_packaging_imports.py`。不以放宽现有检查通过验收。
- **真实界面。** 在前台 macOS Cocoa 和新构建的 Windows Full、Lite 分别记录。用浅色与 Graphite、窄窗和常规窗、Windows 不同缩放，复现规格示例、A9 和 A18。量取复选框、文本、组合按钮总宽和箭头点击区，检查实际像素、键盘访问、菜单圆角、切页闪烁、长名称截断及详情滚动。比较 0、1、3、复用空页、超额时的画面，检查原图未被勾选清空。离屏结果与各平台证据分列，未运行标为未验证。
- **性能与取消（A19）。** 用同一设备、数据和参数比较基线与改后版本。覆盖普通文件、原生独立时钟、跨来源 RPM，分别测 1、3、接近容量上限的通道数、超额全选和缓存命中。统计勾选到摘要更新、点击到首次可见反馈、首项开始及首图可用时间、GUI 事件最大间隔、各来源读取次数与字节数、峰值内存、取消到空闲耗时和释放后在途预留。区分预检、队首准备和实际计算。记录必要重复读取的原因，不以保存整批数组换取次数下降。勾选读样本、全量同步准备后才有反馈、取消残留或跨区误取消均不通过。大文件数据不足时明确保留未验证项。
- **交付。** 按 A1–A19 在 `docs/analyzer/verify/` 记录实测版本、命令、结果和缺口，运行 `git diff --check`。仅保留必要证据，临时截图置于 `.state/`。若发现误换源、错误覆盖、取消残留、跨工程回写或重开触发计算，暂停交付并修复对应状态路径。如需回退新入口，树角色、选择状态与入口一起恢复，保留独立验证过的归属与清理修复。已生成的普通 View 仍按原格式读取。
