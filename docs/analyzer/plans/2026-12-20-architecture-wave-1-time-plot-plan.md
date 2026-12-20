# 第一波实施计划 · 文件导航与时域绘图

2026-12-20 · 二次复核修订版，待执行 · 对应[总规格](../specs/2026-12-20-architecture-optimization-spec.md)阶段 A、B。只执行本波时，在第 6 节交接。下一波为[导入与工程](../plans/2026-12-20-architecture-wave-2-import-project-plan.md)。

**交付目标**是让维护者不启动主窗口也能复现一组时域曲线的来源、顺序、采样点和失败原因。主窗口仍提供原调用入口。一次修改不应同时改变数据组装和绘图时序。

## 1. 分步决策

| 单元 | 收益 | 风险 | 完成信号 |
|---|---|---|---|
| A1 目录与调用地图 | 快速判断改哪里、测哪里 | 误把历史文件当垃圾，路径失效 | 从时域、导入、工程、分析、批处理各走通一条调用链 |
| B0 行为基线与护栏 | 确认工具可用、区分历史缺陷与迁移回归 | 脚本空跑或退出挂起，误把基线错轴判为正确 | 基线可重建，工具资格与 T8 风险有明确结论，护栏能捕获反例 |
| B1 数据组装 | 独立测试时间轴、滤波和失败占位 | 错轴、全量复制、丢来源、重复过滤 | 脱离窗口产生等价结果，原窗口路径仍通过 |
| B2 绘图判断，可选 | 重绘依据和横轴说明可单独测试 | 依据算错导致该重画时不重画 | 有独立收益的纯函数通过正确性与前后对照，调度代码和顺序不变 |
| B3 前台和调试 | 发现延迟、空白、跳帧及缓存残留 | 测量噪声或只看最后一帧 | 对照可重放，列明未验平台 |

## 2. A1 先整理导航，暂缓物理迁移

- [ ] 核对当前 HEAD、git status、相关文件差异和在途任务。重点对照 window.py、_view_mixin.py、_state_holders.py、chart_stack/、pg_canvas/ 和 View 管理器。基线至少包含 `f3ff8e56` 的并排切换。禁止顺带合并别人的修改。
- [ ] 在 docs/analyzer/ 下建立一页维护导航，若已有对应页就补全。每行写清用户动作、入口、决策模块、状态归属、失败反馈、最小测试和打包引用。将入口链接挂到该目录 README 的路由表，避免复制版本历史。
- [ ] 索引包根目录 batch*、blf_dbc_*、startup_*、analysis_* 与 ui/ 下的项目及 View 文件。给 scripts/ 和 tools/ 的常用命令标注平台、是否启动前台、是否需要样本。标注旧入口的兼容责任，不创建预留目录。
- [ ] 对已跟踪的 .tmp-pytest/、scratchpad/ 和根目录报告只做清单。用 `git ls-files` 与 `git grep` 核对引用，再查动态拼接和构建脚本。分别记录可重建、历史证据、仍使用、无法判断。未跟踪的工程与本地数据不纳入。
- [ ] 检查导航中的文件、符号和相对链接。此步只交付导航及分类结论，不改启动路径、文件位置、忽略规则或业务逻辑。若 B0 被在途开发阻塞，可单独交付 A1。更新过时说法时只改导航和对应条目，例如 README 基线段仍写四个分析分区上限为 12，而当前代码统一为 24。
- [ ] A1 到此只做范围、路径、符号、文档契约和空白检查，不依赖 B0 尚未创建的检查，不跑 Qt、随机或性能测试。

## 3. B0 固定输入和可观察结果

### 3.1 先验证工具是否能完成一次有效测量

