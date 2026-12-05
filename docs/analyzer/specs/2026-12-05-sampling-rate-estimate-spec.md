# 采样率估计：从中位间隔改为分段平均采样率 Spec

日期：2026-12-05。状态：**用户已确认 §8 的三项决定，可以写 Plan**。基线：`fix/mf4-filter-clock-admission@cc921814`（在 `main@0362137a3` 之上加了时域滤波时钟准入）。来源：[滤波时钟准入 Plan](../plans/2026-12-05-mf4-time-filter-clock-admission-plan.md) §2.5 与 T4。

本文只改「从时间列**估计**采样率」这件事，以及依赖这个估计值、按序号重建分析时间轴的地方。文件里**声明**的采样率不在范围内：WWT 的 `Zeit`、ZFD、已验证的 HDF、TDMS 波形时基、音视频、CSV/Excel 导入时显式指定的采样率，都不受影响。原生多采样率路径也不受影响：它只认声明值或严格等间隔时间戳的平均值（`native_signal_store._infer_uniform_period`），本来就没有这个偏差。

## 0. 前提：时间戳波动是误差，不是变速率

用户裁决（2026-12-05）：实测数据里的时间戳波动基本都是记录误差，包括接收时刻抖动和打包延迟；真正的变速率采样极少。源端（ECU 任务、采集卡）是周期采样，时间戳是事后打上去的。

本文的所有决定都以此为前提：

- 不因为「偏离等间隔太多」就拒绝分析或滤波，也不在界面上把文件标成「变速率」。
- 正确的模型是：**记录等间隔，时间戳有噪声**。按记录序号处理，采样率取整段的平均值 `(n − 1) / span`。
- 偏离等间隔的程度（漂移周期数）只作为诊断信息记录，不参与判定。
- 真正的记录断档（远大于典型间隔的跳变）和时间复位是另一回事，按 §3 D1 和现有规则处理。

## 1. 问题与证据

### 1.1 中位间隔在抖动时钟上会偏

`FileData` 从时间列取 Fs 的写法是 `1 / median(diff(t))`（`io/file_data.py:342`、`:423`）。CAN、XCP、CCP 记录的是**接收时刻**，相邻间隔的分布既不对称也不集中：`2.W04` 的间隔集中在 1.0、2.0、3.0 ms 三处，中位数是 1.948 ms，而平均周期是 2.000 ms。在中位数和平均数不一致的时钟上，中位估计就是错的。

本机 `testdoc/` 下 36 个 MF4 的情况（用 `scripts/probe_time_filter_clock.py` 测，「偏差」= 中位估计 / 平均采样率 − 1）：

| 文件族 | 个数 | 中位估计 | 平均采样率 | 偏差 |
| --- | ---: | ---: | ---: | ---: |
| `2.W04` | 1 | 513.28 Hz | 499.98 Hz | **+2.66%** |
| `5.W04` | 1 | 512.15 Hz | 499.98 Hz | **+2.44%** |
| V19dcm2 ripple（XCP 500 Hz） | 3 | 499.92～500.47 Hz | 499.997～499.999 Hz | −0.02%～+0.09% |
| 100 Hz / 4 kHz | 27 | — | — | ≤ 0.22% |
| `10.4-*` | 4 | 329～480 Hz | 288～396 Hz | **+11%～+21%** |

文件卡显示的就是这个值（`ui/file_navigator.py:191`）。用户截图里的「513.3 Hz」就是中位估计。

### 1.2 分析结果被同一个系数带偏

FFT、阶次、时频、FRF 遇到不均匀的时间轴时，GUI 走 `analysis_time_axis.prepare_analysis_time_axis`，批处理走 `batch_compute.suggest_fs_from_time_axis`。两者都用**中位间隔**按序号重建时间轴（`analysis_time_axis.py:38`、`batch_compute.py:584`）。本机 36 个 MF4 的相对抖动都超过 `1e-3`，所以全部走这条路。

