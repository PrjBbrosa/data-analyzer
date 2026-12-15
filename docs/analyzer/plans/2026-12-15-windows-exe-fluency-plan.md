# TraceLab Windows EXE 操作等待减半计划

2026-12-15 · [首轮实施结果](../verify/2026-12-15-windows-exe-fluency.md) · 首轮已实施，验收未完成 · [配套规格](../specs/2026-12-15-windows-exe-fluency-spec.md) · [实测报告与证据](../reviews/2026-12-15-windows-exe-fluency-review.md)

**先分离退出异常和测量故障，再优化切换、绘图与重复展示。** 七路样本中，切 View 和五次跨页预计合计约 5.29 s，占 23 步总等待的 49%。即使这部分耗时减半，整体也只下降约 25%。第二轮需要处理重复 FFT、显示刷新和开窗。启动、工程恢复和导入各有专项验收。

## 1. 实施顺序与交付

以规格第 2–4 节为统一计时、动作和判定依据。主目标是同机同包型 **23 步累计等待中位数下降至少 50%**。本次虚拟机近稳态样本估算为 10,777.8 ms，减半约 5389 ms，分配预算 5230 ms。正式验收使用重新测得的基线。下表按执行顺序列出每步需保留的产物。

| 阶段 | 规格 | 计分步骤 | 当前估计 → 预算，ms | 交付物 |
|---|---|---|---:|---|
| T0 | F0 | 全部 | 待复测 | 复现退出异常的最短场景、独立驱动、基线清单及原始数据 |
| T1 | F1 | 01–06、13、18–21 | 5286.3 → 2590 | 逐段时序、切换前后关键帧、快速打断验证 |
| T2 | F2 | 07–12 | 1900 → 940 | 增量和重建原因、各次绘制耗时、连续输入与末点证据 |
| T3 | F3 | 14–17 | 2133 → 980 | 缓存命中、真实计算次数、结果绑定和显示一致性 |
| T4 | F4 | 22–23 | 1458.5 → 720 | 首开、重开、关闭和资源回收记录 |
| T5 | F5 | 独立 | 各自减半 | 主窗首用、预载干扰、工程首图和恢复时序 |
| T6 | F6 | 独立 | 按格式 | 冷热读取分段、峰值、完整性及安全拒绝证据 |
| T7 | F0–F6 | 01–23 与专项 | 按规格判定 | 同机前后对照、未通过项、回退决定及验收报告 |

每项遵循“先证明瓶颈，再做一项可回退修改，最后复测”的顺序。单项毫秒数用于排优先级。若改动未改善端到端耗时或造成回退，不把它带入下一步。每次只保留一套正式默认策略，实验开关不能变成新的用户设置。

## 2. 先让结果可以复查

### T0　稳定性和可重放测量

#### T0a　保留原始证据并分离退出异常

1. 保留本次原包与哈希作现场参照。实施前从同一稳定源码基线打基线包，记录提交、工作区指纹、包型、依赖、文件清单哈希、Windows 架构、缩放、屏幕、工作区、显示主题和空闲内存。并行开发的新功能不得混入前后差异。
2. 单独跑空窗退出、只开工程退出、仅批处理开关两次、仅导入、完整操作后退出、专用启动探针退出。先各一次，首次异常后按操作序列二分，保留 PID、事件 1000、异常偏移、日志和必要的本地转储。若只有探针失败，独立处理回包和进程收尾。若普通退出复现，先跟踪窗口、定时器、连接、子进程与 Qt 包装对象销毁顺序，定位后先加失败复现再修。
3. 先用外部启动及正常关窗重放，再单独运行 `tools/measure_windows_startup.py`。分别核对 WinError 10022 / 10054 和 Windows Application 1000 的 PID。不能把探针断连当作应用已退出，也不以绕过正常析构修复退出码。

#### T0b　形成可独立重放的测量工具

