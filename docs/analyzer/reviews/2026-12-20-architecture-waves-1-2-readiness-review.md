# 架构第一、二波复核与第三波准入评审

2026-12-20 · TraceLab 桌面端 · [收尾优化计划](../plans/2026-12-20-architecture-waves-1-2-followup-plan.md) · [总规格](../specs/2026-12-20-architecture-optimization-spec.md)

**保留第一、二波的拆分，整体验收部分通过，暂缓第三波生产代码重构。** 两个可正常触发的数据读数问题优先处理。四个分析区也存在延迟激活覆盖后续选择的问题，值得做一次小范围修复和复评。当前证据不足以支持整体搬迁分析调度或拆分批处理。

## 1. 发现与影响

| 编号 | 影响 | 证据与归属 |
|---|---|---|
| R1 · P1 | 重开 MAT 工程，陌生分组被套用旧采样率，时间轴缩短且无警告 | 实际 MAT 与工程往返。基线已有，第二波只挡住了分组标识不同的反例 |
| R2 · P1 | WWT 力矩横轴被标成秒，并显示无物理意义的频率 | 正常导入合成 WWT，读取实际双游标信号。第一波已知，仍可复现 |
| R3 · P2 | 新建分析 View 后立即切页，旧回调把用户带回新页 | Qt 键盘事件，模拟 Windows 冻结策略。四区在基线和第二波均复现 |
| R4 · P2 | 三项进度测试和一项精度保护测试到不了目标断言 | 基线和评审工作区均被范围确认弹窗阻断。产品行为尚不能据此判错 |
| R5 · P3 | 比较器可能漏报伴随曲线的记录错位 | 人工构造索引反例已检出工具盲区。未发现真实导入造成该错位 |

### R1　MAT 的分组标识相同，通道证据却冲突

1. 写入两组 MAT。快组含 100 点的 torque、speed。慢组只有 rack，时间列为 `zeit = arange(200) / 50`。将慢组手动改为 80 Hz，勾选 rack 并保存临时工程。
2. 重新导出同一路径的 MAT。快组不动，慢组保留 200 点、50 Hz 的时间列，唯一信号换成 other。在新窗口打开工程。
3. 原文件末点应为 `199 / 50 = 3.98 s`。实际恢复为 **80 Hz、2.4875 s**，`degraded=False`，警告列表为空。影响已证实到工程恢复时间轴，依赖该时间轴的分析也有读错频率的风险。