实测：取 `2.W04` 的真实时间戳，在 500 Hz 周期源上按样本序号注入 50 Hz 单音，送进 `batch_compute.compute_fft_dataframe`：

| Fs 来源 | Fs | FFT 峰位 |
| --- | ---: | ---: |
| 中位估计（现状） | 513.283 Hz | **51.316 Hz** |
| 平均采样率 | 499.976 Hz | 49.985 Hz |

用同一份时间戳重建时间轴，时长会从 307.45 s 压到 299.48 s。阶次 = 频率 ÷（转速/60），转速是通道值，不受时间轴影响，所以阶次结果也整体偏高 2.66%（6 阶会读成约 6.16 阶）。`10.4-*` 的偏差是 11%～21%，在这几份文件上频率和阶次的误差最大。

### 1.3 检查器里的 Fs 框在这条路径上不起作用

FFT、阶次、时频的检查器都有一个可编辑的 Fs 框，初值取自 `fd.fs`（`window.py:3127`、`:3133`、`:3159`、`:3254`、`:3875`）。但 `prepare_analysis_time_axis` 一旦判定时间轴不均匀，就会自己重新取中位间隔，**不管调用方传进来的 Fs**。实测：间隔按 1/1/4 ms 重复的时钟（真实周期 2 ms），Fs 框填 1000 或 500，分析用的 Fs 都是 1000 Hz，时长都被压成一半。

### 1.4 旧项目会把旧值写回

项目文件保存 `fd.fs`。恢复时，只要 `time_source != "auto_rebuilt"`，就执行 `fd.fs = float(ref.fs)`（`_project_io_mixin.py:3110` 附近；HDF 另有 `classify_saved_hdf_sampling` 判定）。时间列来源的 `time_source` 是 `"column"`，所以即使改了估计器，已保存的 `2.W04` 项目重新打开后仍然是 513.28 Hz。

### 1.5 滤波分支与 §0 的前提冲突

刚完成的滤波时钟准入（`fix/mf4-filter-clock-admission`）把「偏离等间隔超过 16 个周期」判为 `rate_drift` 并拒绝滤波，`10.4-*` 四个文件因此不能滤波。这和 §0 的前提矛盾，要一起改（D4）。

## 2. 现状地图

**估计值从哪里来**（本文要改的）：

| 位置 | 用途 |
| --- | --- |
| `io/file_data.py:342`、`:423` | 时间列来源的 `fd.fs`（文件卡、检查器初值、批处理、滤波兜底） |
| `analysis_time_axis.py:38` | GUI 分析按序号重建时用的 `target_fs` |
| `batch_compute.py:584` `suggest_fs_from_time_axis` | 批处理 FRF（`:265`）和时频（`:635`）的重建 Fs |
| `io/file_data.py:651` `suggested_fs_from_time_axis` | 重建弹窗的初值（目前界面上没有入口） |
| `ui/main_window/window.py` `_estimate_fs` | 时域滤波在 `fd.fs` 为 0 时的兜底 |
| `io/tabular_data.py:72`、`io/mat_format.py:277` | CSV/Excel/MAT 时间列的元数据 Fs |

**不改的中位数用法**：这些地方用中位间隔当「典型步长」做阈值，或做严格等间隔校验，用中位数是对的。

- 断档判定：`native_derive_alignment.py:50`、`classify_filter_clock`
- 降采样判定：`analysis_signal_prepare._is_downsample`
- WWT 导出的严格等间隔校验：`wwt_writer.py:80`
- 采集预检：`acquisition/preflight.py:64`，采集领域，另议

**消费方**：

- 文件卡；
- FFT、阶次、时频检查器的 Fs 框初值；
- GUI 的 FFT、阶次、时频、FRF（经 `prepare_analysis_time_axis`）；
- 批处理全部方法（经 `signal_access.known_sampling_hz` → `fd.fs`，以及 `suggest_fs_from_time_axis`）；
- 时域滤波（滤波分支已改为在选区上按平均采样率滤，不再读 `fd.fs`）；
- 项目保存与恢复；
- `FileData.is_time_axis_uniform`、`time_axis_relative_jitter` 这两个诊断。