1. 在 `tools/` 下补一个独立前台入口，提供生成样本、单场景、完整轮次、离线汇总四个动作。复用 `scripts/probe_format_open_speed.py` 的样本和现有启动标记。七路工程生成器不得依赖本机 `.state/` 的旧工程或绝对路径。记录实际使用的有效参数、文件哈希和显示设置，校验生成项目可移到新目录打开。
2. 只操作新建实例，隔离偏好、临时目录和日志。限定目标 PID 和前景窗口，失焦、对话框不符立即中止该轮。按控件身份与窗口实际几何定位，避免坐标跨 DPI 失效。记录输入、窗口首次反馈、目标帧、能否继续输入、任务结束与关闭退出码。
3. 在现有计时开关下扩展分段标记，带操作 ID、View 身份和请求版本。原始读数保留单调时钟，跨进程用外部端到端耗时。计时默认关闭，热路径禁止逐帧同步写盘。短测比较开关开销，带强制 repaint 的诊断轮不计入验收。
4. 设计离线汇总的定向测试。先覆盖恰好 50% 与 49%、乱序或缺步、重复输入、错误 View、内容不变但无回执、非零退出、跨时钟数据、19 与 20 个样本的 P95 边界，防止失败轮被算作快轮。测试只读取合成记录，不依赖 Windows 桌面。

#### T0c　冻结对照

- 同一套基线和候选在本地盘交替测。开发只跑受影响场景 3 对，差值小于噪声或方向不稳定时停止扩改。正式 23 步各 10 轮，专项各至少 5 对。按规格第 2 节处理失败和缺失。每次只开驱动自己的测试进程，绝不对用户现有窗口执行关闭或恢复操作。
- 本地证据建议放入 `.state/windows-exe-fluency/<run-id>/`。清单记录机器、包和初始状态。逐动作记录包含轮次、步骤、输入序号、目标身份、反馈时间、正确内容时间、回执时间、长停顿及结果。逐进程记录包含 PID、退出码、系统事件、资源与偏好恢复情况。每个步骤有可追溯的原始记录，汇总表可离线重新生成。

**通过条件**　可复现原包关键等待，稳定性风险有最小场景和解释，计时正常结束。修复后对最短故障场景连续 10 次及原完整路径 3 次，要求无异常事件、设置恢复、无遗留进程。若故障未复现，保留未关闭风险，允许继续归因和不涉及生命周期的独立优化，暂缓新增窗口常驻缓存和发布验收。

**定向验证**　`tests/test_startup_timing.py`、`tests/ui/test_batch_close_guard_subprocess.py`、`tests/ui/test_batch_first_show_geometry.py`。若动启动入口或打包，补 `tests/test_startup_entrypoints.py`、`tests/test_packaging_imports.py`。专用探针无法回包时保留该指标未验证，外部驱动仍可测量普通操作。

## 3. 按收益和风险执行

下文产品源码相对 `mf4_analyzer/`，测试与工具相对仓库根目录。表内先列最小可验证改动。第一列信号必须由 T0 的测量支持，不能把静态阅读当作已定位的根因。

| 观测信号 | 优先实验 | 停止或回退条件 |
|---|---|---|
| 目标页已画出，但旧画面仍遮挡 | 对比相同输入下原策略、减弱和关闭动效，分别计时准备、截图和交接 | 仅按钮提前变化或目标尚未正确就绪 |
| 数据未变仍重建曲线 | 对比增量与全量路径，先消除一处重复绑定或布局 | 显示数据、轴、隐藏行、滚动锚点任一不匹配 |
| FFT 零计算仍慢 | 分开测取数、结果绑定、频谱和下方预览，只复用确认未变的部分 | 旧请求能覆盖新结果、输入变化后未刷新 |
| 窗口出现前已耗掉多数时间 | 分离首屏必需项和首次访问才需要的项 | 首次访问等量变慢、焦点异常、销毁后仍被引用 |
| 主窗构造或预热占用 GUI | 逐项移除非首屏同步工作，立即操作和空闲后操作对照 | 首用退化、首屏错位或重复初始化 |
| 解析或结果交接占主导 | 按格式单独实验，分别记录耗时、实际峰值和预算 | 改变数值语义、跳过保护、峰值不可控 |

### T1　切 View、切页面和回到时域

