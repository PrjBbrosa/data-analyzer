# 采样率估计改为分段平均：验收记录

日期：2026-12-05。分支：`fix/mf4-filter-clock-admission`。配套 [Spec](../specs/2026-12-05-sampling-rate-estimate-spec.md) 与 [Plan](../plans/2026-12-05-sampling-rate-estimate-plan.md)。探针原始数据：[`2026-12-05-sampling-rate-estimate/probe.json`](2026-12-05-sampling-rate-estimate/probe.json)。

## 1. testdoc 波及面（T0）

命令：`TMPDIR=/tmp PYTHONPATH=. .venv/bin/python scripts/probe_sampling_estimate.py --json OUT testdoc`。每个文件都经 `DEFAULT_SOURCE_ADAPTER_REGISTRY` 和独立导入进程打开，与 GUI 相同。BLF 依次尝试同目录的 DBC，取第一份能解码的。

「偏差」= 中位估计 / 分段平均 − 1，即旧值相对新值偏多少。

| 来源 | 个数 | 时间来源 | 新分级 | 偏差 |
| --- | ---: | --- | --- | --- |
| MF4 `2.W04` / `5.W04`（XCP 500 Hz） | 2 | 时间列 | jittered | **+2.66% / +2.44%** |
| MF4 `10.4-*` | 4 | 时间列 | jittered | **+11%～+21%** |
| MF4 其他（100 Hz / 4 kHz / V19dcm2） | 30 | 时间列 | jittered | ≤ 0.22% |
| BLF + DBC（100 Hz） | 50 | 时间列 | jittered | 一个 −1.16%（`T1EJ Sine/0kph-200-10.blf`，98.84 → 100.00 Hz），其余 ≤ 0.15% |
| Excel（`lvtemporary_…xlsx`） | 1 | 时间列 | uniform | 0 |
| MAT（`175rpm_-45deg-270tighten.mat`） | 1 | 时间列 | uniform | 0 |
| WWT / ZFD / HDF / 音视频 | 30 | 文件声明 | uniform | 0（不受影响） |

- 没打开的 2 个：`HWA1_E4P91_…xlsx` 没有时间列，是导入层的既有拒绝，不是本次改动引起的；`ASC/datalog485.asc` 是 CAN 日志，同目录没有 DBC。
- **所有来源都没有记录断档**（`gap_count = 0`）。按断档切段这一步只有合成测试（`tests/test_sampling_estimate.py` 的断档和 8 倍阈值用例），还没有真实样本验证过。

## 2. 验收项

| 编号 | 结论 | 依据 |
| --- | --- | --- |
| A1 | 通过。`2.W04` 499.976 Hz、`5.W04` 499.977 Hz，文件卡 `500.0 Hz` | `test_real_receive_stamped_mf4_reads_the_mean_rate`；Cocoa 运行中读到文件卡文本「153721 行 · 500.0 Hz · 307.46 s」 |
| A2 | 通过。1/1/4 ms 时钟上 50 Hz 单音，批处理 FFT 峰位在一个分辨率内 | `test_batch_fft_peak_lands_on_the_tone_on_a_receive_stamped_clock` |
| A3 | 通过。严格等间隔新旧相对差 < 1e-6；`whole ±90deg_LowFri` < 1e-4 | `test_file_fs_does_not_move_on_a_strictly_uniform_clock`、`test_real_symmetric_jitter_mf4_barely_moves` |
| A4 | 通过（阶次）。Fs 框的值成为重建采样率，provenance 为 `specified_fs`；未改动的框按 0.01 Hz 显示精度视为文件估计 | `tests/test_analysis_time_axis.py` 新增 4 条；`test_order_effective_params_use_local_time_axis_frequency` |
| A5 | 通过。保存 1000 Hz 的时间列项目重开为 500 Hz，并提示「采样率估计已更新：1000.00 → 500.00 Hz」；`manual` 保持 250 Hz | `test_project_restore_reestimates_a_time_column_rate` |
| A6 | 通过。续跑时 `task_id` 不变，按旧 Fs 算的结果直接跳过；清单分别记录 1000 / 500 Hz | `test_resume_keeps_results_computed_before_the_sampling_estimate_changed` |
| A7 | 逻辑通过，**视觉待拍**。`10.4-Spd200degs-1` 批处理 FFT 按 330.74 Hz 计算；GUI 时域高通 100 Hz、4 阶画出滤波曲线，没有拒绝，提示「时间戳抖动 1.3–8.1 ms，已按平均采样率 330.74 Hz 逐样本滤波」 | `test_real_wandering_clock_mf4_runs_fft_at_the_mean_rate`；Cocoa 运行记录 `cocoa-report-screen-locked.json` |
| A8 | 通过。断档阈值只在 `sampling_estimate.GAP_FACTOR`；`rate_drift`、`_FILTER_CLOCK_DRIFT_PERIODS` 已删除 | `test_filter_clock_has_one_gap_threshold_and_no_drift_ceiling`；`grep -rn "rate_drift\|DRIFT_PERIODS" mf4_analyzer tests` 为空 |
| A9 | **待拍** | 见 §3 |

