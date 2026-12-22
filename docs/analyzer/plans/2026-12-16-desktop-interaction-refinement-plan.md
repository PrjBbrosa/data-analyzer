# TraceLab 桌面端交互精细化分阶段计划

2026-12-16 · **已关闭（2026-12-22，用户决定）**，不再实施，见[稳定化整合计划](2026-12-22-stability-consolidation-plan.md) §4 · [交互规格](../specs/2026-12-16-desktop-interaction-refinement-spec.md) · 2026-12-17 修订 · [交互对照演示](../ui-prototypes/2026-12-17-desktop-interaction-refinement.html) · [FFT-OVL-01 独立记录](../reviews/2026-12-17-fft-overlap-percent.md)

## 1. 顺序与交付

保留 P0–P5 编号便于追踪。建议排期为 P0 → P2 与 P3a → P1 与 P3b → P4 → P5。P2、P3a 用固定项目即可先验收，整条主链再接入 P1。每项记录「已满足，保留」「可复现，实施」「证据不足，待测」。前台已达标的路径直接引用同版本证据。批量撤销、普通 FFT 后台化、复杂溢出菜单另行评估。

| 阶段 | 用户实际拿到的改进 | 规格项 | 进入条件 |
| --- | --- | --- | --- |
| P0 对照基线 | 能重放、核对现有主链，知道哪里该改 | IX-01 至 IX-06 | 本规格进入实施 |
| P1 打开与导入 | 确认后知道请求、目的地、何时可用、如何恢复 | IX-01 | P0 固定对应入口与文件 |
| P2 通道操作 | 搜索与勾选跟手。多选、单勾、眼睛各有明确含义 | IX-02 | P0 固定状态对照。单项不依赖 P1 |
| P3 参数与计算 | 能顺畅编辑、辨认生效值、看懂任务和旧结果 | IX-03、IX-04 | P3a 用 P0 夹具，P3b 用 P2 选源与 P3a 提交 |
| P4 控件与转场 | 小目标易点，切页后能继续操作 | IX-05、IX-06 | P1–P3 反馈位置和操作语义稳定 |
| P5 主链验收与扩展 | 两平台真实工作流验收，并有可复用的检查方式 | IX-01 至 IX-06 | 对应改动的定向验证通过，独立缺陷分项标记 |

以时域到 FFT 的短链做首个完整交付。P3 用 FRF 对照不同的请求作用域。时频、阶次在 P5 首条主链签收后，以各自现有能力扩展。每一页单独通过其计算和窗口边界检查。P0 只需受影响场景的基线，阶段之间复用同一稳定基线并保留版本。切页控制器、资源弹窗和其他专项修改先核对实际分支状态，能复用已通过的路径就直接引用证据。

## 2. P0 固定现状与复测材料

- 记录 `HEAD`、工作树、运行版本、操作系统、窗口尺寸、显示倍率、刷新率、输入设备和主题。先逐项标明 IX-01 至 IX-06 的「代码已存在」「探针复现」「需前台测量」。查 [防抖实施计划](2026-12-15-interaction-debounce-plan.md) 的 S01、S04 至 S07 是否已完成，查 [Windows 复测](../verify/2026-12-16-windows-exe-fluency-round2.md) 后续增量。只给仍缺失的行为安排实现。
- 固定小 CSV（2,048 行、1 kHz，显式时间列，至少三条有单位的确定性信号），准备一个有缩放和游标的两个 View 的项目，以及大树、七路密集图、一个拆为多逻辑来源的 MF4。输入无私人路径。记录文件指纹及各源的通道数。确定性夹具中切到固定 1,024 点局部范围，例如 0.256–1.279 s，频谱页通过现有来源入口核对三路绑定，明确启用有效局部范围。选 hanning、线性平均和 NFFT 512，重叠率由 50% 改到 75%。每路应为 1,024 样本、5 段（50% 对照为 3 段）、256 个频点、间隔 1.953125 Hz。至少一路含 125 Hz 分量，用主峰及绑定顺序核对来源。
- 重放小链、部分失败、读取中切 View、连续勾选、输错数字后按计算、普通 FFT 同步阻塞、FRF 计算中编辑、切回时域。每步保留输入／自然绘制／结果事件。重操作前给可控阻塞，焦点、恢复、禁用原因及状态要能断言。复用 `scripts/probe_interaction_motion.py`、`scripts/probe_import_notice.py`、`scripts/probe_view_switch_quality.py` 和已有格式夹具，按需要添加一段主链探针。前台基线与离屏日志分别落在 `.state/`。
- 退出条件是有可重复输入、正确终态及对照截图或帧记录。缺少某平台时，对应前台证据标 UNVERIFIED。定向实现可用已确认的逻辑和场景继续。每项按规格 §4 记录操作成本、正确终态和最长不可交互时间，先说明预期消除哪一步等待、误操作或无效提交。