- 从 `ui/chart_stack/page_transition.py` 的 `begin_departure`、`accept_target`、`_prepare_target_frame_and_freeze`、`_finish`、`cancel` 以及 `ui/main_window/window.py` 的 `_render_time_section_entry` 标记输入、旧画面捕获、状态恢复、图表准备、自然绘制确认、目标截图、动画开始、解除覆盖。分别测有无结果、首次进入、原样返回、快速连点。
- 在诊断轮比较现行策略和已有减弱动效路径，确认等待主要在动画前还是动画中。若主要等待发生在目标就绪前，先消除重复恢复、重复取帧和原样重绘。若主要等待来自过渡本身，再按耗时选择更短的切换。保留目标身份、自然绘制确认和中途取消。不能露出空白或把旧图当新结果。
- 时域恢复固定为先恢复 X（`flush=False`），再恢复 Y，最后只结算一次。保持 150 ms 静止计时器与独立 0 ms 离散计时器。快速往返及切页中关工程后，焦点、坐标、曲线、光标和检查器都必须属于最终目标。
- 验收规格中 11 次切换，合计预算 2590 ms。另录连续 A→B→A、调整窗口大小、隐藏再显示的逐帧画面。若减少动画只移动了等待位置，回退动效实验。
- 定向验证用 `tests/ui/test_page_transition.py`、`tests/ui/test_page_transition_integration.py`、`tests/ui/test_section_page_transition.py`、`tests/ui/test_view_switch_integration.py`、`tests/ui/test_view_switch_reentrancy.py`、`tests/ui/test_time_section_entry.py` 及 `tests/ui/test_pg_timedomain_canvas.py` 中的 View 恢复和离散结算测试。

### T2　切布局、勾选与连续拖动

- 从 `ui/pg_canvas/canvas.py` 的 `try_apply_selection_delta` 与 `plot_channels` 记录增量更新失败原因，分解建轴、信号绑定、包络、首次 setData、布局和每次绘制。先确认两次约 150 ms 的叠加绘制分别显示了什么，只有同一状态的重复工作才合并。
- 单通道变化先查现有增量路径。模式变化确需重建时，在一次显示更新内完成，避免中间状态先画。复用必须核对复合来源、轴关系、滤波、相机、屏幕尺寸和数据版本。占位、隐藏行、多轴、自定义 X 和跨文件同名通道找不到可靠映射时走原路径。
- 连续动作按输入序号找出排队、吸附、读数、覆盖层和曲线重绘成本。优先保留最新位置和末次刷新，确认读数计算或绘制成为瓶颈后再调整 33 ms 调度。不要用强制高频计时器堆积重绘。
- 4 次勾选和 2 次模式切换的合计预算为 940 ms，并比较密集噪声、高变化信号和窄脉冲。检查 1、7、超出可视区的多路分图，含滚动和退出。禁止绕过 `envelope_ink_dev_px`、画质迟滞和绘制耗时保护。涉及阈值必须另走规范、真实 Cocoa 校准与交互基准。
- 定向验证用 `tests/ui/test_pg_timedomain_canvas.py`、`tests/ui/test_timedomain_hotpath_perf.py`、`tests/ui/test_time_subplot_cursor_scope.py`、`tests/ui/test_cursor_single_pipeline.py`、`tests/ui/test_time_subplot_viewport.py`。若涉及分图滚动，加 `tests/ui/test_time_subplot_scroll_input.py` 和 `tests/ui/test_time_subplot_scroll_session.py`。画布变更加 `tests/ui/test_pg_canvas_backref_invariants.py` 和 `scripts/benchmark_timedomain_interaction.py`，保留实际 Windows 画面复核。

### T3　FFT 重复展示和分析计算

- 在 `ui/main_window/_fft_mixin.py` 及 `ui/pg_canvas/line_canvas.py` 分别记录取数、预处理、命中、计算、绑定、频谱与预览构造、首次绘制。用相同参数重算、只改幅值、换信号、换窗长四组对照验证缓存。
- 若命中后展示占主导，优先复用未变的预览与曲线，保留坐标、单位、标记、固定光标和失效提示。若确为计算主导，再评估沿用现有任务服务。Qt 对象只在 GUI 线程创建和绘制，结果回填校验源、View、窗格和版本，旧任务不得覆盖新请求。
- 时频、阶次、FRF 先分开记录后台计算与 UI 回填。小样本首次结果没有充分证据支持更换算法。按规格第 4 节测长任务首次反馈和取消响应，补较长信号、取消、切页和关工程，只有确认热点才调整相关链路。
- 重复 FFT 与幅值往返的合计预算为 980 ms。首次计算及改参数后显式重算必须正确刷新，比较频率轴、幅值、单位、有效掩码、时域预览及源身份。若改变数值实现，先补空、短、非有限值、dtype、形状、不同时间轴及独立已知信号真值测试。
- 定向验证用 `tests/ui/test_analysis_result_state.py`、`tests/ui/test_analysis_project_explicit_compute.py`、`tests/ui/test_fft_fetch_signal.py`、`tests/ui/test_fft_section_reveal.py`、`tests/ui/test_pg_line_canvas.py`。涉及缓存生命周期加 `tests/ui/test_analysis_cache_pinning.py`。涉及任务提交加 `tests/ui/test_analysis_jobs.py`，按实际涉及模块再选 `tests/ui/test_fft_time_coordinator.py`、`tests/ui/test_pg_heatmap_canvas.py`、`tests/ui/test_order_smoke.py`、`tests/ui/test_frf_coordinator.py`。涉及中性计算层加 `tests/test_signal_no_gui_import.py`。

