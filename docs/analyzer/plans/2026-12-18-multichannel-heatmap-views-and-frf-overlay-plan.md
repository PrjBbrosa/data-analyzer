# 时频与阶次多通道独立 View、频响多输出叠加实施计划

2026-12-18 · T0～T9 已执行（分支 `feat/multichannel-heatmap-frf`，待合并；Windows 新包待用户实测） · 基线 `30924546` · [产品与技术规格](../specs/2026-12-18-multichannel-heatmap-views-and-frf-overlay-spec.md)

交付目标为热图一次生成多个独立 View、已有热图按各自设置重算、频响一个输入与多个输出在一个窗格叠加。本计划只描述未来实施。所有路径相对仓库根目录，正文中的 `ui/` 与 `signal/` 分别指 `mf4_analyzer/ui/` 与 `mf4_analyzer/signal/`。下列新接口名为设计建议，现有入口及兼容用法必须保留。

## 交付顺序与范围

| 阶段 | 前置 | 可独立验证的结果 | 规格验收 |
| --- | --- | --- | --- |
| T0、T1 | 确认规格默认项 | 单算基准、按运行取消、延迟准备和预算保护 | A8、A10 |
| T2～T4 | T1 | 先跑通时频，再接阶次，最后开放两个批量入口 | A1～A4、A8、A10 |
| T5 | T0 | 频响多输出状态、旧工程兼容、引用生命周期 | A5、A9 |
| T6、T7 | T1、T5 | 有向配对分别计算，三联图、读数与标注按组呈现 | A5～A8、A10 |
| T8、T9 | 以上完成 | 接入工程、总览和现有用户操作，原生验证及交付记录 | A1～A10 |

优先交付热图完整路径。频响在模型、调度、画布、保存和恢复均能处理多输出后再开放多选。首版维持分析区当前容量，按操作明确区分新建与重算，不批量覆盖已编辑参数。无需改版本号、重写 Batch、引入另一个窗口状态中心或重构分析算法。

## T0 · 固定当前单项行为与可重复数据（S1、S4、S5）