[time-mainwindow 脚本](../../../scripts/probe_view_switch_quality.py#L271) 在复核时新建第二个 View 后直接勾选通道。[新 View 的来源继承](../../../mf4_analyzer/ui/main_window/_view_mixin.py#L1296) 受偏好设置控制。隔离设置下第二个 View 的来源和勾选均为空，`get_visible_xlim()` 返回 None，第 277 行访问下标抛出 TypeError。另一个停点在[关闭窗口](../../../scripts/probe_view_switch_quality.py#L408)，合成工程会触发未保存确认。仅在离屏测试进程临时补挂来源、模拟放弃保存并缩小样本后走完流程。仓库脚本尚未修复，不能据此采信任何性能读数。

- [ ] 单独验证或修复测量工具，不改产品默认设置和关闭逻辑。使用临时 QSettings 和合成文件，分别在继承打开、关闭时创建第二个 View，待激活完成，缺少目标来源时显式关联。绘制前分别断言两个 View 的目标、实际勾选和来源身份，绘制后断言有曲线、有限且非退化的范围，两个不同场景不能得到同一张空白图。
- [ ] 只对探针自己创建的合成会话，在提示入口模拟放弃保存。正常关闭并核对窗口销毁、任务与读取进程排空、进程返回码和完整结果文件。设置外部超时，超时、异常退出、空结果均记 UNVERIFIED，不能跳过出错场景或用强制退出证明清理成功。
- [ ] 离屏先确认可重复完成，随后按第 5 节在真实 Cocoa 用原始样本规模采集基线。在 B0 检查两版将使用的脚本版本、适用平台和通过条件。工具修复单列，不能只为候选版换脚本。

### 3.2 输入和结果矩阵

从 [window.py](../../../mf4_analyzer/ui/main_window/window.py) 的 _plot_time_on_canvas 与 _build_time_plot_data，追到 [_view_mixin.py](../../../mf4_analyzer/ui/main_window/_view_mixin.py) 的 _render_view_to_canvas、_render_view_onto_canvas 和 _capture_time_view。分别记录用户主动绘图、勾选增量、切回时域、工程重开四条入口。切回时域还要区分单栏、并排复用命中和并排复用失效。读取现有测试的替换点后再确定兼容签名。

| 编号 | 可重建操作 | 必须对照 |
|---|---|---|
| T1 | 两个来源都有名为 Speed 的通道，分别用不同采样间隔、起点和单位。交换文件顺序，主副窗格各选一条 | 来源键、时间向量、单位、颜色、统计和游标各自对应，重排后仍归属原 View |
| T2 | 自定义 X 分别选择精确来源和按源解析。令其中一源缺 X、X/Y 长度不等、原生时钟不同或单位不兼容 | 逐源成功与失败原因、有效范围、轴标题，空字符串单位与无单位决策分开核对 |
| T3 | 仅 WWT 记录绑定、混合普通通道、隐藏一条绑定，再切叠加与子图 | 空勾选也可画合法记录。叠加只画成功行，子图失败占位保持顺序，绑定无重复 |
| T4 | 原始、滤波、两者同时显示，改变范围。加入短段、无效点及接收抖动样例 | 滤波器参数及调用次数、实际采样依据、掩码和诊断相等，原始数组未写入，统计未重复计数 |
| T5 | 全空、单点、全隐藏、范围外、部分失败后清空再勾选 | 空提示、通道计数、预期异常与基线一致，无旧曲线或旧游标残留 |
| T6 | 分屏切焦点、重排、删除后复用 ID、部分关闭文件、保存重开 | 逐窗格比较源、范围、轴、滤波、固定游标和工程载荷，退役对象不再写入 |
| T7 | 慢绘图的进度回调中请求另一个 View，快速连续切页，再关闭 | 最终目标正确，旧任务不能覆盖新画面或清除新进度，退出后无悬挂定时器 |
| T8 | 普通主动绘图开始进度时，分别用零延时回调改变文件集合、曲线绑定、已应用横轴。另测无回调、分区返回及工程恢复 | 记录事件前后实际读取值，检查曲线、轴标题、游标、缓存身份是否一致。按 §3.3 分开判定既有错误和新回归 |
| T9 | 并排时域切到分析页再返回，分别为两侧不变、只改一侧、替换来源 | 不变侧不重画，变化侧只重画一次，不复用旧来源 |
| T10 | CAN 首次实测前的填充值和保持值、共享轴插值、原生采样、派生、时间平移和滤波伴随曲线。切换范围、自定义 X，再恢复时间轴 | 逐行核对有效掩码、sample_origin、measured_rows、sample_kind 和显示绑定。分别核对游标读取方式、实际采样时间、圆环、固定读数与双游标统计。保持值、插值和计算值不能冒充实测点。时间平移沿用其来源规则，自定义 X 不误开时间轴采样点 |

### 3.3 T8 单独判定横轴一致性

在 `f3ff8e56` 的 [window.py](../../../mf4_analyzer/ui/main_window/window.py#L4791) 中，绘图入口先读 applied_x，再[开始进度](../../../mf4_analyzer/ui/main_window/window.py#L4862)。普通主动绘图可能在此处理非用户输入事件。[数据组装](../../../mf4_analyzer/ui/main_window/window.py#L5233) 随后重新取横轴，而[游标上下文与缓存键](../../../mf4_analyzer/ui/main_window/window.py#L4931) 仍使用先前的局部值。

- [ ] 用 200 行合成数据，Time 每步 0.01 秒，Angle 从 100 度每步加 1，Torque 每步加 0.5。先按时间绘制 Torque，再在主动绘图开始前排入零延时回调，将已应用横轴切为按源解析的 Angle。记录回调是否确实落在两次读取之间。离屏复核观察到 X 起始为 100、101、102，标题 Angle (deg)，游标为 time/s，缓存身份仍为 time。该触发方式直接设置内部状态，尚不能推断实际用户操作必然触发。
- [ ] 用真实横轴应用入口和程序已有的延迟回调复查可达性。分别记录首个实际显示帧与队列排空后的曲线 X、来源、解析方式、标题、单位、游标身份、render_context_key 和后续增量命中。分区返回或恢复可能不处理事件，应单独记录，不能把未触发当作通过。
- [ ] **先判有效性，再判变化。** 同一帧必须由同一横轴决策解释，不能把新数据配给旧游标。迁移前后都错，登记基线缺陷。仅候选出错或扩大影响，阻断并回退。候选意外改变行为也须查因，不能在重构中顺带改变取值时机。
- [ ] B0 交接写明日常入口是否可达、哪些路径可以独立验证。尚不能安全区分时暂缓相关迁移。历史问题的修复另行决定，若先修复则重采基线。未解决的错轴场景不能标成通过，也不能因跳过 B2 而免验。

### 3.4 建立可重复对照

- [ ] 先补护栏，单独成一个切片。用 AST 检查 ui/main_window/ 下的非 MainWindow、非 *Mixin 代码，以及本波新增模块，禁止给窗口或宿主对象赋值和使用 `setattr`。评审时该目录内没有此类写入，目录外已有一处 `ui/view_bridge.py` 写 `_overlay_primary`，登记为只许缩小的例外。import_coordinator.py 的 _RunRelay 写的是自己的协调器，不算窗口写入。用一个人为写入的反例证明检查有效。
- [ ] 按[总规格](../specs/2026-12-20-architecture-optimization-spec.md) §6.1 准备隔离基线，含未提交工具修复时先核对两边脚本内容一致。编写一份 T1–T10 对照脚本，放在 scripts/ 下并登记选测路由，两棵树都运行这一份。
- [ ] 优先复用合成 fixture。在临时目录构造多速率和无效点，记录样本公式、长度、dtype、时间范围及操作顺序。使用真实文件时只保留脱敏摘要，不把本机样本变成必需输入。
- [ ] 保存规范化结果，比较行顺序、复合身份、x/y 数组形状与类型、有限点逐值、NaN 位置、有效掩码、来源索引、轴组、颜色、问题码、过滤提示和成功计数。未经数值改动默认精确相等。用交换两个同名来源或移动一个样本的负例检验比较器。
- [ ] 记录原路径一次操作的组装、滤波、画布更新、结算和进度事件。增量命中可能无需完整组装，不能人为要求每次都全量重画。
- [ ] B0 结束时核对工具资格、反例、T8 调查及可用基线。工具无法完成测量或 B1 依赖的正确性判据仍缺失时，交付 A1 和 B0 发现，暂停 B1。

## 4. B1 和 B2 分开实施

### B1 提取时域数据组装

- [ ] 保留 _build_time_plot_data 的参数和兼容行为。入口按原顺序取得选中及可见通道、导航顺序、左轴优先、当前实际 View、范围、已应用 X 规则、轴组、曲线绑定、隐藏项、配色和已验证滤波设置。检查旧 custom_x 参数的实际语义，禁止用单个数组覆盖所有来源。
- [ ] 候选 ui/time_plot_data.py 接受一次调用所需的明确数据和可选进度回调。只保留所需元数据和数组引用，不深拷贝整个文件集合，不将临时请求存入工程或长寿命缓存。View 和会话变化后的下一次调用重新取值。
- [ ] 迁移 TimePlotBuildResult、TimePlotSlot、JitteredFilterNote 时保留原导入路径。沿用 [time_curve_bindings.py](../../../mf4_analyzer/ui/time_curve_bindings.py)、[time_xaxis.py](../../../mf4_analyzer/ui/time_xaxis.py)、现有信号准备及滤波函数。控件配置解析、探针重置、窗口字段写入留在适配边界。评审时检索 mf4_analyzer/，_time_filtered_names 只有写入没有读取，执行时复核后直接删除，不迁入新模块。
- [ ] **保持取值时机。** 以 B0 确认的有效路径为准，分别记录进度开始前的勾选、布局、范围、滤波与横轴，以及组装实际读取的文件、绑定、轴组、隐藏项和横轴。不要为构造请求提前读值，或将两次横轴读取擅自合并。保留当前绘图阶段只重绘进度条的行为，不增加事件泵。遇到 T8 混用按 §3.3 处理。
- [ ] **输入按需读取。** 十余处现有测试用 SimpleNamespace 直接调用 `MainWindow._build_time_plot_data(host, …)`，这些宿主没有 inspector、view_manager 或 _custom_xaxis_spec。适配层沿用原有缺省值，只在原来会读取时才读取，不能为了凑齐请求而提前访问。scripts/capture_sample_points_acceptance.py 也使用该入口。
- [ ] 控制导入代价。评审时用新进程实测，ui/inspector_sections/time_filter.py 会加载 QtWidgets 和 pyqtgraph，ui/view_state.py 会加载 QtWidgets。滤波规格和配色由适配层解析后传入，新模块不导入这两处。time_curve_bindings.py 会加载 PyQt5 但不加载控件，可以沿用。
- [ ] 不依赖 MainWindow 或 QApplication 构造即可运行 T1–T5、T10 的数据部分。补独立组装测试，建议 tests/ui/test_time_plot_data.py。保留真实窗口集成检查，识别“组装正确但传错 View”。
- [ ] 切换唯一调用点并移除已经迁走的分支。若需传入完整窗口或复制一套 X 对齐与滤波规则，停止该切片，缩到单个可验证函数。

#### B1 资源与收益检查

- [ ] 同一大文件分别执行无滤波全范围、范围裁剪、自定义 X 和滤波。记录源、行结果及画布收到的数组类型、形状、字节数和内存共享关系。可用 `numpy.shares_memory` 核对视图，区分必要的掩码、对齐及滤波输出和新增的整列副本。检查原始样本未被改写。
- [ ] 预热后以相同轮次重复切换多 View、开关滤波、切换 X、关闭全部文件和重开工程。记录每轮峰值和空闲内存。移除探针持有的引用、排空后台任务与 Qt 延迟销毁后，检查退役文件、旧数组和请求对象的弱引用。剩余引用须能说明责任方与释放时机。不要只凭一次 RSS 变化判断泄漏。
- [ ] 按总规格 §4.1 用同一组同名异轴信号证明，新模块可以不构造主窗口复现并区分错轴、缺失来源和滤波拒绝。列出窗口保留的读取与写入、迁走的规则和独立用例。若只能换文件位置，停止扩大拆分。

### B2 可选，仅提取有独立收益的绘图判断

_plot_time_on_canvas 使用窗口的 31 个成员，并改写 _last_plot_mode、_last_range_state、_overlay_primary、_last_filter_state_by_canvas 和 _last_time_render_context_by_canvas。**本波不新建 time_plot_coordinator.py，不移动这五项状态，也不移动绘图调用、进度或提示。**

- [ ] B1 完成 B3 验证并观察后，按收益决定是否另行安排 B2。保留 B1 可回退快照，无须以 Git 提交作为开工条件。候选 ui/time_plot_decisions.py 只放无副作用的函数，接收普通值并返回结果，不接收窗口、画布或控件。
- [ ] 提取范围限定为三项。一是范围与滤波状态的规范化及重绘依据，二是横轴标题所需的游标说明，三是完成后的状态栏文字。每项单独切换调用点，可分别撤回。
- [ ] 保留两处重绘依据的现有差异。全部隐藏时优先使用画布上次保存的依据，正常绘制时在组装后加入实际单位。空字符串单位与无单位不能合并。
- [ ] 保持原有短路顺序，即无文件、无选中、记录绑定、高风险确认、全部隐藏、组装、空结果、增量或全量绘制。保留用户操作与静默恢复的不同反馈。现有 _time_render_scope 与 TimeRenderGate 继续管理重入。
- [ ] 恢复仍由 View 路径按 `restore_visible_xlim(flush=False) → restore_visible_ylims → settle_view_restore()` 顺序完成，最终几何只结算一次。保留交互 150 ms 和离散单次 0 ms 定时器各自的职责。
- [ ] 用 T9 验证复用命中和失效两条分支，并复验 T8 的游标及缓存身份。无法保持顺序或无独立收益时跳过并说明。B1 可以独立验收。若执行 B2，重新验证受影响的 B3 场景并单独观察。

## 5. 检查与证据

A1 按第 2 节检查。B0 先验证探针、护栏和反例。B1、B2 沿用[总规格](../specs/2026-12-20-architecture-optimization-spec.md) §6.1，按 `scripts/select_test_gate.py --files <本次路径>` 及下表选择直接相关用例和边界，同一稳定快照复用已有结果。

| 范围 | 现有检查 |
|---|---|
| 状态边界与波末组合 | 改动状态写入时检查 `tests/ui/test_main_window_state_ownership.py` 和 B0 已建立的协作模块检查。波末按影响运行 `tests/ui/test_time_view_random_operations.py`、`tests/ui/test_view_interaction_roundtrip.py` 的默认用例 |
| 直接调用或替换两个绘图函数 | `tests/ui/test_main_window_smoke.py`、`tests/ui/test_main_window_overlay_risk.py`、`tests/ui/test_compute_progress_integration.py`、`tests/ui/test_timedomain_hotpath_perf.py`、`tests/ui/test_view_state_isolation.py`、`tests/ui/test_overlay_grid_ticks.py`、`tests/ui/test_ultraview_capture.py`、`tests/ui/test_view_channel_scope.py` |
| WWT | `tests/ui/test_wwt_import_flow.py`、`tests/ui/test_wwt_initial_view_contract.py`、`tests/ui/test_wwt_mixed_x_controls.py`、`tests/ui/test_wwt_record_only_plot.py` |
| B1 数据 | `tests/ui/test_time_curve_bindings.py`、`tests/ui/test_time_xaxis.py`、`tests/ui/test_time_filter_overlay.py`、`tests/ui/test_native_signal_consumers.py` |
| T10 直接消费组装结果 | `tests/ui/test_pg_timedomain_canvas.py::test_imported_can_holds_never_get_measured_cursor_rings`、`tests/ui/test_pg_timedomain_canvas.py::test_computed_curves_keep_pin_values_without_measured_rings`。两项为已有基础覆盖，补足时间平移、范围和自定义 X 切换 |
| 切换与所有权 | `tests/ui/test_time_view_ownership.py`、`tests/ui/test_time_view_capture_gate.py`、`tests/ui/test_view_switch_reentrancy.py`、`tests/ui/test_time_section_entry.py`、`tests/ui/test_side_by_side_section_switch.py`、`tests/ui/test_section_page_transition.py` |
| 恢复与绘制 | `tests/ui/test_pg_timedomain_canvas.py::TestViewRestoreSettlement`、`tests/ui/test_pg_timedomain_canvas.py::TestDiscreteSettle`、`tests/ui/test_pg_timedomain_canvas.py::TestAaBackstopLatch`、`tests/ui/test_time_canvas_frame_pixels.py` |
| 状态和导入边界 | `tests/ui/test_main_window_state_ownership.py`、`tests/ui/test_import_boundaries.py`、`tests/ui/test_pg_canvas_backref_invariants.py`。涉及信号连接时加 `tests/ui/test_no_lambda_signal_connections.py`，新导入和打包见第三波共用清单 |

B0 取得合格工具后采集基线，B3 复测候选。在真实 Cocoa 会话中先创建独立的 .state/ 证据子目录。以下示例为候选版。基线在独立 worktree 或经指纹核实的隔离副本中运行同一组命令，使用主仓库解释器的绝对路径和另一组文件名。两版交替运行，计时期间不跑其他测试。不要设置 offscreen。

```sh
mkdir -p .state/architecture/w1
QT_QPA_PLATFORM=cocoa PYTHONPATH=. .venv/bin/python scripts/probe_view_switch_quality.py time-mainwindow --json-out .state/architecture/w1/after-switch.json
QT_QPA_PLATFORM=cocoa PYTHONPATH=. .venv/bin/python -m scripts.probe_switch_smoothness --scenario section --reps 4 --assert-standards --out .state/architecture/w1/after-section.json
```

仅采信场景、环境与结束状态均有效的读数。`probe_switch_smoothness.py` 的 `--assert-standards` 要求 Cocoa、DPR 2、1600×950、无 PROBE_ 覆盖。环境不符单列未验，预算失败即使有 JSON 也不能判通过。该脚本用 `os._exit` 结束，仅用作计时参考，不能证明窗口关闭及资源释放。

scripts/benchmark_timedomain_interaction.py 直接构造单独的画布，不经过 MainWindow，**测不到 B1、B2 的改动**，只在意外触及画布时补跑并附加 `--assert-standards`。T1、T4、T6、T7、T9 由 B0 的对照脚本在真实 Cocoa 窗口中执行，自动记录绘制前、首个可见帧、稳定帧与下一次平移，并输出差异结论。比较初绘、切页可用时间、勾选反馈、平移尾部延迟和内存。固定面板尺寸、主题及缩放，分别检查两侧曲线、轴标题、空白区与旧图残留。若命中已有并排验收流程，沿用其测量，不另定预算。

## 6. 观察、回退及停点

- [ ] 建议在隔离的候选版本上实际使用 2–3 天，其他开发可在独立分支继续。先用脚本覆盖多来源滤波、自定义 X、分屏重排、工程往返和资源释放，并对照两次冷启动。仅对候选变动影响的场景重新验证和观察。
- [ ] 数据差异从 B1 的输入和行结果开始查。数据相同而画面异常时先核查输入身份与画布调用。若已实施 B2，先撤 B2 并单独验证 B1。仍有回归时只撤相关改动，重跑最小复现和 T6。A1 的独立导航可保留，回退后同步纠正路径。
- [ ] 交付变更清单、T1–T10 正确性与前后差异、测量工具资格、资源证据、收益对照、未验平台及遗留问题。只有导航通过时标为 A1 完成。B1 经 B3 验证并观察通过即可交付，单列 B2 未做或跳过的原因。停止在本波，不开始工程导入改动。