### T4　批处理与图表选项

- 对 `ui/main_window/window.py` 的 `open_batch`、`ui/drawers/batch/sheet.py` 的 `BatchSheet` 和 `ui/dialogs/chart_options.py` 的 `ChartOptionsDialog` 计时，拆开模型、预设、隐藏页、控件、样式、布局与展示。先减少首次可见前不需要的工作，合并重复回填。保持首帧大小和内容正确，不以先弹空框作为完成。
- 复用窗口须以 T0 销毁验证通过为前提。优先复用无 Qt 所有权风险的数据。任何 Qt 缓存都要有明确父对象、销毁清理、存活检查、文件切换失效和内存上限。
- 两窗合计预算为 720 ms，首开、重开、关闭父窗和换文件后再开均需正确。定向验证用 `tests/ui/test_batch_first_show_geometry.py`、`tests/ui/test_batch_close_guard_subprocess.py`、`tests/ui/test_batch_dbc_parent_close_subprocess.py`、`tests/ui/test_chart_options_capability.py`。只改窗口不改批处理执行逻辑，若触及执行报告则补 `tests/test_batch_run_reporter.py`。

### T5　主窗启动和工程恢复

- 与[现有主窗启动计划](2026-12-14-main-window-startup-performance-plan.md)合并执行，沿用其首帧布局和首次点击要求。依据 Windows 实测先拆分本地 2.74 s 主窗构造，覆盖 Inspector、图表栈、导航栏、样式匹配和资源定位。共享目录单作对照，记录加载文件次数及耗时。
- 先延迟确实未用的内容，避免四套隐藏上下文一次性完成全部工作。预热用可让出事件循环的短步骤，立即打开文件、拖入、快速点击分析页时优先服务用户。不能只加长空闲定时器。
- 工程恢复按打开请求、子进程、接收、登记、还原选区与分析状态、首图和首次输入分段。查明冷入口存在的隔离原因，在兼容且可取消时才实验预热复用。保留文件快照、子进程隔离、失败恢复、重映射与单次结算。禁止多页同步抢算。
- 验收分别测启动后马上 Ctrl+O、立即点分析页、完全空闲三种路径。记录启动至首个正确结果，任何首次操作明显退化都回退延迟构造。工程使用本次七路、多个来源、同名通道和真实大型工程分组报告。
- 定向验证用 `tests/test_startup_timing.py`、`tests/test_startup_import_boundary.py`、`tests/ui/test_startup_preload.py`、`tests/ui/test_inspector_first_show_layout.py`、`tests/ui/test_project_session.py`、`tests/ui/test_import_coordinator.py`。涉及冻结入口加 `tests/test_packaging_imports.py`，涉及子进程加 `tests/test_import_process.py`。

### T6　按格式处理导入

| 顺序 | 实验 | 通过与停止条件 |
|---|---|---|
| 1. CSV 内存与提示 | 先修正分批超限与四舍五入提示，再测表头扫描、行记录、字符串、数值数组各阶段实际峰值与账面预留。对纯数值规则表实验分块转换，保留复杂表旧路径 | 在相同预算下验证完整行数、时间列、原始行号、单位、多行引号、空值与异常行。无法完整容纳时明确拒绝，不放宽预算、不丢行。能否导入 50 万行单列 |
| 2. XLSX | 拆出工作簿打开、单元格遍历、类型转换、表头和时间轴处理。若重复遍历占主导，先合并遍历。再评估兼容的只读流式路径 | 用同一文件比较耗时、峰值、进度及取消。公式缓存、缺失值、单位、日期和错误定位一致才启用。保留 XLS 行为 |
| 3. MF4 | 分离加载、对齐、快照、结果文件写入、接收和数组还原。在多个规模和分组数上重测 594 ms 写出是否稳定 | 只有交接确为瓶颈才减少复制和小文件。公共轴与多采样率分开验，保留样本、脉冲、各组时轴、快照校验、崩溃隔离和临时文件回收 |
| 4. 对照组 | 保留 10 万行 CSV、TDMS，另补用户常用格式和批量任务 | 对照无显著退化，错误分类、取消及再次导入正常。没有热点证据时停止扩展 |