## 3. P1 统一文件反馈

- **现状与接入点** · `_project_io_mixin.py` 负责入口、选择与呈现，`import_coordinator.py` 负责请求、进度、目标和终态，`file_navigator.py`／`widgets/import_notice.py` 提供文件卡片与诊断。
- **实现顺序** · 先使普通打开、最近文件、拖放呈现同一接收反馈，再打通排队 → 读取 → 准备／附到 View → 终态。普通导入复用状态栏和取消入口，排队反馈不得替换活动任务的进度。显示层消费已有快照，目标、取消、会话与合并仍由原协调器处理。然后收敛普通批内可继续错误的汇总与单项重试，普通提示沉到文件卡。对需要决策的 DBC、恢复和资源弹窗保留原时机。
- **重点边界** · 接入 S01 的既有等价保护，核对最近入口和共享 DBC 语义。由导入协调器统一发布登记终态。多逻辑来源不漏。用户取消后已完成项可用，未完成项不登记。重试不继承失效授权。预检／一次尝试的适用规则来自 [现有规格](../specs/2026-12-16-import-attempt-once-spec.md)。
- **失败项归属** · 复用协调器的 [failure 记录](../../../mf4_analyzer/ui/main_window/import_coordinator.py#L590)，补足单纯计数缺少的重试信息。终态释放前按请求标识归档会话、稳定目标、源文件指纹、打开方式、DBC 意图、成功项及失败原因。只保留可重试的事实，不持有线程、源数据或授权。现有任务区域显示一条可展开结果，支持单项／全部失败项重试。成功项不重开，换工程清除，目标失效要求重新选择。测试全失败无卡片、部分失败接下一批、删除目标、文件变更后重试。
- **验收** · `tests/ui/test_drop_import.py`、`tests/ui/test_import_coordinator.py`、`tests/ui/test_import_diagnostics.py`、`tests/ui/test_import_notice.py`、`tests/ui_kit/test_import_progress_dialog.py` 和 `tests/ui/test_project_dirty_guard.py` 中关联用例。触及资源对话框时加 `tests/ui/test_import_recovery_followup.py`。变更可选依赖入口时加 `tests/ui/test_import_boundaries.py`、`tests/test_native_import_boundaries.py`、`tests/test_packaging_imports.py`。前台重放快文件、慢文件、多选部分失败和一次取消后重试，记录首反馈、可用与清理终点。

## 4. P2 稳定通道状态和局部更新

- **现状与接入点** · `ui/widgets/channel_tree.py` 管命中、选择、筛选，`ui/file_navigator.py` 管文件与来源导航，时域 View 和画布各自拥有可见性、适用视野与绘制结算。
- **实现顺序** · 先验证 S07 最新筛选和 S04 同目标重绘，仅补缺口。检查 [主窗分流](../../../mf4_analyzer/ui/main_window/window.py#L4125) 的时域、频谱选源和只读候选树，避免一个命令跨角色。再落地单勾、时域多选空格和右键。按 IX-02 对混合、隐藏、筛除、零改动场景验证集合与计数。合并绘图工作，状态即时记录。专测导出前匹配、切窗格、取消风险提示和过期回调。
- **重点边界** · 全点击 press／release 仅一次生效。Cocoa 和 Windows 在行名称、勾边界、眼睛边界分别测试。保持复合身份、同名来源和分图轴顺序，修复当前层已有的命中或状态通路。新轴沿用现有拟合，既有范围按规格检查。风险确认取消时恢复勾选、显隐和轴组。事后撤销不作为本轮门槛。
- **验收** · `tests/ui/test_channel_widget.py`、`tests/ui/test_view_channel_scope.py`、`tests/ui/test_file_navigator.py`、`tests/ui/test_pg_timedomain_canvas.py` 选择受影响用例。涉及 Canvas 协作者时加 `tests/ui/test_pg_canvas_backref_invariants.py` 及画布 paint backstop。涉及跨 MainWindow 状态时加 `tests/ui/test_main_window_state_ownership.py`。迁移[现有点击批量确认用例](../../../tests/ui/test_channel_widget.py#L1037)，先用失败用例锁定单勾、批量重显隐藏项、空格长按和输入框焦点隔离。保留原取消保护。随入口变更同步 `ui/hints.py`、`ui/quickref.py` 和对应帮助检查。两平台验证普通单击、连续勾选、搜完立刻执行、同名通道和取消风险提示。

## 5. P3 数值草稿与显式计算

### P3a 时间范围和 FFT 字段

- **现状与接入点** · `ui/inspector_sections/persistent_top.py` 已管理范围编辑与提交。先用范围和 `contextual_fft.py` 的线性平均重叠率核实键盘与合法校验，核对 NFFT 下拉的状态。FRF 手动 NFFT 用于整数输入的交叉验证。编辑方法由字段所有者扩展，保留现有精度、单位、步进、显示值与实际计算值。区分 `spin_avg_overlap` 和旧 `spin_overlap`，兼容项收起后核对旧 View、预设往返及计算缓存身份。
- **交付顺序** · 先做编辑中的文本、有效提交、无效提示和 Esc。再使 Enter、Tab、Qt 失焦及点击计算走同一次提交。检查有效局部范围待确认、已启用、全范围和无效输入，以及已有的覆盖不足时对齐／调整路径。测试草稿、已提交参数、已应用结果三个状态具备独立的可观察证据。
- **验收数据** · 记录原文、`compute_params_changed` 次数、实际计算实参和结果事实。键入 75 再回车并失焦只提交一次，99 留原文且零计算。依次核对 0%、1%、2%、50%、75%、95%。[FFT-OVL-01](../reviews/2026-12-17-fft-overlap-percent.md) 独立跟踪，修复前 1% 明列 FAIL，交互结果可单列，P3/P5 数值正确性保持 partial。不得用默认值、跳过或改期望掩盖。
- **验收** · `tests/ui/test_time_range_deferred_plot.py`、`tests/ui/test_time_range_consumers.py`、`tests/ui/test_analysis_time_range_confirm.py`、`tests/ui/test_compact_spinbox.py`。新增场景覆盖粘贴后点计算、Esc 不冒泡、Enter 与失焦不双提，以及两个字段一合法一非法。前台核对焦点、单位对齐、错误文本、显示与真实生效值。

### P3b FFT 结果与 FRF 样板

- **普通 FFT** · [同步入口](../../../mf4_analyzer/ui/main_window/_fft_mixin.py#L659)复用绑定、缓存、有效参数与 S06 画面复用判定。先跑现有重复请求和部分失败测试，再补上次结果说明、计算对象和失败原因。测轻载与大图的首反馈和 GUI 阻塞，导入并行时保住状态栏取消。计算期间的取消、改参和后台排队仅在 FRF 路径验证。
- **FRF** · [_frf_mixin.py](../../../mf4_analyzer/ui/main_window/_frf_mixin.py#L804) 与 [frf_coordinator.py](../../../mf4_analyzer/ui/main_window/frf_coordinator.py#L74) 管活动窗格和后台请求。复查 S05，在途等价提交一次，改参、切页、失效、取消后重试及迟到结果分别检查。两页都保持工程重开显式计算、单位切换零计算，原有状态已清晰则保留。
- **验收** · `tests/ui/test_analysis_explicit_family.py`、`tests/ui/test_analysis_project_explicit_compute.py`、`tests/ui/test_fft_facts_prepared_input.py`、`tests/ui/test_fft_short_signal_feedback.py`、`tests/ui/test_frf_explicit_result_contract.py`、`tests/ui/test_frf_coordinator.py`。FFT 断言计算数、展示次数、部分成功绑定和旧结果。FRF 另断言长任务队列及版本。若触及计算入口，补对应有效参数与原始结果契约（如 `tests/signal/test_auto_nfft_compute_contract.py`）。前台记录确认、受理、首反馈、正确图面、FRF 取消后可重试。

## 6. P4 应用控件规范和连续过渡

- **现状与接入点** · 顶部 `ui/toolbar.py`、现有 `view_tabbar.py`、检查器和 UI Kit 持有各自控件。`ui_kit/motion.py`、选择指示器和页面过渡控制器已经提供动效基础。
- **控件** · 先在 1100 × 640 和常用窗口实测边缘命中、基线、焦点和可见通道数。优先查打开／保存主副区和面板开关。按规格 §3 最低要求只修实测不足项，保留合格的通道行、模式按钮及较高的计算按钮。窄窗先收间距和辅助文字，再保留当前模式名称和其余模式的图标直达。调整[纯图标回归](../../../tests/ui/test_toolbar.py#L502)时保留可逆切换、无重叠和 Tab 覆盖。每阶段入口变更随改随更 `ui/hints.py`、`ui/quickref.py`。
- **过渡** · 先测 A→B→C→A、时域进 FFT 再返回、任务进度切换和 ESC／缩放中断。复用当前呈现状态、指示器和控制器，按最终几何恢复 View。只在匹配旧帧已可用时使用图面层过渡。若掉帧与取图有关，先修承接或采用轻量过渡，再调曲线。对照同机前后整段等待和最长阻塞，无可复现收益就保留现状。
- **验收** · `tests/ui/test_toolbar.py`、`tests/ui/test_toolbar_section_contract.py`、`tests/ui/test_view_tabbar.py`、`tests/ui_kit/test_selection_indicator.py`、`tests/ui/test_page_transition_integration.py`。改 QSS 运行 `tests/ui_kit/test_qss_border_shorthand.py`，涉及原生子控件或菜单再加 `tests/ui_kit/test_qss_subcontrol_coverage.py`、`tests/ui/test_menu_button_contract.py`，改信号接线加 `tests/ui/test_no_lambda_signal_connections.py`。在 macOS Cocoa/Retina 和 Windows 100%＋150%（原版使用更高缩放时追加该档），测标准／窄窗、亮暗、动效三档、Tab、长标签、禁用、错误、运行中。前台截图留控件坐标，录屏留连续动作。

## 7. P5 端到端交付与复用

| 验收场景 | 主张与证据 |
| --- | --- |
| 小文件主链，从开始对话框到回时域 | 鼠标与键盘分别完整走一轮。选择、范围、显示结果和回到的时域 View 与规格一致，过程状态、焦点、轴范围正确。按 P0 核对三路计算事实，另列 FFT-OVL-01 状态。 |
| 大图、大树、快速连续操作 | 三路和六路快速勾选，输入 8 字符后立即执行，快速切页并接管图面。采样首反馈 P95、最长可见停顿、最后一次输入至正确画面。原有 Windows 整体指标继续独立记录。 |
| 失败与可恢复操作 | 打开部分失败、修正数值后计算、计算失败后重试，异常任务取消、工程替换和关闭后旧任务释放。按操作前后的结果身份、已完成项和进程状态复核。 |
| 两个平台 | Cocoa 前台与 Windows 真实冻结包各重放固定流程，至少一个实际分发的 Windows 分析器形态做完整主链，记录包哈希和配置。若触及打包或外置资源，按影响面做对应形态的入口与渲染冒烟。其余未运行组合单列 UNVERIFIED。 |

同机同输入交错比较改前／改后，每个高频动作至少 20 个有效输入初筛，临界和波动大的结果追加配对复测。记录首反馈 P95（典型小工程 ≤ 50 ms）、末次输入到正确画面、最长不可交互间隔、点击／按键数、阻断确认数和等待。单勾、批量、失败重试分开比较。P5 复用分阶段样本，单次整链走查不推算 P95。正确性回退、额外阻断或稳定变慢则退回该项，缺证据标 UNVERIFIED。

每阶段按目录一次组织定向测试，使用仓库运行时，例如 `TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest <已选择的测试文件或节点>`。用户可见声明需要运行时和平台证据归档。阶段提交或验收依据为本阶段产物、适用边界检查和 `git diff --check`。正常范围无全量套件要求。本次只修订文档与独立 HTML，对照引用、交互示例、浏览器布局和验收覆盖，不涉及产品运行时，无需执行产品测试套件。

完成后记录每项通过、部分通过或 UNVERIFIED、截图／原始记录、版本和理由。可回退粒度按导入呈现、通道动作、字段提交、结果呈现、控件和转场分开。回退后用同一主链确认业务状态。P5 用同一规则复测 FRF 后，时频与阶次分别补自己的份额、预算失败、取消、结果作用域和小工程前台证据。

## 8. 既有专项交界

- [防抖计划](2026-12-15-interaction-debounce-plan.md)的 T1／T5 至 T8 分别承接导入去重、FRF 等价请求、通道重绘、FFT 展示、搜索合并。P1–P3 复用其已通过的回归结果，同时验证新反馈和命中路径。
- [Windows EXE 流畅度计划](2026-12-15-windows-exe-fluency-plan.md)保留原计分、性能和退出证据。P4/P5 的反馈帧、控件与操作连续性与该专项共享合适的输入序列，分别给接受结论。
- [导入单次尝试计划](2026-12-16-import-attempt-once-plan.md)保留资格与风险决策。P1 接入现有结果与状态。适用环境以相应验收记录为准。
- 相关经验按阶段引用 [复选框完整点击](../../lessons-learned/codex-qt-checkbox-press-release-toggle.md)、[通道树刷新保持 View](../../lessons-learned/codex-channel-tree-refresh-preserves-view-state.md)、[联动编辑器先同步](../../lessons-learned/paired-qt-editors-sync-before-aggregate-state.md) 和 [前台图像证据](../../lessons-learned/codex-visual-parity-rendered-screenshot.md)。