## 3. 决策

### D1 一个估计器，一套阈值

新增纯 NumPy 模块 `mf4_analyzer/sampling_estimate.py`。它不 import pandas、PyQt5、asammdf，满足 `test_startup_import_boundary.py` 与 `test_signal_no_gui_import.py` 同类约束。提供：

```python
estimate_sampling(time) -> SamplingEstimate(
    kind,            # "uniform" | "jittered" | "gapped" | "unknown"
    fs,              # 分段平均采样率；unknown 时为 None
    median_fs,       # 旧估计，只用于诊断和迁移提示
    gap_count, max_gap_s,
    drift_periods,   # 诊断：各段中最大的偏离等间隔量（单位：该段平均周期），不参与判定
    dt_p1_ms, dt_p99_ms,
)
```

算法：

1. 时间非有限、少于 2 点或存在 `dt ≤ 0`，返回 `unknown`。时间列导入阶段已经拒绝了重复和回退，这里只是兜底。
2. 在 `dt > 8 × median(dt)` 处切段（`_FILTER_CLOCK_GAP_FACTOR`，与共轴 v2 §4.2 的断档定义一致）。
3. `fs = Σ(n_seg − 1) / Σ span_seg`，即各段内部间隔的平均。断档不计入时长。
4. 分级：
   - 全部间隔与 `1/fs` 相差不超过 `1e-3`：`uniform`；
   - 无断档：`jittered`；
   - 有断档：`gapped`。

   不再有 `rate_drift` 级（§0）。

`analysis_signal_prepare.classify_filter_clock` 改为调用这个模块，断档阈值只定义一次。滤波对**选区**分级，文件 Fs 对**整列**分级，用的是同一个函数。

本机 testdoc 的 MF4 都没有断档（36 个文件 `gap_count = 0`），断档一级目前没有真实样本。T0 扫其他格式时要专门找有断档的文件。

### D2 `FileData.fs` 用分段平均采样率

时间列来源（`file_data.py:342`、`:423`）改为 `estimate_sampling(t).fs`。估计结果挂在 `fd.sampling_estimate` 上，供诊断和 provenance 读取。

- 如果 `kind == "unknown"`，保持现在的行为（中位数可用时用中位数，否则 0）。
- 对严格等间隔的时间列，新值与中位估计只在末位有效数字上不同。对称抖动的时钟也几乎不变（例如 `whole ±90deg_LowFri` 相对抖动 0.31，新旧都是 99.998 Hz）。不为它们另设分支。
- 声明 Fs 的来源仍按声明值。`apply_verified_zfd_sampling`、`apply_verified_hdf_sampling` 的顺序不变，它们在估计之后覆盖。
- `tabular_data.py:72`、`mat_format.py:277` 的元数据 Fs 同样改用 `estimate_sampling`，保证同一列在导入元数据和 `FileData` 里是同一个值。

### D3 按序号重建用调用方的 Fs

`prepare_analysis_time_axis` 判定时间轴不均匀后，用**传入的 `fs`** 重建，不再自己取中位间隔。provenance 的 `method` 改为：

- `"segment_mean"`：传入值等于 `fd.fs`；
- `"specified_fs"`：用户改过 Fs 框。

`batch_compute.suggest_fs_from_time_axis` 改为返回 `estimate_sampling(time).fs`。

这样 Fs 框真正生效，默认值就是 D2 的估计值。Plan 要逐个核对调用方实际传的是 `fd.fs` 还是 Fs 框的值：`_fft_mixin.py:444`、`:487`、`:814`，`_order_mixin.py:386`，`_fft_time_mixin.py:186`、`:545`、`:674`，`_frf_mixin.py:615`，`analysis_signal_prepare.py:2278`。多来源 FFT 按来源各取 `fd.fs`，这一点保持；单来源以 Fs 框为准。

### D4 不拒绝，滤波同步取消 `rate_drift`

按 §0 和 Q1 的决定：

