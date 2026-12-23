# TraceLab 稳定化整合计划

2026-12-22 · 基线 `e957129e`（v8.6.8） · **T0–T5 已完成（Windows 100%、150% 缩放和 Win10 实机未验证），T6 只差实际使用 3 个工作日** · [规格与证据](../specs/2026-12-22-stability-consolidation-spec.md)

**抖动收口后停止加新功能，按 T1 → T6 执行。** 本计划是冻结期内唯一的待办来源。旧计划的剩余项已并入、冻结或建议关闭，见 §4。

## 1. 顺序

| 任务 | 内容 | 产品行为变化 | 前置 |
|---|---|---|---|
| T0 | 抖动收口，进入冻结 | 见浮层同步计划 | — |
| **T1** | **修 N1：阶次分屏用错采样率** | 有，修正错误结果 | T0 提交后 |
| T2 | 多文件随机测试、回读比对、两条棘轮 | 无 | T1 |
| T3 | 固定候选：锁依赖、旧工程样本、全量、Windows 实包 | 无 | T2 |
| T4 | 分析页状态改为单向 | 预期无 | T2、T3 |
| T5 | 四个画布共用约定测试 | 只修测出的缺陷 | T2 |
| T6 | 终验、实际使用观察、解冻 | 无 | T1–T5 |

- T1 排第一，因为它给出错误数字，而且不依赖其他任务。
- T3 在 T4 之前，这样改状态流时有一个可以退回的已验收版本。
- T4 和 T5 会改同一批画布与分析页文件，串行执行。

## 2. 冻结期规则

- **可以做**：本计划的任务、新发现的缺陷、测试、文档。
- **不做**：新功能、新交互、新动效、性能优化、纯重构。确有需要的记入 §4 的冻结清单。
- **新缺陷先归类**：对照规格 §3、§5、§6，看它违反了哪条规则。能归类的，把检查加进对应的共用测试，再修代码。归不进去的才写单点用例。
- **同一根因第二次出现就停下**，改共同的那一层，不再逐页打补丁。
- **同一时间只有一个会话修改** `window.py`、`_analysis_mixin.py` 和 `_order_mixin.py`。开工前核对 `HEAD` 和工作区，只提交自己的文件。
- 修复和重构分开提交，每项可以单独回退。
- 改前基线只跑该任务的用例。全量只在 T3 和 T6 各跑一次。

## 3. 任务

### T0　抖动收口，进入冻结

- [x] 按[浮层同步计划](2026-12-22-chart-overlay-sync-and-resize-session-plan.md)完成 T0–T4 和 T7。它的 T5、T6 有准入条件，不满足就关闭。
- [x] 提交后工作区只剩与本计划无关的已知文件，冻结起点为 `93124279`。
- [x] 按 §4 在已关闭的旧计划头部补一行状态，指向本计划。只改状态行，不改正文。

**用例**　浮层同步计划自带。旧计划状态行是纯文档改动，只查链接和 `git diff --check`。
**停止**　Windows 拖动帧率不在收口范围内，不因为它延后冻结。

### T1　修 N1

