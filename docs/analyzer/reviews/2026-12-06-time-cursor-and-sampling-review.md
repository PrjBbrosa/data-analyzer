# 近期提交评审 · 时域游标、采样率与滤波

**结论：需修订。** 最影响分析可信度的两处问题：游标会把保持值、插值和计算值标成实测点；Batch 降采样会跨记录断档插值，再把结果判为均匀时钟。两项均已复现。普通文件已能使用时域游标。扩大文件支持和扩大 section 支持是两个独立决定。修复按 [跟进 plan](../plans/2026-12-06-time-cursor-and-sampling-review-followup-plan.md) 执行。

审查区间为 `c3955f4e..8cd9c4ed`，共 29 个提交。起点取第一批游标圆圈改动（`74e35c91`）之前的提交。主体包含时域游标、时间列 Fs 估计、GUI/Batch 滤波和项目恢复。区间末尾的双游标悬停预览 `96fe8ed3`、测试窗口清理 `7e957c1e` 和分析 worker 的 Qt 槽修复 `8cd9c4ed` 是审查期间才进入 main 的，同样做了核对。

**行号基准**：下文所有链接行号都按 `8cd9c4ed`。之后的 `17493794` 改了 `io/loader.py`（TDMS 对齐段下移约 11 行），其余被引用的文件未变。按当前树定位时，以函数名为准。

## 发现（按严重度）

「引入」列：**本轮**指问题由审查区间内的提交带来；**既有**指区间起点已有，本轮相关改动未修。

| 级别 | 引入 | 触发条件与实际影响 | 可复现的修复验收 |
| --- | --- | --- | --- |
| **P1 · 保持值、插值和计算值获得「实测」圆圈** | 本轮（`74e35c91` 起画圆，`2832e7ce` 统一取点） | 根因是一个默认值：画布在缺少来源掩码时令 `measured = finite`，即「没有来源信息就当全部实测」。目前只有 v2 共轴 MF4 带来源信息，以下两类路径都没带。**① 导入时合成的行**：BLF、CAN ASC 经 DBC 解码后，共轴使用零阶保持，首帧之前回填首值。实读两份生成文件，`Speed` 第一帧为 0.05 s，游标在 **0.00 s** 返回 `sample_time=0.0, value=20, approximate=False` 并画圆。异时基 TDMS 对齐用 `np.interp`，属于同一路径（未做实文件复现）。**② 计算出来的曲线**：共轴 MF4 的慢通道每 40 ms 采一次，在 10 ms 处原曲线正确取 0 ms，低通伴随曲线却在 10 ms 的计算值上画实测圆。派生通道（`channel_edits` 的 derive）的 `sample_origin_for` 返回 `None`，按代码会落入同一默认（代码阅读，未复现）。 | 用错开 50 ms 的两条 CAN 消息、4:1 的 MF4 快慢通道、一条派生通道验证。只有能对应原始记录的点才使用实测样式。保持、插值、端点回填和滤波/派生结果仍可作为曲线值查看，但不画实测圆，读数标明来源。覆盖单游标、双游标预览/A/B，以及单游标步进。修复要先定「谁来声明来源」：见 plan D1/D2。 |
| **P1 · Batch 降采样跨断档插值，绕过断档拒绝** | 本轮（`87eb5578` 只在用户滤波处判级） | 1 kHz、1,000 点，从第 501 点起把时间加 1 s。原采样模式加 30 Hz 低通，报「记录断档」。改成二倍降采样后，Batch 先插值、抗混叠，再对新轴判级，返回 `uniform / 500 Hz`，在原始断档内生成 **500 点**，`warnings=()`。不开用户滤波时，降采样路径同样跨断档插值，抗混叠低通本身也跨断档运行；`anti_alias.regularized_input=True` 不区分抖动和断档，输出里没有任何断档痕迹（代码阅读）。输出可被当作连续记录使用，违背「不拿插值点冒充测量点」。 | 在改变时间轴前，对裁剪后的原始时钟判级。原采样、指定较低 Fs、按因子降采样三个入口开用户滤波时，均须拒绝跨同一断档运行。只降采样不滤波时的处理见 plan D3；无论选哪种，输出里都不能没有断档痕迹。只选断档一侧时仍应成功。 |
| **P2 · 原生 MF4 的方向键能读到绘图区间外的记录** | 本轮（`6bb9d5db`） | 从生成的原生 MF4 取 `fast`，设置绘图区间 0.25–0.75 s。主窗口构建的曲线只有 `[0.25, 0.50, 0.75]`。在末点向右步进，游标跳到 **1.00 s**，返回值 4。键盘索引取自完整的 `query.display_time`，画布画的是裁剪后的 `binding.display_x`。自动平移会把用户带到曲线外。 | 两端连续按键应停在该曲线最后或最初的可用记录。另测只缩放视窗的情形，这时仍应允许平移到已绘制区间内的下一点。 |
| **P2 · 左右窗格使用不同横轴时，游标设置读错窗格** | 本轮（`76004b17`） | 左侧时间、右侧 Custom X，焦点在右侧。点开共享设置，圆圈开关仍可用，提示按 Option 解除吸附。交换两边的横轴，右侧此时是时间轴，开关却被禁用。两个方向均在实际 ChartStack 和弹出控件上复现。共享工具栏同步了焦点窗格的游标模式，判断横轴时却读主卡的 `canvas`。 | 对调两侧横轴并切换焦点，开关和提示跟随当前窗格。圆圈显示偏好仍在两侧同步。 |
| **P2 · 稀疏普通曲线的双游标统计与图上极值矛盾** | 既有 | 普通时域曲线 `[0, NaN, 2, NaN, 4]`，A/B 包住五行。极值标在 0 和 4，差值为 4，Min、Max、Avg 却全为 `NaN`。极值标记只取有效值，统计直接对含空值的区间计算。本轮统一读数和稀疏 CSV 验收都漏了它。 | 同一组有效样本应得到 Min=0、Max=4、Avg=2。完全没有有效样本的区间应显示明确的空态。 |
| **P2 · 分析重建丢失断档数量** | 本轮（`61c53228`） | 同一组合成时间戳，估计器得到 `gap_count=1`。分析轴按合同从 1.999 s 压到 0.999 s，返回的来源信息有 `method=segment_mean` 和 `dt_max=1.001`，缺少 spec D4 承诺的 `gap_count`。回看分析结果时无法直接看出记录中有几次断档。 | 保留现有分析重建策略，把当前选区的断档数写入重建记录，并核对 GUI 和 Batch 输出。 |
| **P3 · 旧的「放大显示采样点」关闭后无法再打开** | 本轮（`76004b17`） | 新游标浮层按计划去掉了旧开关，旧保存值继续控制原生 MF4 的采样点自动绘制。生产代码只调用 `SamplePointSettingsStore.load()`，`save()` 只有测试调用。用户以前关过这项，现在任何界面都无法重新开启。现有用例 `test_ring_switch_syncs_split_and_preserves_saved_curve_preferences` 把「保留旧值」钉成了合同，没有钉恢复入口。 | 按 plan D5 选定的方式，关过的用户能在界面上重新开启；新老用户的默认行为不变。 |

