# MF4 时域滤波被时钟闸门全拒：根因与修复 Plan

日期：2026-12-05。基线：`main@0af49b1d`。工作区里有别的会话在改 `ui/pg_canvas/cursor.py`、`ui/quickref.py`、`help/time-domain-guide.html`、`tests/ui/test_pg_timedomain_canvas.py`，这些改动和本文无关。T5 要改其中两个文件，开工前先对账。本文只写根因和 Task，**还没有授权修改产品代码**。

**执行状态（2026-12-05，分支 `fix/mf4-filter-clock-admission`）**：T0–T3、T5、T6 已完成，T4 仍待单独立项。验收与偏差见 [验收记录](../verify/2026-12-05-mf4-time-filter-clock.md)。与本文的偏差有三处：

- §3.2 的披露改为信息级 toast。状态栏 `SurfaceStatusBar` 不绘制 `showMessage` 文本，用户看不到。
- T3 的接入点改为 `batch_preprocess.preprocess_batch_signal` 第 6 步。这是批处理唯一真正执行用户滤波的地方；`batch_compute.apply_filter_if_enabled` 的生产调用方都传入已关闭的滤波参数。
- 时间复位沿用 quality `time`，没有改名为 `reset`，以免影响下游消费者。

**后续（同日，同一分支）**：用户裁决时间戳波动是记录误差、不是变速率采样。§3.1 的 `rate_drift` 拒绝和 16 周期上限已取消，`10.4-*` 也按平均采样率滤波；T4 已按 [采样率估计 Spec](../specs/2026-12-05-sampling-rate-estimate-spec.md) 与 [Plan](2026-12-05-sampling-rate-estimate-plan.md) 完成。

## 1. 现象

用户在 v8.5.0 打开 `2.W04_360_1s_rt_11201724.mf4`（文件卡显示 513.3 Hz），时域开高通 100 Hz、4 阶，绘图后滤波曲线没有画出来。占位卡的提示是：

> 所选区间含重复、复位或无法证明的均匀时钟，不能滤波。请缩小到有效段或选择有效段。

无论怎么缩小时间范围都画不出来，因为任何一段都过不了这道检查（见 §2.2）。

## 2. 根因

### 2.1 拒绝发生在哪里

`window.py` 的时域绘图在滤波前调用 `analysis_signal_prepare.prepare_time_filter_input`（`window.py:5235-5262`）。这个函数一共有三处会给出上面这句提示：

| 位置 | 判据 | 本文件 |
| --- | --- | --- |
| `_time_filter_bounds` | segment 非单调 | 不触发 |
| `analysis_signal_prepare.py:2005` | 存在 `dt ≤ 0` | 不触发（0 处） |
| `analysis_signal_prepare.py:2016-2017` | `max|dt − 1/fs| / (1/fs) > DEFAULT_TIME_JITTER_TOLERANCE`（`1e-3`，即 0.1%） | **触发**：相对抖动 4.14 |

`1e-3` 是时频分析器 `SpectrogramAnalyzer._validate_time_axis` 的容差。这道检查要求每一个采样间隔都和名义间隔相差不超过 0.1%。

### 2.2 本机所有 MF4 都过不了这道检查

我在 `testdoc/` 下的 36 个 MF4 上跑了真实 `DataLoader.load_mf4`（默认 v2 共轴）。结果如下，探针在会话 scratchpad，T0 会把它入库：

| 文件族 | 个数 | 标称 Fs | 相对抖动（最小～最大） | 断档 >8×中位间隔 | 累计漂移（周期） | 当前闸门 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| P166 / LowFri / yaundi | 17 | 100 Hz | 0.10～0.48 | 0 | 0.09～0.48 | 全拒 |
| locktolock 等 4 kHz | 10 | 4000 Hz | 0.048 | 0 | 0.41～1.37 | 全拒 |
| W04 / V19dcm2（XCP 500 Hz） | 5 | 500 Hz | 2.7～5.3 | 0 | 2.56～5.57 | 全拒 |
| 10.4-*（变速率） | 4 | 不定 | 4.0～4.8 | 0 | **155～876** | 全拒 |

「累计漂移」的算法：用整段平均间隔 `(t_end − t_0)/(n − 1)` 画一条等距直线，取实际时间戳偏离这条直线的最大值，再除以平均间隔，单位是周期。

