# TraceLab 连续操作与防抖实施计划

2026-12-15 · **已关闭（2026-12-22，用户决定）**，值得做的小项已在 12-20 分别修复，其余不再实施，见[稳定化整合计划](2026-12-22-stability-consolidation-plan.md) §4 · 评审基线 `2bc15fe971cd4d132e4069ba9ae678551fac4eda`

[产品与技术规格](../specs/2026-12-15-interaction-debounce-spec.md) · 本轮只交付两份文档。以下任务供后续实施，不含采集功能。

## 1　执行顺序与责任边界

| 阶段 | 对应规格 | 交付内容 | 前置 |
|---|---|---|---|
| T0 | 全部 | 核对基线、重建探针和隔离环境 | 无 |
| T1 | S01 | 同一导入意图只处理一次 | T0 |
| T2 | S02 | 目标身份、导航顺序和预览队列 | T0 |
| T3 | S03 | 双光标最后位置及回调失效 | T0 |
| T4 | S08、S09 | 保存与草稿移除过滤自动重复 | T0 |
| T5 | S05 | FRF 相同在途计算去重 | T0 |
| T6 | S04 | 时域通道勾选合并重绘 | T2，复用导航失效场景 |
| T7 | S06 | FFT 保留显式计算语义，复用有效画面 | T0 |
| T8 | S07 | 两处搜索合并刷新 | T4、T6，验证删除和勾选读取最新筛选 |
| T9 | M01、M02、M03 | 测量并分别给出是否需要后续改动的结论 | T0，保留改动前样本 |
| T10 | 全部 | 交叉场景和分平台验收记录 | T1–T9 |

按表顺序实施。源码路径相对 `mf4_analyzer/ui/`，下文测试文件名相对 `tests/ui/`。每项先让对应失败样例可重复，再改责任模块。先跑新增用例，再选列出的相关节点及第 4 节适用边界。无关模块不扩测。

### T0　准备基线

- [ ] 记录实际 HEAD、相关工作树差异、平台、Qt 后端和输入规模。对已由其他工作修复的项目，先用同一复现和反例证明，再记录已覆盖范围。
- [ ] 将评审中的临时探针转为各任务的定向测试。复用现有 `qtbot`、临时工程、隔离 QSettings、模拟时钟与可控 worker。通过事件、信号或状态等待制造重叠，避免依赖机器速度和固定睡眠。成功路径至少保留一个真实 CSV 子进程和真实分析结果。
- [ ] 先留 M01–M03 及 S04、S06、S07 的输入序列、原始计数与耗时。函数调用、模型提交、后台执行、实际绘制分开统计。临时证据存入 `.state/`。基线只跑受影响节点，跨会话记录可复现命令和失败原因。
- [ ] 核对同工作区 Windows EXE 流畅度专项的 F1–F3 与 T1–T3。S02 共享导航场景，S03、S04、M01 共享绘图轨迹，S05、S06、M02 共享分析计数。同一项只改一处，前后证据必须匹配源码和环境。Windows 退出异常由原专项单独跟踪。
- [ ] 基线按各任务下列测试选取对应节点。先跑 `test_import_coordinator.py` 的普通打开和 `test_view_switch_reentrancy.py` 的最后一次切换场景，确认隔离和事件调度正常。其余按任务启动时执行，记录已有失败。T0 没有产品改动，无额外架构边界检查。

## 2　修复与定向验证

### T1 · S01　普通文件打开

- [ ] 在 `test_import_coordinator.py` 先阻塞第一次读取，通过 `_open_paths` 再提交同一文件，检查队列、读取次数、登记的 fid、View 附件、进度和终态。再用真实三行 CSV 在首个读取线程存活时重放。加入排队未启动、批次部分重叠、路径别名与完成后重开。
- [ ] 从 `main_window/_project_io_mixin.py:645–685,802–814,957–961` 传递本次普通打开的身份及策略。在 `main_window/import_coordinator.py:338–352,643–706` 利用现有请求、活动项和队列管理占用。先过滤再做大文件确认，返回后在入队前复核，防止模态期间状态改变。不要依赖只在处理过程中才填充的 `request.path`。
- [ ] 逐项验证不同 View、读取选项、文件变更、批量 CAN 解码选择和多逻辑来源。验证失败、取消、内部重试、目标删除、换工程、旧结果迟到后立即重开。旧请求不能清理新请求，重复项不能改变原请求的进度、取消目标或最近文件记录。
- [ ] 定向跑 `test_import_coordinator.py` 的新增、取消、切工程、目标删除和重试用例，`test_blf_batch_import.py::test_import_transaction_deduplicates_normalized_paths_with_feedback` 及 `test_open_and_save_entry.py` 的最近文件入口。确认同一 CSV 最终只有 1 个来源，A、B 与 B、C 得到 A、B、C。

