# 第三波实施计划 · 分析页面调度与批处理复评

2026-12-20 · 二次复核修订版，暂缓 · 对应[总规格](../specs/2026-12-20-architecture-optimization-spec.md)阶段 E、F。复核[第一波](../plans/2026-12-20-architecture-wave-1-time-plot-plan.md)的时域与[第二波](../plans/2026-12-20-architecture-wave-2-import-project-plan.md)的会话边界。

**本波暂缓，当前内容是重新评估时的依据，不能直接开工。** _analysis_mixin.py、_frf_mixin.py、_order_mixin.py 和画质、热图复用逻辑刚由 `f3ff8e56` 改写，继续在同一处重构会让两次改动的缺陷混在一起。

同时满足以下条件才重新评估 E。

1. 并排切换的未结项有结论，包括首次进入频谱的长绘制、Windows 访问冲突（0xC0000005）和 Full/Lite 实包对照。
2. 第一波已完成观察，协作模块写入检查已在当前基线可运行。第二波若已开始，也要完成观察。
3. 最近一段实际使用中，能举出至少一个因分析页职责混杂而难以定位或反复出现的缺陷。举不出时维持现状。
4. 按当时代码重新核对第 2 节的入口、成员数量和行号，更新本计划并经用户确认。

E 重启时只先做 E0 和 E1 的一个切片，通过后再决定是否继续。E2 的 _render_bound_analysis_panes 评审时只有 76 行，却使用窗口的 22 个成员，外提收益低，默认保留原处并只补测试。F0 可在 E 之外独立完成。F1 需要实际维护收益和独立执行安排，禁止与 E 在同一候选版本首次验证。

## 1. 切片顺序

| 单元 | 预期收益 | 回归风险 | 放行信号 |
|---|---|---|---|
| E0 记录操作轨迹 | 分辨切换、重绘、计算和结果提交 | 只看最终图，漏掉中途重复计算或旧画面 | 能按原 View 和请求追查动作 |
| E1 窗格切换 | 将旧控件的提交和目标控件的恢复分开验证 | 焦点错绑、草稿丢失、信号重入 | 比较双方参数和工程往返一致 |
| E2 缓存与显示，只补测试 | 能独立判断某结果能否在某窗格显示 | 草稿借用缓存、旧图闪回、锁定条目泄漏 | 定向场景通过，显示过程无额外计算 |
| E3 异步收尾 | 迟到、失败、取消行为可重放 | 结果串页、进度被清、状态复活 | 单任务与任务组分别验证终态 |
| E4 观察 | 验证连续切换和真实前台响应 | 离屏通过仍有可见回归 | 通过前台场景，平台证据单列 |
| F0 目录与批处理复评 | 判断再拆分是否有独立收益 | 低价值迁移影响打包 | 给出做或暂缓的依据 |
| F1 可选频响预检 | 独立重放预检失败，保持输出流程单一 | 提前写盘、错误续跑、重复报告 | 预检、事件、内容和取消对照全通过 |

## 2. E0 对照入口与状态归属

执行前读取实际代码，特别核对并排切换、View 数量、缓存驻留与快速恢复。chart_stack/section_display.py 负责整页显示，fft_reveal.py、time_reveal.py、reveal_source.py 和 _state_holders.py 的 HeatmapRevealBook 负责判断画面能否复用，优先让它们承担对应规则，不复制其状态。

| 决策 | 当前需追踪的入口 | 保留的边界 |
|---|---|---|
| 切换到某分析页 | window.py 的 _on_mode_changed、_enter_fft_mode 和 _analysis_mixin.py 的 _on_analysis_view_switched | 分区进入、View 切换、同页焦点变化分别记录 |
| 提交及恢复 | _capture_active_analysis_view、analysis_comparison.py、analysis_context.py、ui/analysis_view_bridge.py | 旧编辑器验证归旧对象，目标参数、附属文件和活动窗格归目标对象 |
| 结果显示 | _render_analysis_view_from_cache、_render_bound_analysis_panes、[analysis_result_state.py](../../../mf4_analyzer/ui/analysis_result_state.py) | 请求快照、已接受绑定、共享缓存和画面复用分开判定 |
| 异步任务 | ui/analysis_jobs.py、ui/analysis_run_ledger.py、fft_time_coordinator.py、frf_coordinator.py | 调度、任务组及有效性核对仍各有责任方 |
| 存储和失效 | _store_analysis_result、AnalysisPinBook、现有各区缓存、会话清理 | 单一路径写入、按原归属固定缓存、通知 UltraView |

