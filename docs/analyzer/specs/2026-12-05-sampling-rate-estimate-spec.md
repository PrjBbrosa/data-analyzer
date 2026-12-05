# 采样率估计：从中位间隔改为分段平均采样率 Spec

日期：2026-12-05。状态：**草案，待用户确认 §8 的待决问题后再写 Plan**。基线：`fix/mf4-filter-clock-admission@458b274f`（在 `main@0362137a3` 之上加了时域滤波时钟准入）。来源：[滤波时钟准入 Plan](../plans/2026-12-05-mf4-time-filter-clock-admission-plan.md) §2.5 与 T4。

本文只改「从时间列**估计**采样率」这件事，以及依赖这个估计值、按序号重建分析时间轴的地方。文件里**声明**的采样率不在范围内：WWT 的 `Zeit`、ZFD、已验证的 HDF、TDMS 波形时基、音视频、CSV/Excel 导入时显式指定的采样率，都不受影响。原生多采样率路径也不受影响：它只认声明值或严格等间隔时间戳的平均值（`native_signal_store._infer_uniform_period`），本来就没有这个偏差。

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
| `10.4-*`（变速率） | 4 | 329～480 Hz | 288～396 Hz | +11%～+21% |

文件卡显示的就是这个值（`ui/file_navigator.py:191`）。用户截图里的「513.3 Hz」就是中位估计。

### 1.2 分析结果被同一个系数带偏

FFT、阶次、时频、FRF 遇到不均匀的时间轴时，GUI 走 `analysis_time_axis.prepare_analysis_time_axis`，批处理走 `batch_compute.suggest_fs_from_time_axis`。两者都用**中位间隔**按序号重建时间轴（`analysis_time_axis.py:38`、`batch_compute.py:584`）。本机 36 个 MF4 的相对抖动都超过 `1e-3`，所以全部走这条路。

实测：取 `2.W04` 的真实时间戳，在 500 Hz 周期源上按样本序号注入 50 Hz 单音，送进 `batch_compute.compute_fft_dataframe`：

| Fs 来源 | Fs | FFT 峰位 |
| --- | ---: | ---: |
| 中位估计（现状） | 513.283 Hz | **51.316 Hz** |
| 平均采样率 | 499.976 Hz | 49.985 Hz |

用同一份时间戳重建时间轴，时长会从 307.45 s 压到 299.48 s。阶次 = 频率 ÷（转速/60），转速是通道值，不受时间轴影响，所以阶次结果也整体偏高 2.66%（6 阶会读成约 6.16 阶）。

### 1.3 检查器里的 Fs 框在这条路径上不起作用

FFT、阶次、时频的检查器都有一个可编辑的 Fs 框，初值取自 `fd.fs`（`window.py:3127`、`:3133`、`:3159`、`:3254`、`:3875`）。但 `prepare_analysis_time_axis` 一旦判定时间轴不均匀，就会自己重新取中位间隔，**不管调用方传进来的 Fs**。实测：间隔按 1/1/4 ms 重复的时钟（真实周期 2 ms），Fs 框填 1000 或 500，分析用的 Fs 都是 1000 Hz，时长都被压成一半。

### 1.4 旧项目会把旧值写回

项目文件保存 `fd.fs`。恢复时，只要 `time_source != "auto_rebuilt"`，就执行 `fd.fs = float(ref.fs)`（`_project_io_mixin.py:3110` 附近；HDF 另有 `classify_saved_hdf_sampling` 判定）。时间列来源的 `time_source` 是 `"column"`，所以即使改了估计器，已保存的 `2.W04` 项目重新打开后仍然是 513.28 Hz。

### 1.5 批处理断点续跑会留下旧结果

批处理的 Fs 来自 `signal_access.known_sampling_hz` → `fd.fs`，改了估计器就会跟着变。但任务指纹 `batch_recipe.recipe_fingerprint` 只包含请求参数和来源/组/通道身份，不包含 Fs，也不包含估计器版本。续跑时，按旧 Fs 算出的结果会被当成「已完成」直接跳过，与新跑出来的结果混在同一批里。

### 1.6 变速率文件按序号重建本身就不成立