### T2 · S02　UltraView 打开来源与同步预览

- [ ] 在 `test_ultraview_mode_integration.py` 建立三个 View。跳转到第二个后，在回调前交换后两项，核对对象与 ID。另测随后主动点第三个、重新选择当前项、连续打开两个来源、删除、同 ID 替换、切 Section 及关窗。时域与分析页分别验证。
- [ ] 修改 `main_window/window.py:5983–6024` 的 `navigate_to_view`，移除对旧下标的依赖。在切页前后与实际执行时核验会话、目标及导航次序。检查 `main_window/_view_mixin.py:_switch_view`、`main_window/_analysis_mixin.py:_on_analysis_switch` 和 `main_window/window.py:_on_mode_changed` 的正常入口，显式区分用户选择和本次内部切换，避免自我取消。渲染忙时经已有门控重放，并在最终执行前再次验证。
- [ ] 检查 `main_window/ultraview_coordinator.py:295–321,797–857`。同步预览按目标依次完成，等正确画布就绪再抓取。取消或失败要结束当前项，不给不相关的 View 发布预览，不留下忙碌状态或无限 0 ms 轮询。
- [ ] 定向跑 `test_ultraview_mode_integration.py` 的 open_source、`test_ultraview_capture.py` 的 user_sync、`test_view_switch_reentrancy.py`、`test_time_section_entry.py` 和 `test_analysis_view_navigation_contract.py` 的相关节点。核对最终激活、焦点、置前次数、抓图目标与队列清空。

### T3 · S03　时域双光标

- [ ] 扩展 `test_cursor_snap_radius.py` 的真实 viewport 移动与可控时钟。0、10、20 ms 分别送入 1、2、3，停止输入，检查虚线和环最终与直接移到 3 相同。单独在回调到期前点击，验证 A/B 只按点击位置落一次。
- [ ] 在 `pg_canvas/cursor.py:1202–1233,1253–1306` 复用已有单次计时器和最近位置。同步处理入队与到期的双光标分支，检查 `pg_canvas/canvas.py:4334–4365` 的事件优先级及离开清理。不要改吸附半径、采样值或画质参数。
- [ ] 覆盖反向移动、自由落点、Alt 释放、A/B 已存在、离开和重入、切模式、换数据、分图滚动及控件销毁。定向跑 `test_cursor_snap_radius.py`、`test_pg_timedomain_canvas.py` 中 dual_cursor_hover 相关节点、`test_time_subplot_cursor_scope.py` 的滚动与悬停交接。补第 4 节画布边界及前台末帧验证。

### T4 · S08、S09　防止按住按键重复产生副作用

- [ ] 在已绑定的临时工程窗口送入一次保存键按下、两次自动重复、释放、再按。通过 QAction 的真实快捷键分发，核对首次只写一次，第二次独立按下后累计写两次。检查首次保存取消和失败后重试。
- [ ] 在 `main_window/command_coordinator.py:118–149` 仅限制保存动作。保持平台原生组合键与工具栏共享 QAction。定向跑 `test_open_and_save_entry.py` 的保存用例和 `test_standard_desktop_interactions.py` 的原生键位、快捷键作用域用例。
- [ ] 在配置表首行和行内控件分别发送 Delete / Backspace 的原始及重复事件，跟随实际焦点投递。于 `widgets/channel_config_manager.py:998–1021,1139–1176` 限制草稿移除，核对撤销恢复完整列表及单位。定向跑 `test_channel_config_manager.py` 的表格键盘、撤销、搜索切换用例。搜索框长按删字与方向键重复仍有效。

### T5 · S05　FRF 相同请求