- [ ] 先选一个最小场景。两个不同来源的同名通道，各自建立 A、B 两个 View，设置不同范围、参考值、游标和窗格。再建立跨 View 比较，以及单 View 内部分屏。保留普通单栏对照。
- [ ] 每次动作记录分区、实际 View 对象和 ID、窗格、来源、参数版本、请求身份、缓存键、结果绑定、显示目标、任务提交次数、状态栏和进度。将进程内对象映射为本次轨迹代号，不写入项目。
- [ ] 记录同步返回与队列排空后的状态。用可控任务完成顺序触发旧请求，确认测试能发现错窗格、重复提交和任务泄漏。不要用固定等待掩盖竞争。

## 3. E1 先处理切换，不移动计算

- [ ] 沿 [_analysis_mixin.py](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py) 列出所有调用者对 render、apply_params、比较暂停和延迟呈现的要求。核对焦点先变化与管理器先激活两种顺序。禁止只依据当前活动下标定位旧编辑器。
- [ ] 保留原入口。先把目标结构、参数、来源、时间范围、联动和焦点的应用提取为一次明确调用。优先复用 AnalysisContext 与 analysis_view_bridge。若需要协调多步且已有边界不合适，才新增同包 analysis_view_restore.py。只接收当次所需的对象、事实和回调，禁止持有整个窗口。
- [ ] 按当前行为提交离开对象的有效输入，再调整窗格结构。结构变化时抑制反馈写回，目标来源与参数就绪后再投影。保留 _applying_analysis_view、dirty 恢复保护及 finally 清理。比较时区分主 View、对方 View 和各自窗格。
- [ ] FFT 延迟恢复仍由原入口负责。不得把“面板参数已同步”当作“首帧已显示”。不新增定时器、重复连接、强制绘制或额外事件循环。先通过 S1、S2、S3 再评估是否需要补充 E2 的行为测试。

## 4. E2、E3 分开验证

### E2 只补缓存恢复和画面复用测试

- [ ] 生产代码保留在 _render_bound_analysis_panes 和现有协作者中。选择一个分区和窗格，用测试对照已绑定来源、键、结果、显示参数及实际画布，覆盖普通、比较和热图颜色事务。保持原画布 API，不新增显示决策模块。
- [ ] 继续区分“曾经算过”“结果仍在缓存”“该窗格已经接受”“画面仍可复用”。共享缓存命中不能为未计算窗格建立绑定。草稿修改不能替代已接受来源。已有结果过期、缺失或被驱逐时保持对应原提示与空态。
- [ ] 显示编辑只刷新可用结果。沿用 snapshot_request、mark_pending、bind_result 的请求版本规则。不要重新生成一套计算键或把图例、焦点等纯显示变化加入任务有效性判断。
- [ ] 保留 _store_analysis_result 的写入、固定缓存和通知顺序。检查删除、复制、比较退出、关闭文件和会话结束的对应释放。不能将缓存固定与用户固定游标共用状态。
- [ ] 用负例证明测试可捕获未计算窗格借用缓存、过期请求覆盖和固定项未释放。若未来出现多处重复判断或实际缺陷，先列出最小复现、拟减少的依赖和独立收益，再单独评估是否修改生产代码。E2 本轮不包含提取。

### E3 限定异步修改范围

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
| S5 | 复制和删除共享结果的 View，改变来源后再回到原页 | 存活绑定仍可用，退役项释放，失效画面不能重现 |
| S6 | 热图第二项排队时分别改配色、真实计算参数、来源版本 | 纯显示变动不误杀，过期输入不被当作新请求，检查队首实际使用的数据 |
| S7 | 计算中切到另一页、删除发起 View、取消关闭、确认关闭工程，分别注入迟到完成和失败 | 区分有效隐藏目标与退役会话，旧状态不覆盖新状态，排空后任务数与令牌符合预期 |
| S8 | 频响一个输入三个输出，故意乱序完成、单对失败、整组取消、再算 | 选择顺序、输出身份、图例、游标、错误项及终态符合基线 |
| S9 | 时频、阶次多通道计算中切页，修改一页后再打开其他页 | 逐 View 保持绑定、独立时间范围和颜色，任务进度只收尾一次 |