**结论：36 个 MF4 全部被拒，没有一个能滤波。** CAN、XCP、CCP 录下来的时间戳是**接收时刻**，本来就带总线和 DAQ 打包的抖动。0.1% 这个容差只有合成数据和 WAV 之类按样本计时的源才能满足。

另外核对了 v1 共轴（`MF4_SHARED_ALIGNMENT_POLICY_V1`）。`2.W04` 在 v1 下的相对抖动是 5.6，同样被拒。所以**这个问题和 12-04 的共轴 v2（`efac0be7`）无关**。

### 2.3 引入时间

这道检查是 `630bf656`（2026-11-19，Cursor 会话）随「滤波前完成质量准入」引入的，对应 [11-18 大提交质量 Spec](../specs/2026-11-18-large-commit-quality-spec.md) §3 R02。R02 要拦的是**失效样本、非有限值、复位、短段、精度**，验收反例是「invalid 千值脉冲」。规格里没有要求时钟抖动必须在 0.1% 以内，这一条是实现时从时频分析器的判据照搬过来的，而且没拿真实 MF4 回归。

在这之前（`630bf656^`），GUI 直接执行 `_filters.apply(sig, gspec, fd.fs)`，按序号滤波，MF4 能出滤波曲线。

### 2.4 同一份数据，其他分析的处理方式不一样

| 入口 | 遇到抖动时钟的处理 |
| --- | --- |
| FFT / 阶次 / 时频 / FRF（`analysis_time_axis.prepare_analysis_time_axis`、`batch_compute`） | 判为 `auto_nonuniform`，按序号乘中位间隔重建时间轴，留下 provenance，**照常计算** |
| 批处理时域滤波（`batch_compute.apply_filter_if_enabled`） | **完全不检查**，断档和复位也照样滤 |
| GUI 时域滤波（本文） | **一律拒绝** |

同一份 MF4，GUI 不让滤波，批处理却会跨断档滤波。两种做法都不对。

### 2.5 旁支发现：Fs 用中位间隔估计，抖动时钟上会偏

`FileData` 的 `fs`（`file_data.py:344`、`425`）和 `suggest_fs_from_time_axis`（`batch_compute.py:584`）都取**中位间隔的倒数**。XCP 抖动时钟的间隔分布不对称（`2.W04` 的间隔集中在 1.0、2.0、3.0 ms 三处），中位数不等于平均周期：

- `2.W04`：中位估计 513.28 Hz，真实平均采样率 499.98 Hz，**偏高 2.66%**。文件卡显示的 513.3 Hz 就是这个值。
- `prepare_analysis_time_axis` 用 513.28 Hz 按序号重建时间轴，时长从 307.45 s 压到 299.48 s。在这份文件上，**FFT 频率轴和阶次结果都会整体偏高约 2.7%**（已用真实 `prepare_analysis_time_axis` 复现）。
- `5.W04` 偏高 2.44%。10.4-* 偏高 11～21%，但这几份文件本身是变速率，按序号重建本来就不成立。

用户做的是 EPS 阶次分析（base 为电机转速），2.7% 的阶次偏差足以把 6 阶看成 6.16 阶。这个问题不在本次滤波修复的范围里，T4 单独立项。

## 3. 修复目标与合同

**目标**：采样本身等间隔、只有时间戳带抖动的 MF4，要能滤波，并且说明是怎么滤的。真有断档、复位或变速率的数据，要拒绝，并给出具体原因。

### 3.1 时钟分级（新纯函数，放在 `analysis_signal_prepare.py`）

`classify_filter_clock(window_time) -> ClockVerdict`。只看选区窗口内的时间戳，不分配新的时间网格。

| 级别 | 判据（按顺序） | 结果 |
| --- | --- | --- |
| `reset` | 窗口内有 `dt ≤ 0` 或非有限时间 | 拒绝（沿用现有语义） |
| `gap` | 存在 `dt > 8 × median(dt)`（与共轴 v2 §4.2 的断档定义一致） | 拒绝：「所选区间跨过 X s 的记录断档」 |
| `uniform` | 相对抖动 ≤ `1e-3` | 准入，用调用方给的 `fs`，行为和现在一样 |
| `jittered` | 累计漂移 ≤ `_FILTER_CLOCK_DRIFT_PERIODS` | 准入，`effective_fs = (n − 1)/(t_end − t_0)` |
| `rate_drift` | 累计漂移超过上限 | 拒绝：「采样间隔不稳定（累计偏差 N 个周期），不能按单一采样率滤波」 |