`10.4-*` 四个文件每秒样本数在 238～414 之间浮动（按 1 s 窗口统计），偏离等间隔累计 155～876 个周期。无论 Fs 取多少，按序号重建都会在局部拉伸或压缩时间。现在它们照常出 FFT 和阶次结果，没有任何提示。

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

**不改的中位数用法**：这些地方用中位间隔当「典型步长」做阈值或做严格等间隔校验，用中位数是对的。

- 断档判定：`native_derive_alignment.py:50`、新的 `classify_filter_clock`
- 降采样判定：`analysis_signal_prepare._is_downsample`
- WWT 导出的严格等间隔校验：`wwt_writer.py:80`
- 采集预检：`acquisition/preflight.py:64`，采集领域，另议

**消费方**：

- 文件卡；
- FFT、阶次、时频检查器的 Fs 框初值；
- GUI 的 FFT、阶次、时频、FRF（经 `prepare_analysis_time_axis`）；
- 批处理全部方法（经 `fd.fs` 和 `suggest_fs_from_time_axis`）；
- 时域滤波（滤波分支已改为在选区上按平均采样率滤，不再读 `fd.fs`）；
- 项目保存与恢复；
- `FileData.is_time_axis_uniform`、`time_axis_relative_jitter` 这两个诊断。

## 3. 决策

### D1 一个估计器，一套阈值

新增纯 NumPy 模块 `mf4_analyzer/sampling_estimate.py`。它不 import pandas、PyQt5、asammdf，满足 `test_startup_import_boundary.py` 与 `test_signal_no_gui_import.py` 同类约束。提供：

```python
estimate_sampling(time) -> SamplingEstimate(
    kind,            # "uniform" | "jittered" | "gapped" | "rate_drift" | "unknown"
    fs,              # 分段平均采样率；unknown 时为 None
    median_fs,       # 旧估计，只用于诊断和迁移提示
    gap_count, max_gap_s,
    drift_periods,   # 各段中最大的偏离等间隔量，单位：该段平均周期
    dt_p1_ms, dt_p99_ms,
)
```

算法：

1. 时间非有限、少于 2 点或存在 `dt ≤ 0`，返回 `unknown`。时间列导入阶段已经拒绝了重复和回退，这里只是兜底。
2. 在 `dt > 8 × median(dt)` 处切段（`_FILTER_CLOCK_GAP_FACTOR`，与共轴 v2 §4.2 的断档定义一致）。
3. `fs = Σ(n_seg − 1) / Σ span_seg`，即各段内部间隔的平均。断档不计入时长，所以不会把 Fs 拉低。
4. 每段计算相对于本段首尾连线的最大偏差，取最大者为 `drift_periods`。
5. 分级：
   - 全部间隔与 `1/fs` 相差不超过 `1e-3`：`uniform`；
   - 否则无断档且 `drift_periods ≤ 16`（`_FILTER_CLOCK_DRIFT_PERIODS`）：`jittered`；
   - 有断档且各段都在 16 以内：`gapped`；
   - 其他：`rate_drift`。

`analysis_signal_prepare.classify_filter_clock` 改为调用这个模块，两个阈值常量搬过来，只定义一次。滤波对**选区**分级，文件 Fs 对**整列**分级，用的是同一个函数。

### D2 `FileData.fs` 用分段平均采样率

时间列来源（`file_data.py:342`、`:423`）改为 `estimate_sampling(t).fs`。估计结果挂在 `fd.sampling_estimate` 上，供显示和诊断读取。

- 如果 `kind == "unknown"`，保持现在的行为（中位数可用时用中位数，否则 0）。
- 对严格等间隔的时间列，新值与中位估计只在末位有效数字上不同。对称抖动的时钟也几乎不变（例如 `whole ±90deg_LowFri` 相对抖动 0.31，新旧都是 99.998 Hz）。不为它们另设分支。
- 声明 Fs 的来源仍按声明值。`apply_verified_zfd_sampling`、`apply_verified_hdf_sampling` 的顺序不变，它们在估计之后覆盖。

### D3 按序号重建用调用方的 Fs