[MAT 分组标识](../../../mf4_analyzer/io/source_adapters.py#L357)只包含长度和采样间隔。[身份匹配](../../../mf4_analyzer/ui/project_source_match.py#L129)提前接收了这对来源，未经过[剩余一对的通道冲突检查](../../../mf4_analyzer/ui/project_source_match.py#L142)。[恢复入口](../../../mf4_analyzer/ui/main_window/_project_io_mixin.py#L3073)随后[重建时间轴](../../../mf4_analyzer/ui/main_window/_project_io_mixin.py#L3150)。现有[重导出测试](../../../tests/ui/test_project_session.py#L4043)将新组改成了 300 点、20 Hz，故能通过却覆盖不到这个分支。

完全改名与替换为陌生信号在本例中无法可靠区分。建议保留实际时间并提示来源未核实，避免无提示重放数值修改。保留旧工程无清单、单来源和部分改名的兼容测试。

### R2　WWT 自带横轴和游标上下文不一致

用 [record_only_clipped_initial_view](../../../tests/_helpers/wwt_factory.py#L754) 生成文件，正常导入并接受排版。两条曲线使用记录 4 的 **Symmetry X [Nm]**。将双游标置于 0.2 和 0.8，实际收到 `A=0.2000s`、`B=0.8000s`、`ΔT=0.6000s`、`1/ΔT=1.67Hz`。在这条共用物理横轴上应显示 ΔX 为 0.6 Nm。

[曲线绑定](../../../mf4_analyzer/ui/time_curve_bindings.py#L778)按各自的 `x_ref` 取数。[时域组装](../../../mf4_analyzer/ui/time_plot_data.py#L173)接收绑定行，而 [窗口的游标上下文](../../../mf4_analyzer/ui/main_window/window.py#L4752)只在全局应用了通道 X 时才进入自定义轴分支。记录自带的 X 因此落入秒单位分支。修复需同时检查单游标、双游标、固定读数、轴标题与重绘依据，混合横轴不得借用首条曲线的单位。

### R3　分析页的旧激活请求覆盖较新的快捷键选择

加载 CSV 并启用新页继承。当前在 View 1，另有未激活的 View 2。模拟[冻结版 Windows 策略](../../../mf4_analyzer/ui/main_window/view_activation.py#L8)，聚焦加号，连续发送 Space 和 Alt+2，中间不排空事件。记录按键返回和队列处理后的目标。表中为用户看到的页号。

| 分区 | 重构前最终页 | 第二波按键返回 → 队列处理后 | 评审工作区最终页 |
|---|---|---|---|
| 时域 | View 3 | View 1 → View 2 | View 2 |
| 频谱、时频、阶次、频响，各测一次 | 均为 View 3 | 均为 View 2 → View 3 | 均为 View 3 |

[新建入口](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py#L260)排入零延时激活。[快捷键切换](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py#L182)已经选中 View 2，随后[旧回调](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py#L283)按 ID 找到 View 3 又执行激活。第一波的[时域处理](../../../mf4_analyzer/ui/main_window/_view_mixin.py#L157)已区分文件继承和最终激活。分析区还需保留比较焦点与编辑提交语义。本次未在真实 Windows 包中测得触发概率，也未证明已发生跨页数据写入。

### R4　分析调度的四项基线测试失效

[FFT 多来源](../../../tests/ui/test_compute_progress_integration.py#L273)、[时频](../../../tests/ui/test_compute_progress_integration.py#L634)、[阶次](../../../tests/ui/test_compute_progress_integration.py#L939)和[原生精度拒绝](../../../tests/ui/test_native_derived_followup.py#L147)均进入 [范围确认](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py#L2736)，由测试框架拦截 `QDialog.exec_()`。无法用这四项验证缓存命中、计算提交或拒绝策略。修复测试输入并保留独立的对话框行为覆盖。

### R5　绘图对照遗漏输入索引

[normalize](../../../scripts/probe_time_plot.py#L98)记录了 `record_indices`，遗漏 [selected_time_series](../../../mf4_analyzer/ui/time_curve_bindings.py#L990) 和 [align_companion_y](../../../mf4_analyzer/ui/time_curve_bindings.py#L1009) 使用的 `_input_indices`。构造带断点标记的绑定，保持显示数组和输出记录号不变，仅将输入索引从 [0, 1] 交换为 [1, 0]。伴随值从 [10, 20] 变为 [20, 10]，比较器仍返回 `[]`。这是工具负例，不能据此认定产品已产生错位。

## 2. 两波交付判断

| 范围 | 结论与可保留的收益 | 未完成事项 |
|---|---|---|
| A1、B0 | [维护导航](../maintenance.md)和[协作模块写入检查](../../../tests/ui/test_main_window_state_ownership.py)可用 | R5 和下述 T8 诊断反例需独立判读 |
| B1、B3 | [时域组装](../../../mf4_analyzer/ui/time_plot_data.py#L153)可脱离主窗口复现同名异轴、缺源、滤波和占位。第一波三项回归已在后续复验覆盖 | R2、实际使用观察和 Windows 实包仍开放。B2 继续保留原调度 |
| C1、C2 | [DBC 决策](../../../mf4_analyzer/ui/main_window/dbc_selection.py#L244)可单独重放。已核对移交、跨文件内容变化和登记回滚的回归测试 | 注册留在原入口。导航控件本身持续故障时，日志不能保证控件立即恢复 |
| D1、D2、D3 | [来源对应](../../../mf4_analyzer/ui/main_window/project_restore.py#L103)可用来源事实单测。工程替换、保存和取消保护继续由原入口负责 | R1、实际使用观察及包型验证仍开放 |

早期[优化报告](2026-12-20-architecture-waves-1-2-optimization-report.md)记录了修复前快照。已处理项以[第一波复验](../verify/2026-12-20-architecture-wave-1.md#L5)及[第二波复验](../verify/2026-12-20-architecture-wave-2.md#L5)为准。本次没有发现需要撤销三个模块拆分的证据。

## 3. 第三波准入

**暂缓 E1–E3 生产改动。** R3 提供了明确的诊断场景，可单独验证。尚缺真实使用中的复现或维护成本证据。当前的切页改动与 E1 重叠，历史行号不能直接作为实施位置。

- [并排切换记录](../verify/2026-12-20-side-by-side-section-switch.md#L54)曾测到首次 FFT 单次绘制 909.29 ms，另有[一次 Windows 退出异常](../verify/2026-12-20-side-by-side-section-switch.md#L77)返回 `0xC0000005`，关联原因未确认。缺少新 Full/Lite 对照和两波固定候选的实际使用观察。
- 成文时另有本地验证记录 `docs/analyzer/verify/2026-12-20-chart-switch-flicker.md`。其 macOS 最后一轮时频转频谱 10 次均未采到旧图。Windows 11 虚拟机源码从频响回时域时，不含 Home 的一轮最大心跳间隔为 1342.5 ms，阻塞位置未定。该指标与首次 FFT 单次绘制耗时口径不同。该轮未验证 R3 的冻结版按键顺序。
- 对 `_on_analysis_view_switched` 做 AST 核查，第二波为 98 行、20 个直接访问的 self 成员，评审工作区为 97 行、19 个。两版 `_render_bound_analysis_panes` 均为 76 行、22 个成员。先用 E0 追踪一次旧编辑提交和目标激活，再判断 E1 能减少哪些依赖。E2 仅建议补测试。
- F0 可独立复评。[代表预览](../../../mf4_analyzer/batch.py#L1479)和[正式预检](../../../mf4_analyzer/batch.py#L2959)已共用 `prepare_frf_task`，并有[预检先于预留的顺序测试](../../../tests/test_batch_runner.py#L7307)。暂缓 F1，未改批处理，未开展批处理运行验收。

## 4. 证据边界

评审基线为 `f3ff8e56`，第一波提交 `15d6db12`，第二波提交 `778f8298`。工作区另取当时在途代码的隔离副本。成文时 HEAD 已到 `0579dd48`，增加 FFT 图例与游标改动，切页仍有本地差异。本文行号按写作时的工作区标注，实测结果仅归对应快照。

| 证据 | 结果 |
|---|---|
| 第二波提交，Qt 离屏定向组合 | 155 通过、1 跳过，29.23 秒。覆盖来源匹配、状态归属、时域组装与游标、激活、DBC、登记和工程替换 |
| 第二波提交，横轴探针 | 11 个场景中 `replace_source`、`replace_source_custom`、`add_binding` 仍报不一致。三者直接拆开正常事务，日常可达性未确认。R2 通过正常导入独立复现 |
| 评审工作区，分析相关组合 | 44 通过、6 失败，33.95 秒。失败包括 R1、R2 两个临时反例及 R4 四个既有用例。R3 另测，未计入此组 |
| 第二波历史日志 | 952 项导入与工程、25 项随机与往返、22 项边界通过。该 999 项为历史结果，未在本次重复执行 |

本地复现文件位于 `.state/architecture/review.ZdYrXr/`。R1、R2 对应 `test_review_probe.py`、`base.log`、`working.log`，R3 对应 `test_review_fft.py` 和 `fft-base.log`、`fft-head.log`、`fft2.log`，R4 另见 `modal-base.log`，T8 见 `axis.json`。使用合成数据和临时工程，未操作用户工程。没有重跑全量、Cocoa 前台或 Windows 实包验收。