在 `io/loader.py`、`io/import_limits.py`、`io/import_worker.py` 和 `io/import_process.py` 按实际热点选取修改位置。用规格 F6 的两组字节边界先复现提示舍入问题。沿用导入协调器处理进度与取消，核对第 4 节长任务响应要求。

定向验证按修改选 `tests/test_import_limits.py`、`tests/test_loader_resource_limits.py`、`tests/test_csv_header_loading.py`、`tests/test_excel_loader.py`、`tests/test_mf4_loader.py`、`tests/test_tdms_loader.py`。交接与恢复涉及 `tests/test_import_transport.py`、`tests/test_import_process.py`、`tests/ui/test_import_recovery_followup.py`。涉及冻结包依赖与原生边界补 `tests/test_import_packaging.py`、`tests/test_native_import_boundaries.py`。

## 4. T7　最终验收与回退

- [ ] 基线包与候选包清单只存在计划范围内差异。先核验普通退出，再核验探针退出。确认测试过程中设置、缩放和数据哈希不变。
- [ ] 完成规格 23 步及各专项，在相应机器分别给出日常等待、连续流畅度、启动、工程、各格式导入、首算与退出结论。复用 T0–T6 中同一构建、同一协议的有效数据，不重复运行已经满足要求的专项。
- [ ] 在 `docs/analyzer/verify/` 写入前后对照。每项记录环境、包哈希、样本数、两版中位数、P95 或最大值、失败数、改善率、证据位置和判定。附关键帧对比与回退项。

1. **T0 后先做 T1、T2，再做 T3、T4。** 每步更新 23 次操作的剩余等待、消息长停顿和正确性，达到目标后不再扩展高风险缓存。T5 和 T6 各自按专项指标验收，不能由日常组合达标替代。
2. **独立 Windows 电脑为用户体验主验收环境。** 在同盘、同机、同数据、同版本条件下先比较 Windows 源码运行与冻结 EXE，再比较基线包和候选包。独立电脑无法安装源码时先对比两包，打包增量保留未知。虚拟机本地盘作为可重复对照，另测共享目录。Mac 命令行前台可作体验参照，不跨硬件计算提速百分比。
3. 先验用户当前 Lite Modular 和 200% 环境，再按实际使用的 100% / 150% / 200% 及受影响的 Full、Lite 变体补关键场景。验证七路工程、用户典型大工程、密集波形、长信号、批处理真实执行及连续开关工程。按动作记录时间、错误、峰值内存、长停顿、输入与画面一致性、退出码和 Windows 事件。缺少包型或实机数据就单列未验证。
4. 触及主窗状态加 `tests/ui/test_main_window_state_ownership.py`，跨层加 `tests/ui/test_import_boundaries.py`，新增信号连接加 `tests/ui/test_no_lambda_signal_connections.py`。若改批处理实际执行，补 `tests/ui/test_batch_smoke.py` 和 `tests/test_batch_run_reporter.py`。每项先跑对应定向检查，再跑适用边界。最终用新打包的前台程序验收。离屏 Qt 只证明相应逻辑，不足以确认 Windows 体验。
5. 每步单独保留前后证据和可回退提交。若出现异常退出、内容错误、无上限内存增长、首次点击变慢或只改善探针数据，回退引入问题的最小改动，保留基线和失败记录。最终报告给出各机器分表、23 步原始总耗时与中位数、改善比例、未达标项，不以最快一次结案。

首轮已完成 T0–T6 的部分改动和 T7 开发对照。正式结果仍需逐动作回执、稳定性复测与独立 Windows 电脑验证。各项实测、未通过项和下一批优先级见[实施记录](../verify/2026-12-15-windows-exe-fluency.md)。