**定位**

1. 圆圈的数据来源：[默认全实测 L64](../../../mf4_analyzer/ui/pg_canvas/cursor_sampling.py#L64) · [画布登记掩码 L1398](../../../mf4_analyzer/ui/pg_canvas/canvas.py#L1398) · [BLF 共轴 L537](../../../mf4_analyzer/io/blf_format.py#L537) · [ZOH 首值回填 L287](../../../mf4_analyzer/io/blf_format.py#L287) · [滤波伴随曲线 L5503](../../../mf4_analyzer/ui/main_window/window.py#L5503) · [派生通道无来源 L398](../../../mf4_analyzer/io/file_data.py#L398) · [TDMS 对齐（`8cd9c4ed` 为 L1130，当前树约 L1141）](../../../mf4_analyzer/io/loader.py#L1141)
2. Batch 先建均匀轴并插值，后检查滤波时钟。现有断档测试只开用户滤波、不降采样。[插值 L171](../../../mf4_analyzer/batch_preprocess.py#L171) · [抗混叠无断档记录 L222](../../../mf4_analyzer/batch_preprocess.py#L222) · [先降采样 L414](../../../mf4_analyzer/batch_preprocess.py#L414) · [判级 L443](../../../mf4_analyzer/batch_preprocess.py#L443) · [现有测试 L439](../../../tests/test_batch_preprocess.py#L439)
3. 原生绑定同时带着完整采集时轴和裁剪后的绘制序列，键盘用的是前者。[绑定 L963](../../../mf4_analyzer/ui/time_curve_bindings.py#L963) · [键盘选轴 L957](../../../mf4_analyzer/ui/pg_canvas/cursor.py#L957)
4. 分屏焦点同步和弹出面板用了不同的窗格来源。[焦点路由 L890](../../../mf4_analyzer/ui/chart_stack/stack.py#L890) · [弹出入口 L1653](../../../mf4_analyzer/ui/chart_stack/cards.py#L1653)
5. 普通曲线的区间标记与统计分别选数。[有效值极值 L1670](../../../mf4_analyzer/ui/pg_canvas/cursor.py#L1670) · [区间统计 L1683](../../../mf4_analyzer/ui/pg_canvas/cursor.py#L1683)
6. 断档数已由估计器算出，重建时没有带进输出。[规格 D4](../specs/2026-12-05-sampling-rate-estimate-spec.md#L148) · [估计器 L119](../../../mf4_analyzer/sampling_estimate.py#L119) · [分析重建 L60](../../../mf4_analyzer/analysis_time_axis.py#L60)
7. 采样点偏好只读不写。[读取 L109](../../../mf4_analyzer/ui/chart_stack/stack.py#L109) · [存取类 L116](../../../mf4_analyzer/ui/chart_stack/cursor_display.py#L116) · [旧值回归 L934](../../../tests/ui/test_cursor_display_settings.py#L934) · [去掉旧开关的决定](../plans/2026-12-05-cursor-and-xaxis-inline-hints-plan.md#L15)

**复现材料**：表中反例来自审查时另跑的数值探针和 Qt offscreen 控件操作，探针脚本没有留下来。跟进 plan 的 T0 会把每条反例落成 `xfail(strict=True)` 用例，修复时去掉标记即为验收。

## 游标的实际覆盖

| 用户操作 | 当前覆盖及边界 | 本次依据 |
| --- | --- | --- |
| 时域 → 时间横轴 → 单/双游标 | 普通时域曲线、共轴 MF4、原生 MF4 都能读数。单游标读各通道的最近点，约 8 个逻辑像素内吸附，Option/Alt 可自由放置。单游标支持按点步进。双游标按精确命中画 A/B 圆和悬停预览。 | 经文件适配器、主窗口绘图数据构建和画布实际取点。CSV 在 1 s 读到 2，仓库 Excel 的 `current` 在 0.1 s 读到 0.2825，MAT 的 `A1___angle`、ZFD 的 `Fzyl 1` 也有读数。另测了共轴及原生 MF4。只覆盖代表样本的读数，没有逐格式重放全部手势。 |
| 游标设置 → 吸附点圆圈 | 控制当前读数和 A/B 标记是否显示。关闭后，取点、吸附、Pin 各自照旧。选项在时间横轴下才可用，左右窗格共享显示偏好。分屏时可用状态读错窗格，见 P2。 | [时域设置 L1365](../../../mf4_analyzer/ui/chart_stack/cursor_display.py#L1365) · [跨窗格同步 L3091](../../../mf4_analyzer/ui/chart_stack/stack.py#L3091) |
| 放大后显示整条曲线的原始采样点 | 自动画点目前只对原生 MF4 时间轴开放，取决于点间距能否分辨和保存的偏好。本轮去掉了旧开关，旧值仍然生效；旧值为关时无法恢复，见 P3。 | [来源限制 L15](../../../mf4_analyzer/ui/sample_point_policy.py#L15) · [绘制范围 L5478](../../../mf4_analyzer/ui/main_window/window.py#L5478) |
| 时域 → 指定通道作 X | 仍有单/双游标、Pin 和 X↑/X↓ 分支读数。同一个 X 可能对应多次经过，这里保留分支语义。时间采样圆圈和按时间记录步进不适用。 | [分支取数 L1531](../../../mf4_analyzer/ui/pg_canvas/cursor.py#L1531) · [键盘条件 L934](../../../mf4_analyzer/ui/pg_canvas/cursor.py#L934) |

## 其他 section 是否同步（建议，不是缺陷）

以下是产品范围的提议，不在本次跟进 plan 内。要做需另行立项。

| Section | 已有交互 | 建议 |
| --- | --- | --- |
| **FFT** | 已有单/双频率游标、频点吸附、Δf 和 Pin。显示值来自频谱结果。 | **优先考虑按频点步进**。图上需要标记时用「频点」。要先定清楚：多条频谱分辨率不同时由哪条谱决定步长，各行读的又是哪个频率。 |
| **FRF** | 已有单/双频率游标和 Pin。幅值、相位、相干性取自同一频率索引。 | **与 FFT 一起考虑方向键和标记偏好**。一次移动应让三项指标走到同一频点，Hz、角度和相干性各自的含义保持不变。 |
| **FFT vs Time / Order** | 两者都用二维热图，可选时间/频率或时间/阶次切片。现有主图悬停会清掉旧的游标浮窗。 | **保留切片交互**。要提高精确定位能力，优先做沿当前方向逐格移动切片，并显示该单元格的坐标和幅值。直接加入时域那套 A/B 极值面板，会让一个区间对应哪个维度变得含糊。 |
| **Batch** | 复用计算与预处理，输出文件或报告。 | 断档判级与来源记录已列为上面两条缺陷，由跟进 plan 处理。 |

各 section 能共用的部分可以限定为按键命中、焦点和偏好存取。时间记录、频率点和热图单元格分别交给各自的画布解释。[section 工厂 L252](../../../mf4_analyzer/ui/chart_stack/stack.py#L252) · [FFT 取点 L4517](../../../mf4_analyzer/ui/pg_canvas/line_canvas.py#L4517) · [FRF 取点 L2030](../../../mf4_analyzer/ui/pg_canvas/frf_canvas.py#L2030) · [热图悬停 L2534](../../../mf4_analyzer/ui/pg_canvas/heatmap_canvas.py#L2534) · [时域按键路由 L133](../../../mf4_analyzer/ui/chart_stack/pinning/key_router.py#L133)

## 执行质量与验证边界

- 值得保留的做法：时域取点显式选择最近点、精确命中或插值三种规则，A/B 预览和落点用同一规则。采样率估计考虑了实际 CAN/XCP 接收抖动，历史记录里有真实 MF4 的频率对照。两条 P1 都出在数据进入公共取点函数之前：公共函数忠实执行了「无掩码即全实测」，问题在上游没给掩码。所以修复要测「导入或预处理 → 画布或滤波输出」整段路径，只测公共函数不够。[时域读数 L868](../../../mf4_analyzer/ui/pg_canvas/cursor.py#L868) · [双游标预览和端点 L2096](../../../mf4_analyzer/ui/pg_canvas/cursor.py#L2096) · [采样率验证](../verify/2026-12-05-sampling-rate-estimate.md)
- 两处可以顺手去掉的冗余。GUI 滤波在初始 Fs 和实际滤波 Fs 上各做一次 Nyquist 检查，建议改这条路径时只在最终采用的 Fs 上检查一次。`next_sample_x` 只有测试在调，生产步进用的是 `next_sample_index`，对应的边界测试可以直接测生产函数。[第一次检查 L5290](../../../mf4_analyzer/ui/main_window/window.py#L5290) · [最终检查 L5346](../../../mf4_analyzer/ui/main_window/window.py#L5346) · [步进包装 L20](../../../mf4_analyzer/ui/pg_canvas/cursor_keyboard.py#L20)
- 本轮第一组定向 pytest 输出 `236 passed, 28 warnings in 10.48s`，覆盖游标采样、吸附半径、设置、FRF 读数、采样率估计和 Batch 预处理。后两组各 `2 passed`：一组是双游标悬停预览和未释放窗口的子进程检查，一组是 worker 的 Qt 槽注册和并行分析后的 sender 检查。三组共 240 项，分批对应上述提交。[窗口生命周期测试 L455](../../../tests/ui/test_qt_fixture_lifecycle.py#L455) · [并行 worker 检查 L400](../../../tests/ui/test_analysis_jobs.py#L400)
- 历史 Cocoa 验收记录覆盖 CSV/共轴 MF4、单/双游标、Option 和两种布局。这次用 offscreen 检查行为，没有重验 Cocoa 前台外观、Windows 冻结包和全量套件。原生 MF4 裁剪、保持型 CAN、双窗格不同横轴和含 NaN 的统计，应在下一轮定向回归中优先覆盖。[既有 Cocoa 验收](../verify/2026-12-05-cursor-sampling-acceptance.md)

## 修订记录

- 2026-12-06 初稿（Codex）。
- 2026-12-06 修订（Claude）：逐条对照代码核实了 6 条发现，结论不变。改动如下：发现表加「引入」列；P1 圆圈拆成「导入合成行」和「计算曲线」两类，补上派生通道路径和 ZOH 首值回填；P1 Batch 扩到只降采样不滤波的情形；覆盖表里「旧采样点偏好无法恢复」一条升为 P3；写明行号基准和复现材料的去向；section 同步一节标为建议；挂上跟进 plan。