- **分析**（GUI 的 FFT、阶次、时频、FRF 和批处理）：不增加任何拒绝。不均匀的时间轴一律按平均采样率（或 Fs 框的值）按序号重建。跨断档的窗口保持现有行为（按序号重建），只在 provenance 里记录 `gap_count`。
- **滤波**（滤波分支）：`classify_filter_clock` 去掉 `rate_drift` 级和 `_FILTER_CLOCK_DRIFT_PERIODS` 常量。原来判为 `rate_drift` 的窗口改为 `jittered`，按平均采样率滤波。`10.4-*` 四个文件因此可以滤波。断档（`gap`）和时间复位仍然拒绝：这两条来自「不删点拼接」的滤波合同，与变速率无关。
- **同步修改**：滤波 Plan §3.1 的表、`analysis-gate-calibrate-on-real-files` lesson 里的「32/36 + 4 个 rate_drift」、验收记录 §1/§2，以及相应测试。`test_time_filter_rejects_a_rate_change_with_the_drift_in_periods`、`test_rate_change_mf4_refuses_the_filter_with_the_drift`、`test_batch_filter_refuses_a_rate_change_like_the_gui`、`test_time_filter_on_a_rate_change_fails_the_item_with_the_clock_reason`、`test_filter_clock_drift_ceiling_is_the_calibrated_value` 改为断言照常滤波。

### D5 显示不加后缀

按 Q2 的决定，文件卡只把数值换成 D2 的估计值，例如 `2.W04` 从 `513.3 Hz` 变为 `500.0 Hz`。不加「抖动」「变速率」之类的后缀，也不新增悬停文案。

### D6 项目恢复不写回自动估计的 Fs

`time_source == "column"` 时，`ref.fs` 是当时自动估计的，不是用户设定的。恢复时**不写回**，改用 D2 重新估计。新旧相差超过 0.1% 时，加一条 timebase notice：「采样率估计已更新：513.28 → 499.98 Hz（由中位间隔改为平均采样率）」。

- `manual`、`generated`、`project_restore` 以及 HDF 判定的路径不变。
- 项目 schema 不升版：字段没变，只是对 `column` 来源的 `fs` 不再信任。重新保存时写入新值。

### D7 批处理续跑不重算

按 Q3 的决定，`recipe_fingerprint` 不变。续跑旧批次时，已完成的任务保持跳过，旧结果仍是按中位估计算的。

- 清单里每个任务的 `effective_fs` 照实记录，新旧结果可以从清单区分。
- changelog 和说明文字写明：升级前跑过的批次，需要修正后的结果时，请重新跑（不续跑）。

## 4. 不变量与验收

| 编号 | 内容 | 怎么验 |
| --- | --- | --- |
| A1 | `2.W04` 的 `fd.fs` = 499.98 Hz（±0.01），`5.W04` = 499.98 Hz，文件卡显示 `500.0 Hz` | 真实 `DataLoader.load_mf4` + `FileData`；文件卡单测 |
| A2 | §1.2 的单音实验，峰位在 50 Hz 的一个 FFT 分辨率内（nfft 8192 时 ±0.061 Hz） | `compute_fft_dataframe` 与 GUI `_fft_compute_arrays` 各测一次 |
| A3 | 严格等间隔的时间列，新旧 `fd.fs` 相对差 < 1e-6，FFT 峰位不变；对称抖动的 `whole ±90deg_LowFri.MF4` 新旧相对差 < 1e-4 | 合成严格等间隔 + 真实文件 |
| A4 | 在 Fs 框填 500，1/1/4 ms 突发时钟按 500 Hz 重建，provenance 为 `specified_fs` | GUI 单测 |
| A5 | 保存了 513.28 的旧项目重开后为 499.98，并出现 timebase notice；`manual` 项目保持保存值 | `ui/test_project_session.py` 同类用例 |
| A6 | 续跑旧批次：`task_id` 不变，已完成任务仍跳过 | `test_batch_runner.py` 的 resume 用例（锁住 Q3） |
| A7 | `10.4-Spd200degs-1` 的 FFT、阶次在 GUI 和批处理都按平均采样率（330.74 Hz）照常计算，没有拒绝或警告；时域滤波也照常出曲线 | GUI + 批处理；Cocoa 截图重拍滤波验收 |
| A8 | 断档阈值只在 `sampling_estimate.py` 定义一处，代码里不再有 `rate_drift` 和 `_FILTER_CLOCK_DRIFT_PERIODS` | grep 加单测 |
| A9 | 文件卡和检查器 Fs 框的真机显示 | Cocoa 截图 |