- [x] 先写失败用例，走界面操作：两个 CSV 分别为 1000 和 2000 Hz，20 Hz 正弦，1200 rpm，分屏后两边都应为 1 阶。覆盖焦点在左、焦点在右、保存后重算、重开后重算。
- [x] 按规格 §4 确定每个窗格的 Fs，只写一处判断。[任务构建](../../../mf4_analyzer/ui/main_window/_order_mixin.py#L864)、[有效参数](../../../mf4_analyzer/ui/main_window/_order_mixin.py#L490)和[缓存键](../../../mf4_analyzer/ui/main_window/_order_mixin.py#L386)都用它。
- [x] 采样率不同时，Fs 栏复用频谱页的“多采样率”显示，阶次和时频一致。
- [x] 退出分屏后，Fs 恢复为剩余窗格来源的采样率，不能留下另一侧的值。
- [x] 核对相邻路径：跨 View 对比、按信号建立多个 View、带独立时钟的 MF4、转速来自另一文件、批处理。有同样问题的一起修，没有的记录证据。
- [x] 查清回读比对中另一处改动：切 View 时 `nfft` 由 1024 变为空。
- [x] 阶次指南写明两侧各按自己的采样率计算。
- [ ] 下次升版时在更新说明写明：旧版本中采样率不同的阶次分屏，以及带入当前信号后又加了其他文件的批处理频谱和阶次，结果需要重算。

**结果**（2026-12-22，基线 `93124279`）

- 判断集中在新文件 [`pane_sampling.py`](../../../mf4_analyzer/ui/main_window/pane_sampling.py)，任务、缓存键、预览、Fs 栏和批处理带入都用它。工程格式没有变化。
- **多采样率 MF4 也会波及旁边的表格窗格**：CSV 窗格会拿到 MF4 通道的时钟（样本中 1000 Hz 变成 500 Hz）。已一并修复。
- **批处理有同类错误，已修**：从当前信号带入的 Fs 会用到后来加入的文件，频谱和阶次受影响，时频不受影响。现在只对原文件有效，导出的方案不再携带它。
- 跨 View 对比的结果正确，已加用例。按信号建立的多个 View 各自保存来源的 Fs，转速来自另一文件时按时间对齐，现有用例均通过。
- 归属与护栏用例两批共 1553 项通过、1 项跳过，包含新增的 24 项，两批有少量重复。没有跑全量。
- `nfft` 由 1024 变为空是测试写入了矛盾的参数，界面上造不出来，不是产品错误。
- 旧工程里存错的 Fs 不再参与计算。从未打开过的 View 关掉一侧来源后，也不会沿用错误值。
- 多文件随机原型 20 组全过，修复前 6 组失败。没有在 Windows 上验证。
- 漏掉一种情形：焦点在空窗格时关闭文件并保存。T2 的随机测试发现后已修。

**用例**　新增用例放入 `tests/ui/test_source_rate_lifecycle.py`。另跑 `test_order_smoke.py`、`test_order_multirate_rpm.py`、`test_heatmap_order_queue.py`、`test_heatmap_focus_ownership.py`、`test_heatmap_multichannel_views.py`、`test_native_analysis_clock_flow.py`，以及 `tests/test_native_analysis_clock.py`、`tests/test_help_content.py`。
**护栏**　`test_main_window_state_ownership.py`、`test_no_lambda_signal_connections.py`。
**通过**　两侧主峰都为 1 阶，与各自单窗格 View 的结果逐元素一致。采样率相同和单窗格的结果、缓存命中与改前一致。
**停止**　必须修改工程格式才能完成时，停下来重新决定，不顺手升级格式。

### T2　护栏

**T2a　多文件随机测试**

- [x] 以本机原型 `.state/stability-1222/test_multisource_walk.py` 为起点，新增 `tests/ui/test_multisource_operations.py`。沿用现有随机测试的独立子进程和硬超时。
- [x] 操作：切换活动文件、打开新文件、关闭无关文件、关闭正在使用的文件、切焦点、切页、保存、保存后重开。跨 View 对比留给 T4 增补，重算已含在重开前后的比较里。
- [x] 每步按规格 §5 的表检查数据、控件、图面和保存内容。
- [x] 时域、频谱、时频、阶次、频响各 40 个种子，前 4 个进默认测试，其余标 `slow`。
- [x] 反向验证：把 S01、S02、S03 和 N1 的旧行为逐一放回隔离副本，每一项都必须被抓到。

**T2b　回读比对**

- [x] 在 [`capture_params_to_state`](../../../mf4_analyzer/ui/analysis_view_bridge.py) 比较回读前后的参数。已有的非派生参数发生变化时，记一条 `warning`，写明分区、键名和调用入口，不写文件名和数据。
- [x] 随机测试中出现这条警告就失败。用户编辑走[编辑提交入口](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py#L1802)，不触发它。
- [x] 时域先只统计，不报错。把“首次补默认值”和“真实改动”分开，结果写入验收记录，供 T4 之后决定。

**T2c　两条棘轮**

- [x] 新增 `tests/test_broad_except_ratchet.py`：按文件冻结宽泛异常捕获数，只许减少。基线 841 处，其中直接 `pass` 的 328 处。原先的 818 / 323 没有计入 `BaseException`、裸 `except` 和元组写法。
- [x] 冻结回读入口的调用点，只许减少。分析页 19 处已由 `test_analysis_view_capture_gate.py` 冻结，本次补上参数回读函数；时域 27 处加进 `test_time_view_capture_gate.py`。不另建文件，避免同一规则写两份。
- [x] 两条都标 `static_source`，写入 `CLAUDE.md` 和 `AGENTS.md` 的护栏清单。

**结果**（2026-12-22，基线 `0c273707`，[验收记录](../verify/2026-12-22-stability-guardrails.md)）

- 200 组随机操作全过，默认 20 组约 73 s。S01、S02、S03、N1 放回后，每一项都被默认 20 组抓到。
- **新发现两个产品错误，已修**：
  - 重开工程后，关闭空窗格的文件再保存，会写入无关文件的采样率，阶次因此算错。这是 T1 漏掉的情形。
  - 计算结束时偶发永久卡死。后台任务在工作线程里销毁，与正在绘图的主线程互等。
- 分析页回读除 Fs 外，没有改动任何已有的非派生参数。Fs 的例外见规格 §3，由 T4 处理。
- 时域回读没有发现产品错误，暂不改。
- 没有在 Windows 上验证，没有跑全量。

**用例**　上述新文件，加 `test_analysis_view_bridge.py`、`test_analysis_random_operations.py`、`test_time_view_random_operations.py`、`test_view_interaction_roundtrip.py`。
**护栏**　[测试路由](../../../scripts/test_gate_routes.json)补新文件，跑 `tests/test_test_gate_selection.py`。
**通过**　默认部分新增耗时不超过 2 分钟。原型每组约 3–5 s，5 个分区各 4 个种子。
**停止**　随机测试发现新缺陷时，先按规格 §5 判断是产品错误还是判据错误。产品错误单独修，不放宽判据。

### T3　固定候选版本

- [x] **锁依赖**：在 Windows 构建环境导出实际版本，新增锁文件，三份构建脚本改为按锁文件安装，去掉 `--upgrade` 的浮动解析。`requirements.txt` 保留为开发用的范围声明。
- [x] **旧工程样本**：用旧版代码在隔离副本里生成合成工程，至少覆盖项目格式 4 到 9 和含分屏、对比、固定读数、派生通道的情况，放入 `tests/fixtures/projects/`。测试检查能打开、来源对应正确、再次保存不丢内容。
- [x] **全量一次**：按仓库规则分两段串行运行，记录前后的 `HEAD` 和工作区指纹。失败逐条归属，不与历史清单混淆。
- [x] **Windows 实包**：从同一提交构建 Lite 和 Full。自动检查导入、五区切换、分屏计算、保存重开、导图，再做“开工程、跨页、关闭”10 次并记录退出码。
- [ ] 系统缩放至少测 100、150、200%（只测了 200%），其余和 Win10 实机没有环境就标“未验证”。
- [x] 结果写入 `docs/analyzer/verify/`，写明提交号、包的 SHA-256 和未验证项。

**用例**　`tests/test_windows_build_script.py`、`tests/test_packaging_imports.py`、`tests/test_import_packaging.py`、`tests/ui/test_project_session.py`、`tests/ui/test_multichannel_project_roundtrip.py`，加新的旧工程用例。
**通过**　规格 §7 的 E4、E5。
**停止**　实包退出异常或数据不一致，先修，不进入 T4。

**结果**　[验收记录](../verify/2026-12-23-stability-candidate.md)。全量没有新增失败，既有失败剩 6 条样式归属检查。实包通过，但不含随后合入的两处产品修复，T6 重做。

### T4　分析页状态改为单向

只处理分析页四区。时域不在本任务内。

- [x] 核对 T2b 的记录。非派生参数的改动必须先降为 0，再开始删除回读。
- [x] 派生值 `signal`、`nfft_preview`、`nfft_effective` 不再随参数保存。`_order_mixin.py`、`_fft_time_mixin.py`、`fft_time_coordinator.py` 和 `heatmap_targets.py` 目前有读取，先让它们改从窗格来源和有效参数取值。旧工程里的值读入后忽略。
- [x] 阶次和时频的手动 Fs、换来源后的 Fs 目前只靠回读进入 View。先让它们在编辑时写入，再删回读，并把 `capture_params_to_state` 对 Fs 的例外一起去掉。
- [x] View 创建时就写入完整默认参数，不再等第一次回读补齐。728 次回读属于这一类。
- [x] 按调用点逐个去掉参数回读，顺序为：切页与切 View → 保存 → 计算 → 分屏、对比、复制、删除。每处一个提交，棘轮同步下调。
- [x] 尚未提交的编辑仍由[现有入口](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py#L1742)中的提交步骤先写入 View，不能随回读一起删掉。
- [x] 缩放、备注、游标等画布状态保留采集，与参数回读拆成两个入口。

**用例**　T2 的全部随机测试，加 `test_analysis_view_bridge.py`、`test_analysis_multiview_integration.py`、`test_heatmap_focus_ownership.py`、`test_analysis_partial_close.py`、`test_source_rate_lifecycle.py`、`test_project_session.py`、`test_analysis_time_range_intent.py`。
**护栏**　状态归属棘轮、`TestViewRestoreSettlement`、`TestDiscreteSettle`。
**通过**　参数回读调用归零。同一组操作前后，工程文件除派生值和补齐的默认参数外逐字段一致。40 个种子全过。
**停止**　某个调用点去掉后需要新增标志位或镜像状态才能通过，就恢复它，记录原因，转到下一个。

**结果**　分析页参数回读归零，回读入口已删除。参数栏只显示 View，只有用户编辑和预设提交会写入。

- 五个分区各 40 个种子、分析页随机操作和混合往返共 403 条全过。
- 多文件随机操作取四个分析分区各 10 个种子，改前改后各保存 160 份工程。除派生值不再写入外逐字段一致。
- 去掉回读后查出并修复：时频页把 499.9764 Hz 取整成 499.98 Hz 参与计算；自动模式下直接改 dB 参考值，View 没有记下已切为手动。后者见[经验条目](../../lessons-learned/readback-hides-missing-view-write.md)。
- 没有调用点需要恢复，也没有新增标志位。
- T5 留下的标注残留不用处理：文件编号不复用，保存后重新打开会丢掉找不到来源的标注。

### T5　画布约定测试

- [x] 新增 `tests/ui/test_canvas_contract.py`，对时域、频谱、热图、频响四个画布参数化，检查规格 §6 的五条约定。
- [x] 第 1 条直接复用浮层同步计划的探针判据。第 3 条复用现有结算用例的计数方法，不重写。
- [x] 每条约定都要有一个能失败的反例。
- [x] 测出的缺陷逐项修复。某个画布确实不适用某条约定时，在测试里写明原因。
- [ ] 顺带减少所改文件里的宽泛异常捕获，下调棘轮。不为减少数量单独改文件。（未减少，数量没有变）
- [x] 复查 12-17 记录的“添加标注后第一次拖动会跳”。能复现就在这里修，不能复现就关闭。

**用例**　新文件，加 `test_pg_timedomain_canvas.py`、`test_pg_line_canvas.py`、`test_pg_heatmap_canvas.py`、`test_frf_canvas.py`。
**护栏**　`test_pg_canvas_backref_invariants.py`，`scripts/benchmark_timedomain_interaction.py --assert-standards`。
**通过**　四个画布全部适用的约定都通过，性能门禁不变。

**结果**　102 条约定测试在离屏和 Mac 真机上都通过，放回改前的产品代码有 16 条失败。跟图标签和时域性能门禁没有回退。Windows 未验证。

- 四个画布加标注后，第一次拖动都会跳。标注吃掉了松开事件，场景留着旧的按下。见[经验条目](../../lessons-learned/consumed-release-leaves-scene-press.md)。
- 关闭全部文件后，时域标注会被重新写回 View。
- 热图撤下后，切片读数、幅值轴和色标范围还是旧值。
- 时域图隐藏后仍补发键盘光标读数。

**已查清**　时域 View 里有 A、B 两个文件，切到别的页再关闭 A，A 的标注仍留在 View 里。图上不显示，重新打开工程时会丢掉，不影响使用，不改。

### T6　终验与解冻

- [x] 在 T4、T5 完成后的提交上重做 T3 的全量和 Windows 实包检查。
- [ ] 固定该版本实际使用 3 个工作日。用户只需正常使用并反馈异常，不交人工逐项清单。
- [ ] 期间的修复只重测受影响的部分。出现数据错误、误保存或崩溃，修复后重新计时。
- [x] 逐条核对规格 §7 的 E1–E6，写入[验收记录](../verify/2026-12-23-stability-final.md)。E6 待观察结束后补写。
- [x] 在 `docs/lessons-learned/` 记两条：“窗格事实不能存在 View 上”和“投影不得写回”，并登记 `INDEX.md`。
- [ ] 解冻时从 §4 的冻结清单里重新挑选，每项按当时的代码重新核对，不直接照旧计划执行。

## 4. 旧计划的处置

旧计划的勾选不可靠：第一波架构计划已实施，勾选仍是 0/39。以下按各计划头部状态、验收记录和提交归类，没有逐条重测。

### 并入本计划

| 来源 | 剩余内容 | 去向 |
|---|---|---|
| [浮层同步](2026-12-22-chart-overlay-sync-and-resize-session-plan.md) | 已实施并提交（`93124279`），缺 Windows 验证 | T3 |
| [状态残留](2026-12-21-state-interaction-stability-plan.md) S07 | Windows 退出崩溃，根因已修（`02ff938c`），缺实包重复验证 | T3 |
| [绘制收口](2026-12-22-paint-optimization-consolidation-plan.md) T7 | Windows 验收矩阵 | T3，只取关键格 |
| [Win10 切片与标题栏](2026-12-21-win10-slice-text-resize-and-titlebar-plan.md) | 已有修复提交（`be0dd1fc`、`23e5e275`），缺 Win10 实机 | T3，没有实机则标未验证 |
| [时域 View 切换](2026-12-21-time-view-switch-stability-plan.md)、[图表切换闪动](2026-12-20-chart-switch-flicker-plan.md)、[分析页闪动](2026-12-18-analysis-page-flicker-and-layout-stability-plan.md) | 平台和连续帧验收 | T3 抽查 |
| [架构三波](../specs/2026-12-20-architecture-optimization-spec.md) | 各自的实际使用观察 | 合并为 T6 的一次观察 |
| [操作鲁棒性](2026-12-19-interaction-robustness-and-fluency-plan.md) | 随机测试的覆盖缺口 | T2 |

### 冻结，解冻后再评估

| 来源 | 内容 | 说明 |
|---|---|---|
| [多 DBC 兼容](2026-12-10-can-multi-dbc-compatibility-plan.md) T4–T6 | 按总线和信号身份导入 | 需先补规格。冻结期只处理会静默给出错误数据的情况 |
| [CAN 导入跟进](2026-12-11-can-import-review-followup-plan.md) | 批处理枚举名与实际信号名不一致等 | 先核对是否已修，静默错配按缺陷处理 |
| [Windows 窗口缩放](2026-12-22-windows-live-resize-plan.md) | 拖动帧率，停在 T4 | 冻结帧原型未达标，不继续 |
| 进入并排的首帧耗时、时频切片慢帧 | 性能 | 不影响正确性 |
| 时域状态单向化 | 26 处回读 | 由 T2b 的统计决定 |

### 已关闭

用户 2026-12-22 决定。文档保留作历史记录，今后需要时重新立项。

| 来源 | 理由 |
|---|---|
| [防抖](2026-12-15-interaction-debounce-plan.md) | 值得做的小项已在 12-20 分别修复，其余收益不足 |
| [启动提速](2026-12-14-main-window-startup-performance-plan.md) | 主要一项已被后续改动覆盖，其余收益不足 |
| [桌面交互精细化](2026-12-16-desktop-interaction-refinement-plan.md) | 属于新交互，与冻结冲突 |
| [导入预算与恢复收敛](2026-12-17-import-budget-and-project-restore-consolidation-plan.md) | 属于重构，没有正在发生的缺陷 |
| 架构第三波的剩余部分 | 原规格已判断没有收益依据 |

## 5. 决定记录

| 编号 | 问题 | 结论 |
|---|---|---|
| D1 | 阶次分屏两侧采样率不同时，Fs 栏改为只读，不能手动指定 | **同意**（用户，2026-12-22）。需要手动 Fs 时用单窗格 View |
| D2 | 批处理阶次换转速通道后续跑，会复用旧结果。修复会让旧清单失效一次 | 暂不改，未单独询问用户。批处理窗口目前不提供续跑，普通用户碰不到 |
| D3 | 是否启用 GitHub Actions，在推送时跑静态护栏和导入边界 | **不启用**（用户，2026-12-22）。静态护栏在本机随各任务的用例运行 |
| D4 | 是否关闭 §4 第三张表的计划 | **关闭**（用户，2026-12-22） |



## 6. 风险

| 风险 | 应对 |
|---|---|
| T1 只改了任务，缓存仍命中旧结果 | 三处共用一个判断，用例检查缓存中的实际 Fs |
| T4 去掉回读后丢失未提交的编辑 | 先提交编辑再切换，随机测试覆盖“改参数后立即切页、保存、计算” |
| 随机测试变成新的不稳定来源 | 独立子进程、硬超时、失败时输出种子和操作序列 |
| 锁依赖后安全或兼容更新停滞 | 升级依赖作为单独任务，升级后重做 T3 |
| 冻结期被新需求打断 | 新需求记入冻结清单。用户明确要求插入时，重新确认候选版本 |
