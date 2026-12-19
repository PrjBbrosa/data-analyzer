# 五个 Section 并排 View 切换优化实施计划

2026-12-20 · 评审修订版，[执行记录与未验证项](../verify/2026-12-20-side-by-side-section-switch.md) · [行为规格与 Windows 验收标准](../specs/2026-12-20-side-by-side-section-switch-spec.md)

## 1. 执行顺序与边界

先让测量能抓住错误，再消除不完整呈现，随后减少重复工作。每一阶段都保留可独立验证和撤回的边界。规格 §7 是成绩判定的唯一口径。计划中的新增文件名和接口均为建议，现有入口以实施时工作树为准。

| 阶段 | 依赖 | 输出与退出条件 |
|---|---|---|
| T0 复现和测量 | 无 | D1、D2 旧版失败样本，五区方向表，Windows 实机基线或明确缺口 |
| T0.5 测量资格 | T0 | 先做冻结包小样本。证据不足时只作诊断，不启动大规模计分 |
| T1 识别两端布局 | T0 | 任何多窗格端点都不会启动单栏过渡，单栏对照保持原行为 |
| T1.5 布局验证 | T1 | 时域、FFT、2+2 确认挂载次序、真实几何和输入保护 |
| T2 合并整页显示 | T1 | 两至四张画布同次提交，正常路径无需等保护定时器，首个手势有效。P0 独立验收 |
| T2.5 前台复查 | T2 | 先复查 W0 与代表性四窗，记录剩余耗时及平台缺口 |
| T3～T6 按分区复用 | T2 | 时域、频谱、两种热图、频响分别通过无变化和单侧变化测试。P1 独立验收 |
| T7 协调画质与预览 | T2 后先量，T3～T6 后定案 | 首帧之后无集中长停顿，无永久降质、预览回退或资源残留。P2 验收 |
| T8 有条件的后台准备 | T7 后依据实测决定 | 只保留可证明有收益的实现，或提交无需并行的测量结论 |
| T9 实机验收 | T0～T7 和 T8 决策 | Windows 独立电脑按包型给出分项结论，其他环境单列 |

实施开始记录 HEAD、工作区文件清单、依赖与包型。调查版本为 `6e168ac0`，写作期间另有主题与工具栏提交至 `79742524`。用实施时的稳定快照重建基线，固定两版中与本专项无关的变化。不要清理他人修改或将用户工程放入样本、补丁和构建。所有临时数据、日志和录像放在隔离目录，仓库内使用 `.state/side-by-side-switch/`。仅在实施时写入新的验收报告。

### 1.1 本次执行进度

以下按验收证据标记进度。后续清单每一条包含多个条件，未全满足时保留复选框。

| 阶段 | 状态 | 可复查结果与缺口 |
|---|---|---|
| T0、T0.5 | 部分完成 | [场景生成](../../../tools/side_switch_scene.py)、[Qt 探针](../../../scripts/probe_side_by_side_switch.py)、[Windows 外部诊断](../../../tools/measure_windows_side_by_side.py) 已实现。GDI 无法证明逐刷新帧完整或 Qt 已接收输入。冻结包未取得计分资格 |
| T1、T1.5、T2、T2.5 | 源码已实现，前台待验 | 五区 80 个准入组合及真实控件切换回归。共同提交由 [SectionDisplay](../../../mf4_analyzer/ui/chart_stack/section_display.py) 管理。仍需前台逐帧检查、四窗和首次手势 |
| T3～T6 | 源码已实现，覆盖有边界 | 时域、FFT、时频、阶次和 FRF 按窗格复核。原始数据版本无法低成本核验、记录曲线绑定等保留原恢复路径。副栏焦点回归已覆盖四分析区，实机大工程待验 |
| T7 | 部分完成 | 延后并分批恢复画质，相同并排 FFT 画面的已测量会话继续计数。首次返回仍可能出现昂贵绘制，实机交互门槛开放 |
| T8 | 当前不新增线程 | 无变化返回未提交分析任务。最长阻塞落在真实 Qt 绘制中，未发现适合拆出的主要纯数据准备成本 |
| T9 | 未验证 | 仅有开发机和 Windows 11 虚拟机源码诊断。缺独立 Windows 设备、本地 Full/Lite、连续帧和输入回执，不能计算正式成绩 |