## 5. E4 定向验证与真实观察

按[总规格](../specs/2026-12-20-architecture-optimization-spec.md) §6.1 分层选测。E0–E3 按实际改动运行相关节点和边界，E2 仅验证现有行为及测试有效性。独立的 F0 只核查资料与引用，F1 若获安排则按第 6 节验证。

| 范围 | 现有测试 |
|---|---|
| 状态边界与波末组合 | 触及状态写入时运行 `tests/ui/test_main_window_state_ownership.py` 和第一波协作模块检查。分析页集成后按影响运行 `tests/ui/test_analysis_random_operations.py`、`tests/ui/test_view_interaction_roundtrip.py` 默认用例。任务生命周期或跨页状态发生变化时提前扩大对应场景覆盖 |
| 并排切换 | `tests/ui/test_side_by_side_section_switch.py`、`tests/ui/test_comparison_section_reveal.py`、`tests/ui/test_frf_section_reveal.py`、`tests/ui/test_discrete_quality_hold.py`、`tests/ui/test_section_page_transition.py` |
| S1–S3 | `tests/ui/test_analysis_comparison_state_contract.py`、`tests/ui/test_analysis_view_capture_gate.py`、`tests/ui/test_heatmap_focus_ownership.py`、`tests/ui/test_analysis_view_comparison_regressions.py` |
| S4–S5 | `tests/ui/test_analysis_result_state.py`、`tests/ui/test_analysis_view_cache_residency.py`、`tests/ui/test_frf_explicit_result_contract.py`、`tests/ui/test_analysis_project_explicit_compute.py` |
| S6–S9 | `tests/ui/test_analysis_jobs.py`、`tests/ui/test_heatmap_order_queue.py`、`tests/ui/test_heatmap_run_lifecycle.py`、`tests/ui/test_fft_time_coordinator.py`、`tests/ui/test_frf_coordinator.py`、`tests/ui/test_frf_multichannel.py` |
| 跨边界 | `tests/ui/test_main_window_state_ownership.py`、`tests/ui/test_import_boundaries.py`、`tests/ui/test_no_lambda_signal_connections.py`。涉及画布时加 `tests/ui/test_pg_canvas_backref_invariants.py`、`tests/ui/test_pg_line_canvas.py`、`tests/ui/test_frf_canvas.py` 相应节点 |

- [ ] 真实 Cocoa 下用 scripts/probe_view_switch_quality.py 的 analysis-frames 和 spectrum-switch 子命令比较基线与候选。前台应用按时域 → 频谱 → 时频 → 阶次 → 频响 → 时域正反向切换，分别测首次、缓存命中、修改后失效。逐帧检查双侧首次可见、稳定时刻、下一次输入响应和旧图残留。Windows 另查真实构建，不能用 Cocoa 替代。
- [ ] S1–S9 由脚本自动对照并给出结论。建议独立候选观察 3–5 个实际使用日，至少两次启动。其他工作可在独立分支继续，候选发生变动后仅重验受影响场景。故障先查编辑归属、再查结果绑定、最后查绘制。仅撤回实际实施且相关的 E3、E1 代码，保留有效的 E2 测试。
- [ ] 连续切页、关闭对比、取消计算和关闭工程后，核对仍有效的缓存绑定、固定项及任务令牌。确认旧回调没有延长大结果和已销毁窗格的寿命。按总规格 §4.1 对照 E1 的窗口依赖、E2 新能捕获的错误、E3 是否消除了重复判断。没有可验证收益时停止扩展。

## 6. F0 复评与 F1 可选实施

### F0 默认只评估

- [ ] 更新第一波导航。核对是否出现同一预检规则在多处维护、一次失败需要整批真写盘才能定位、或新的频响需求必须重复修改长流程。列举具体调用点与失败样例。
- [ ] 能给出独立输入输出、真实维护收益、可隔离测试和可撤回边界时，才建议安排 F1。若仅因行数较长、目录不整齐，或必须同时重写续跑和输出，则保留现状。批处理包迁移及根目录清理不随 F1 启动。
- [ ] F0 可独立交付目录核对和收益结论，无须先实施 E。E 已执行时另附其候选及观察记录。F1 未执行时写明“暂缓，未改批处理”，不宣称批处理已得到运行验收。

### F1 实施边界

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
