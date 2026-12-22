# TraceLab 主窗口启动提速计划

2026-12-14 · **已关闭（2026-12-22，用户决定）**，主要一项已被后续改动覆盖，其余不再实施，见[稳定化整合计划](2026-12-22-stability-consolidation-plan.md) §4。以下为原计划。后续按 T0 → T1 → T2 → T3 → T4 执行，T5 由剩余瓶颈决定，T6 验收。

**目标是从点击启动到能直接操作时域主界面的时间减半。** 优先让用户能立即打开文件、拖入数据、操作 View 或切换分析页。第一帧就要有正确的主题、布局和可用控件。首屏之后的第一次点击也计入验收。

## 1. 范围与基线

沿用 [Windows 启动与空闲预加载计划](2026-09-22-windows-startup-and-idle-preload-plan.md) 已落地的模块延迟导入、分析图表延迟构造和启动计时。保留现有启动反馈与主窗交接、PyQt5、pyqtgraph、文件导入进程及数据契约。本轮不改 DSP、导入算法、绘图质量、安装包类型、版本号或用户操作。

初查基于 `main` 的 `19615d26` 及当时未提交的主题等改动。Apple M5、Python 3.12.16、Qt 5.15.14、Precision Light、offscreen。本机原始记录在 `.state/perf-analysis-20261214/`，执行时重新冻结对照版本，不依赖该目录存在。

| 观察 | 证据与判断 |
| --- | --- |
| 新进程到交互探针回包中位数 1,625 ms | 5 次新进程，未清系统缓存。含工具观察和通信时间，不能当成 Windows EXE 或物理点击延迟。 |
| Python 入口至首次 Paint 1,268 ms，其中主窗构造 877 ms | 约 69% 花在构造。另有 GUI 导入 196 ms、应用准备 76 ms。各段分别取中位数。 |
| Inspector 构造约 346 ms，主窗 `_init_ui` 直接调用的 6 次 `addWidget` 合计约 213 ms | 单次 cProfile，包含下层调用。先逐处计时，再判断挂载、重新设父对象、字体和样式匹配各占多少。不能把嵌套时间相加。 |
| 最近打开弹窗构造约 99 ms | 约 95 ms 落在首次 `setModel`。可能包含一次性字体初始化，需检查是否转移到别的控件。 |
| 样式安装到显示并处理一轮事件，原路径 1,028 ms，延后安装 522 ms | 单次局部实验，图表宽度由 858 变为 774 px，**该方案当前不合格**。删掉约半数样式只降到 966 ms。 |

构造耗时即使减半，按当前样本也只节省约 439 ms。交互时间减半需要节省约 813 ms。因此每步都看端到端收益，另查首次绘制、空闲任务和工具观测延迟。禁止按局部加速比推算整机达标。

## 2. 怎样判定更快

以下为本计划建议指标。执行前固定测试环境和比较规则。以同机、同包型、同主题、同设置的改前中位数为分母。不同平台分别报告。

| 指标 | 计时边界 | 目标 |
| --- | --- | --- |
| 主界面可见 | 启动请求至主窗首次完整出现，前台录屏核对 | 减少 ≥ 50%，同时报告首帧与稳定帧 |
| 主界面可交互 | 工具发起启动至收到主窗排队探针回包，`interactive_ns_from_spawn` | 减少 ≥ 50%，当前 Mac 离屏参考约 810 ms |
| Qt 启动阶段 | `qapplication_ready → mainwindow_constructed` 及 `python_entry → first_frame` | 当前 Mac 离屏参考分别 ≤ 400 ms、≤ 650 ms。更改阶段顺序时另列同边界总耗时 |
| 首次操作 | 首帧后立即输入至相应控件可操作或请求被接收 | 逐项中位数较改前增加不超过 max(20 ms, 10%)，无丢失或重复 |
| 首开文件 | 选定同一文件至通道登记完成，另记启动至登记总时间 | 同一候命状态下中位数增加不超过 max(50 ms, 10%)，报告实际命中率 |
| 首屏后流畅性 | 启动后首个可见 Paint 起 5 秒及全部空闲准备期间，分别采事件循环心跳 | 相邻回调间隔扣除设定周期后 P95 ≤ 50 ms，最大 ≤ 100 ms。可选准备累计可用空闲时间目标 ≤ 5 秒 |

**结果分开判定。** 同时满足可见、可交互及首用保护线才称该环境启动提速一倍。未达时列实际节省、剩余最长阶段和原因。发生错位、闪白、卡死、交互丢失、结果变动或状态污染时，拒绝对应改动。Windows 未实测则记 `UNVERIFIED`。

## 3. 实施顺序

### T0　建立可重放的启动对照