## 2. T0 先建立可失败的测量

### T0.1 可重建样本和方向

- [ ] 用 [合成信号生成器](../../../scripts/_switch_probe_inputs.py) 的 `make_csv(..., 32000, 6, 10000, eps=False)` 复建 W0，时域 A 取 ch3～5、B 取 ch0～2，频谱 A 取 ch3/4、B 取 ch0/1。两条路线分别建立，出发页为单栏。预先显式计算并等待成功，断言各自已经绑定，切换中不再点击计算。分别测 A 焦点和 B 焦点。
- [ ] W1 复用 [fluency_scene.py](../../../tools/fluency_scene.py) 的 7 路样本，保留原 23 步样本。新建独立的对比场景生成/准备入口。时域分别取 channel0～2、channel3～5，FFT 取 0/1 与 3/4，时频取 1 与 4，阶次取 2 与 5 并共用 channel6 转速，频响以 0 为输入，对比 1、2 两个输出。预检实际单位、转速选择和每个结果有效性，固定可复现的参数和已接受请求。若频响需要确认单位，使用带已知单位的合成数据及正常确认路径，禁止在产品中补造。W2 另设多输出和四窗。
- [ ] 先由真实 UI 或支持的工程格式创建关系，使用正常导入、显式计算和绑定流程。首次准备、热切换、状态变化分别编号。不得靠写入缓存或直接设置画布冒充 Windows 冻结包成功。记录源文件摘要、每侧可识别的峰值/图例、视口、颜色或游标标记。加入跨文件同名、两侧像素相似但结果不同的负例。
- [ ] 枚举 `time, fft, fft_time, order, frf` 的 5×4 个有向方向，断言没有缺项和重复计分。对每方向做单→单、单→并、并→单、并→并结构测试，共 80 个组合。主计分为 W1 的 20 个并→并、W1B 的 8 个时域与分析区双向单→并、W0 的两个原样本单→并。按组、方向和焦点隔离。
- [ ] 四个分析区各加单 View 双窗格、1+2、2+1、2+2，轮换 A1、B1、A2、B2 的有效焦点。内部联动、跨 View 联动、锁色阶、展开、窄窗、上下排列和有一栏为空采用重点组合，不做全量笛卡尔积。

### T0.2 两套独立证据

**源码诊断。** 扩展 [probe_switch_smoothness.py](../../../scripts/probe_switch_smoothness.py) 或共用其采样器新增独立场景。现有 `--scenario section` 仍按原四区 12 方向、原轻动效标准执行。新增场景必须含 FRF、两端布局、焦点和每个画布标识。用隔离 QSettings，记录以下事件，保留含父子关系的原始时间，不能累加嵌套耗时。

| 时间段 | 必记事件或计数 |
|---|---|
| 输入和离页 | 点击送达、导航代次、状态捕获、UltraView 抓取、动画准入及端点捕获、同步返回 |
| 目标恢复 | 控件投影、挂载/解绑、几何变化、各窗格复用与拒绝原因、缓存与已接受绑定、清空/建图/矩阵绑定/任务次数、联动和固定游标提交 |
| 绘制 | 每张画布的首个有效自然 paint 起止、是否来自 grab、AA、遮罩矩形及覆盖比例、请求和收到的确认、结束或取消原因、Qt 心跳最大间隔 |
| 后续 | 首次手势送达和结果、画质恢复、延后预览、线程与句柄、内存和退出码 |

