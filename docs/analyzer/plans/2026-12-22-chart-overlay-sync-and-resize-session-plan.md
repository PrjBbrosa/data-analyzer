# 图表浮层同步与拖动会话优化计划

2026-12-22 · 审查基线 `e957129e` · **T0–T4 已实施，T5、T6 关闭，Mac 已验收，Windows 未验证** · [验收记录](../verify/2026-12-22-chart-overlay-sync.md) · 前序：[绘制优化收口计划](2026-12-22-paint-optimization-consolidation-plan.md)、[Windows 边框缩放计划](2026-12-22-windows-live-resize-plan.md)

## 1. 结论

- **抖动的根因是标签比曲线晚一步。** 拖动窗口时，竖线和坐标轴在当前帧画到新位置，底部 A/B 标签要等下一轮事件循环才移动。每一步都会先在旧位置画一次，再跳过去。
- **受影响的是全部固定游标页面。** 时域、FFT、频响都有，单栏和并排都有，拖窗口、拖内部分隔条、平移曲线都会触发。
- **临时补丁已验证有效。** 横向误差从最大 13.9 px 降到 1 px 以内，纵向从整步偏移降到 0。
- **不建全局状态机，也不建中断管理器。** 只补三条小规则：跟图走的控件在当前帧定位；一次拖动有明确的开始和结束；排队的旧任务能识别自己已过期。

先做 T0、T1、T2，它们直接消除可见抖动，互相独立，可单独回退。T3 解决读数卡换位。T5、T6 有准入条件，不满足就不做。

**本计划不解决 Windows 拖动帧率低。** 上一轮实测两次更新间隔的 P95 仍约 420–600 ms，见[验证记录 T6](../verify/2026-12-22-paint-optimization-consolidation.md)。本计划保证每一帧内部一致，不增加帧数。标签的偏移与每步位移成正比，所以 Windows 更新越稀疏，抖动可能越明显（推断，待 T0 实测）。

## 2. 实测

Mac Cocoa、DPR 2、合成数据，每步 13 px（横向）或 9 px（纵向）。统计每次标签绘制时，它与对应竖线的偏差。

| 场景 | 偏差超过 1.5 px 的绘制次数 | 最大偏差 |
|---|---:|---:|
| 单栏横向缩放，时域 / FFT / 频响 | 各约 108–110（共 188–248） | 约 11.5 px |
| 单栏纵向缩放，同上三页 | 未单独计数 | 9 px（整步） |
| 拖内部分隔条 | 未单独计数 | 11.5 px |
| 平移曲线（窗口不动） | 128 / 约 190 | 13.9 px |
| 并排横向缩放，时域 | 114 / 158 | 12.4 px |
| 并排横向缩放，FFT | 104 / 188 | 12.1 px |
| 并排横向缩放，频响 | 134 / 158 | 12.6 px |
| **临时补丁后**（缩放两个方向、平移、时域并排） | **0** | **横向 ≤ 1.0 px，纵向 0** |

离屏平台也能复现：三页各 54–55 / 192 次，最大 11.5 px；打补丁后为 0。所以回归用例可以进常驻测试，不依赖真机。

补丁的单次定位耗时中位数 0.55–0.87 ms，P95 0.8–2.8 ms。固定游标相关的 8 个测试文件在补丁前后均为 197 通过。

同时发现三处相关问题：

| 现象 | 实测 | 原因 |
|---|---|---|
| 展开的读数卡在拖动中换位 | FFT 收窄时一次跳 162 px | 原位置放不下就立即重新选位 |
| 频响每步重绘 4 次，其他页 2 次 | 停掉延后的轴对齐后降到 2 次 | 每次缩放都把左轴宽度放开，下一轮再收紧 |
| 时频、阶次并排时，View 标签栏的溢出和加号按钮跳动 | 16 步中 2 次，每次 89 px | 标签压缩后按钮晚一轮布局，成因待 T4 确认 |