- `_FILTER_CLOCK_DRIFT_PERIODS = 16` 是**标定值，不是旋钮**。依据 §2.2：本机合格时钟的最大漂移是 5.57 周期（`5.W04`），变速率文件的最小漂移是 155 周期，16 离两边都有约 3 倍和 10 倍的余量。以后要改这个值，先改本节，再用 T0 的探针在 testdoc 上重测。
- `jittered` 级**不插值、不改值、不删点**。滤波仍按记录序号进行，输出和原记录一一对应，画在原始时间戳上。这和 quickref 写的「不改零、不插值、不删点拼接」一致。
- **已知盲区要写进文档**：漂移小于上限的少量丢样（例如抖动范围内丢了 1～2 个点）无法从接收时间戳上证明。8 倍中位间隔以上的断档由 `gap` 拦住，持续丢样累积起来由 `rate_drift` 拦住。
- 现有判据保留不动：失效样本、非有限值、整数精度、字节预算、取消。

### 3.2 provenance 与披露

- `PreparedSignal.provenance` 增加 `clock`（`uniform` 或 `jittered`）、`effective_fs`、`drift_periods`、`dt_p1_ms` 和 `dt_p99_ms`。
- `jittered` 准入后，用户要能看到「按平均采样率 499.98 Hz 逐样本滤波，时间戳抖动 0.4～8.0 ms」。实现前先查 `TimePlotIssue` 和占位卡有没有信息级（非警告）的条目。有就复用；没有就在状态栏提示一次。**不新增浮层。**

### 3.3 Nyquist 和截止频率用同一个 Fs

现在的顺序是先用 `fd.fs`（513.3）执行 `nyquist_guard`，再进准入。改成**先准入，再用 `prepared.source_fs` 执行 `nyquist_guard` 和 `_filters.apply`**。这样截止频率按真实平均采样率计算，不会被中位估计带偏 2.7%。

## 4. Task

### T0 探针和红测

- 入库 `scripts/probe_time_filter_clock.py`：遍历一个目录下的 MF4，输出 §2.2 表格的各列（中位 Fs、平均 Fs、偏差、相对抖动、断档数、累计漂移、闸门结论）。只读，不写已跟踪文件。
- `tests/test_analysis_signal_prepare.py` 新增合成用例，先让它们红：
  1. XCP 型：名义 2 ms，接收抖动 0.4～10 ms，不丢样（漂移约 5 周期）→ 应为 `ready`、`clock=jittered`，`effective_fs` 与真值相差小于 1e-4。
  2. 变速率：前半段 2 ms、后半段 3 ms（漂移远超 16）→ `rate_drift`。
  3. 中间缺 50 ms 的断档 → `gap`。
  4. 现有的 `uneven` 用例（`forward`，8 个点里有一次 1 s 跳变）：quality 从 `time` 变成 `gap`。这是合同变化，在测试注释里引用本 Plan §3.1。
- 验证：只跑这一个文件，确认新用例是红的。

### T1 实现时钟分级（`analysis_signal_prepare.py`）

- 新增 `classify_filter_clock` 和 `ClockVerdict`（frozen dataclass），替换 `prepare_time_filter_input` 里 `:2003-2025` 那两段时钟判定。拒绝文案分别给出 `gap`、`rate_drift`、`reset` 的具体数字；只有缩小选区确实可能有用时（`gap`、`rate_drift`），才保留「请缩小到有效段」。
- 只用 NumPy；漂移的计算要向量化、O(n)，不能复制整段时间数组。
- 验证：`tests/test_analysis_signal_prepare.py` 全绿，`tests/test_filters.py` 全绿。

### T2 GUI 接线（`ui/main_window/window.py:5218-5280`）