**Windows 外部测量。** 复用 [Windows 驱动](../../../tools/measure_windows_fluency.py) 的进程归属、UIA、前台检查及 [设置保护](../../../tools/fluency_win32.py)。新增 `tools/measure_windows_side_by_side.py`，不改变原 23 步口径。现有 [fluency_capture.py](../../../tools/fluency_capture.py) 的单区域稳定判定和 [frame_metrics](../../../scripts/_switch_paint_metrics.py) 只能作起点。

- [ ] 同一刷新帧截取整个目标区域，按客户区物理坐标拆出 A1～B2、分隔条、坐标和附属区。禁止依次抓左右窗口拼接。对每个区域用已验证的源和目标画面特征分类为旧、正确新、合法空、空白、错误或未知。区分允许的 AA 差异、旧页残留和错误数据。保留原始帧时间与关键帧。
- [ ] 对照录制与不录制的开销。采样提前启动，输入触发不得含现有驱动点击后的固定等待、移鼠标或 UIA 查询。独立采窗口消息和队列回执。避免同步写图、强制重绘、提前结束动画或用点击探测清除遮罩。主成绩用无干扰前台采样，另跑真实首个手势，检查实际数值与焦点。若包中没有轻量回执，先验证非侵入式 UI 队列回执方案，无法证明时标未验证，不能把 WM_NULL 当成 Qt 已完成。
- [ ] 保留帧序号、刷新周期和最大采样间隔。使用可验证逐刷新覆盖的前台取帧或独立高速录制核对首帧。前后样本给出可见时间区间，计算窗格差上界。漏帧、区域遮挡、时间区间跨门槛时定向补测。单张终态图不能证明中间帧没有问题。
- [ ] 给分类器喂入正常、半页旧图、缺一栏、同色空图、先新再旧、四窗漏 B2、采样掉帧和整组超时的固定帧序列。给统计器加入样本不足、合并错误方向、应用崩溃和缺失回执的反例。覆盖 `tests/test_switch_smoothness_metrics.py`、`tests/test_fluency_capture.py`、`tests/test_fluency_results.py` 和新增专项测试。

**退出条件。** 在旧实现中复现 D1 的半宽遮罩、仅主栏参与和 D2 的未完成请求。自动化测试直接检查错误准入和残留，避免每条单测真的睡一秒。至少一次前台自然运行保留超时原因。W0 截图应能被分类器判错，W1 各区先出一轮分段表。没有实机时继续执行可验证的改动，保留可复建的 A 版，实机判定保持开放。

### T0.5 Windows 工具资格

- [ ] A 包先跑 W0 和一条 W1，检查已知坏帧与真实手势。B 包复测。用显示帧号或独立高速录像验证丢帧，量采样扰动。回执必须在目标输入处理和解锁之后且关联本次操作，缺失时相应证据标未验证。源码里的结果绑定、任务和重建计数独立取证。
- [ ] 在 1080p 125%/150% 先验证最大化工作区，另测能容纳的固定客户区。几何改变重建区域参照。验证两次 101 ms 变一次 240 ms 不能靠次数改善通过，检验抢占与超时分类。
- [ ] 实机或冻结包缺失时保留资格缺口，可并行做独立源码红测、实现和诊断，禁止将虚拟机、合成帧或源码结果升级为正式验收。

## 3. T1～T2 先消除分批呈现

### T1 统一单栏动效准入