`prepare_analysis_time_axis` 判定时间轴不均匀后，用**传入的 `fs`** 重建，不再自己取中位数。provenance 的 `method` 改为 `"specified_fs"`（传入值不等于 `fd.fs`，即用户改过 Fs 框）或 `"segment_mean"`（等于 `fd.fs`）。`batch_compute.suggest_fs_from_time_axis` 改为返回 `estimate_sampling(time).fs`。

这样 Fs 框真正生效，默认值也就是 D2 的估计值。Plan 要逐个核对调用方实际传的是 `fd.fs` 还是 Fs 框的值：`_fft_mixin.py:444`、`:487`、`:814`，`_order_mixin.py:386`，`_fft_time_mixin.py:186`、`:545`、`:674`，`_frf_mixin.py:615`，`analysis_signal_prepare.py:2278`。多来源 FFT 按来源各取 `fd.fs`，这一点保持；单来源以 Fs 框为准。

### D4 变速率和跨断档：拒绝自动按序号重建（待确认，见 Q1）

分析窗口（选区）的分级为 `rate_drift`，或窗口跨过断档时：GUI 的 FFT、阶次、时频、FRF 和批处理对应方法都**不再自动按序号重建**。拒绝原因沿用滤波的文案，例如「采样间隔不稳定（相对等间隔累计偏差 876 个周期，上限 16），不能按单一采样率分析。请缩小到有效段或选择有效段」。

理由：产品约束是「绝不臆造采样率」。按序号重建等于假设这些记录是等间隔采的，`10.4-*` 的每秒样本数实测在 238～414 之间浮动，这个假设不成立，算出来的频率和阶次没有意义。

用户确实需要时，Fs 框里显式填入的值（D3 的 `specified_fs`）仍然放行，结果上标注「按指定 Fs 重建」。按真实时间戳插值重采样到均匀网格，属于另一个能力，见 §5。

### D5 显示

文件卡显示 D2 的值，并按分级加后缀：

- `uniform`：`500.0 Hz`（同现在）
- `jittered`：`500.0 Hz（抖动）`
- `gapped`：`500.0 Hz（有断档）`
- `rate_drift`：`≈331 Hz（变速率）`

悬停提示给出中位估计、间隔的 P1–P99 和漂移周期数。多轨文件卡（`file_navigator.py:201`）按同样规则拼接。

### D6 项目恢复不写回自动估计的 Fs

`time_source == "column"` 时，`ref.fs` 是当时自动估计的，不是用户设定的。恢复时**不写回**，改用 D2 重新估计。新旧相差超过 0.1% 时，加一条 timebase notice：「采样率估计已更新：513.28 → 499.98 Hz（由中位间隔改为平均采样率）」。

- `manual`、`generated`、`project_restore` 以及 HDF 判定的路径不变。
- 项目 schema 不升版：字段没变，只是对 `column` 来源的 `fs` 不再信任。重新保存时写入新值。

### D7 批处理指纹带上采样率策略

`recipe_fingerprint` 的 payload 增加 `"rate_policy": "segment-mean-v1"`。这会让**所有**旧任务在续跑时重算一次。这是有意的：只有这样才能保证一个批次里不会同时出现两种 Fs 算出的结果。清单里的 `effective_fs` 自然会变成新值。Plan 要先确认 `recipe_fingerprint` 有没有别的消费者（比如报告去重、组身份），再决定是加在 payload 上还是加在 `normalize_batch_params` 的产物里。

## 4. 不变量与验收