- [ ] 记录 HEAD、相关工作区差异和未跟踪依赖的指纹、包型与 EXE 哈希、机器、Qt、主题、字体、缩放、屏幕、窗口尺寸和设置快照。隔离 QSettings、日志和缓存。前后版本用相同初始值，不覆盖真实使用记录。主题工作若并行变更，先固定两边相同的主题版本。
- [ ] 用 [现有启动工具](../../../tools/measure_windows_startup.py) 跑真实入口。读取 `marks.jsonl`、`tool_timeline.jsonl` 和 `summary.json`。工具时钟只比较启动、消息接收、探针发送和回包。应用时钟只做内部阶段差。单列 Paint 标记到工具观察的延迟、探针往返、首个 `page_ready` 的位置。探针轮询或等待策略前后保持一致。
- [ ] `app.py:_arm_startup_observation` 在 Paint 事件进入时打点。前台用同一录屏时间轴标出启动、完整时域首帧、首个操作反馈及后续布局变化。启动提示、`show()` 返回、零延迟定时器和预加载完成均不能替代主窗可用证据。
- [ ] 单独做一次带插桩归因。拆 `MainWindow._init_ui` 中各控件构造与挂载、分栏尺寸计算、`_connect`、启动交接、首次绘制及每次空闲任务。记录 `ParentChange`、`Polish`、`StyleChange`、`LayoutRequest` 次数和触发对象。计时成绩用无 profiler 的进程。
- [ ] 现有工具回包后退出。另用独立长驻探针观测首用与空闲期，首帧后排入操作，不等待预载完成。每个首用场景用新进程。分别测立即操作与空闲后操作。用事件、登记结果及超时判断结束。

源码示例，单次运行自动分配目录。

```bash
TMPDIR=/tmp MPLCONFIGDIR=/tmp PYTHONPATH=. .venv/bin/python tools/measure_windows_startup.py \
  --package-type source --qt-platform offscreen --perf-root .state/startup-main-window/before
```

**验证**　计时工具若需修改，先跑 `tests/test_startup_timing.py`、`tests/test_startup_entrypoints.py` 和 `tests/test_startup_import_boundary.py`。补探针成功、超时、错误会话和未收到回包的用例。T0 仅建对照，不跑全量套件。

### T1　减少主窗挂载过程中的重复布局

