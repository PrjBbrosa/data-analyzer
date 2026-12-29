# 时域两点对齐 · 实施复核与验收

2026-12-29　[规格 §9](../specs/2026-12-29-time-two-point-align-spec.md) · [计划 T0–T9](../plans/2026-12-29-time-two-point-align-plan.md)

## Review 结论

未发现尚未处理的阻断性问题。以下问题已修复，行号对应本次工作区。

| 级别 | 触发和影响 | 修复位置和证据 |
|---|---|---|
| 高 | 在高风险叠加提示中拒绝重画，可能把没有画出的平移量写入工程 | `ui/main_window/time_align_coordinator.py:237–275` 在修改 View 和备注前确认风险，`window.py:4803` 只复用同一风险的许可。见 `test_time_align_flow.py:240` |
| 高 | 指定 0.5–4 s 后缩放到 1–3.5 s，微调会缩窄指定范围，影响后续统计与导出 | `ui/main_window/_view_mixin.py:83`、`time_align_coordinator.py:304` 在重画时保护范围和相机，依次恢复 X、Y 并完成布局。见 `test_time_align_flow.py:83,225` |
| 中 | 清除后移除来源，再执行旧撤销可能恢复失效的文件引用 | `time_align_coordinator.py:341–355` 校验 View 对象、对齐状态和原来源。见 `test_time_align_flow.py:257` |
| 低 | 首点在图顶附近时，步骤提示会遮住点标 | `ui/pg_canvas/align_pick.py:253–269,309` 避让选点。Cocoa 两套主题重拍预览核对 |

上表源码路径相对 `mf4_analyzer/`，测试路径相对 `tests/ui/`。回归日志及截图均留在本机 `.state/align/`，不随仓库分发。

## 逐条验收

| 条目 | 结果与证据 |
|---|---|
| A1 | 通过。两条合成曲线采样间隔均为 10 ms。真实 Cocoa 画布点选 2.000 和 3.160 s，移动量 −1.160 s，在 20 ms 容差内。见两套主题的 `report.json` |
| A2 | 通过。`test_time_align_flow.py:52` 用同组数据交换顺序。Cocoa 两文件先点基准，三文件先点移动文件，结果相同 |
| A3 | 通过。`test_time_plot_data.py:230–285` 和 `test_time_alignment_plot.py:44,81` 比较原始和滤波后的数组，覆盖不等间隔 MF4、无效值以及指定范围 |
| A4 | 通过。`test_time_range_consumers.py:244` 以 −0.1 s 平移和 [−0.05, 0.2] s 范围核对图、统计、风险计数及 Excel/WWT 写入参数。均为原记录 5–30，时间列 0.05–0.30 s。测试截获写入器输入，未用外部软件读取文件 |
| A5 | 通过。`test_time_alignment_plot.py:13` 对原采样率与普通表格连续设不同偏移，核对单游标、双游标、固定读数和原始时间 |
| A6 | 通过。`test_time_alignment.py:71,195` 构造同一物理文件的拆分来源，覆盖后加入、恢复补齐、移除同组来源和冲突数据 |
| A7 | 通过。`test_time_alignment.py:29,107` 比较固定 ID 的无对齐工程与基线字节摘要（统一换行）。两 CSV 工程保存为 11，重开并再保存，核对基准、完整精度平移量、采样策略和两条曲线实际 X/Y。损坏数据丢弃并报告 |
| A8 | 通过。`test_time_alignment.py:46,163` 核对移除、关闭和恢复缺失基准。其余来源保持相对位置，范围、缩放和备注随新原点变化，通道横轴保持原单位 |
| A9 | 通过。`test_time_align_flow.py:83` 对取消前后整个 `ViewState.to_dict()` 做等值检查，包括备注。真实 MF4 的 Esc 探针也验证恢复 |
| A10 | 通过。`test_time_align_flow.py`、`test_multisource_operations.py:305`、缩略图、模板、频响回看、UltraView 和批处理交接测试覆盖归属与隔离。时域 40 个种子全部通过，默认分区测试还检查四个分析页 |
| A11 | macOS 真机 Cocoa 的 Qt 事件、截图和计时通过。人手连续按键的主观流畅性未评定，性能数据见下文 |
| A12 | Windows 11 虚拟机 Lite 验收包已走完明暗两套主题交互。打包和复测范围见下文 |

## 真实画面和数据