- [ ] 用 `test_frf_main_window.py` 的输入输出对和真实计算按钮，阻塞第一次任务后再点两次。记录提交、替换、取消、版本、进度和终态。断言 1 次提交、0 次替换、1 个正确结果，释放后可再次显式计算。
- [ ] 联合检查 `main_window/_frf_mixin.py:705–829`、`main_window/frf_coordinator.py:74–150,272–300` 和 `analysis_result_state.py:53–66`。等价判断必须早于重复的 `mark_pending`、窗格代次递增和旧任务清理。复用既有计算键与请求快照，保留有效任务的绑定资格。能够提前证明相等时避免重复复制数组。
- [ ] 同参数但不同窗格不得合并。覆盖改窗长、交换输入输出、显示单位变化、强制计算、预检失败、取消后重试及另一个窗格仍排队。检查编辑后改回的旧请求不会重新获得发布资格。
- [ ] 定向跑 `test_frf_coordinator.py` 的 same_pane、跨 View、invalidate 用例，`test_frf_explicit_result_contract.py` 的失败与迟到结果，`test_analysis_jobs.py` 的替换和线程清理窗口。保留时频及阶次原有忙碌策略。

### T6 · S04　时域多通道勾选

- [ ] 在 `test_timedomain_hotpath_perf.py` 构造真实六路通道树，逐一设置复选状态，分别观察每次状态提交和最终画布。比较一次突发、独立单击、先勾后取消、多选批改。检查最后曲线和原先逐项绘制一致。
- [ ] 在 `main_window/window.py:4167–4242` 保留即时捕获和变更标记。将普通勾选的绘图请求交给已有时域渲染状态持有者，复用 `main_window/_view_mixin.py` 的渲染退出与 `_replot_canvas_for_view`。先试事件轮合并，只有跨轮输入仍积压时才测有上限的时间窗口。
- [ ] 验证分屏切焦点、切 View、切布局、勾选后立即保存重开、复制或抓图、跨过绘图风险阈值后取消、同名跨文件通道、来源关闭。不能把非活动目标的请求绘到当前焦点，不能从旧图反向覆盖已更新的选择。
- [ ] 定向跑 `test_timedomain_hotpath_perf.py` 的 selection_delta、`test_split_focus_routing.py` 的 channel_check 与 channel_eye、`test_view_switch_reentrancy.py`、`test_main_window_smoke.py::test_multi_selected_channel_checkbox_plots_all_selected`。核对增量更新、最终可见曲线与轴限。独立操作计时仍逐次等待正确内容。

### T7 · S06　FFT 重复展示

- [ ] 在 `test_analysis_explicit_family.py` 复用已绑定源和真实窗格，两次显式计算分别统计请求接受、取数、计算、绑定、频谱和预览构建。相同且有效的单窗格场景要求 2 次请求均成功，累计 1 次数值计算、1 次完整频谱构建。
- [ ] 从 `main_window/_fft_mixin.py:658–766` 及单信号入口追到 `main_window/window.py:1928–1987,2125–2163`。检查现有页面重入签名能证明哪些条件，另核实窗格、当前绑定、目标轴限和实际画布内容。不能直接把页面签名当作所有窗格的绘制凭据。
- [ ] 对比线性与 dB、逐源参考、切换信号、手动缩放、改参再改回、缓存失效、清空后再算、部分失败和对比窗格。比较频率和幅值数组、预览、有效参数、轴限、Pin、待计算状态与反馈。无法证明相等时保留原绘制。
- [ ] 定向跑 `test_analysis_explicit_family.py` 的 FFT 用例、`test_analysis_explicit_refresh_contract.py` 的 FFT 参数分支、`test_fft_section_reveal.py`、`test_analysis_cache_pinning.py` 及 `test_pg_line_canvas.py` 的频谱和预览节点。若涉及画布，补对应边界。

### T8 · S07　搜索

- [ ] 在 `test_channel_filter_context.py` 构造 5000 个通道，在 `test_channel_config_manager.py` 构造 500 个配置内通道。命名采用 sensor 加五位序号，快速键入 `sensor03`，对比一次性设置完整查询。记录筛选次数、行控件创建数及静止到结果就绪的耗时。
- [ ] 分别处理 `widgets/channel_tree.py:1013,3854–3910` 和 `widgets/channel_config_manager.py:493,894–975` 的用户编辑。区分程序赋值与用户输入。复用各自现有筛选和恢复逻辑，保持单一待处理查询。避免计时器晚到时再次重建已提交的结果。
- [ ] 快速输入后不等待就全选可见项、按 Enter、删除、清空、换配置或关窗。检查操作落在预期通道，隐藏选择保留，清空恢复原展开和滚动位置。中文输入法只应用已提交文本。
- [ ] 定向跑上述两个文件中的 rapid_clear、select_all、invalidate、config_switch 和键盘用例，另跑 `test_channel_widget.py` 的复选及多选相关节点。确认程序调用仍能立即读到筛选结果。