另外，T0 必须扫一遍 testdoc 里所有**时间列来源**的格式：MF4、BLF/ASC CAN、CSV/Excel、ASCII、MAT。按文件族给出新旧 Fs，作为波及面的实测依据，并找出有断档的样本。本文只量了 MF4。

## 5. 不做

- 按真实时间戳插值重采样。§0 的前提下，时间戳是噪声，按序号加平均采样率才是对的模型，插值反而会把噪声带进数值。
- 原生多采样率路径的 Fs 判定（只认声明值或严格等间隔）。抖动时钟在原生路径下仍然没有 Fs，这与 §0 有张力，留给原生收尾 spec 处理，本文只记录。
- 断档检测、降采样判定、WWT 导出校验里的中位数。
- 采集预检（`acquisition/preflight.py`）。
- 补一个「重建时间轴」的界面入口。D3 之后 Fs 框已经承担这个作用。

## 6. 影响面与迁移

| 面 | 变化 | 处理 |
| --- | --- | --- |
| 文件卡、检查器 Fs 初值 | W04 类文件从 513.3 变为 500.0；`10.4-*` 变化 11%～21%；其他 MF4 ≤ 0.22% | D2、D5 |
| GUI 分析结果 | 频率轴和阶次按同样比例修正 | changelog 写明 |
| 时域滤波 | `10.4-*` 从拒绝变为照常滤波 | D4 |
| 项目文件 | `column` 来源重开时重新估计，差别明显时提示 | D6，不升 schema |
| 批处理 | 新跑的结果用新 Fs；续跑保留旧结果 | D7，changelog 提醒重跑 |
| 回归快照 | `acquisition/regression.py` 不记 Fs，不受影响 | — |
| 说明文字 | quickref 的时域滤波质量、MF4 共轴、FFT、阶次条目，使用说明的 Fs 段落 | `/update-hints` + help |

## 7. 后续 Plan 要点

- **T0** 探针：扩展 `scripts/probe_time_filter_clock.py`，覆盖所有时间列格式，输出 §4 末段要求的表；先写 A1–A7 的红测。
- **T1** 新建 `sampling_estimate.py`；`classify_filter_clock` 改为调用它并去掉 `rate_drift`（D1、D4 滤波部分、A8）；同步修改滤波分支的测试、Plan、lesson 和验收记录。
- **T2** `FileData`、`tabular_data`、`mat_format` 的估计点改用新估计器（D2），并更新文件卡（D5）。
- **T3** `prepare_analysis_time_axis` 与 `suggest_fs_from_time_axis`（D3），逐个核对 GUI 调用方。
- **T4** 项目恢复（D6）。
- **T5** 锁住批处理指纹不变（D7、A6）。
- **T6** 说明文字、changelog、Cocoa 截图（A7、A9）、lessons。

建议在同一个分支上做。滤波分支的 `rate_drift` 拒绝还没合并，与其先合进 main 再改，不如在合并前一起改掉。

## 8. 已决问题（2026-12-05，用户裁决）

- **Q1 变速率和跨断档时，分析拒绝还是照算？** → **不拒绝。** 实际变速率极少，时间戳波动基本是误差（§0）。滤波也一并取消 `rate_drift` 拒绝（D4）。
- **Q2 文件卡加不加后缀？** → **不加**（D5）。
- **Q3 批处理续跑要不要重算？** → **不重算**（D7）。