- macOS arm64、Cocoa、DPR 2，主窗口 1400 × 860。用 `scripts/probe_time_align.py` 分进程运行 `--theme precision_light` 和 `--theme graphite`。使用隔离设置的 MainWindow 和 Qt 鼠标键盘事件。每套主题覆盖单文件禁用、两份和三份文件点选、右移一个采样点、完成、撤销，以及五页侧栏。没有横向滚动，对齐仅在时域页可见。
- 对照[交互原型](../ui-prototypes/2026-12-29-two-point-align.html)，检查步骤提示、首点、连线、预计平移、微调、文件标记和完成态。按规格 §4.3 将平移说明放入横轴标题，保留曲线原名。截图在各主题目录的 `2-preview.png`、`3-adjust.png`、`2-done.png`、`2-undo.png` 和 `panel-*.png`。
- 两份原采样率 MF4 分别有 593,023 和 595,268 行，选用同名 TrqRef 信号下降过零前的采样点，目标事件相差 618.032161 ms。Cocoa 画布全景 148.817 s 下点选得到右移 607.037242 ms，事件残差约 −11.0 ms。放大至 0.738 s 视窗后右移 617.782164 ms，残差约 −0.250 ms，一步微调约 249.98 µs。两次所点采样的对齐残差均为 0。取消后恢复，源文件大小和修改时间不变。见 `native-results.json`。
- 实用建议是先放大同一事件附近再点。功能取实际采样点，不自动找峰。极密集曲线若超出既有 8 ms 或单次 49,152 候选点的查询预算，可能不命中，放大可缩小待查范围。

## 交互性能

两条各 50 万点曲线叠加，较小值代表耗时较短。下表为 9 次中位数，单位 ms。计时包含事件处理和同步请求重画，不能直接推算屏幕实际帧率。

| Cocoa 试验 | 选择不变时重画 | 隐藏一条 | 恢复一条 |
|---|---:|---:|---:|
| T0 改前 | 2.25 | 15.38 | 20.41 |
| T9 复测 | 5.83 | 32.87 | 36.63 |
| 同机插桩复核，基线加开工前模板改动 | 64.73 | 46.08 | 54.50 |
| 同机插桩复核，对齐实现 | 63.93 | 44.49 | 53.04 |

T9 单次测量比 T0 慢。同机成对复核时差异未稳定重现，部分轮次同步重画耗时接近 0。两版选择不变时均复用可见性更新，叠加图增减曲线时均会因结构变化重建。不能据此认定提速或排除所有场景的退化。记录见 `base.log`、`perf-final.log`、`check-control.log`、`check-current.log`。

连续交替按方向键 20 次，每步核对位移及待重画状态，中位数 **28.89 ms**，P95 **33.40 ms**。`scripts/benchmark_timedomain_interaction.py --assert-standards` 通过，未调整门限。6 条各 1,188,000 点，首绘 127.00 ms，平移 P95 21.60 ms，调整窗口 P95 27.15 ms。见 `standards.json`。

## Windows 打包验证

Windows 11 ARM 虚拟机，x64 Python 3.12.10，PyInstaller 6.22.3，Windows Qt 平台，200% 缩放。使用隔离的 Lite 验收构建和启动探针，加载冻结的产品模块，通过 Qt 事件操作主窗口。未覆盖实体 Windows、Full 包或正式发布包。

初次构建后，风险确认逻辑有更新。重新打包并核对 PYZ 目录，确认包含最新的 `window.py` 和 `time_align_coordinator.py`。最终清单中 760 个输入文件的摘要与工作区吻合。验收 EXE 的 SHA-256 为 `B79F5F6CE8CA61CA71CE2F6F33FBAE6814FF08450034AD42D95DDA1604A04B55`。本机保留 `win/manifest-final.json`、`win/rebuild.log`、`win/relaunch.log` 和分主题截图。

两套主题在最终包中均从 −1.160 s 微调到 −1.150 s，完成后撤销。每个进程退出码为 0，撤销后的 2800 × 1720 整窗与各自初始截图差异均为 0 像素。见 `win/verification.json`、`win/final-precision_light/` 和 `win/final-graphite/`。

## 核对范围

- 验收前后均为 `main@7a599a8fc91d165149f008119cf2d73ebf61338b`，未提交。开工快照为 `initial` 和 `initial.diff`，验收前后完整的未提交路径清单为 `before` 和 `after`。原有 11 份模板相关文件逐项比对，原差异保留。提示、速查、用户指南和模板测试仅合入对齐相关改动。产品版本仍为 v8.7.3，只有实际使用对齐的工程才需版本 11。
- 按计划分批选测，未跑全库。各轮有重叠，不能相加。T0 基线 691 项通过，T1 471，T2 330，T3 274，T4 194，T5 1,341（另 1 项未选），面板和导航 389，T7 231，T8 162。选测路由及相关护栏 324 项通过。
- `seeds.log` 记录 40 个时域种子通过，另 160 个非时域用例未选。最后修复后，`review3.log` 125 项通过，`last-seeds.log` 包含两个代表性时域种子及范围、缩略图和菜单回归共 104 项通过，`reopen-plot.log` 20 项通过。没有把较早的 40 种子结果当作最后修改后的重跑。