| 编号 | 内容 | 怎么验 |
| --- | --- | --- |
| A1 | `2.W04` 的 `fd.fs` = 499.98 Hz（±0.01），`5.W04` = 499.98 Hz | 真实 `DataLoader.load_mf4` + `FileData` |
| A2 | §1.2 的单音实验，峰位在 50 Hz 的一个 FFT 分辨率内（nfft 8192 时 ±0.061 Hz） | `compute_fft_dataframe` 与 GUI `_fft_compute_arrays` 各测一次 |
| A3 | 严格等间隔的时间列，新旧 `fd.fs` 相对差 < 1e-6，FFT 峰位不变；对称抖动的 `whole ±90deg_LowFri.MF4` 新旧相对差 < 1e-4 | 合成严格等间隔 + 真实文件 |
| A4 | 在 Fs 框填 500，1/1/4 ms 突发时钟按 500 Hz 重建，provenance 为 `specified_fs` | GUI 单测 |
| A5 | 保存了 513.28 的旧项目重开后为 499.98，并出现 timebase notice；`manual` 项目保持保存值 | `ui/test_project_session.py` 同类用例 |
| A6 | 续跑旧批次：旧任务全部重算，不会把旧结果标为已完成 | `test_batch_runner.py` 的 resume 用例 |
| A7 | （Q1 选拒绝时）`10.4-Spd200degs-1` 的 FFT、阶次在 GUI 和批处理都给出 `rate_drift` 原因；Fs 框填值后放行并标注 | GUI + 批处理 |
| A8 | `classify_filter_clock` 与 `estimate_sampling` 的阈值只在一处定义 | grep 加单测 |
| A9 | 文件卡和检查器的真机显示 | Cocoa 截图 |

另外，T0 必须扫一遍 testdoc 里所有**时间列来源**的格式：MF4、BLF/ASC CAN、CSV/Excel、ASCII、MAT。按文件族给出新旧 Fs 和分级，作为波及面的实测依据。本文只量了 MF4。

## 5. 不做

- **按真实时间戳插值重采样**（变速率数据的「显式生成均匀分析数据」）。原生路径有这个说法，但没有通用入口。如果 Q1 选拒绝，这会是变速率文件唯一正确的分析途径，另立 spec。
- 原生多采样率路径的 Fs 判定（只认声明值或严格等间隔）。
- 断档检测、降采样判定、WWT 导出校验里的中位数。
- 采集预检（`acquisition/preflight.py`）。
- 补一个「重建时间轴」的界面入口。D3 之后 Fs 框已经承担这个作用。

## 6. 影响面与迁移

| 面 | 变化 | 处理 |
| --- | --- | --- |
| 文件卡、检查器 Fs 初值 | W04 类文件从 513.3 变为 500.0，带分级后缀 | D5 |
| GUI 分析结果 | W04 类文件的频率轴、阶次修正约 2.7%；其他 MF4 变化 ≤ 0.22% | 说明文字和 changelog 写明 |
| 变速率文件的分析 | Q1 选拒绝时，从「出结果」变为「拒绝并说明原因」 | Q1 |
| 项目文件 | `column` 来源重开时重新估计 | D6，不升 schema |
| 批处理 | 续跑重算一次；清单里的 `effective_fs` 变化 | D7 |
| 回归快照 | `acquisition/regression.py` 不记 Fs，不受影响 | — |
| 说明文字 | quickref 的 MF4 共轴、FFT 和阶次条目，使用说明的 Fs 段落 | `/update-hints` + help |

## 7. 后续 Plan 要点（确认后展开）

- **T0** 探针：扩展 `scripts/probe_time_filter_clock.py`，覆盖所有时间列格式，输出 §4 末段要求的表；先写 A1–A6 的红测。
- **T1** `sampling_estimate.py`，`classify_filter_clock` 改为调用它（A8）。
- **T2** `FileData` 与 `tabular_data`、`mat_format` 的估计点（D2），文件卡（D5）。
- **T3** `prepare_analysis_time_axis` 与 `suggest_fs_from_time_axis`（D3），逐个核对 GUI 调用方。
- **T4** D4（按 Q1 的结论）。
- **T5** 项目恢复（D6）。
- **T6** 批处理指纹（D7）。
- **T7** 说明文字、真机截图、lessons。

## 8. 待决问题

- **Q1 变速率和跨断档时，分析是拒绝还是警告后照算？** 建议**拒绝**，并允许在 Fs 框显式填值放行（D4）。代价是 `10.4-*` 这类文件的 FFT 和阶次从「有结果」变成「要先缩小选区或手填 Fs」。另一个选择是照算，但在结果卡上标红警告。
- **Q2 文件卡的后缀是否接受**（D5）？还是只在悬停提示里说明，卡面保持 `500.0 Hz`？
- **Q3 批处理续跑全部重算一次（D7）是否接受？** 另一个选择是只对时间列来源的任务改指纹，声明 Fs 的来源（WWT、HDF 等）续跑照旧跳过。实现会复杂一些，但能少重算。