- [ ] 实施前记录 HEAD、已有改动、Python/Qt/pyqtgraph、操作系统与运行方式。核对当前 `AGENTS.md`、规格中的源码锚点、相关 lessons 及可用测试。证据放在 `.state/`。仅对可能受影响的单项路径做基线。工程打开行为以 [当前入口](../../../mf4_analyzer/ui/main_window/_project_io_mixin.py#L3781) 和 `tests/ui/test_analysis_project_explicit_compute.py` 为准，旧恢复函数存在不代表应启用。
- [ ] 建立小型、确定性夹具。两逻辑来源均有 Acc_X，采样率分别为 4096 和 2048 Hz，各 12 秒；再构造同长度错开起点、截短、重复时间戳、失效位、非有限值。时频使用 128 Hz 与 256 Hz 两条分离正弦，显式 1024 点和自动窗分别测。对比单算频率峰、时间覆盖、矩阵方向、dtype 与有效参数。
- [ ] 阶次用手动 1200 RPM 和独立 100 Hz 采样的转速通道，完整覆盖和末端少 1 秒两版。恒速 20 转/秒时构造 60 Hz 与 100 Hz 输入，验证主峰 3 阶和 5 阶。再用给定转速曲线积分生成角度测试变速，确认逐信号对齐和有效时间网格。预期值不直接抄自被测函数。
- [ ] 频响用固定随机种子的宽带输入 F，响应 2F、0.5F 及故意不合规的一对。各对至少两个完整段，H1、H2 分别检查有效频点幅值、零相位和相干性 1。另设延迟响应、零能量区、异频率网格与不同覆盖范围。独立验证相位方向和缺失掩码。
- [ ] 保留当前真实按钮单算结果作对照。相同执行路径要求形状、dtype、轴、有限性掩码、有效参数与警告一致；同算法同输入优先逐值相等。浮点比较需按既有数值测试和精度说明容差，不能用过宽容差吞掉错位。相位按既有展开/包裹策略比较。先写能区分缺失能力的失败测试，禁止仅检查新增方法存在。

> 实测说明（T0 执行，2026-12-18）：夹具在 `tests/_helpers/multichannel_fixtures.py`，数值基准在 `tests/test_multichannel_single_compute_baseline.py`（纯算法，预期值来自构造），按钮单算对照在 `tests/ui/test_multichannel_single_compute_gui_baseline.py`（`single_compute_fft_time` / `single_compute_order` / `single_compute_frf` 直接跑生产 job builder，与直接调用算法逐值相等）。两条发现供 T3 使用：① 阶次 Inspector 只有一个 Fs 字段，按钮路径靠选信号时 `order_ctx.set_fs(fd.fs)` 重设，`_order_analysis_axis` 以该字段为准；多目标批量必须逐目标取自身来源的 Fs，不能复用该字段（4096 Hz 信号用默认 1000 Hz 会得到 97 帧而非 23 帧的错误时间轴）。② 转速通道必须覆盖信号末样本，现行规则不做端点保持，“完整覆盖”夹具因此把 100 Hz 转速时钟包含到 12.00 s。“末端少 1 秒”版本在单算路径下直接拒绝（返回 None）。

基线选用 `tests/test_spectrogram.py`、`tests/signal/test_order_cot.py`、`tests/ui/test_order_multirate_rpm.py`、`tests/test_frf.py`、`tests/test_frf_scipy_parity.py` 和各入口相关测试。下面的验证清单是按改动选用的集合，同一快照已通过的检查不重复运行。

## T1 · 逐项准备、资源准入与取消（S7、S8）

- [ ] 在 `tests/ui/test_analysis_jobs.py` 先覆盖两个不同运行交错排队、取消其中一个、全命中、预检跳过、线程结束后再发、排队期间关页。用可控完成顺序和信号观察，避免依赖 sleep。区分业务项结束与线程资源已释放。
- [ ] 保持 `ui/analysis_jobs.py:AnalysisJobService` 只管工作队列和线程。复用 `submit_batch`、`DeferredAnalysisJob` 与现有 generation。给排队项附可定位的运行身份，补充按运行或目标取消的窄接口。不能为取消一个窗格直接执行 `cancel(section)`。在工作和信号被抑制时也要通知归属方完成结算，防止等待永不结束。
- [ ] 各分析协调器管理自己的目标清单与终态，任务服务只报告执行进度。建立一次提交的不可变请求快照，登记目标总数后再处理缓存同步命中。运行状态按“等待 → 准备 → 计算 → 终态”更新，命中与拒绝可直接终结。确保每项仅结算一次，最后一个终态收起本轮进度，旧轮不能清除新轮。不要把源数组、控件或当前 tab 下标当作请求身份。
- [ ] 在 `mf4_analyzer/spectrogram_resources.py`、`mf4_analyzer/io/import_limits.py` 和现有资源提供方核实额度来源。沿用时频的 `admit_compute` 和 `admit_display`。为阶次、频响补齐实际缺少的在途预留，复用同一可用内存快照和共享预留规则。不得把同一笔原生读取预留或已驻留矩阵扣两遍。不可获知系统内存时沿用现有保守回退并明确提示。
- [ ] 对照 `signal/order_cot.py` 的角域长度、帧中心、输出阶次网格与临时数组、`signal/frf.py:plan_frf_request` 的分段及频域缓冲估算峰值。大分配前先用元数据和范围给保守边界，准确形状只能在准备中得到时按阶段复核。任何共享规划公式应从原实现提取并有一致性测试。保留原单项限制。对计数乘积、极端参数、空数据和未知大小失败路径给明确结果。
- [ ] `DeferredAnalysisJob.prepare` 在服务所属线程执行，仅做轻量检查、预留和安全引用取得。大数组读取、转换和计算应在确认线程安全的数据路径上进行，不能从 worker 访问 Qt 或可变的 MainWindow。必须快照的数据只为队首一项取得。检查跳过、构建异常、取消、正常结束及 shutdown 的释放路径。

> 实测说明（T1 执行，2026-12-18）：
> - 任务服务：`submit`/`submit_batch` 现返回运行 ID（`batch_id`），新增 `cancel_batch(section, batch_id)`、`cancel_where(section, predicate(ctx))`、`outstanding(section, batch_id=None)` 与 `settled(section, ctx, outcome)`、`idle(section)` 信号；`cancel(section)`、`replace=True`、generation 语义不变。结算时机：业务项在取消时立即结算 `cancelled`，线程与预留在线程结束后释放（`is_running` 仍为真）。原实现里 `DeferredAnalysisJob.prepare` 抛出非 `AnalysisJobSkipped` 异常会冒出 `_start_next` 并卡住整个分区队列，现改为记日志、该项 `failed`、队列继续；`shutdown` 无条件释放在途预留，且不再广播结算信号。
> - 目标账本：协调器侧的目标登记、阶段推进、单次终态与“只有最新一轮收起进度”落在新模块 `ui/analysis_run_ledger.py`（纯 Python）。本阶段只建能力与测试，接入时频/阶次/频响协调器留给 T3/T6，避免在还没有多目标入口时改动单项路径的进度行为。
> - 资源：`spectrogram_resources` 新增 `admit_peak(peak_bytes, label)`、`AnalysisBudgetError`、`in_flight_bytes()`，与 `admit_compute`/`admit_display` 共用同一在途账本与开账快照，不重复扣已驻留字节；系统内存不可读时按 `UNKNOWN_MEMORY_ANALYSIS_BYTES`（与 `admit_display` 相同的 448 MiB）保守处理并在文案中注明。估算公式：`signal/order_cot.py` 提取 `cot_angle_step`/`cot_output_orders`（`compute` 改为调用它们）并新增 `cot_output_order_count`、`estimate_cot_working_set`；`signal/frf.py` 新增 `estimate_frf_working_set(plan)`（复用 `plan_frf_request`）与 `frf_pair_input_bytes`。一致性测试用 tracemalloc 实测峰值，要求估算 ≥ 实测且 ≤ 4 倍。
> - 接线：`_build_order_job` 与 `_build_frf_candidate` 的 job 改为 `DeferredAnalysisJob`，队首准备时预留工作集、拒绝时以 `AnalysisJobSkipped` 给出所需/可用额度；阶次跳过经 `window._on_analysis_job_skipped` → `_on_order_job_skipped`（计入 outcome.skipped 或 warning toast），频响经 `FrfCoordinator._on_job_skipped` 走原 `failed` 路径。`import_limits` 的原生读取预算只在导入/准备自身的字节上限内生效，与本账本不重叠。
> - 未完成、移交后续：阶次与频响的输入数组仍在构建时物化（阶次的对齐转速向量、频响的四份 float64 副本），排队等待项仍各持一份完整输入；服务层已保证只有队首执行 `prepare`，把物化移进 `prepare` 属于 T3（阶次显式目标快照）与 T6（频响“轻量预检与队首物化”）。

验证用 `tests/test_spectrogram_resources.py`、`tests/ui/test_analysis_jobs.py`、`tests/ui/test_analysis_cache.py`、`tests/ui/test_analysis_cache_pinning.py`。新增跨区低额度测试，注入确定余量，断言拒绝发生在大数组构造之前，任务排队长度增加不增加完整副本数量，结束后在途额度归零。

## T2 · 热图目标规划与原子创建（S2、S3）

- [ ] 在 `ui/main_window/` 增加专管本次热图目标的轻量规划逻辑。新建输入为焦点模板快照、有序复合通道、通用参数、RPM 意图、确认过的范围、当前容量。输出为预览行及独立状态。重算输入只收已有目标 ID，按 ID 解析各自请求，不复制当前设置。规划期间不建控件、不写 View、不分配整段数据。
- [ ] 复用 `ui/analysis_view_state.py:AnalysisViewState`、`PaneState` 和 `validate(allow_overlay=False)`。检查同名来源、重名序号、来源顺序、手动 RPM 与跨来源 RPM、预设基线和自定义轴依赖。每页只含一个信号，参数深拷贝，模板的手动颜色基准、标注及结果无泄漏。普通复制和“＋”路径不改变。
- [ ] 在 `ui/view_state.py:ViewManager` 增加一次接收已构建状态的窄操作。事务内重验容量、ID 唯一性和目标有效性，失败保持原列表、活动页与信号计数不变。全组放入后才发一次 `views_changed`。不要循环触发现有 `new_view()`。沿用 `ui/main_window/_analysis_mixin.py` 和 `view_activation.py` 的安全激活机制，按 ID 定位，并校验用户在延迟期间是否改变焦点。
- [ ] 既有页重算时不触发创建事务。双窗格、无效来源及未确认范围的不可选原因可测试。覆盖重排、删除、用户重命名、满额、预览打开时模板被换掉、当前焦点是并排另一侧等情况。

聚焦 `tests/ui/test_view_manager.py`、`tests/ui/test_analysis_view_state.py`、`tests/ui/test_analysis_source_scope.py`、`tests/ui/test_analysis_view_navigation_contract.py`。新增 `tests/ui/test_heatmap_multichannel_views.py` 覆盖 A1、A2、A4，检查信号发出瞬间每一页已完整可用。

## T3 · 时频和阶次按目标快照计算（S3、S4、S7）

- [ ] 先接时频。在 `_fft_time_mixin.py:do_fft_time` 与 `_build_fft_time_job` 之间提取单目标候选构建，单次和多目标共享。按真实来源生成有效参数、范围、缓存键、pane token 与快照，再通过 `fft_time_coordinator.py:request_batch` 提交。检查当前 `job_factory` 在枚举未命中项时即执行，确保它只建立延迟描述，不提前捕获整批输入。
- [ ] 再接阶次。沿 `_order_mixin.py:_build_order_job` 显式传入目标状态、信号、RPM、区间与设置，消除批量路径对当前 Inspector 的隐式依赖。队首先验证 `_order_rpm_for`、`prepare_order_speed` 和原生分析轴，逐目标确定有效参数及缓存键。不得复用另一信号的对齐向量。确保手动 RPM 不要求通道存在。
- [ ] 两种模式均走现有完成判定和 `_store_analysis_result`、`_replace_analysis_pane_pins`。在入库、固定与画布发布前分别核验存活、源版本和请求版本。缓存命中与异步完成应同样绑定。后台 View 仅保存结果及自身事实，切回沿绑定渲染。用实际可见画布而非“当前 tab”判断并排页面。显示拒绝不等同于计算失败。
- [ ] 覆盖既有同参数双窗格一次计算两项的行为、单信号兜底、显示参数在计算中变更、缓存全命中、改源后迟到回调、删 RPM 来源、部分失败与取消重试。禁止在循环内调用多次 `do_fft_time()` 或 `do_order_time()`，也不要借用工程恢复入口。

> 实测说明（T2/T3 执行，2026-12-18）：
> - 规划在 `ui/main_window/heatmap_targets.py`（纯数据），编排在 `ui/main_window/heatmap_multichannel.py:HeatmapMultichannelController`（窗口持有 `_heatmap_multi`）。`ViewManager.append_states_atomic(states, validate=...)` 是新的窄事务：容量、`view_id` 唯一、对象身份、校验任一不过则零变化零信号；成功只发一次 `views_changed`、不激活；首项激活走 `_on_analysis_switch`，冻结 Windows 包上延迟一轮且用户已切页则放弃。
> - 单目标候选：时频抽出 `_fft_time_pane_candidate`（按钮与多目标共用），阶次多目标走 `_order_build_for_target`（从 View 自身意图取 Fs/RPM/区间，收集拒因而非弹提示）与按钮共用 `_build_order_job` / `_order_apply_cache_hit`。多目标入口 `_request_fft_time_targets` / `_request_order_targets` 只按 `view_id` 计算，不读 Inspector、不循环调用 `do_*`。
> - 队首物化只在多目标路径实施：排队项的 job 是 `DeferredAnalysisJob(partial(...))`，参数只有标量与键；阶次为得到缓存键（自动 NFFT 依赖对齐后的转速）会在提交时短暂物化一次并立即释放，队首再物化并核对键一致，不一致则该项跳过并提示重算。按钮路径（至多两个窗格）保持原有构建时物化，未改，以免改变单项的同步跳过与提示行为——这是对 T1 遗留项的保守收口。
> - 账本接入：控制器在派发前 `begin` 全部目标，缓存命中与预检拒绝由派发返回值同步结算，排队项由 `AnalysisJobService.settled` 结算（finished 再按绑定是否生效区分“已完成 / 已失效 / 已计算暂无法显示”），关页经 `_forget_analysis_view` → `forget_view` 记“已失效”并 `cancel_where` 撤掉该页的排队或运行项；取消只作用于本轮 `cancel_batch`。同区已有任务时整批拒绝提交（不建页）。原有进度条与汇总提示不变，账本只追加状态栏汇总与逐项状态。

验证用 `tests/ui/test_fft_time_coordinator.py`、`tests/ui/test_order_cache_key_params.py`、`tests/ui/test_order_multirate_rpm.py`、`tests/ui/test_analysis_explicit_family.py`、`tests/ui/test_analysis_view_cache_residency.py`、`tests/ui/test_heatmap_color_state_integration.py` 与 T2 新测试。对照 T0 单算，覆盖 A3、A4、A8、A10。

## T4 · 热图选择器、已存 View 重算和反馈（S2、S3）

- [ ] 在 `ui/inspector_sections/contextual_fft_time.py`、`contextual_order.py` 中保留 `btn_compute`、`btn_ot` 的主动作，增加可聚焦菜单。复用现有搜索控件与候选提供方，公共选择控件只接收纯数据、发出选择意图。多选草稿不写导航树勾选、普通信号下拉或 `pane.sources`。
- [ ] 通过 `_analysis_state_for_dispatch` 和 `_dispatch_focus_index` 解析真实模板。核对 `_offer_analysis_time_range_before_compute` 与 `analysis_time_range.py`，复用确认决策，分离“读取草稿”与“写入模板”。新建取消后不能改写模板或脏状态。已存目标重算按 S3 处理未决草稿。提交时再比对预览版本，防双击、重复建页及跨模式误提交。
- [ ] 提交后接入现有进度与错误反馈。逐项显示目标名、来源、状态和可操作原因，取消只影响本轮。成功一项即可切入，完成不抢走焦点。覆盖键盘、筛选外已选项、同名长名称、剩余容量和列表滚动。按真实用户路径验证并排、关闭其他 View、总览和重新计算。

> 实测说明（T4 执行，2026-12-19）：
> - 菜单按钮位置：现有契约 `tests/ui/test_inspector.py::test_inspector_primary_buttons_share_section_width` 钉住各分区主按钮与「应用横轴」同宽同位，`test_order_contextual_presets_precede_compute_and_no_cancel` 钉住 `btn_ot` 直属参数卡布局。保守取法：主按钮原位原宽不动，「多通道计算」菜单按钮（`make_menu_button(caret=True)`、StrongFocus、可访问名）放在主按钮正下方一行右对齐（`ui/inspector_sections/heatmap_multi_menu.py`），两项动作经 `Inspector.heatmap_multichannel_requested(section, kind)` 中继到 `HeatmapMultichannelController.open_picker`。
> - 选择器在 `ui/dialogs/heatmap_targets.py`，只接收纯数据并回调宿主的 planner / submitter；不写导航树、信号下拉或 `pane.sources`。打开时先 `_capture_active_analysis_view` 收齐焦点 View 的合法编辑（与主按钮一致）；新建的区间走新增的 `_resolve_analysis_time_range_without_commit`：复用冲突检测、确认对话与 `_freeze_analysis_time_range_candidates` 校验，但只返回所选区间、不写模板的 `pane.time_range` 也不清草稿。「计算已有 View」对当前页沿用 `_offer_analysis_time_range_before_compute`（规格 S3 要求先处理当前页草稿），其他页有草稿则不可选。
> - 反馈：多目标运行的 `ComputeOutcome(summary_owner=...)` 让分区原有的汇总 toast 让位（它按“图”计数，多目标时数错），由控制器按账本给状态栏汇总；有排队、跳过、失败或失效时弹非模态“运行状态”窗（逐项 View / 状态 / 原因 + “取消本轮”），全命中只写状态栏。原有进度条不变。
> - 截图只是 offscreen 排版草稿（`.state/multichannel/t4/`，两主题 × 窄/常用宽度，附布局几何检查 JSON），不是 Cocoa 视觉验收。

验证用 `tests/ui/test_analysis_time_range_confirm.py`、`tests/ui/test_analysis_time_range_intent.py`、`tests/ui/test_analysis_view_comparison.py`、`tests/ui/test_view_tabbar.py` 和 T2 新测试。以真实按钮触发并核对目标数、来源、信号、状态栏和截图。完成至此可独立验收热图功能。

## T5 · 频响有序输出、工程兼容与引用清理（S5、S9）

- [ ] 从 `ui/analysis_view_state.py:PaneState` 和 `ui/analysis_result_state.py:AnalysisRequestSnapshot` 开始。建议用 `output_sources` 表示有序复合键，保留历史单对构造、读写与测试兼容。仅在确有单对时使用单值适配，多对需要显式选定配对。不能长期维护两份互相覆盖的可变真值。显隐、用户焦点、标注按有向配对保存，实际生效的临时焦点属于显示状态。
- [ ] 核对 `analysis_view_source_fids`、`analysis_view_has_sources`、`validate`、`ui/main_window/analysis_source_scope.py`、`_channel_scope_mixin.py`、`_project_io_mixin.py` 和 `window.py` 中的引用收集、附加、解绑、重命名、删除及重新填充下拉。逐项处理整个输出集合。失去输入时杜绝自动匹配，失去一个输出不清掉其他有效配对。
- [ ] 扩展 `analysis_time_range.py:make_source_signature` 和 `analysis_context.py` 的轴事实、范围与覆盖提示。输入输出有方向，签名包括全部输出及轴修订。纯图例排序、显隐、焦点不得改变数值请求。全段逐对求实际交集，展示每对边界；不能用全体相交作为唯一准入条件。
- [ ] 在 `ui/project_io.py` 落实按内容提升格式。当前顶层支持 1～8、分析 View 内层为 12。若实施时仍可用，建议新增顶层 9、相关分析 View 13，仅在存在旧格式无法表达的意图时写出。单对能无损表示则继续写既有字段与版本。多输出列表与旧字段冲突时优先验证新版列表并报告异常，不得回退成错误首对。列表缺省时才迁移旧字段。
- [ ] 联查 `_payload_schema`、`SUPPORTED_SCHEMA_VERSIONS`、文件行版本规则、`remap_analysis_view_fids`、`collect_dropped_analysis_refs`、`canonical_project_digest` 和实际保存入口。新格式须覆盖同一项目中的原生时钟、通道编辑、跨时钟及时间平移能力。对旧读者执行拒绝测试。新程序保存前说明兼容影响，原子替换失败时原件保持完整。不能只提高嵌套版本让旧程序悄悄丢字段。
- [ ] 用 `rg -n 'output_source|effective_time_range|analysis_view_has_sources' mf4_analyzer/ui` 逐个分类单对适配、全组遍历、明确当前输出三种用途。检查 `view_overlay_state.py`、`pinned_cursor_state.py`、`analysis_view_bridge.py` 的序列化和映射，确保重新选输入不会迁移原标注。旧单对无法唯一归属的历史标注不猜测。

验证用 `tests/test_project_io.py`、`tests/test_project_io_analysis_views.py`、`tests/ui/test_analysis_view_state.py`、`tests/ui/test_analysis_result_state.py`、`tests/ui/test_analysis_source_scope.py`、`tests/ui/test_project_dirty_guard.py`。新增往返、残缺字段、重复、跨来源、缺源和旧读者拒绝样例。此阶段先打通读写和隔离，不开放多选。

> 实测说明（T5 执行，2026-12-19）：
> - 唯一真值是 `PaneState.output_sources`（有序、去重的复合键元组）。`output_source` 不再是字段：构造参数保留为 `InitVar`（旧的 `PaneState(output_source=...)` 照用），实例上是类外挂的适配属性——恰好一个输出时返回它，0 个或多个时返回 `None`，从不给“首对”；赋值即整体替换为单元素集合。`AnalysisRequestSnapshot` 增 `output_sources`（冻结全组），原 `output_source` 同样只是单对适配。显示偏好 `frf_hidden_outputs` / `frf_focus_output` 按输出身份入模，只在多输出窗格写出；全被隐藏时恢复首个输出可见。
> - 工程格式：`project_io.FRF_MULTI_OUTPUT_SCHEMA_VERSION = 9`，`_payload_schema` 只在某个窗格有 ≥2 个输出时（`analysis_payload_has_multi_output`）写 9，分析 View 同时写内层 `schema: 13` 并写 `output_sources`（`output_source` 置 null）；单对仍写旧字段与原版本。9 在 6～8 之上，原生时钟/通道编辑/跨时钟/时间平移的文件字段照写。读取时列表优先：坏项、重复项丢弃并告警，与旧字段冲突告警且以列表为准；列表缺省才迁移旧字段。旧读者（支持集 1～8）对 v9 抛 `UnsupportedProjectVersion`，现有打开入口提示“由更新版本保存”。`tests/ui/test_mf4_native_project_migration.py` 钉的支持集同步加 9。“保存前说明兼容影响”的界面提示需要多选入口才有意义，留到 T8 与工程 UI 一起做。
> - 引用分类（`rg -n 'output_source|effective_time_range|analysis_view_has_sources' mf4_analyzer/ui`）：全组遍历——`analysis_view_source_fids`、`validate`、`analysis_view_has_sources`/`pane_has_frf_pair`、来源用途收集、解绑 `detach_analysis_files`、通道删除、工程丢失引用列表、`remap_analysis_view_fids`、`collect_dropped_analysis_refs`、来源签名、全段边界；单对适配——Inspector 单选回显与捕获、FRF 候选构建/缓存键/渲染上下文/时域查看/旧恢复路径（T6/T7 接组）、UltraView 捕获（T8）；按对身份——`FrfCacheKey`、协调器逐对 ctx、时域 View 的 `frf_source_signature`。失输入整组失效，失一个输出只去掉该输出，单对失输出仍连带清输入（`PaneState.drop_frf_roles` 一处实现）。Inspector 单选控件对多输出窗格显示为空，捕获时空值或组内成员都不视为编辑，只有选了组外输出才是显式单对改写，避免静默缩成首对。
> - 签名：多输出以排序后的输出集合入签名（图例顺序、显隐、焦点不改变数值请求），单对保持原形状不使旧草稿失效。全段：多输出窗格用 `bounds_from_frf_pairs` 逐对求输入∩输出，`per_source` 为按输出键的 `FrfPairCoverage`，显示范围取各对区间的包络；手动区间只要有一对覆盖即准入，覆盖不足的对在计算时单独失败。
> - 标注与固定读数目前是窗格级、无配对身份（`view_overlay_state` / `pinned_cursor_state` / `analysis_view_bridge` 中没有输入输出字段），重选输入不会迁移它们；按配对保存标注属于 T7。多输出窗格的逐对实际区间不落 `pane.effective_time_range`（由 T6 的逐对结果提供）。
> - 测试：`tests/ui/test_frf_output_sources.py`（模型、往返、冲突/坏项/重复、旧读者拒绝、混合能力格式、重映射与缺源、解绑与通道删除、单选捕获不塌缩、签名与逐对边界）。

## T6 · 频响整组提交、逐对计算与结果聚合（S5、S7、S8）

- [ ] 在 `tests/ui/test_frf_coordinator.py` 先写“同一窗格三对、另一窗格一对”的人工回调序列。用一次提交登记全组，模拟同步命中、预检错误、异步完成交错。当前 `FrfCoordinator.request` 会调用 `_begin_pane_request`，不能逐对循环调用。建议新增 `request_group`，原 `request` 以单项委托，保持返回值和调用者语义。
- [ ] 在 `ui/main_window/frf_coordinator.py` 每窗格每轮只递增一次 generation。先建立目标集合、排序、运行 ID，再查缓存或提交。保留每对独立 job ID、实际缓存键和终态。将 `_may_replace_section`、`invalidate_pane`、`invalidate_fid` 及关窗清理纳入同组规则。被替换的旧请求和重复回调均不可重复结算。
- [ ] 在 `_frf_mixin.py` 将单对准备改为接收显式配对快照。保留 `_frf_prepare_pair_samples`、`_frf_prepare_native_pair`、`prepare_native_frf_pair`、`plan_frf_request` 和 `compute_frf` 的原有合法性与错误分类。禁止临时改动 live pane 的输出再改回来。当前 `_build_frf_candidate` 会复制输入、输出和两轴四个数组，须拆分轻量预检与队首物化，缓存命中不复制。有效区间与对齐策略须与最终任务一致。
- [ ] `do_frf` 在范围确认后仅对焦点 pane 执行一次请求快照与 `mark_pending`。重写多对路径中 `_on_frf_failed` 的整窗格失效和 `show_error` 逻辑，单项失败不能推进整组 revision。逐对错误可查，全部失败才进入整组错误表现。修正输入、参数或范围后允许真实按钮重试；并排另一侧不可继承错误。
- [ ] `_on_frf_render_requested` 及 `_frf_bound_result_for_pane` 等消费者要区分单对适配和有序多对绑定。首次成功以新集合替换旧绑定，此后按原顺序合并成功项。只在当前请求有效时更新 `AnalysisResultBinding.keys` 与 `AnalysisPinBook`，不能逐条覆盖为最后一项。利用实际缓存键重建每对上下文、有效区间与标签，不用当前选择反推旧图。将逐对入库与总览发布解耦。
- [ ] 建立取消、全失败、部分成功和过期状态的确定性测试。验证缓存全命中零 worker，增添一个输出只计算新增未命中项，整批参数变化逐对重验，旧 worker 晚到不固定结果、不触发通知。保留手动计算只处理焦点窗格的规则。

验证用 `tests/ui/test_frf_coordinator.py`、`tests/ui/test_frf_main_window.py`、`tests/ui/test_frf_explicit_result_contract.py`、`tests/ui/test_frf_validation_recovery.py`、`tests/ui/test_frf_time_range_surface.py`、`tests/ui/test_frf_pinning.py`。新建 `tests/ui/test_frf_multichannel.py` 跑 A5、A6、A8，按 T0 逐对比对。若改及共享准备函数，补 `tests/test_batch_frf_pairing.py`、`tests/test_batch_frf_export.py`，不能仅用 GUI 与 Batch 相等证明数值正确。

> 实测说明（T6 执行，2026-12-19）：
> - 协调器：`FrfCoordinator.request_group(candidates, *, grouped=True) -> FrfPairGroup`，一组只属于一个窗格，generation 每轮只加一次（`_begin_pane_request` 一处），随后三段：① 全组登记（`AnalysisRunLedger` 运行，目标是有序有向对 `(input_key, output_key)`；每对 ctx、缓存键、job id 进 `_pending`），② 按选择顺序发同步预检失败与缓存命中，③ 其余对用一次 `submit_batch` 追加；`replace` 只在登记前按 `_may_replace_section()` 判一次，另一窗格的排队项不会被替换。`request(candidate)` 委托为 `grouped=False` 的单对请求：ctx 不带组字段、仍走 `submit`，返回值语义不变（只有提交了 worker 才为 True）。每对终态只结算一次（ledger 拒绝重复）；新请求、`invalidate_pane`/`invalidate_fid`/`invalidate_all`（关 View 走 `invalidate_pane`）把旧组标为非当前，未完成对结算为 `stale`，晚到结果仍按原 generation 规则丢弃。定向取消 `cancel_group(view_id, pane_idx)` 只撤本组批次，服务的 `settled(cancelled)` 结算为 `cancelled`。全组结算后发 `group_finished(group)`（单对请求不发）。
> - 准备拆分：`_build_frf_candidate(state, pane_idx, *, force=False, output_source=None, request_snapshot=None)` 用冻结的 `_FrfPairIntent` / `_FrfStateIntent` 代替 live pane，不再临时改输出。先用 `materialize=False` 的描述算缓存键，命中（且非 force）则零拷贝；未命中做完整校验与 `plan_frf_request`（同步预检错误语义不变）后丢掉数组。排队项只持有冻结意图、规范参数、预期 Fs 与有效区间；队首 `_frf_prepare_queued_pair` 重新物化、核对 Fs/区间（变了即 `AnalysisJobSkipped("来源数据在排队期间已变化，请重新计算")`），再按“工作集 + 四份 float64 副本”（`frf_pair_input_bytes`）准入后复制。准入额度因此比旧实现多计四份副本——旧实现复制发生在准入之前，现在复制在准入之后，额度须覆盖它们。
> - 窗口侧：`do_frf` 与恢复重算对多输出窗格调用 `_frf_group_candidates`（共享一份请求快照，单对预检失败转成该对的 `preflight_error` 候选），`mark_pending` 仍只在 `do_frf` 开头一次。组内成功由 `_on_frf_group_pair_ready` 处理：绑定键 = 本组截至目前的成功键（按选择顺序，`FrfPairGroup.successful_keys()`），首个成功以新请求替换旧绑定，之后同版本合并；`AnalysisPinBook` 同步替换为同一集合；多输出窗格不写 `pane.effective_time_range`（每对区间在各自 `FrfCacheKey.effective_time_range`）。组内单对失败不再整窗格失效（`_on_frf_failed` 对组 ctx 直接返回），汇总在 `_on_frf_group_finished`：有成功则状态栏“频响完成 k/N · 失败对: 原因”并只发一次总览刷新；零成功保留旧组（已 stale）并显示整组错误。
> - 给 T7 的读面：`win.frf_group_status(view_id, pane_idx)` → `((pair, phase_or_outcome, reason, cache_key), …)`；`win.frf_bound_pair_keys(pane)` → 已绑定键（有序，含对身份与各自有效区间）；`_frf_render_context_for_key(key)` 由缓存键重建标签。画布仍是单对适配（`_frf_bound_result_for_pane` 取首个成功对），叠加绘制归 T7。
> - 已知限制：Inspector 单选控件对多输出窗格显示“请选择输入和输出”并禁用计算按钮，失败原因写入后会被该阻断文案盖住；多选入口和逐对状态展示归 T7，本阶段测试从状态栏与 `frf_group_status` 读。
> - 测试：`tests/ui/test_frf_coordinator.py`（全组先登记再发命中、三对加另一窗格一对任意顺序结算、旧组 stale、定向取消、单对 ctx 形状不变），`tests/ui/test_frf_multichannel.py`（A5 逐对等于单算、generation 只加一次且一批提交、A8 排队项不持数组、全命中零 worker 零物化、A6 预检失败/队首失败只影响该对、零成功保留旧组 stale、逆序完成仍按选择顺序绑定与固定、排队期间来源变化跳过、加一个输出只算新增对、参数变化全组重算）。共享准备函数 `_frf_prepare_pair_samples` / `_frf_prepare_native_pair` 未改，批处理 FRF 用例照跑通过。

## T7 · 频响画布、游标及多选入口（S5、S6）

- [ ] 在 `ui/pg_canvas/frf_canvas.py:PgFrfCanvas` 增加有序结果集合入口。保留 `set_result` 作为单对适配。先逐项检查频率、复数传递函数、相干性的维度和各自等长，再提交画面。允许不同对长度不同。无效值留缺口，三面板共用配对标识。图例操作更新同一组曲线、自动范围及读数，不在重绘时积累 Qt 对象和信号。
- [ ] 在每次呈现按所有可见曲线的真实绘制成本执行现有 FRF 抗锯齿、绘制计时、首次关 AA 与离散 settle 策略。缓存连续命中合并绘制。保留手动范围、线性/对数频率坐标语义、相位设置、Home、历史、陈旧提示与空态。无需调整现有墨量阈值。
- [ ] 扩展 `evaluate_frequency_cursor`、双游标和 `ui/chart_stack/cursor_display.py` 的结构化投影。以当前输出物理 Hz 查询各输出自己的频率轴，完整与紧凑切换使用同一采样事实。测试同位置跨网格、恰好中点、无效掩码、超出频带、仅 A、A/B 及隐藏一对。避免每次移动重新构造完整曲线或做频响计算。
- [ ] 在 `cursor_source_bindings`、固定读数重采样、标注命中、`_view_frf_pair_in_time_domain` 和 `_frf_time_view_signature` 明确传入选定配对和该对真实区间。固定记录投影用记录自身配对，不跟随当前图例焦点漂移。颜色与名称一致，隐藏后重显不丢身份，删除后不指向其他输出。
- [ ] 接入 `ui/inspector_sections/contextual_frf.py:FrfContextual` 与 `window.py` 候选刷新、信号布线。输入仍单选，输出可搜索多选。草稿确认发一次集合变更；恢复控件使用信号阻断。多选时禁用交换，显示逐对有效事实与单位问题。未知单位确认只用于当前明确提交。保持单对操作、快捷键、模型验证与重试。
- [ ] 用实际菜单和按钮验证图例、复制、并排焦点与显示设置。区分模板选择、已应用图例、当前焦点，不允许旧数据配新标题。新 UI 能稳定工作后再开放入口。

验证用 `tests/ui/test_frf_canvas.py`、`tests/ui/test_frf_cursor_layout.py`、`tests/ui/test_frf_faded_render.py`、`tests/ui/test_cursor_single_pipeline.py`、`tests/ui/test_pinned_cursor_capture.py`、`tests/ui/test_pinned_cursor_lifecycle.py`、`tests/ui/test_analysis_comparison_cursor_contract.py` 和 T6 新测试。用真实渲染截图及图元数据共同校验，不能只数曲线对象。

> 实测说明（T7 执行，2026-12-19）：
> - 画布：`PgFrfCanvas.set_results(entries, display_params, *, focus_output, hidden_outputs, input_text, status_text, status_detail)`，`entries` 为 `ui/frf_overlay_model.FrfPairEntry`（按选择顺序，颜色 `frf_pair_color(选择序号)`，失败对不挪色）；全部条目先经 `validate_frf_entries` 校验（一维、同对等长、输出不重复）再动画面。`set_result` 仍是单对适配（原配色、无图例）。曲线按槽位池化（`_FrfCurveSlot`），重绘只 `setData`，条目减少时多余槽位清空隐藏，不增删图元；图例 chip 也池化，`全部输出` 菜单在 `aboutToShow` 时懒重建。为保证现有单对代码（标注、读数、区间）仍只有一种含义，`_draw_*` / `_result` / `_context` 始终镜像“有效焦点”那一对，其他对由各自 `_PairDraw` 数组服务。
> - AA：`_ink_rows` 把所有槽位的曲线按行汇总，隐藏曲线由 `isVisible()` 排除；`_frf_view_signature` 首项改为 `(输出, 点数)` 的可见集合，显隐改变即换签名，backstop 黑名单不会串到另一组可见集合。阈值常量未改。实测（offscreen 1400×900）：769 点噪声单对 ink≈52k（开 AA），三对≈143k（> `_FRF_INK_AA_OFF`，拒绝），隐藏两对后回到单对值并重新离散 settle。
> - 图例是绘图区上方的 Qt 条（`pg_canvas/frf_legend.FrfPairLegend`），不是 pyqtgraph 叠在绘图区内的 LegendItem——满足“不能遮挡主要绘图区”；窄宽度下多余 chip 收进 `全部输出 · 另 N`（`make_menu_button(caret=True)`）。焦点被隐藏时回落到首个可见项只是显示层回落，`pane.frf_focus_output` 仍保存用户选择，重显后恢复。点击曲线（按各对自身网格、6 px 垂直容差、无效点不命中）也设为当前输出，双游标模式下点击仍归游标。
> - 读数：`FrfLiveCursorFacts.pairs` 携带全部可见对的 `FrfPairCursorReading`；当前输出按原逻辑吸附自身网格得到参考 Hz，其他对用 `nearest_valid_index`（覆盖外半格以上或最近格无效即 `None` → “—”）。完整模式每对一块（列头“指标”，`CursorPresentation.branch_header` 新字段，默认仍为“方向”），紧凑模式为当前输出三项 + “另 N 个输出”。切换焦点会把双游标 A/B 重新吸附到新焦点网格（最多移动半格），不重算。
> - 标注 / 固定读数：叠加模式标注额外保存 `input_source`（`normalize_remark` 本就保留未知键），`remap_remarks` 同步重映射且输入端缺失即丢弃；多输出窗格已按内容写格式 9 / View 13，所以没有再升格式。固定读数在叠加模式由 `PinSampleEvaluator.evaluate_frf_pair_intent` 先按记录的输入/输出角色找对：隐藏 → `已隐藏` 诊断且 `pin_marker_suppressed` 抑制标记；不在结果中 → `None`（来源已更换）；可见 → 在该对网格重采样。新建固定读数仍取 `cursor_source_bindings()`，即当前输出那一对。
> - Inspector：输出多选为 `ui/dialogs/frf_outputs.FrfOutputsDialog`（复用热图表格工具），`FrfContextual.outputs_changed(tuple)` → `_on_frf_outputs_changed` → `pane.set_output_sources`（置待计算，不自动算）。单位检查只对 2+ 输出生效：已知输出单位不同 → 阻断；缺单位 → 列出通道并要求勾选“单位未核实，按原值绘制”，点击计算后复位。叠加的幅值轴在线性刻度下不标未核实单位（“单位未核实”/“单位不一致”）。
> - 偏离：T5 用例 `test_single_select_inspector_capture_never_collapses_a_group` 的最后一段（经隐藏的单选框把组改成单对）改为 T7 语义——多输出时单选框隐藏、不能改组，改成单对须经多选（`outputs_changed`）。
> - 给 T8：叠加签名 `PgFrfCanvas.frf_overlay_signature()` → `(有序配对, 隐藏输出, 有效焦点, 显示修订号)`，只在叠加模式非 None；显隐/焦点变化会增修订号并发 `presentation_content_invalidated`，但不重算。`grab_pixmap` 在叠加模式抓整块画布（含图例与状态），单对仍只抓绘图区。图例状态由 `win.frf_overlay_status(view_id, pane_idx, pane)` 给出（`已完成 k/N`、`上次结果` 前缀、失败对原因），`_mark_frf_pane_stale` 时同步刷新。
> - 截图草稿与矩形检查（offscreen，非真机验收）：`.state/multichannel/t7/capture_t7.py`，两套主题各 120 项检查。

## T8 · 工程、总览、帮助与边界（S6、S9）

- [x] 保存包含三张新热图、手动与通道 RPM、多输出频响、隐藏配对、并排及固定读数的项目。重新映射 fid、重排、移除部分来源，再测试旧单对工程。用真实 `open_project` 并排空延迟事件，观察 `submit_batch`、频响单对及整组入口和计算器调用均为零。用户点“计算已有 View…”或主按钮后才得到正确结果。检查保存、取消保存、失败、二次打开的脏状态。
- [x] 在 `ui/main_window/ultraview_capture_coordinator.py` 检查原单值输出、结果键规范化和呈现摘要；`_store_analysis_result` 不能提前把半组当成完整图通知总览。验证切换显隐、部分成功、全失败、取消和过期结果的截图与身份，Board 无权重新计算。复制图片含图例，必要时验证现有剪贴板入口。
- [x] 更新 `ui/hints.py`、`ui/quickref.py` 及对应用户帮助，写清新建数量、保留原页、重算范围、单位确认、交换限制、逐项失败、当前配对操作及重开待计算。核实 `docs/analyzer/README.md` 的历史自动重算描述与当前行为，避免沿用旧说法。版本号及历史记录不在本次功能范围。
- [x] 运行与改动相关的结构检查，保留薄入口、信号连接及状态所有权约束。若增加模块检查打包发现和隐藏导入，不放宽现有白名单。

集成聚焦 `tests/ui/test_project_session.py`、`tests/ui/test_analysis_project_explicit_compute.py`、`tests/ui/test_ultraview_capture.py`、`tests/ui/test_ultraview_capture_facts.py`、`tests/ui/test_analysis_comparison_state_contract.py`。结构检查选 `tests/ui/test_main_window_state_ownership.py`、`tests/ui/test_import_boundaries.py`、`tests/ui/test_no_lambda_signal_connections.py`、`tests/ui_kit/test_qss_border_shorthand.py`、`tests/ui/test_pg_canvas_backref_invariants.py`。改动中性层或打包时补 `tests/test_signal_no_gui_import.py`、`tests/test_native_import_boundaries.py`、`tests/test_batch_render_import_boundary.py`、`tests/test_packaging_imports.py`。

> 实测说明（T8 执行，2026-12-19）：
> - 工程端到端：`tests/ui/test_multichannel_project_roundtrip.py` 用真实 CSV（1024 Hz 驱动 + 100 Hz 转速）建三张新时频 View、通道 RPM 与手动 RPM 阶次、一入三出频响（隐藏一对、指定当前输出、Pin、并排、重排），经 `_save_project_from_ui` 保存，在 fid 整体偏移的新窗口真实 `open_project`。`submit_batch` / `submit` / `request` / `request_group` / `_recompute_restored_analysis_view` 与 `compute_frf`、`COTOrderAnalyzer.compute`、`SpectrogramAnalyzer.compute` 调用均为零；显式计算后与第一会话逐值相等；未计算前不脏，二次打开仍零计算；删除转速文件只丢 RPM 引用。旧单对工程、原子写与旧读者拒绝由 `test_frf_output_sources.py` 已有用例覆盖，没有重复建。
> - 兼容提示放在 `_project_io_mixin._save_project_from_ui`（用户保存入口），不放在 `save_project`：程序化保存与测试不弹窗。只有写多输出内容且目标文件不存在或格式低于 9 时才问；旧文件可「覆盖为新格式 / 另存副本… / 取消」，新文件「按新格式保存 / 取消」，默认取消。读旧文件格式用新增的 `project_io.read_project_schema_version`。
> - 单位确认改在计算入口强制：`do_frf` 在 `mark_pending` 之前对多输出窗格调用 `_frf_unit_refusal`，冲突一律拒绝，未知单位只认 `FrfContextual.consume_unit_confirmation()` 返回的、与本次输入/输出集合完全一致的一次性确认；`_frf_group_candidates` 也带同一闸门，工程恢复后的重算路径不带确认，所以不会提交。偏离：T6/T7 两条用例的夹具原本恰好是单位冲突（`one_segment` 为 N）或未知单位（缺通道），已把短输出夹具改为 `g`、缺通道用例先勾确认；两条用例断言的失败原因（长度不足 / 通道缺失）不变。
> - 总览：`ultraview_capture_coordinator` 的呈现摘要对频响窗格追加 `output_sources`、隐藏集合、**有效**焦点（焦点被隐藏时回落到首个可见项，避免画面相同而摘要不同）、绑定配对键、陈旧标记与图例状态。整组在途（`frf_group_in_flight`）时 `request_capture` / `_try_publish_now` / `_publish_grab` 都延后（`frf-round-in-flight`，DEBUG 级），所以半组不会被抓；成功或部分成功只发布一次，零成功保留旧组。捕获协调器源码不含任何计算入口名（用例看守）。
> - Inspector 徽标：多输出时「SISO」改为「逐对 SISO × N」，tooltip 说明不做多输入辨识。
> - 帮助：滚动提示加 4 条、速查加「多通道 · 频响多个输出」组；时频、阶次、频响指南与用户指南补对应段落；`docs/analyzer/README.md` 把「非活动标签自动重算」的旧说法改为显式计算。未改版本号与更新记录。`/update-hints` 第 6 步（列候选等用户确认）因本任务已明确要求同步而略过。
> - 结构：状态所有权、UI 分层、lambda 棘轮、QSS 简写、画布 backref、signal 无 GUI、原生惰性导入、批渲染边界、打包导入等 66 passed / 1 skipped。新增 8 个模块都被已登记模块静态导入，PyInstaller 沿导入图可达，没有追加 hidden-import，也没有放宽任何白名单。
> - lessons：`docs/lessons-learned/analysis-job-prepare-failure-settles-one-item.md`（`DeferredAnalysisJob.prepare` 非跳过异常曾卡死整区队列）。`CLAUDE.md` 工程 schema 清单补 `FRF_MULTI_OUTPUT_SCHEMA_VERSION` 9；`AGENTS.md` 没有逐项 schema 常量清单（grep 无命中），按「只改这一处事实」未新增段落。

## T9 · 验收、性能与回退（S10）

使用项目虚拟环境。以下为实施时的示例命令，不表示已执行。

```bash
TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. \
  .venv/bin/python -m pytest -q tests/ui/test_heatmap_multichannel_views.py \
  tests/ui/test_frf_multichannel.py tests/ui/test_analysis_project_explicit_compute.py
git diff --check
```

| 验证 | 操作与记录 | 通过条件 |
| --- | --- | --- |
| 数值与归属 | T0 数据与可用真实 MF4，分别跑单算、批量、缓存再算，保存每个身份对应的差异和状态 | A1～A6 全部满足，不能仅看最后一张图或最后一个输出 |
| 交互与视觉 | Qt 离屏实绘、macOS Cocoa 前台、Windows Full/Lite 新包分列。浅色和 Graphite，窄窗、常用窗口、高 DPI、长名、12 个标签、多个图例和三联图 | A7，无裁切重叠、失焦抢页、颜色串用、游标越界和不可达操作。核对布局矩形与真实截图 |
| 生命周期 | 缓存交错、关闭排队页、切换工程、取消重提、立刻关窗，分别验证重开与显式计算 | A8、A9，旧结果和旧状态无法回写，无活动线程泄漏、无额外计算 |
| 资源与响应 | 同输入单算及 1、4、8 项，低额度和跨区混跑。记录首项/总时长、UI 定时探针间隔、峰值 RSS、预留与释放、队列中持有的数组、可见画布数 | A10，同区重任务最多一个，排队无成批完整副本，低预算在大分配前拒绝，取消后预留归零。区分绑定缓存与泄漏，不用 RSS 是否立即回落作为唯一标准 |

- [x] 单项测试先行，再执行触及的边界和集成检查。不要反复跑全套。若另行进入发布或合并验收，按仓库规则检查运行中的 pytest、记录稳定快照，并将主套件与 acquisition_ui 分进程顺序执行。异常退出、超时、未取得用户数据或无 Windows 包的项目逐项标记未验证。
- [x] 在 `docs/analyzer/verify/` 留一份按 A1～A10 映射的实施证据，记录环境、命令、退出码、测量值、失败项和剩余风险。检查变更范围、链接、工程夹具、`git diff --check` 与 lessons 状态。不能用离屏数据替代前台或发布包结论。
- [x] 回退按交付边界处理。热图可关闭新增入口并保留已经创建的普通单图 View；频响出现身份、数值或稳定性问题时停止新增多选提交，保留新版工程读取及无损保存，不能直接移除读取能力或将已保存的多输出截为一对。若不能安全回写，保持原件并明确告知。队列改动回退前验证没有依赖其取消语义的已启用入口。

> 实测说明（T9 执行，2026-12-19）：完整记录见 [验收记录](../verify/2026-12-19-multichannel-heatmap-frf-acceptance.md)。
> - 全量采样 `97af3fde`：主体 28 failed / 16962 passed / 2 errors，采集界面 373 passed。本分支引入 2 条，已改产品代码修复，护栏与白名单未动；其余 26 条在基线 `30924546` 上复现（23 条单跑即红，3 条为顺序污染）。修复后只跑聚焦用例，没有重跑全量。
> - 真实 MF4 两份各 20 项检查全部通过，批量与单算逐值相等。1、4、8 项的在途预留峰值相同，取消或结束后归零。
> - Cocoa 两套主题、两种尺寸。看图发现图例省略和 Inspector 摘要被裁两处问题，已修复并重拍。窄窗受应用最小宽度限制，实际为 1100×680。
> - 回退条款没有触发，也没有演练。
> - 未验证：Windows Full/Lite 新包（待用户实测）、Cocoa 下的真实鼠标操作与高 DPI 外接屏。
> - 产品决定（2026-12-19）：同一窗格改输出后重算自动适配纵轴，同一组输出重算保留缩放。已实施，见验收记录末节。