- [ ] 在 `tests/ui/test_section_page_transition.py` 和新增的 `tests/ui/test_side_by_side_section_switch.py` 写红测。现有 `test_split_and_programmatic_admission_skip_prepare` 只覆盖从已显示的并排时域离开这一方向，新增反向、跨分析区、已挂载的 A+B 和尚未挂载但已记住 B 的目标。再测单栏动效中快速改向到并排。
- [ ] 在 `ui/main_window/` 的现有协调层集中解析两端身份和预期窗格。接入 [跨区入口](../../../mf4_analyzer/ui/main_window/window.py#L2675)、[分析标签入口](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py#L300)、[时域标签入口](../../../mf4_analyzer/ui/main_window/_view_mixin.py#L815)。不改变 `split_active()` 对当前可见时域的含义。缺少伙伴、ID 重用、页面未就绪或结构不明均保守直切，按现有业务规则修复关系。
- [ ] 任一端有多窗格时，在动画专用的缓存探测、截图和 token 创建之前返回直切。通过已有取消路径解除上一轮残留，先核对请求归属，不得误撤新一轮。保留正常离页捕获、单页重定向、空图和程序恢复分支。检查没有滞留的遮罩、输入拦截、定时器、画质 token、固定游标阻塞或过期信号连接。
- [ ] 运行新增准入测试及 `test_page_transition.py`、`test_page_transition_integration.py`、`test_section_page_transition.py` 相关单栏、空态、重定向与关闭用例。D1/D2 都应零动画抓取、零误建 token、零保护超时。仅通过这一项还不能证明整页同帧。

### T1.5 先证明布局顺序

- [ ] 用真实页面切换检查规格 §4.3。预检不挂隐藏伙伴，set_mode 后验证 current_mode、主副几何与浮动读数，再走合法恢复。对延后一轮的时域插入改向、外层绘制、关闭和异常。检查入口前已禁用更新的状态得到保留，旧请求不能释放新保护。实机优先检查 W0 和 2+2。

### T2 共同准备，统一显示

- [ ] ChartStack 负责公共展示边界，AnalysisSectionPage 提供已挂载的主副区域与真实画布，`AnalysisComparisonDisplay` 继续拥有绑定。主窗口协调业务恢复。复用已有状态持有者，不新增跨 mixin 的共享写入，不把业务来源判断塞给画布。
- [ ] 按规格 §4 先捕获源、解析目标、分离旧连接，再准备所有目标内容。把 `set_mode`、对比挂载、最后一次控件投影、视口与联动恢复纳入一次协调。优先对共同图表容器做短作用域的更新合并，保存进入时原状态，嵌套、异常和取消都要恢复。不能只冻结左区，也不要冻结整个窗口。隐藏时只做预检。确需下一轮布局按规格 §4.3 保持整页保护和导航抢占，在合法布局回调一次性提交或取消。验证真实 Qt 几何，不能删掉时域延后布局保护来强求同步。
- [ ] 统一枚举全部可见主画布，包含 `peer_cards()` 和时域副栏。准备结束后释放更新，再观察自然 paint。参考 [现有多画布确认和固定游标提交](../../../mf4_analyzer/ui/chart_stack/stack.py#L1949) 的按对象去重和失效处理。直切不伪造动画 token，不把绘制确认变成阻塞式等待。测试同时检查视口可见与屏幕实际内容。
- [ ] 对时域的 `TimeRenderGate` 和 FFT 的延后入口执行同一代次与归属核验。模拟回调乱序、重入、同 ID 换对象、关文件、切项目、切主题、隐藏、最小化、销毁画布和绘制异常。每次仅最新合法请求可以交付。无效回调不触碰已销毁 Qt 对象。工作线程完成不能借旧展示代次改变当前界面。
- [ ] 验证焦点 B2 的选中项、有效参数、提示、标签、固定游标和工具栏一致。执行 `test_time_section_entry.py`、`test_view_switch_reentrancy.py`、`test_analysis_comparison_stack_contract.py`、`test_analysis_linked_view_restore.py`、`test_analysis_comparison_expansion.py`、`test_pinned_cursor_lifecycle.py` 相关用例。前台 W0 加四区各一次 2+2，检查连续帧及首次输入。

**P0 退出条件。** 80 个方向与布局组合通过结构检查，D1、D2 在具备连续帧证据的平台上消失。记录仍慢的方向和时间段。若取消单栏动画后仍有裸白或早露一栏，回到公共布局提交边界修复，不用延长遮罩或延时补画。

- [ ] 复现四个分析区均有对比、最后停在频响时的关闭。核对 `chartHintBar` 的父对象、非当前页提示条隐藏和返回后的快捷帮助入口。检查最后一个窗口关闭信号、Qt 正常返回和进程退出码，禁止只看主窗口不可见。

### T2.5 先查实际观感

- [ ] 重跑 W0、单栏对照和四窗，检查首次操作、分栏暴露、布局重绘与 1000 ms 超时。实机缺席时记录已有平台和证据层级，保留未通过的验收项。确认职责边界后分别集成复用。

## 4. T3～T6 让未变画布直接恢复

**共同前置。** 先用成对测试冻结每个窗格的业务结果、视口和画质，在相同输入下比较保留路径与强制走原合法恢复路径。另用已知峰值、范围、通道身份、提示和真实手势独立校验，防止两条路径一起错。每个分区至少测全命中、只变 A、只变 B、两边变化、缓存丢失、同键换结果、旧任务晚到、几何变化、同名不同来源和同 ID 替换。记录拒绝复用的原因。

只复用成功呈现过的内容。先检查绑定、缓存固定、结果版本和提示，再决定是否跳过重建。保留授权后仍同步必要的控制状态与有效参数。缓存固定、图表固定游标是两种不同资源，分别验证。每阶段单独启用、测量并可局部撤回，避免一次改写全部分区。

- [ ] 核对机械解绑再登记与实际换绑。按规格 §5.1 验证共享 X、B 草稿 Y、仅 B 解绑、晚到、切回及保存重开。运行 test_analysis_source_scope.py、test_analysis_explicit_refresh_contract.py 和 test_analysis_project_explicit_compute.py 的相关用例。保留合法单栏恢复调用，局部更新与清图分别计数。

### T3 时域

- [ ] 责任入口为 `window.py` 的 `_render_time_section_entry`、`_plot_time_preserving_xlim` 和 `_plot_time_on_canvas`，`_view_mixin.py` 的绑定与恢复，以及 `_state_holders.py` 的 `ViewFocusState`、`TimeRenderGate`。先测主副焦点分别切回。记录实际绘图对象、结算对象和两栏最终 X/Y。副栏绘图却固定主栏结算的行为需有回归保护。
- [ ] 给主副画布各自核验 View 对象、通道顺序与显隐、曲线绑定、数据或派生版本、滤波、X 轴、范围、布局、刻度和外观。检查现有 render context 覆盖的字段，缺项按变更事件补齐。不得使用共享导航当前勾选推断未聚焦栏的内容。无选中、仅记录、无效自定义 X、源部分关闭各有明确预期。
- [ ] 全命中时不再进入数据构造、选择增量和 `plot_channels`。变化时沿用增量或完整恢复路径，必要时显式按该 View 构建。共用控制投影只在最终拥有者生效。完整恢复遵循 `restore_visible_xlim(flush=False)` → `restore_visible_ylims` → 刻度和锚点 → `settle_view_restore()` 一次，不以重置缩放换取速度。
- [ ] 运行 `test_time_view_ownership.py`、`test_time_view_capture_gate.py`、`test_time_curve_bindings.py`、`test_time_subplot_viewport.py`、`test_timedomain_mode_switch_empty_frame.py` 相关场景，补保存重开、重排换位和同 ID 对象退出。检查一侧空时另一侧仍可立即操作。

### T4 频谱

- [ ] 跟踪 `_apply_active_analysis_context` 下已挂载对比页直达路径及原 `_on_analysis_view_switched(render=False)` 路径、`_restore_remembered_comparison`、`_present_comparison`、`_render_bound_analysis_panes` 到 `_enter_fft_mode`。对每个窗格分别统计 `_plot_fft_entries`、`plot_spectra`、预览刷新和曲线对象身份。判明哪一步在延后检查之前已经做了重建。
- [ ] 在真正清曲线前判定。把同一请求内已处理的范围细化到窗格，不允许只记整个 View 已处理就掩盖 B2 变化。延后入口仍需确认当前焦点来源、时间范围、参考值和合法展示状态。A 未变 B 已变时只恢复 B，预览独变时不清频谱，命中时复用两边的 `begin_section_reveal` 生命周期。
- [ ] 运行 `test_fft_section_reveal.py`、`test_pg_line_canvas.py`、`test_analysis_comparison_cursor_contract.py`、`test_analysis_comparison_state_contract.py`、`test_analysis_view_comparison.py` 相关用例。现有 `test_return_to_section_renders_each_comparison_side_once` 未覆盖 FFT。新增已计算 FFT 的完整路径，分别验证状态恢复和真实重建次数，防止用函数调用数代替最终内容。

- [ ] 对非焦点 B 修改 Auto 参考库和单个来源参考值，核对幅值与单位。Manual 作为无关变动对照。

### T5 时频与阶次

- [ ] 沿用 `_heatmap_picture_is_current`、`HeatmapRevealBook`、现有热图输入构建器、色阶协调器和 `pg_canvas/heatmap_canvas.py`。先追踪每侧输入实际来自哪个 View，测试 A/B 不同参数、不同来源、不同 RPM 和右侧焦点。不得机械删除单窗格保护。
- [ ] 用所属窗格的已绑定结果和已应用显示条件作无副作用的判定，区分矩阵变化与色条、切片或视口变化。核对组状态后再保留，恢复期间不向其他窗格传播临时范围。一次恢复完成后重连内部和跨 View 关系。覆盖不同锁定组、手柄尚未提交、隐藏切片、解除联动、颜色单位不兼容、单侧空、动态增减窗格。
- [ ] 运行 `test_heatmap_color_state_integration.py`、`test_heatmap_color_coordinator.py`、`test_heatmap_focus_ownership.py`、`test_heatmap_multichannel_views.py`、`test_pg_heatmap_canvas.py` 相关用例。检查矩阵/色条/切片同帧正确、联动实际范围及 RPM 归属。时频和阶次分列，不以一种热图代验另一种。

- [ ] 审核 _store_analysis_result 的 forget_section 全区失效和各画布记录，按结果依赖重验。补独立 B、隐藏 C、共享键替换、锁色阶、工程清空及 test_analysis_multiview_integration.py 相关用例。

### T6 频响

- [ ] 在 `_frf_mixin.py` 的 `_render_bound_frf_pane`、`_set_frf_overlay` 和 `_flush_frf_overlay_render` 核对单对/多输出的绑定、状态和延后刷新。使用 `frf_coordinator.py` 已有请求身份，计数 `pg_canvas/frf_canvas.py` 的 `set_result`、`set_results` 以及 `full_reset`。
- [ ] 逐对核对结果和显隐，焦点或图例改变时只更新受影响显示。若局部更新无法证明正确，走该窗格的合法恢复。测试 A 单对+B 多输出、部分失败、全部不可用、组内晚到、替换输出、频率尺度不兼容、关闭后重用 ID。确认备注、光标、读数、三行与物理 Hz 一致。
- [ ] 运行 `test_frf_explicit_result_contract.py`、`test_frf_overlay_window.py`、`test_frf_overlay_ultraview.py`、`test_frf_canvas.py`、`test_frf_output_change_refit.py` 相关场景，验证不同焦点下缓存固定、过期提示、手动范围和导出。

**P1 退出条件。** 五区每个复用命中均有零重建证据。仅改一侧时，另一独立侧不重建。命中也必须正确恢复焦点、联动与编辑归属。共同运行 `test_analysis_view_cache_residency.py`、`test_analysis_result_state.py`、`test_analysis_view_comparison_regressions.py`、`test_analysis_comparison_interaction_contract.py` 的受影响用例。记录每分区相对 T2 的收益和剩余误差。

## 5. T7 画质和 T8 并发决策

### T7 切换后仍要能操作

- [ ] 以 T0 和 P1 的持续采样定位第一帧之后最长的绘制、AA 升级、UltraView 抓取、布局和重复控件投影。先测每项包含时间及其子项，按方向排序。禁用单项的实验只供归因，正式成绩保持正常功能。
- [ ] 复用 `ChartStack` 的画质持有/释放语义和四类画布各自的管理器。区分当前单页动画持有者和并排短期准备，不能覆盖单槽 token。用实际绘制完成、取消和隐藏信号处理恢复，必要时分批安排允许升级的画布，交互输入优先。直接切换没有动画结束信号，需有独立可验证的释放路径。
- [ ] 延后预览只在来源、内容版本、尺寸与遮挡条件仍正确时执行。切走后无法重建的预览保留原捕获时点。检查跨 View 对比截图范围、FRF 图例、固定读数、用户显式导出与预览相互独立。不得让旧预览回写当前页。
- [ ] 在 W2 连续切换、滚轮、拖动、隐藏再显示、快速改向和关窗下核对最终画质、预览、信号计数、堆积任务与资源。按相同输入做至少 50 次往返，按每 10 次稳定后记录进程私有内存、GDI/USER 句柄、活动画布和未完成任务。退出后核对进程、子进程和实际退出码。持续增长要归因并修复或标未通过。
- [ ] 聚焦 `test_pg_quality_backstop.py`、`test_pg_timedomain_canvas.py` 的 `TestInkBudget`、`TestAaBackstopLatch`、`TestViewRestoreSettlement`、`TestDiscreteSettle` 以及频谱、FRF 和热图的画质用例。对照切换前后静止画面，验证高成本场景依旧允许受保护的降级。

- [ ] 补 test_discrete_quality_hold.py 的已稳定 AA、持有期间静置超过 150 ms、重复持有、取消、隐藏和手势中释放。逐条核对曲线 AA 与实际计时器，禁止单看 token。按规格 §7.2 各偏移测首次输入和末次读数。

### T8 只处理剩余的可并行成本

- [ ] 若 W0/W1/W1B 已过且 W2 无显著回退，或主要耗时为 Qt 绘制、布局、预览抓图，则不增加线程。记录分段结果与决定。若主时间花在绘制，回到 T3～T7 查重复工作及画质调度。
- [ ] 若同机重复样本显示超标方向有能独立执行的纯数据准备，先选成本最高的一项做同步与单后台任务对照。计入快照、排队、复制、内存和返回 GUI 的总成本。再按测量决定是否允许第二项并发。禁止直接把 `_render_comparison_view` 或 Qt 绘制移到线程池。
- [ ] 只有收益覆盖调度成本且没有输入、内存和正确性退化时才保留。限制运行数、等待数和临时字节，超预算回退当前合法路径，优先取消被替换任务。乱序、失败、替换、销毁和关闭须有测试。若提取数值准备，先冻结空、短、非有限值、dtype、形状、长度、时间对齐及边界输出，再验证同步/异步一致。无必要时不新增执行器。

## 6. T9 验收与交付

### 6.1 日常验证与集成

测试名未写目录时位于 `tests/ui/`。新增测试先证明旧行为失败，每步只跑本步受影响的用例，复用相同快照上的有效结果。示例为 T1/T2 现有入口，新增用例按实际落点加入。

```bash
TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. \
  .venv/bin/python -m pytest -q \
  tests/ui/test_time_section_entry.py tests/ui/test_view_switch_reentrancy.py \
  tests/ui/test_section_page_transition.py tests/ui/test_page_transition_integration.py
```

- [ ] 集成后按影响运行 `test_main_window_state_ownership.py`、`test_pg_canvas_backref_invariants.py`、`test_import_boundaries.py`、`test_no_lambda_signal_connections.py` 和 `test_qsettings_isolation.py`。新增打包模块再跑 `tests/test_packaging_imports.py`，涉及中性层再跑 `tests/test_signal_no_gui_import.py` 等对应边界。不得拓宽白名单。无交互更名时不改帮助。若实施另行变更交互，需同步 hints 与 quickref。
- [ ] 在独占的 macOS Cocoa 参考机串行执行既有[绘图性能标准 §10](../specs/2026-07-26-plot-performance-standards.md)，分别用全新进程执行第一条三次、第二条两轮。单页门槛和合成样本不变，另外运行新的并排场景。

```bash
.venv/bin/python -m scripts.benchmark_timedomain_interaction --assert-standards
.venv/bin/python -m scripts.probe_switch_smoothness --scenario section --reps 4 --assert-standards
```

### 6.2 Windows 正式对照

- [ ] 按规格 §7 单独冻结 A/B 的源码清单、依赖、构建参数和 EXE 摘要。在实际 Windows 电脑本地盘验证 Full、Lite 和用户常用缩放，先 W0 确认基线能检出问题，再 W1、W1B 和 W2～W4。两包各自比较，不能把 Lite 的结果归给 Full。禁止用关闭动效的候选与开启动效的基线比速度。
- [ ] 开发筛选只测改变的方向。最终稳定快照才执行每包型至少 5 对交替测试。每版每对一圈预热，随后四圈，W0、W1、W1B 各方向分开统计。每版每包型至少 (2+20+8)×20 = 600 条主计分记录。外部采样不全时保留原始证据，按规格补齐。另测首次立即输入和大工程，不计入主分数。
- [ ] W0、W1、W1B 固定 A1 焦点做主计分，B1 焦点另跑回归，不混入 A1 样本。根据规格 §7.2 逐方向核对整页首次有效显示 P95 ≤100 ms、可操作 P95 ≤150 ms、同步差 ≤1 个刷新周期、混合帧为零。另测 W2 标准 2+2 的 150 ms 目标和 W3 最后一次导航。W3 时分别在 B1/B2 聚焦下触发新结果、换页和关闭。W4 核对原单栏动效仍正常。
- [ ] 按同机同方向报告首次手势、首帧后停顿、最终画质和退出。每次记录机器、包型、版次、配对/圈次、操作 ID、源目标、布局、焦点、结果身份、画面证据、采样间隔、排队回执、错误及退出码。CPU 时间和外部等待分别报告。实机当前不可用时可先做 Windows 虚拟机对照，保留实机未验证结论。
- [ ] 在 `docs/analyzer/verify/` 输出本专项报告及复建指令，附每个方向原始数值索引、关键帧与异常清单，排除私有路径与用户数据。执行 `git diff --check`、变更范围及经验状态检查。不得以文档完成、单元测试、虚拟机或进程异常退出前的部分结果声明实机通过。

### 6.3 失败时如何收敛

保留公共协调、时域、频谱、热图、频响、画质调度和可选后台准备的独立改动边界。回退时仅撤对应路径，复跑该区单栏、两栏、受影响的联动、W0 和首次操作，不增加用户开关。

| 发现 | 返回阶段和保留范围 |
|---|---|
| 半屏旧图、保护超时、动画残留 | 回 T1 核对两端与抢占清理，再查 T2。禁止延长超时 |
| 无遮罩仍有缺栏、坐标回跳、首个手势丢失 | 回 T2 检查实际提交边界和目标绑定。单栏正常路径继续保留 |
| 某栏复用后内容过期或范围错误 | 仅撤该种复用条件，恢复合法局部绘制，保留 P0。该项性能仍记未达标 |
| 首帧快但后续卡顿、持续模糊、资源增长 | 回 T7 核对释放、真实耗时和任务积压。优先移除新增调度，保留正确性 |
| 并发收益不稳定或存在竞态 | 撤 T8，保留已验证同步路径。报告未达标项和剩余成本 |
| 仅 Windows 冻结版失败 | 固定本地包、DPI、现场输入和依赖，在同机源码/冻结包对照。按包型挂起结论，不扩大到无关功能 |