## 3　T9 · 仅测量与归因

| 编号 | 入口与输入 | 记录与定向对照 |
|---|---|---|
| M01 | `main_window/window.py:2443–2479`，七路及超视口分图，快速分→叠→分 | 分开统计布局请求、建轴、绘制和最终命中。对照 `test_timedomain_mode_switch_empty_frame.py` 的 rapid_mode、`test_time_subplot_viewport.py` |
| M02 | `pg_canvas/line_canvas.py:4827–4835`、`pg_canvas/frf_canvas.py:1909–1918`，固定轨迹改变频点数，FFT 再改变曲线数 | 记录查找、读数、绘制与停手末点。对照 `test_pg_line_canvas.py` 与 `test_frf_canvas.py` 的单光标读数、对数轴和单位 |
| M03 | `drawers/batch/signal_picker.py:338,878–892`，小列表与 5000 路输入、清空和关闭再开 | 记录列表扫描、布局、最终可见项和选择信号。对照 `test_batch_signal_picker.py` 的 search、escape、selection 用例 |

每项输出可复现输入、时间分解、结果一致性及是否值得立项。无明显重复、差异处于噪声内或证据不足时停止扩展。即便复现新问题，本轮只记录，另行决定修复范围。

## 4　边界检查与 T10 集成验收

按实际变更选用，已在同一稳定快照通过的检查可复用。

| 触发条件 | 定向边界 |
|---|---|
| T1、T2、T5–T7 涉及主窗可变状态 | `test_main_window_state_ownership.py`。跨层导入变化补 `test_import_boundaries.py` |
| T3、T6、T7 涉及画布或渲染 | `test_pg_canvas_backref_invariants.py`，时域再选 `test_pg_timedomain_canvas.py` 的 View 恢复、离散结算和绘制耗时保护 |
| 任一任务改信号连接或计时器 | `test_no_lambda_signal_connections.py`，另在对应模块验证隐藏、关闭、销毁、重开后无迟到写入，计时器随所有者释放 |
| 实施中新增、移除或更名用户操作 | 同步 `hints.py` 与 `quickref.py`，跑 `test_hints.py` 和 `test_quickref.py` 相关节点。当前计划保留既有操作 |

- [ ] 在同一工程重放「重复打开 → 连勾 → 立即保存 → 重开」「UltraView 跳转 → 手动切换 → 删除目标」「光标停手 → 切页 → 返回」「FRF 连点 → 改参 → 重试」「搜索未结束 → 移除 → 撤销」。复用 `test_project_session.py`、`test_view_switch_integration.py` 和各任务的交叉节点。核对来源、选区、焦点、曲线、结果及退出状态。
- [ ] 前台按 macOS Cocoa、Windows 新构建的受影响 Full / Lite 包分别记录。用真实鼠标、键盘和自然绘制验证末点、焦点、短按与长按。七路工程做 2 秒匀速光标横移、快速反向与停手。每段至少 20 个有效绘制样本才报告 P95，以每帧覆盖的最早未呈现输入计时。按规格第 5 节判定。缺失环境单列未验证。
- [ ] 同 Windows 专项复用时，四次独立勾选和两次显式 FFT 均逐次确认完成。不得用同一轮六路突发合并来抵扣独立操作。未出现新数值计算也要记录真实反馈和正确内容可用时间。
- [ ] 按 S01–S09 逐项给出复现、修复前后计数、正反例、适用边界和平台结论。M01–M03 单列测量结果。出现吞掉独立输入、串 View、错绑来源、旧结果覆盖或关窗异常时，停止对应优化并退回该项原路径，保留失败样例。

**本次文档验收**　检查两份文件互链、编号覆盖、路径和符号、工作树范围及空白错误。只新增规格和实施计划，未改变可执行行为，无需运行产品测试。上面所有实施复测与平台验收均待执行。