## 3. 真机截图：未完成

2026-12-05 18:11 在 Cocoa 平台运行 `scripts/probe_time_filter_clock_cocoa.py`，窗口逻辑正常（结果见 `cocoa-report-screen-locked.json`），但当时屏幕处于锁定或休眠状态：`screencapture` 对窗口区域报错，整屏截图是全黑的。所以：

- `2026-12-05-mf4-time-filter-clock/` 里的三张 PNG **仍是改动前拍的**。其中 `2-10.4-Spd200degs-1.png` 显示「1 条未绘制」，已被本次改动取代，不再代表当前行为。
- 屏幕可用后执行下面的命令重拍，然后人眼核对文件卡和滤波曲线：

```bash
TMPDIR=/tmp PYTHONPATH=. .venv/bin/python scripts/probe_time_filter_clock_cocoa.py \
  docs/analyzer/verify/2026-12-05-mf4-time-filter-clock \
  testdoc/mf4/2.W04_360_1s_rt_11201724.mf4 testdoc/scu3/10.4-Spd200degs-1.MF4
```

## 4. 实施与 Plan 的偏差

- **T0 顺序**：估计器先于红测写好，因为探针要用它。估计器自己的用例从一开始就是绿的；消费方的 9 条验收用例按预期先红。
- **Fs 框只在阶次分析里生效**。FFT、时频、频响按既有规则（D7：多来源不借用代表性的 Fs 框）用各来源自己的 Fs。这些来源的 Fs 现在就是分段平均值，所以偏差同样修好了；只是在这三种分析里改 Fs 框仍然不起作用。要改这条规则需另立需求。
- **Fs 框的显示精度**：框里显示两位小数（499.98），文件估计是 499.976。相差在 0.005 Hz 以内时按「没改过」处理，用精确的文件估计，provenance 记 `segment_mean`。
- **批处理重建用窗口自己的平均值**（`suggest_fs_from_time_axis`），GUI 用整文件的平均值。按 §0 的前提两者只差抖动噪声；批处理预设里显式填写的 Fs 在不均匀时间轴上仍然不生效，这是改动前就有的行为。
- **选测器**：`scripts/select_test_gate.py` 在本分支基线上输出账本时报 `KeyError: 'kind'`（main 上另一个会话正在改这个脚本），所以按引用手工挑选 owner 用例。

## 5. 聚焦测试（offscreen）

采样状态：`HEAD f09daf28`，加上本 Task（T6）尚未提交的文档、帮助页和截图脚本改动。范围：本次改动涉及的 owner 用例，加上导入边界、状态所有权、lambda 连接三条护栏，共 45 个测试文件。没有跑全量。

结果：1466 passed、3 skipped、1 failed。

既有红：`tests/ui/test_frf_main_window.py::test_frf_completion_publishes_resident_effective_facts_and_warnings`（`FrfParams` 不接受 `align_then_compute`），基线 `0362137a3` 上同样失败，与本次无关。

## 6. 升版时 changelog 要写的内容

本分支没有写 changelog：主工作区的 `TraceLab-使用说明.html` 有其他会话的在途修改。升版时补上：

- 从时间列估计的采样率改为平均采样率（断档不计入）。CAN/XCP 接收时间戳的文件，文件卡、FFT 频率轴和阶次都会修正：`W04` 类约 2.7%，`10.4-*` 类 11%～21%，BLF 个别文件约 1%。
- 时间戳波动按记录误差处理，时域滤波不再因「采样间隔不稳定」拒绝。
- 阶次分析的 Fs 框在时间戳不均匀的文件上也会生效。
- 以前保存的项目重开时会重新估计采样率，变化明显时给出提示。
- 升级前跑过的批处理续跑时不会重算；需要修正后的结果，请重新跑，不要续跑。