- [ ] 从 [MainWindow._init_ui](../../../mf4_analyzer/ui/main_window/window.py#L552) 入手。现有 Toolbar、三栏控件、splitter 和 strip_row 多处先挂主窗再进入实际容器。根据 T0 逐处耗时，优先试验先建最终容器，再创建和挂载子树。保留原来应用完整样式的时序。
- [ ] 检查 QSplitter 自动接管子控件的行为，避免重复插入和顺序变化。核对构造函数中经 `parent()`、`window()` 获取宿主的调用。保持导航、时域、Inspector 顺序、折叠、临时展开、焦点及快捷键行为。
- [ ] 记录 `FileNavigator.expanded_minimum_width()`、`default_expanded_width()`、`splitter.sizes()`、Inspector 固定宽度与画布区域。按当前字体和实际内容求宽度。只合并输入未变的重复计算，保留字体、样式或内容变化后的必要重算。
- [ ] 在构造结束、第一帧、事件队列稳定、首个分析页准备完成四个时点检查几何。不得硬编码 858 px 或在窗口出现后补跳一次布局。

**验证**　`tests/ui/` 下的 `test_file_navigator.py`、`test_side_panel_widgets.py`、`test_side_panel_interaction.py`、`test_layout_probe.py`，以及 `test_main_window_smoke.py` 中的首屏用例。补同尺寸三栏几何和折叠后复原断言。若挂载事件与总耗时均无明确改善，撤掉该试验。

### T2　从启动路径移出“最近打开”弹窗

- [ ] [Toolbar._make_open_split](../../../mf4_analyzer/ui/toolbar.py#L476) 只建可见按钮。取消构造阶段为初始化而创建弹窗和投递空列表的组合，改由 Toolbar 按需创建并持有单个弹窗。保留外部显式 `set_recent_entries(...)` 后即可访问已填充弹窗的现有行为，包括空列表。
- [ ] 按钮和 `CommandCoordinator._on_open_recent` 共用入口。保留 `recent_menu_about_to_show → _populate_recent_menu → prepare_open()`，每次真正打开只刷新一次，已显示时重新聚焦。初始化、连接、关闭防抖及销毁后清理均由 Toolbar 负责，不影响 Batch 的独立弹窗。
- [ ] 对照首次打开、第二次打开及从未打开直接退出。若 `setModel` 成本只是转移，按首用保护线决定空闲时提前准备或放弃本项。空闲准备只创建控件，不能提前读最近路径、检查文件存在性或启动额外导入进程。

**验证**　`tests/ui/test_toolbar.py`、`tests/ui/test_recent_open_popup.py`、`tests/ui/test_open_and_save_entry.py` 的最近记录用例，以及 `tests/ui/test_import_coordinator.py::test_opening_the_recent_menu_prepares_the_reader`。补未打开时零实例、首开单实例、反复打开无重复信号、销毁安全的测试。

### T3　时域优先，按需创建四个分析参数面板

先用 FFT 走通，再依次推广至 FFT vs Time、FRF、阶次。实施中每完成一种就验证一次首次进入与再次进入。保持未迁移页面可用。

- [ ] [Inspector](../../../mf4_analyzer/ui/inspector.py#L251) 保留常驻的横坐标、时间范围、滤波、时域绘图及帮助。由 Inspector 持有分析面板，区分只查已建实例和按需创建。保留 `fft_ctx`、`fft_time_ctx`、`frf_ctx`、`order_ctx` 既有访问方式。按分区定位组件，避免依赖创建顺序的固定页码。准备隐藏页时不改当前页或移动共享时间范围组件。
- [ ] 先消除隐式全量创建。[AnalysisContext.section_ctx](../../../mf4_analyzer/ui/main_window/analysis_context.py#L125) 和 `Inspector._place_range_group_for_mode` 目前先求四个属性的值再取一个。改为只解析目标。审查 `getattr`、`hasattr`、元组遍历、保存、关闭和清空路径，给四个实际构造函数加测试计数，计数本身不能触发创建。
- [ ] 拆开 `Inspector._wire` 和 [MainWindow._connect](../../../mf4_analyzer/ui/main_window/window.py#L1535) 的常驻接线与分区接线。实例就绪后绑定一次，覆盖标题、预设、信号源、FRF 配对、计算与显示参数、dB 参考值、自动 NFFT 和备注。保证注册前已创建、注册后新建、空闲与前台同时请求都只绑定一次。保持图表和参数面板各自的就绪状态。
- [ ] 区分“更新用户意图”与“刷新已创建控件”。追踪 `_apply_audio_weighting_default`、`_on_file_activated`、采样率回显、预算提示清理及预设恢复。未建面板首次投影读取当前来源、View 和窗格的有效状态，绝不能漏掉音频默认 A 计权或覆盖已保存的显式选择。复用现有状态所有者，禁止缓存旧会话文件对象。
- [ ] [工程恢复](../../../mf4_analyzer/ui/main_window/_project_io_mixin.py#L3342) 继续恢复用户意图，等待用户主动计算。立即打开非时域工程、未访问页保存再打开、比较窗格、同名通道和项目 A → B 均需验证。首开保留 `_schedule_first_show_settle`，确认表单行距、滚动、帮助和范围归属。

**验证**　先扩展 `tests/ui/test_analysis_deferred_charts.py` 与 `test_inspector.py`，锁定默认空白启动至首帧四个分析面板及分析画布均为零，禁用空闲时直达任意分区只创建目标。再跑同目录 `test_inspector_first_show_layout.py`、`test_analysis_context.py`、`test_analysis_view_bridge.py`、`test_smart_default_weighting.py`、`test_db_reference_controls.py`，以及 `test_project_session.py` 的非时域、比较和显式计算用例。失效或失败路径不得留下半绑定实例。

### T4　首帧之后把主线程优先留给用户

- [ ] 复用 [StartupCoordinator](../../../mf4_analyzer/ui/main_window/startup_coordinator.py)，从 T2、T3 起就用同一个调度者。保留 `ChartStack.ensure_analysis_page_ready` 与图表就绪回调的原语义。面板与图表拆成独立步骤，弹窗仅在 T2 实测需要时加入。不要把图表已就绪误判为面板已绑定。
- [ ] 当前 `showEvent` 排入零延迟任务，调度者已有 200 ms 输入静默期和 25 ms 步间隔。核实首次 Paint 已发生并已回到事件循环再执行可选工作。运行时不依赖诊断探针连接或回包。禁止 `processEvents()` 嵌套等待、后台线程创建 QWidget 或整批同步创建。
- [ ] 用户点击、快捷键、工程恢复和导出需要的目标优先。同步调用者返回时必须已有可用对象，异步请求完成时校验当前会话和目标。连续切页、切换项目、隐藏、最小化、恢复及关窗时不能让旧任务覆盖新状态。保留禁用空闲和强制提前建图的诊断模式。
- [ ] 每个可选步骤计时，目标 ≤ 16 ms。超预算先拆实际控件子树或推迟到明确需要时，测量首用代价。仅加长定时器间隔无法缩短正在执行的构造。输入、拖动、模态窗口、导入、绘图、恢复和计算繁忙时让出可选任务，失败可诊断且不循环重试。
- [ ] 保留 `ImportCoordinator` 的独立候命和打开前准备。当前真实窗口显示后计时 750 ms，offscreen 默认跳过。实机记录子进程启动与主线程停顿是否重叠，再决定是否调整调度。不能通过关闭候命改善启动成绩。

**验证**　`tests/ui/test_startup_preload.py`、`test_analysis_deferred_charts.py`、`test_analysis_section_page.py` 和 `test_import_coordinator.py` 中候命与关闭用例。补“只建图／只建面板／两者已建”、输入抢占、准备失败后显式重试、会话失效和关闭时取消回调。空闲准备不能改变选区、视口、dirty、View 或提交计算。

### T5　按剩余瓶颈决定是否调整样式时序

T1–T4 达标就跳过。若仍未达标，按同一计时口径重新排序。仅当样式和布局仍是主要成本时执行本项。

- [ ] 单独比较现行顺序与“先搭必要控件树，完整 QSS 一次安装，在首次显示之前完成样式处理和尺寸决策”。跟踪导航最小宽度、通道树不可裁剪宽度、字体度量、分栏初值和侧栏控制器保存的默认宽度，定位 84 px 差异来源。优先局部修正布局顺序。
- [ ] 保持 [主题契约](../specs/2026-12-13-graphite-dark-theme-spec.md)。GUI 模块导入前选主题，Fusion 就绪后按主题安装调色板，完整 QSS 只装一次。检查 tooltip 样式代理、下拉框外壳、消息框、图标和布局探针。独立 Cockpit 入口保持原行为。
- [ ] 维持 `StartupHandover` 唯一负责显示，启动提示隐藏确认或既有降级路径后只显示一次。不得先展示无样式主窗、删除交接保护、移动打点掩盖成本或显示后再次安装 QSS。若不能保持像素与几何，放弃此变体，保留已验证的独立优化。
- [ ] 若剩余等待集中在 Python 入口前、GUI 模块导入或启动反馈交接，记录可归因的时长与理论收益上限。将 Windows 加载或打包专项单独列出，不继续扩大本轮 UI 改造。

**验证**　`tests/ui_kit/` 下的 `test_theme_registry.py`、`test_app_palette.py`、`test_qss_theme.py`、`test_stylesheet_parses.py`，以及 `tests/ui/test_layout_probe.py`、`tests/ui/test_inspector_first_show_layout.py`、`tests/test_startup_splash_integration.py`。固定字体、DPR、图标路径、设置和主题，自动比较三栏几何、工具栏、标题、按钮、圆角和稳定区域像素，核对第一帧无主题闪烁。

### T6　真实入口验收与取舍

1. 每步先跑所属测试和小样本计时。最终候选与 T0 在同机交替测热启动各 10 次，列中位数、最慢值、失败次数和原始序列。冷启动单列，Windows 以重启后首次启动为一轮，前后各 3 轮。缺样本明确标记。超时、异常退出、无窗口或缺回包全部保留。
2. 分开报告 Mac offscreen、Mac Cocoa 前台、Windows 前台源码和新的 Windows Full、Lite、Lite Modular 冻结包。以实际使用包型为主，能取得同包型前后对照才判定性能。Windows 通过 `tools/measure_windows_startup.py --package-type exe --exe <实际路径>` 启动正式入口。冻结包另做正常用户双击，核对启动器、启动提示和主窗交接。
3. 两主题分别检查默认窗口、小屏、高 DPI 和双屏。每个首用场景独立启动，分别执行打开按钮、打开快捷键、最近打开、拖入文件、四个分析页直达、打开多 View 工程、立即关闭。另测通道登记后立即勾选至曲线首次绘出。对照空闲后同操作，记录请求接收与操作完成两个时点。检查预载完成后的内存和关窗后残留进程。
4. 按实际变更运行边界测试。启动导入用 `tests/test_startup_import_boundary.py` 和 `tests/test_native_import_boundaries.py`，主窗接线用 `tests/ui/test_import_boundaries.py`、`tests/ui/test_main_window_state_ownership.py`、`tests/ui/test_no_lambda_signal_connections.py`。涉及 QSS 规则时加 `tests/ui_kit/test_qss_border_shorthand.py`，涉及冻结导入时加 `tests/test_packaging_imports.py`。已通过且代码未变的检查不重复跑。
5. 临时计时与截图放在 `.state/startup-main-window/`。实施后在 `docs/analyzer/verify/` 汇总每阶段净收益、首用回归、视觉差异、平台缺项和最终保留的改动。每项独立可撤回，未证明净收益的改动不进入最终候选。检查差异范围和 `git diff --check`。

本次计划文档只检查路径、引用、范围和格式。上述运行时与平台验收均属于后续实施。