## 3. 控件清单

| 控件 | 结论 | 任务 |
|---|---|---|
| 底部 A/B 标签及其引线 | **必须修** | T1 |
| 展开的固定读数卡 | **必须修**，拖动中不换位 | T3 |
| 频响左轴对齐 | 应修，多画 2 次 | T2 |
| View 标签栏溢出和加号按钮 | 应修，只在跨过压缩阈值时出现 | T4 |
| 画质标记、时间诊断标记 | 清理，当前帧定位后又延后重复一次 | T4 |
| UltraView 浮动工具层 | 应修。延后的一次在纠正过期的工具栏高度，窗口高度跨过约 640 px 时跳 42 px | T4 |
| 热图、线图、频响的跨栏对齐 | 不单独改，T0 补测 | T0 |
| 时域实时读数、工具栏、坐标轴、标题、场景内文字 | 不改，未见先画后移 | — |
| FFT、频响的实时读数，侧栏悬浮面板 | 未验证 | T0 |

## 4. 设计

### 4.1 时序：跟图走的控件在当前帧定位

现在的顺序是“图缩放 → 图重绘 → 0 ms 计时器 → 标签移动 → 再重绘”。改为“图缩放 → 布局完成 → 标签移动 → 重绘一次”。

- 四类画布共用 [`_WheelDeltaGraphicsLayoutWidget`](../../../mf4_analyzer/ui/pg_canvas/viewbox.py#L13)。在它的 `resizeEvent` 末尾发一次“布局已定”通知，标签、引线、轴对齐都从这里同步更新。
- 窗口不动而 X 范围变化时，FFT、频响由最底行的 `sigXRangeChanged` 同步更新标签。时域各行写入范围时屏蔽信号，由画布在全部行写完后通知一次。
- 其余来源保留现有 0 ms 合并，避免一次重建触发多次定位。
- **规则**：0 ms 计时器可以用来合并计算，不能用来决定跟图控件的位置。

### 4.2 状态：一次拖动是一个完整会话

[`LiveResizeTracker`](../../../mf4_analyzer/ui_kit/live_resize.py#L24) 已有 `started` 和 `finished(cancelled)`，但只在 Windows 创建，产品代码只查询布尔值，没有订阅信号。Mac 和内部分隔条没有开始、结束的概念。

新增窗口级 `ResizeSession`（放在 `ui_kit`），只有三个状态：

| 状态 | 进入 | 允许做的事 |
|---|---|---|
| 空闲 | 初始，或结算完成 | 一切正常 |
| 拖动中 | Windows 边框事件、分隔条按下，或 Mac 首次连续缩放 | 当前帧定位、收进可见区。不重新选位，不改行数 |
| 结算 | 松手、取消，或静置 150 ms | 各订阅者收尾一次，然后回到空闲 |

- 来源不同，出口相同。Windows 用系统消息，分隔条用按下和松开，Mac 边框没有 Qt 信号，沿用 150 ms 静置判断。
- 窗口隐藏、最小化、关闭、切页时强制结束，不能停在“拖动中”。
- 它只管缩放。侧栏、页面过渡、导入各有自己的状态，不并入。

### 4.3 中断：旧任务识别自己已过期

取消机制已经不少：页面过渡、分析任务和导入都能取消，另有 45 种自写的序号字段。缺的是统一写法，不是管理器。

只提供一个小工具 `LatestTicket`：`issue()` 发新号，`is_current(号)` 判断是否过期，`cancel()` 作废全部。新代码使用它，旧代码在被改到时再迁移。

正在主线程执行的绘制无法被打断，只能拆小或减少，这属于前序绘制计划的范围。

## 5. 任务

共同边界：

- 不改墨水量和抗锯齿阈值、150 ms 与 0 ms 计时器间隔、采样点数、线条外观、项目文件格式。
- 不启用冻结帧，不新增 `processEvents`，不新增 `.connect(lambda`。
- 改前基线只跑该任务的用例，不跑全量。每项单独提交，可单独回退。

顺序：T0 → T1 → T2 → T3 → T4 → T7。T5 在 T3 之后判定，T6 随时可做。

### T0　固化探针，补齐未测场景

- [x] 新增 `scripts/probe_overlay_sync.py`：驱动缩放、分隔条和平移，记录每次绘制时标签与竖线的偏差、控件“先画后移”的次数、每步重绘次数，输出 JSON。
- [x] 场景：时域、FFT、频响、时频、阶次，单栏和并排。方向：横、纵、分隔条、平移。
- [x] 补测：FFT 和频响的实时读数、分析页跨栏对齐、侧栏悬浮面板、进程内 DPR 1.25 / 1.5。
- [ ] Windows 测一份改前基线：时域、FFT、频响的下沿和右沿，各三轮。没有环境就标“未验证”，不阻塞 T1。**未验证。**
- [x] 探针隔离用户偏好，控件身份用底层对象地址，不用 Python `id()`。后者会被复用，产生假阳性。

**用例**　新增 `tests/test_overlay_sync_probe.py`：合成一个晚移动的控件必须检出，同帧移动的不得误报。
**通过**　改前代码上稳定报告 §2 的偏差。

### T1　标签在当前帧定位（最高优先）

- [x] 先写失败用例，再改代码。用例记录标签的 Move 与 Paint 顺序，并在每次 Paint 时比较标签中心与竖线。
- [x] 在 `_WheelDeltaGraphicsLayoutWidget.resizeEvent` 末尾通知 `_owner_canvas`，由[固定游标浮层](../../../mf4_analyzer/ui/pg_canvas/pinned_cursor_overlay.py#L1532)同步定位，并取消待触发的 0 ms 计时器。
- [x] [`_on_view_geometry_changed`](../../../mf4_analyzer/ui/pg_canvas/pinned_cursor_overlay.py#L1635) 区分来源：最底行 X 范围变化时同步定位，`sigResized` 和其他来源仍走 0 ms 合并。
- [x] 同一步合并为一次定位。临时补丁每步约 3 次，离屏时重绘从 3 次增到 4 次，需要消掉。
- [x] 没有固定游标时直接返回，不增加开销。
- [x] 处理三种特殊时机：控件构造期间 `_owner_canvas` 尚未赋值，`replace_central_layout()` 会主动触发 `resizeEvent`，定位过程中的重入。

**用例**　`tests/ui/test_pinned_cursor_geometry.py` 新增缩放（横、纵）、平移、并排，覆盖时域、FFT、频响。另跑其余 `test_pinned_cursor_*.py`、`test_cursor_placement_stability.py`、`test_pg_cursor_placement.py`。
**护栏**　`test_pg_canvas_backref_invariants.py`、`test_import_boundaries.py`，`test_pg_timedomain_canvas.py` 的 `TestViewRestoreSettlement` 和 `TestDiscreteSettle`。现有 `test_view_geometry_coalesces_and_reuses_leaders` 必须原样通过。
**通过**　每次绘制的横向偏差 ≤ 1 px，纵向为 0。每步定位 1 次。Cocoa 每步重绘不多于改前的 3 次。`scripts/benchmark_timedomain_interaction.py --assert-standards` 通过。
**停止**　View 恢复期间出现额外的数据刷新，或平移帧 P95 增加超过 1 ms，就只保留缩放路径，平移另行处理。

### T2　频响轴对齐并入当前帧

- [x] 缩放时在 T1 的同一通知里完成[轴对齐](../../../mf4_analyzer/ui/pg_canvas/frf_plot_host.py#L68)，顺序为先对齐、再定位标签。
- [x] 左轴所需宽度没变时直接跳过，不再先放开再收紧。
- [x] 换结果、换主题、改坐标类型仍走现有延后路径。

**用例**　`tests/ui/test_frf_canvas.py`、`test_split_layout_alignment.py`、`test_analysis_resize_quality.py`。新增：缩放时左轴宽度不出现中间值，刻度变宽时仍能正确加宽。
**护栏**　`test_frf_set_result_arms_discrete_aa_instead_of_painting_an_aa_frame` 等频响画质用例。
**通过**　无固定游标时每步重绘从 4 次降到 2 次，终态图与改前逐像素一致。

### T3　建立拖动会话，读数卡松手后再选位

- [x] 实现 §4.2 的 `ResizeSession`，复用 `LiveResizeTracker`，不重写 Windows 消息处理。
- [x] [`PaneSplitter`](../../../mf4_analyzer/ui_kit/pane_splitter.py#L24) 和两处并排分隔条接入按下、松开。
- [x] 读数卡订阅会话。拖动中只收进可见区，不调用[重新选位](../../../mf4_analyzer/ui/chart_stack/pinning/presentation.py#L848)。松手后选位一次。
- [x] 放不下的卡片在原地缩小，最小布局仍放不下才隐藏，空间恢复后在结算时显示。
- [x] 导出、复制图片和 UltraView 取图前调用已有的 `flush_layout()`，不得拿到拖动中的临时位置。
- [x] 用户手动放置的卡片保持现有锚点行为。
- [x] 现有 6 处布尔查询先不动，会话稳定后再逐处替换。

拖动中多张卡片可能短暂重叠，松手后分开。这是有意的取舍：短暂重叠比来回跳动更容易接受。

**用例**　新增 `tests/ui_kit/test_resize_session.py`：正常松手、取消、隐藏、关闭、连续两次拖动、丢失松开事件。`test_pinned_cursor_geometry.py` 新增“收窄到放不下时，拖动中位置不跳，松手后只移动一次”。现有 `test_border_resize_keeps_fitting_pin_cards_in_place`、`test_manual_pin_uses_new_anchor_on_first_resize_paint`、`test_resize_burst_coalesces_qtextdocument_reflow` 必须通过。
**护栏**　`tests/ui_kit/test_live_resize.py`、`test_native_window.py`、`test_import_boundaries.py`、`test_main_window_state_ownership.py`、`test_no_lambda_signal_connections.py`、`test_ultraview_capture.py`。
**通过**　拖动中除收进可见区外位移为 0，松手后最多移动一次。任何中断路径都能回到空闲。
**停止**　Mac 静置判断在用户按住边框停顿时提前结算，并造成可见跳动，就改为查询系统的窗口缩放状态，仍不可靠则只启用 Windows 和分隔条。

### T4　清理剩余的延后定位，加棘轮

- [x] 先确认 View 标签栏的成因，再让[溢出和加号按钮](../../../mf4_analyzer/ui/view_tabbar.py#L1418)与标签压缩在同一次布局完成。
- [x] [画质和时间诊断标记](../../../mf4_analyzer/ui/chart_stack/cards.py#L668)：验证当前帧位置已正确后，去掉缩放路径上的重复延后，首次显示时保留。
- [x] [UltraView 浮动层](../../../mf4_analyzer/ui/chart_stack/ultraview/page.py#L2985)：宿主尺寸到位时先算好工具栏高度再定位，去掉延后的一次。
- [ ] 新增棘轮测试 `tests/ui/test_deferred_position_ratchet.py`：冻结“0 ms 计时器回调里移动控件”的现存位置，只许减少。白名单逐项写明原因。**未做**：静态扫描分不清“合并计算”和“决定位置”，改由同帧行为用例看守。

**用例**　`test_view_tabbar.py`、`test_view_tabbar_mount.py`、`test_pg_diagnostics_seams.py`，以及 `test_ultraview_*` 中涉及布局的用例，执行前用 `scripts/select_test_gate.py` 确认实际文件。
**通过**　T0 探针在全部场景的“先画后移”为 0，或已写明接受原因。

### T5　松手后只结算一次（未满足准入，已关闭）

松手后，布局、数据、卡片、精细画质各有自己的计时器。目前单栏结算重绘 1–2 次，并排 3–6 次。

**准入**　T1–T4 完成后，并排仍 ≥ 4 次，且用户能看到分阶段变化或合计超过 250 ms。否则关闭本项。

- [ ] 由会话按固定顺序通知：布局 → 数据 → 读数卡 → 精细画质。
- [ ] 保持 150 ms 与 0 ms 两类计时器各自独立，不合并，不改间隔。

**用例**　`TestViewRestoreSettlement`、`TestDiscreteSettle`、`test_analysis_resize_quality.py`、`test_time_subplot_viewport.py`、`tests/test_switch_smoothness_metrics.py`。
**通过**　并排结算重绘 ≤ 3 次，可见数据刷新恰好一次，终态逐像素一致。

### T6　统一“最新任务”写法（未满足准入，已关闭）

**准入**　T3 或 T5 确实需要新的序号判断，或某个缺陷由旧回调引起。否则不为统一而统一。

- [ ] 新增 `LatestTicket`，先用在 T3、T5 的新代码。
- [ ] 不批量迁移现有 45 种字段，改到哪里迁移哪里。

**用例**　新增 `tests/ui_kit/test_latest_ticket.py`：发新号后旧号失效，取消后全部失效，对象销毁后回调安全。

### T7　验收与收口

- [x] Mac：T0 探针改前改后各跑一次，输出对比表。
- [ ] Windows：源码和 Lite 各测时域、FFT、频响的下沿和右沿，复用 `tools/measure_windows_fluency.py`。自动比对，不出人工清单。
- [ ] 系统缩放 100 / 125 / 150 / 200% 中没有环境的，标“未验证”。
- [ ] 核对标签被边缘挡住时伸出的短引线是否多余。目前只从代码推断，未确认。
- [x] [测试路由](../../../scripts/test_gate_routes.json)补上 `live_resize`、`frf_plot_host`、`cursor_pill` 和新文件，跑 `tests/test_test_gate_selection.py`。
- [x] 同帧定位规则写入 `CLAUDE.md` 和 `AGENTS.md`。
- [x] 在 `docs/lessons-learned/` 记一条“跟图控件不能靠 0 ms 计时器定位”，并登记 `INDEX.md`。
- [x] 结果写入 `docs/analyzer/verify/`，本文头部更新状态。

全量测试只在合并或发版验收时跑一次。

## 6. 风险

| 风险 | 应对 |
|---|---|
| 同步定位让平移变慢 | 单次约 1 ms，用现有性能门禁把关，超限按 T1 停止条件处理 |
| 中间几何触发多余定位 | 每步只在布局完成后定位一次，用例计数 |
| 会话卡在“拖动中” | 静置、隐藏、切页、关闭都能强制结束 |
| 与并行会话改同一文件 | 每项开工前核对 `HEAD` 和工作区，只提交自己的文件 |

## 7. 暂不做

- 不建全局状态机、事件总线或中断管理器。现有 UI 有约 82 处计时器和 72 处 `singleShot`，多数与定位无关，集中管理只会扩大影响面。
- 不把标签改成图内元素。它们需要悬停、点击和样式表，改动远大于收益。
- 不重启 Windows 冻结帧路线，不处理空窗口的绘制耗时。
- 不改固定读数卡的内容、样式和默认位置规则。

## 8. 证据边界

- §2 来自 Mac 单机的程序化缩放，不是手拖窗口边框。测的是 Qt 绘制时的位置，不是屏幕实际呈现。
- 临时补丁只在内存中生效，没有改仓库文件。并排 FFT、频响测了改前，没有测补丁后。
- Windows 与系统级缩放未测。代码路径相同，因此推断同样存在，幅度未知。
- 197 项通过来自离屏的 8 个文件，没有跑其他用例或全量。