- 按 §3.3 调整顺序：准入先于 `nyquist_guard`，滤波用 `prepared.source_fs`。
- 原生路径（`native_curve.fs_hz`）同样走准入。顺带确认原生抖动轴的 `fs_hz` 是怎么来的：如果是 `None`，现在会落到「采样率未知」，需要决定是否让 `jittered` 级的 `effective_fs` 兜底。这个决定在本 Task 里写明，不要静默放行。
- 按 §3.2 接上披露。
- 守住 `window.py` 的护栏：不新增 `.connect(lambda`；新状态如果要跨 mixin，放进 holder。
- 验证：`tests/ui/test_time_filter_overlay.py`、`tests/ui/test_native_signal_consumers.py`（含 invalid 千值脉冲回归）、`tests/ui/test_time_filter_panel.py`，加上护栏 `tests/ui/test_main_window_state_ownership.py`、`tests/ui/test_no_lambda_signal_connections.py`。
- **真机验收**：Cocoa 打开 `2.W04`，按截图里的参数（高通 100 Hz、4 阶）绘图，截图证明滤波虚线出现，并且披露文案可见；再打开 `10.4-Spd200degs-1.MF4`，截图证明给出的是 `rate_drift` 的具体原因。截图放 `docs/analyzer/verify/2026-12-05-mf4-time-filter-clock/`。

### T3 批处理和 GUI 一致

- `batch_compute.apply_filter_if_enabled` 有 4 个调用点：时域导出 `:720`，以及 FFT、阶次等的前置滤波 `:857`、`:1062`、`:1147`。改为调用同一个 `classify_filter_clock` 和准入函数。被拒的条目要有明确状态和原因，不能静默跳过。结果记录走 `_RunReporter`，不新写一套 emit/record。
- 这会改变批处理的既有行为：跨断档的文件以前会出结果，现在会被拒。提交说明里要写清楚这一点。
- 验证：`tests/test_batch_run_reporter.py`、批处理滤波相关 owner（先执行 `scripts/select_test_gate.py --files mf4_analyzer/batch_compute.py` 选出），以及 `tests/test_batch_render_import_boundary.py`。

### T4（独立立项，先写 spec）Fs 中位估计偏差

- 证据见 §2.5。初步方向：对单段、无断档、漂移在上限内的时钟，Fs 改用 `(n − 1)/span`；有断档的保留中位估计，或者按段分别估计。
- 影响面很大：文件卡、FFT、阶次、时频、FRF 的 `auto_nonuniform` 重建、批处理、回归快照都会变。所以要先在 `docs/analyzer/specs/` 写 spec，说明影响面和快照迁移方案，再开 plan，**不跟 T1–T3 一起提交**。
- 修好之前，在 W04 和 V19dcm2 这类 XCP 500 Hz 文件上，FFT 和阶次结果都会偏 2～3%。

### T5 文档和发现性面

- `ui/quickref.py:297`：滤波条目改写成三档行为（等间隔 / 抖动时钟按平均 Fs 逐样本滤 / 断档、复位、变速率拒绝）。**这个文件工作区里有别的会话的在途改动**，开工前先 `git diff` 对账，只改这一条。
- `ui/hints.py` 用 `/update-hints` 同步。`help/time-domain-guide.html` 第 05 节补一句抖动时钟的说明（同样有在途改动，先对账）。
- 验证：`tests/test_help_content.py`，以及 hints/quickref 的 owner（用 `select_test_gate.py --files` 选）。

### T6 lessons-learned

写一条 `analysis-gate-calibrate-on-real-files.md`，内容：从别的分析器照搬的容差，必须先在 testdoc 的真实文件上跑一遍拒绝率再上线。checks 用 T0 的探针。在 `INDEX.md` 登记一行。

## 5. 验证范围说明

- 全程只跑聚焦用例，不跑全量。这次不属于全量的四种情况；合并验收时由协调者决定是否跑。
- 改前基线：`tests/test_analysis_signal_prepare.py`、`tests/ui/test_time_filter_overlay.py`、`tests/ui/test_native_signal_consumers.py`。
- 视觉验收必须是 Cocoa 真机截图（T2）。offscreen 只能当排版草稿。

## 6. 现在的临时办法

GUI 里没有可用的绕行办法：没有让用户手动重建时间轴的入口，原生多采样率路径也走同一道检查。批处理的时域滤波能出结果，但它不检查断档和复位，而且 Fs 来自调用方传入的文件 Fs；如果用的是中位估计，截止频率会偏 2.7%（T3 开工时核实）。**不建议当正式结果用。**
