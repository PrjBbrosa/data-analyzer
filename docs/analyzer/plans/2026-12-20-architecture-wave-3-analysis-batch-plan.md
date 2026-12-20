# 第三波实施计划 · 分析页面调度与批处理复评

2026-12-20 · 基线 `a5ffd7ec` · [总规格](../specs/2026-12-20-architecture-optimization-spec.md)阶段 E、F · [前两波收尾](../verify/2026-12-20-architecture-waves-1-2-followup.md)

**本次已完成 E0、E1 的挂载判断、E2 的缓存测试和 F0 复评。** [执行记录](../verify/2026-12-20-architecture-wave-3.md)列出定向结果和 E4 观察缺口。E3 保留现状，F1 暂缓。下文未选场景供今后复评。

- 前两波 R1–R5 已修复。实际使用观察仍未完成。R3 的延迟激活已有保护。用并排右侧存在未提交输入时切区再返回的场景，检查已挂载布局和必须重建布局的差异。收益以脱离主窗口复现错绑为准，无法缩小依赖则停止外提。
- [首次 FFT 长绘制](../verify/2026-12-20-fft-preview-paint.md)已定位至预览行，Windows 11 VM 源码单帧由 975–1,226 ms 降至 183–342 ms。此前 Full/Lite 只覆盖收尾候选的切页，不能替代新版验收。[退出异常](../verify/2026-12-20-windows-time-return-paint.md#L50)的原因仍未确定。这些缺口保留在平台观察项，不扩大本次代码范围。
- 三个 agent 并行做 E0 切换轨迹、E2 缓存反例、F0 导航和复评，分别只写各自测试或文档。协调者负责 E1、测试路由、集成和交接。E1 改动前先在原版冻结恢复路径，修改后重放同一轨迹。每项保留独立差异。只在稳定候选上集中运行受影响的边界和默认随机、往返组合。

### 开工条件说明

本计划的上一版列有四条准入条件，要求同时满足才重新评估 E。**本次开工时没有全部满足**，本次改写计划时也没有说明，现补记如下。

| 原准入条件 | 开工时状态 |
|---|---|
| 并排切换的未结项有结论 | 部分满足。首次 FFT 长绘制已定位并修复，Windows 退出异常的原因未确定，新 Full/Lite 实包未验 |
| 前两波完成观察，协作模块写入检查可运行 | 部分满足。检查可运行，实际使用观察未完成 |
| 能举出至少一个因分析页职责混杂而难以定位或反复出现的缺陷 | 不满足。E1 的错绑为人为构造，没有现场案例 |
| 重新核对入口、成员数和行号，更新计划并经用户确认 | 入口与行号已更新。本文未留下用户确认记录 |

因此本次范围限于一处等价的判断提取和测试，不作为后续切片的先例。继续 E1 其余部分、E3 或 F1 前，仍须满足以上四条。

## 1. 切片顺序

| 单元 | 预期收益 | 回归风险 | 放行信号 |
|---|---|---|---|
| E0 记录操作轨迹 | 分辨切换、重绘、计算和结果提交 | 只看最终图，漏掉中途重复计算或旧画面 | 能按原 View 和请求追查动作 |
| E1 已挂载比较的恢复判断 | 单测两侧的绑定是否完整 | 焦点错绑、草稿丢失、信号重入 | 比较双方参数和工程往返一致 |
| E2 缓存与显示，只补测试 | 能独立判断某结果能否在某窗格显示 | 草稿借用缓存、旧图闪回、锁定条目泄漏 | 定向场景通过，显示过程无额外计算 |
| E3 暂缓，仅复核现有测试 | 迟到、失败、取消行为可重放 | 结果串页、进度被清、状态复活 | 单任务与任务组分别验证终态 |
| E4 观察 | 验证连续切换和真实前台响应 | 离屏通过仍有可见回归 | 通过前台场景，平台证据单列 |
| F0 目录与批处理复评 | 判断再拆分是否有独立收益 | 低价值迁移影响打包 | 给出做或暂缓的依据 |
| F1 暂缓 | 独立重放预检失败，保持输出流程单一 | 提前写盘、错误续跑、重复报告 | 预检、事件、内容和取消对照全通过 |

## 2. E0 对照入口与状态归属

执行前读取实际代码，特别核对并排切换、View 数量、缓存驻留与快速恢复。chart_stack/section_display.py 负责整页显示，fft_reveal.py、time_reveal.py、reveal_source.py 和 _state_holders.py 的 HeatmapRevealBook 负责判断画面能否复用，优先让它们承担对应规则，不复制其状态。

| 决策 | 当前需追踪的入口 | 保留的边界 |
|---|---|---|
| 切换到某分析页 | window.py 的 _on_mode_changed → _mount_section → _apply_active_analysis_context，另有 _finish_fft_entry → _enter_fft_mode 和标签激活 _on_analysis_view_switched | 分区进入、View 切换、同页焦点变化分别记录 |
| 提交及恢复 | _capture_active_analysis_view、analysis_comparison.py、analysis_context.py、ui/analysis_view_bridge.py | 旧编辑器验证归旧对象，目标参数、附属文件和活动窗格归目标对象 |
| 结果显示 | _render_analysis_view_from_cache、_render_bound_analysis_panes、[analysis_result_state.py](../../../mf4_analyzer/ui/analysis_result_state.py) | 请求快照、已接受绑定、共享缓存和画面复用分开判定 |
| 异步任务 | ui/analysis_jobs.py、ui/analysis_run_ledger.py、fft_time_coordinator.py、frf_coordinator.py | 调度、任务组及有效性核对仍各有责任方 |
| 存储和失效 | _store_analysis_result、AnalysisPinBook、现有各区缓存、会话清理 | 单一路径写入、按原归属固定缓存、通知 UltraView |

基线按函数物理行和直接访问的不同 self 成员计。window.py 的 _on_mode_changed 在 2240（62 行、11 项），_mount_section 在 2303（70、17），_finish_fft_entry 在 2374。_analysis_mixin.py 的 _capture_active_analysis_view 在 1741（33、15），_on_analysis_view_switched 在 2204（97、19），_apply_active_analysis_context 在 2326（30、8），_render_bound_analysis_panes 在 4446（76、22）。

- [x] E0 选择包含同名通道的两个不同来源，分别建立 View，右侧获得焦点后切出、返回。记录离开编辑器、目标对象和窗格、比较投影、完整恢复、任务提交与队列排空后的状态。通过打断一处绑定让两条路径可区分。沿用现有延迟激活、内部分屏及工程往返测试。轨迹只存在于测试进程。
- [x] 核对 UltraView 跳转被打断、管理器直接激活与用户点标签的差异。FFT 延迟回调继续检查代次、目标对象和关闭状态。控件同步不能代替首帧可见。

## 3. E1 仅提取双侧挂载匹配判断

- [x] 保留 _apply_active_analysis_context 的进入条件和两个恢复出口。由 AnalysisComparisonDisplay.matches_mounted 校验当前主从关系、两侧窗格数、每个位置绑定的实际画布。页面提供已存在的卡片，不创建控件，不向协作者传窗口，不缓存第二份映射。
- [x] 主窗口验证匹配时跳过完整投影、丢失绑定后完整恢复。独立测试验证替换画布、错序、数量不一致或 Qt 对象失效时拒绝快速恢复。两条路径均不得提交计算或覆盖对方参数。
- [x] 捕获、dirty 和信号保护、联动、目标投影、_restore_remembered_comparison、FFT 延迟呈现留在现有入口。禁止顺带改动调度、画质、计时、工程格式和缓存键。单独回退时一并恢复调用点与比较方法。

## 4. E2、E3 分开验证

### E2 只补缓存恢复和画面复用测试

- [x] S4–S5 验证 FFT 副本的首次空态、显式接受缓存、逐一删除和清理。用两项故障注入确认测试能抓住借图和固定项泄漏。

以下条目为扩展时的检查清单。

- [ ] 生产代码保留在 _render_bound_analysis_panes 和现有协作者中。选择一个分区和窗格，用测试对照已绑定来源、键、结果、显示参数及实际画布，覆盖普通、比较和热图颜色事务。保持原画布 API，不新增显示决策模块。
- [ ] 继续区分“曾经算过”“结果仍在缓存”“该窗格已经接受”“画面仍可复用”。共享缓存命中不能为未计算窗格建立绑定。草稿修改不能替代已接受来源。已有结果过期、缺失或被驱逐时保持对应原提示与空态。
- [ ] 显示编辑只刷新可用结果。沿用 snapshot_request、mark_pending、bind_result 的请求版本规则。不要重新生成一套计算键或把图例、焦点等纯显示变化加入任务有效性判断。
- [ ] 保留 _store_analysis_result 的写入、固定缓存和通知顺序。检查删除、复制、比较退出、关闭文件和会话结束的对应释放。不能将缓存固定与用户固定游标共用状态。
- [ ] 用负例证明测试可捕获未计算窗格借用缓存、过期请求覆盖和固定项未释放。若未来出现多处重复判断或实际缺陷，先列出最小复现、拟减少的依赖和独立收益，再单独评估是否修改生产代码。E2 本轮不包含提取。

### E3 暂缓，以下约束供复评

本次用现有 S8 测试核对 _frf_request_in_flight、FrfCoordinator.pending_request 与进度归属。仅有代码相似不能启动迁移。

- [ ] 从 FftTimeCoordinator、FrfCoordinator、阶次和频谱实际完成入口追到任务账本、结果存储及界面反馈。核对单任务、分组任务、尚未开始的任务和已取消任务。先验证 S6–S9。
- [ ] 仅当两个入口确实重复同一有效性判断，且失败、取消、部分成功和重试语义完全相同时，将该判断交还已有责任方。否则保留各区差异，明确接口，不统一重写队列。
- [ ] 已切走但仍有效的任务可按原契约更新原 View，不触碰当前画布和状态栏。已过期请求不得替换有效绑定，按原规则释放无用固定项。已关闭工程的旧任务不得复活结果、进度或状态。只清理本任务持有的资源。
- [ ] 保持时频和阶次按信号建 View、频响按输入和有序输出组处理的差异。不要将输入输出对简化为单一来源，不改变单对失败、组取消及部分结果策略。

### 操作矩阵

| 编号 | 操作 | 判定 |
|---|---|---|
| S1 | 在比较右侧输入参考值不回车，切左侧或直接保存重开。再试非法值和自动转手动 | 合法值仅写离开对象，无效值保留原校验及上次有效值，延迟刷新不写新焦点 |
| S2 | 删除有焦点的第二窗格，再原位新建，重排标签、关闭对方及部分文件 | 幸存窗格的来源、范围、RPM、草稿和标记不变，无旧回调写回 |
| S3 | 单栏、内部分屏、跨 View 并排之间切换，按各管理器上限和溢出场景操作 | 目标标签、指示器、联动、面板和画布一致，无错页或分侧残留 |
| S4 | 已计算 A、未计算 B 使用相同参数。改草稿、切回、取消、重开工程 | B 不借用 A 的结果。单纯切页、显示编辑与工程恢复的计算提交增量为 0 |
| S5 | 复制已计算 View，在副本显式计算，再逐一删除并尝试清理缓存 | 副本初始只继承意图，显式接受结果后才能共享缓存。仍有绑定时保留结果，最后一项释放后可清理 |
| S6 | 热图第二项排队时分别改配色、真实计算参数、来源版本 | 纯显示变动不误杀，过期输入不被当作新请求，检查队首实际使用的数据 |
| S7 | 计算中切到另一页、删除发起 View、取消关闭、确认关闭工程，分别注入迟到完成和失败 | 区分有效隐藏目标与退役会话，旧状态不覆盖新状态，排空后任务数与令牌符合预期 |
| S8 | 频响一个输入三个输出，故意乱序完成、单对失败、整组取消、再算。单输出与多输出重复点击，换焦点后取消 | 同窗格有效请求不重提，强制重算、换源、输出重排及部分失败可重试。取消归显示的任务组。选择顺序、输出身份、图例、游标、错误项及终态符合基线 |
| S9 | 时频、阶次多通道计算中切页，修改一页后再打开其他页 | 逐 View 保持绑定、独立时间范围和颜色，任务进度只收尾一次 |

## 5. E4 定向验证与真实观察

按[总规格](../specs/2026-12-20-architecture-optimization-spec.md) §6.1 分层选测。E0–E2 按实际改动运行相关节点和边界，E3 仅复核 S8 已有用例。独立的 F0 只核查资料与引用，F1 若获安排则按第 6 节验证。

| 范围 | 现有测试 |
|---|---|
| 状态边界与波末组合 | 触及状态写入时运行 `tests/ui/test_main_window_state_ownership.py` 和第一波协作模块检查。分析页集成后按影响运行 `tests/ui/test_analysis_random_operations.py`、`tests/ui/test_view_interaction_roundtrip.py` 默认用例。任务生命周期或跨页状态发生变化时提前扩大对应场景覆盖 |
| 并排切换 | `tests/ui/test_side_by_side_section_switch.py`、`tests/ui/test_comparison_section_reveal.py`、`tests/ui/test_frf_section_reveal.py`、`tests/ui/test_discrete_quality_hold.py`、`tests/ui/test_section_page_transition.py` |
| S1–S3 | `tests/ui/test_view_activation_timing.py`、`tests/ui/test_analysis_view_comparison.py`、`tests/ui/test_analysis_comparison_display.py`、`tests/ui/test_ultraview_mode_integration.py`、`tests/ui/test_analysis_comparison_state_contract.py`、`tests/ui/test_analysis_view_capture_gate.py`、`tests/ui/test_heatmap_focus_ownership.py`、`tests/ui/test_analysis_view_comparison_regressions.py` |
| S4–S5 | `tests/ui/test_analysis_result_state.py`、`tests/ui/test_analysis_view_cache_residency.py`、`tests/ui/test_frf_explicit_result_contract.py`、`tests/ui/test_analysis_project_explicit_compute.py` |
| S6–S9 | `tests/ui/test_analysis_jobs.py`、`tests/ui/test_heatmap_order_queue.py`、`tests/ui/test_heatmap_run_lifecycle.py`、`tests/ui/test_fft_time_coordinator.py`、`tests/ui/test_frf_coordinator.py`、`tests/ui/test_frf_multichannel.py` |
| 跨边界 | `tests/ui/test_main_window_state_ownership.py`、`tests/ui/test_import_boundaries.py`、`tests/ui/test_no_lambda_signal_connections.py`。涉及画布时加 `tests/ui/test_pg_canvas_backref_invariants.py`、`tests/ui/test_pg_line_canvas.py`、`tests/ui/test_frf_canvas.py` 相应节点 |

- [x] 本次按 S1–S3 选择比较编辑提交、直接返回、失配重建、延迟激活和工程往返。S4–S5 选对应缓存反例，S8 复用在途请求测试。S6、S7、S9 全矩阵留给异步改动。检查路由、状态归属、导入和信号边界。
- [x] 用真实 Cocoa 主窗口比较两条返回路径、画布内容与计算次数。单独画布的 analysis-frames 和 spectrum-switch 只作绘制诊断。未覆盖的前台连续帧、Windows 新包、真实工程和 3–5 个实际使用日观察单列。仅报告实际验证范围。
- [x] 按总规格 §4.1 对照 E1 的依赖、可单独复现的错绑和 E2 新能捕获的错误。没有新增缓存、定时器或持久状态。出现串页或额外计算时停止扩展，先撤回 E1，保留有效测试。

## 6. F0 复评与 F1 可选实施

### F0 复评完成

- [x] [维护导航](../maintenance.md)补入频响估算、代表图和正式运行的调用路径。核对时间轴失败反例与预检先于预留的测试。
- [x] 预览和正式运行已共用 prepare_frf_task，未发现重写两处预检规则或必须批量写盘才能定位的问题。F1 暂缓，未改批处理，未做批处理运行验收。保留现有包和根目录。

### F1 暂缓，以下为重新启动时的边界

- [ ] 从 [BatchRunner._run_frf](../../../mf4_analyzer/batch.py#L2807) 选取元数据计划到任务预检结果之间可独立验证的一段。复用 batch_frf.py、batch_compute.prepare_frf_task 和现有身份构造。先用两个来源、三个输出、部分缺通道、无效时间轴及取消样例冻结顺序。
- [ ] 只有现有模块不适合时才新增 batch_frf_preflight.py。输入为当前计划、必要的来源解析和取消检查，输出为有序任务及逐项预检结果。保持惰性读取、生命周期和错误分类。禁止引入 UI、重复加载、写入预设或在预检阶段预留输出。
- [ ] 维持所有候选完成必要预检后才进入预留的顺序。_RunReporter 仍为模块私有的唯一进度和记录出口。保留 batch_output 的发布机制、续跑身份、重试范围和可选渲染器错误策略。暂不拆 _run_impl、_run_one 或分组渲染。

| 编号 | 验证场景 | 通过条件 |
|---|---|---|
| F1a | 最后一项预检失败、预检中取消 | 预检结束前无输出预留或任务产物，失败项无伪成功，其他项按原策略处理 |
| F1b | 正常、部分失败、分组图、数据与图像分别启用 | 对照有序任务、状态、事件序列、清单与产物集合，逐任务不重复记录 |
| F1c | 预留后取消、同名文件竞争、渲染器缺失与内部异常 | 释放本次预留，不覆盖已有输出。允许的降级可见，内部异常不被吞掉 |
| F1d | 完整续跑、篡改一份测试副本、失败重试、分组缺图 | 命中项不重复计算，失效项按规则补做，健康文件不被改写 |

先跑 `tests/test_batch_frf_pairing.py`、`tests/test_batch_frf_export.py`、`tests/test_batch_run_reporter.py`。在 `tests/test_batch_runner.py` 中按 `-k 'batch_frf and (preflight or cancellation or resume or group)'` 选择节点。按实际影响补 `tests/test_batch_manifest.py`、`tests/test_batch_output.py`、`tests/test_batch_render_import_boundary.py`、`tests/test_batch_render_qt_frf.py`。

用隔离临时目录跑一轮真实批量工作并重试。CSV 核对列序、单位、数值及确定性字节，XLSX 核对工作表和单元格，图片在同平台同字体下核对尺寸、图例、曲线与像素差异。仅忽略明确的非业务时间戳与临时路径。对照基线外再用已知输入验证方向、频率和增益，避免两条路径共享同一错误。F1 有差异时单独撤回该切片，保留已验证的 E，不删除用户产物。

## 7. 三波共用的导入及交付核对

新增或移动模块时确认旧导入、猴子补丁、子进程和冻结路径。按影响选择 `tests/test_signal_no_gui_import.py`、`tests/test_native_import_boundaries.py`、`tests/test_batch_render_import_boundary.py`、`tests/test_startup_import_boundary.py`、`tests/test_packaging_imports.py`。核对 tools/ 下 build_windows_folder.ps1、build_windows_folder_lite.ps1 和 build_windows_folder_lite_modular.ps1 的隐式导入及资源。禁止为规避缺失而整包预加载。

涉及交付路径时，记录从候选快照新建的 Windows 包类型、指纹和运行路径，分别验证启动、对应功能与退出。仅有源码检查则保留实包未验状态。按总规格交接已改和保留的入口、已验证收益、问题、回退点与后续建议。没有独立证据支持下一项调整时，到此结束。
