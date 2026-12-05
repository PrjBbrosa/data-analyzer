# 采样率估计：从中位间隔改为分段平均采样率 Plan

日期：2026-12-05。配套 [Spec](../specs/2026-12-05-sampling-rate-estimate-spec.md)（已定稿，§8 三项用户裁决）。分支：在 `fix/mf4-filter-clock-admission` 上继续做（基线 `e9993e8f`）。滤波的 `rate_drift` 拒绝还没合进 main，与这次改动一起改掉再合并。

**前提（Spec §0，用户裁决）**：时间戳波动是记录误差，不是变速率采样。任何 Task 都不能新增「因变速率 / 漂移过大」而拒绝或警告的分支。漂移量只进 provenance 和诊断。

## 0. 约定

- 解释器：`PY="/Users/donghang/Downloads/data analyzer/.venv/bin/python"`（worktree 里没有 `.venv`，下文命令里的 `$PY` 指它）。Qt 用例加 `TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=.`。
- 每个 Task：先写红测，再改代码，然后跑本 Task 列出的 owner 用例和护栏。不跑全量；合并验收时由用户决定是否跑全量。
- 既有红：`tests/ui/test_frf_main_window.py::test_frf_completion_publishes_resident_effective_facts_and_warnings`。它在基线 `0362137a3` 上同样失败，不归本 Plan。
- 每个 Task 一个提交，只 stage 本 Task 的文件。
- 真实文件的读数以 T0 探针输出为准，下文出现的数字只是 Spec 里已经测过的值。

## T0 探针与红测

**目的**：先量清波及面，并用红测锁定验收项。

1. 扩展 `scripts/probe_time_filter_clock.py`（或新建 `scripts/probe_sampling_estimate.py`，二选一，不要两份）：
   - 遍历 `testdoc/` 下所有**从时间列取 Fs** 的来源：MF4（非原生）、BLF/ASC CAN（配 DBC 的样本，没有 DBC 就跳过并记一行）、CSV/Excel、通用 ASCII、MAT。
   - 每个来源输出：文件、来源/组、点数、中位估计、分段平均、相对差、`gap_count`、`max_gap_s`、`drift_periods`、新分级。
   - 结果写到 `docs/analyzer/verify/2026-12-05-sampling-rate-estimate/probe.json`，汇总表放进验收记录（T6）。
   - **专门列出 `gap_count > 0` 的来源**。如果整个 testdoc 都没有，验收记录要写明「断档切段没有真实样本，只有合成测试」。
2. 红测（此时应失败，T1–T5 依次变绿）：
   - `tests/test_sampling_estimate.py`（新文件）：合成严格等间隔、1/1/4 ms 突发、带一处 50× 断档、少于 2 点、含 `dt ≤ 0`；断言 `fs` 与 `kind`。
   - `tests/test_file_data_time_axis.py`：A1（真实 `2.W04`，testdoc 不存在时 `skip`）、A3（合成严格等间隔 + `whole ±90deg_LowFri`）。
   - `tests/test_batch_compute_time_axis.py`：A2，在 `2.W04` 时间戳上注入 50 Hz，`compute_fft_dataframe` 峰位在 50 ± 0.061 Hz。
   - `tests/test_analysis_time_axis.py`：A4 的纯函数部分（传入 500，1/1/4 ms 时钟按 500 重建，`method == "specified_fs"`）。

**验证**：只跑上面四个文件，确认新用例按预期红、旧用例不受影响。探针是脚本，不进测试。

## T1 中立估计器，滤波去掉 `rate_drift`

**改动**

1. 新建 `mf4_analyzer/sampling_estimate.py`，只 import `numpy` 和标准库：
   - `GAP_FACTOR = 8.0`、`UNIFORM_TOLERANCE`（复用 `analysis_time_axis.DEFAULT_TIME_JITTER_TOLERANCE` 的值 `1e-3`；如果那边会引起循环 import，就把常量搬到这里，由 `analysis_time_axis` 反向引用）。
   - `SamplingEstimate` frozen dataclass，字段按 Spec D1。
   - `estimate_sampling(time)`。`drift_periods` 复用 `analysis_signal_prepare._drift_periods` 的分块写法（65536 一块），挪进本模块。
2. `analysis_signal_prepare.py`：
   - 删 `_FILTER_CLOCK_GAP_FACTOR`、`_FILTER_CLOCK_DRIFT_PERIODS`、`_drift_periods`，改为从 `sampling_estimate` 引用。
   - `classify_filter_clock` 内部调用 `estimate_sampling`：`unknown` → `reset`（保持现有文案和 `quality='time'`）；`gapped` → `gap`（保持现有文案）；`uniform` → `uniform`；`jittered` → `jittered`。**删除 `rate_drift` 分支和它的文案**。
   - `FilterClockVerdict.kind` 的取值和 docstring 去掉 `rate_drift`；`drift_periods` 字段保留，写入 provenance。
   - 注意 `uniform` 判据：滤波原来是对**调用方 Fs** 判 1e-3，估计器是对**自身平均 Fs** 判。两者在严格等间隔时一致；在 Fs 与时间戳不符时，滤波以估计器为准（按平均采样率滤，provenance 记录调用方 Fs）。在红测里各写一条锁住。
3. `batch_preprocess.py` 第 6 步：不用改调用，只确认 `rate_drift` 的 warning/分支已删干净。
4. 测试，按 Spec D4 改为断言照常滤波：
   - `tests/test_analysis_signal_prepare.py`：`rate_drift` 那条（约 1622 行）改为 `jittered`、按平均采样率；`test_filter_clock_drift_ceiling_is_the_calibrated_value`（约 1651 行）改为断言常量已不存在，并且断档阈值只在 `sampling_estimate` 定义（A8）。
   - `tests/ui/test_time_filter_overlay.py::test_rate_change_mf4_refuses_the_filter_with_the_drift` → 改名为照常滤波，断言有 toast、无未绘制药丸。
   - `tests/test_batch_preprocess.py::test_batch_filter_refuses_a_rate_change_like_the_gui`、`tests/test_batch_runner.py::test_time_filter_on_a_rate_change_fails_the_item_with_the_clock_reason`：改为任务成功，`filter_state["clock"]["kind"] == "jittered"`。
   - `grep -rn "rate_drift\|DRIFT_PERIODS" mf4_analyzer tests scripts` 只允许剩下探针脚本里的历史说明（同步改掉）。
5. 文案：`ui/quickref.py`「时域滤波质量」行和 `help/time-domain-guide.html` 第 05 节，删掉「采样速率变化」和「偏离等间隔的周期数」。保留「缩小到有效段」（`tests/ui/test_quickref.py:798` 钉着）。

**验证**

```bash
TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. "$PY" -m pytest \
  tests/test_sampling_estimate.py tests/test_analysis_signal_prepare.py \
  tests/test_batch_preprocess.py tests/test_batch_runner.py \
  tests/ui/test_time_filter_overlay.py tests/ui/test_quickref.py tests/test_help_content.py -q
TMPDIR=/tmp PYTHONPATH=. "$PY" -m pytest tests/test_startup_import_boundary.py tests/test_signal_no_gui_import.py -q
```

再跑一次探针：`10.4-*` 四个文件的滤波结果应为 `ready/jittered`。

## T2 `FileData` 及表格、MAT 的估计点

**改动**

1. `io/file_data.py:342`、`:423`：`fs = estimate_sampling(t).fs`，结果存到 `self.sampling_estimate`。`kind == "unknown"` 时退回现有中位数逻辑。
   - `sampling_estimate` 是新的实例属性：在 `__init__` 里初始化为 `None`。检查 `FileData` 有没有 `__slots__`、pickle 或导入进程回传（`import_transport.py`）的字段白名单，需要的话一并登记。
   - `suggested_fs_from_time_axis`（:651）改为返回 `estimate_sampling(...).fs`，`unknown` 时返回 `self.fs`（与现在一致）。
   - `TIME_AXIS_PROVENANCE_METHOD`（:48）改为 `"segment_mean"`。读旧项目时 `"median_dt"` 仍然要能显示：`window.py` 的 provenance chip（约 6349、6359 行）默认值改为 `"segment_mean"`，同时保留对 `"median_dt"` 的显示文字。
2. `io/tabular_data.py:72`、`io/mat_format.py:277`：元数据 Fs 改用 `estimate_sampling`。
3. `window.py` 的 `_estimate_fs`：改为调用 `estimate_sampling`。
4. 文件卡（`ui/file_navigator.py:191`、`:201`）：**不改代码**。数值由 `fd.fs` 带过来，不加后缀（Spec D5）。
5. 不改的地方（Spec §2「不改的中位数用法」）：`native_derive_alignment.py:50`、`_is_downsample`、`wwt_writer.py:80`、`acquisition/preflight.py:64`、`shared_axis_alignment.py` 的 `median_dt` 原因字段。提交说明里列出来。
6. 测试：
   - 修改钉住中位数的旧用例：`tests/test_file_data_time_axis.py:47`（`method == "median_dt"`）、`tests/test_nonuniform_fft_preflight.py:168` `test_suggested_fs_from_median_dt`（改名并改为平均值语义）。
   - `tests/test_tabular_*.py`、`tests/test_mat_format.py` 里断言元数据 Fs 的用例：先 grep `fs` 的断言，只改真正受影响的。
   - 文件卡：`tests/ui/test_file_navigator.py` 加一条，1/1/4 ms 突发时钟显示 `500.0 Hz`。

**验证**

```bash
"$PY" scripts/select_test_gate.py --files mf4_analyzer/io/file_data.py mf4_analyzer/io/tabular_data.py mf4_analyzer/io/mat_format.py
```

按选测结果跑 owner 用例，再加 `tests/ui/test_file_navigator.py`、`tests/ui/test_main_window_state_ownership.py`。如果碰了导入进程回传，加 `tests/test_import_process*.py`。

## T3 按序号重建用调用方的 Fs

**改动**

1. `analysis_time_axis.prepare_analysis_time_axis`：判定不均匀后，`target_fs is None` 时用传入的 `fs`，不再取中位数。新增关键字参数 `default_fs=None`（文件的估计值）：`fs == default_fs`（相对差 < 1e-9）或 `default_fs is None` 时 `method = "segment_mean"`，否则 `"specified_fs"`。`reason` 仍然是 `auto_nonuniform`。
2. `batch_compute.suggest_fs_from_time_axis`（:584）：返回 `estimate_sampling(time).fs`，`unknown` 时返回 `None`（与现在一致）。检查 `:265`、`:635`、`_order_auto_time_axis`（:938/:983）是否都经过它。
3. 逐个核对 GUI 调用方传的是 `fd.fs` 还是 Fs 框的值。把结果写进提交说明：

   | 调用点 | 应传 |
   | --- | --- |
   | `_fft_mixin.py:444`、`:487`、`:814` | 单来源：Fs 框；多来源：各自 `fd.fs` |
   | `_order_mixin.py:386` | Fs 框 |
   | `_fft_time_mixin.py:186`、`:545`、`:674` | 原生分支（`prepared.source_fs`）不动；其余用 Fs 框 |
   | `_frf_mixin.py:615` | 看 FRF 检查器有没有 Fs 框；没有就传 `fd.fs` |
   | `analysis_signal_prepare.py:2278` | `source_fs`，不变 |

   每个调用点同时传 `default_fs=fd.fs`。
4. **行为变化要锁住**：严格等间隔的时间轴，用户把 Fs 框改成别的值时，`time_axis_spacing_stats(axis, fs)` 会判为不均匀，于是按用户的 Fs 重建（`specified_fs`）。这正是 Spec D3 的「Fs 框真正生效」，但以前是静默按中位数（即真实值）算。加一条 GUI 用例锁住，结果的时间轴 provenance chip 要能看出是 `specified_fs`。
5. 测试：
   - `tests/test_analysis_time_axis.py:20`、`:77`（`reason == 'auto_nonuniform'`）保持；新增 `method` 断言。
   - `tests/test_batch_compute_time_axis.py`：A2 变绿。
   - GUI：`tests/ui/test_fft*`、`test_order*`、`test_fft_time*` 里各加一条 A4（Fs 框填 500，1/1/4 ms 时钟按 500 重建）。具体文件用选测器定位。
   - `10.4-Spd200degs-1`（A7）：FFT 与阶次在 GUI 和批处理都照常出结果、没有警告（testdoc 不存在时 `skip`）。

**验证**：`select_test_gate.py --files` 本 Task 改动的文件，跑 owner 用例；加 `tests/test_shared_axis_alignment.py`、`tests/test_nonuniform_fft_preflight.py`、`tests/test_batch_render_import_boundary.py`、`tests/ui/test_no_lambda_signal_connections.py`。

## T4 项目恢复

**改动**

1. `_project_io_mixin._apply_verified_file_ref`（约 3108 行）：`ref.time_source == "column"` 时**不执行** `fd.fs = float(ref.fs)`，保留 T2 的新估计值。相对差 > 0.1% 时向 `timebase_notices` 加一条：`采样率估计已更新：{old:.2f} → {new:.2f} Hz（由中位间隔改为平均采样率）`。
2. `manual`、`generated`、`project_restore`、HDF 判定路径不变。`auto_rebuilt` 本来就不写回，不变。
3. 时间列来源的 `time_axis_provenance` 不写回的条件也要同步检查：`column` 来源通常没有 provenance，确认后在提交说明里写一句。
4. 不升 `SCHEMA_VERSION`。

**测试**：`tests/ui/test_project_session.py` 加 A5 两条：

- 构造保存了 `fs=513.28`、`time_source="column"` 的项目，重开后 `fd.fs` 为新估计值并出现 notice；
- `time_source="manual"` 的项目保持保存值。

先读 `docs/lessons-learned/INDEX.md` 里 `project-restore-*` 相关条目。

**验证**：`tests/ui/test_project_session.py`、`tests/ui/test_project_dirty_guard.py`、`tests/ui/test_main_window_state_ownership.py`。

## T5 批处理续跑不重算

**改动**：不改 `recipe_fingerprint`。只加测试锁住 Spec D7：

- `tests/test_batch_runner.py`，仿照 `test_runner_manifest_proven_resume_skips_load_compute_and_render`（约 2300 行）：同一批任务在估计器变更前后的 `task_id` 相同，续跑跳过已完成的任务（A6）。
- 断言新跑任务的清单里 `effective_fs` 记录了实际使用的采样率。

如果发现 `effective_fs` 进了指纹或续跑比对，导致续跑会重算，停下来报告，不要自行改指纹。

**验证**：`tests/test_batch_runner.py -k resume`、`tests/test_batch_manifest.py`、`tests/test_batch_run_reporter.py`。

## T6 文案、真机截图、验收记录、lessons

1. 文案：
   - `/update-hints`：检查 quickref 中 MF4 共轴、FFT、阶次、时域滤波相关条目里有没有「中位间隔」「按中位数」之类的说法。
   - 帮助页 `fft-guide.html`、`order-guide.html`、使用说明里的 Fs 段落：如果描述了自动估计采样率，改成「平均采样率」。
   - **changelog 不在本分支写**：主工作区的 `TraceLab-使用说明.html` 有别的会话的在途修改。changelog 条目留到升版时写，内容记在验收记录里：W04 类文件频率轴和阶次修正约 2.7%；`10.4-*` 修正 11%～21% 并且可以滤波；升级前跑的批次需要修正结果时请重新跑，不要续跑。
2. Cocoa 真机（复用 `scripts/probe_time_filter_clock_cocoa.py`，必要时加参数）：
   - `2.W04`：文件卡显示 `500.0 Hz`，FFT 检查器 Fs 框初值 500（A1、A9）。
   - `10.4-Spd200degs-1`：高通 100 Hz、4 阶滤波画出曲线，toast 显示平均采样率（A7）。原来那张「1 条未绘制」截图作废，覆盖重拍。
3. 验收记录：新建 `docs/analyzer/verify/2026-12-05-sampling-rate-estimate.md`，内容包括 T0 探针表、A1–A9 逐条结论、聚焦测试结果（注明提交态还是工作区态）。同时修改滤波验收记录 `2026-12-05-mf4-time-filter-clock.md` 的 §1 表和 §2 第三行，注明「被 2026-12-05 采样率估计 Plan T1 取代」。
4. 滤波 Plan（`plans/2026-12-05-mf4-time-filter-clock-admission-plan.md`）头部加一行状态：`rate_drift` 拒绝已按用户裁决取消，见本 Plan。这是同一分支上尚未合并的文档，不属于「不要改的历史文档」。
5. lessons：
   - 修改 `docs/lessons-learned/analysis-gate-calibrate-on-real-files.md`：把「32/36 + 4 个 rate_drift」改为最终结果，并补一句教训：用真实文件标定之前，先问用户这种分布在领域里是误差还是真实现象。
   - 新增一条 `analysis-fs-estimate-mean-not-median.md`：抖动时钟上中位间隔不是周期。Trigger / Past failure（513.28 vs 499.98，50 Hz → 51.32 Hz）/ Rule / Verification（grep `np.median(np.diff` 在估计 Fs 的地方不得出现，以及 A2 用例）。在 `INDEX.md` 登记。

**验证**：`tests/ui/test_quickref.py`、`tests/ui/test_hints.py`、`tests/test_help_content.py`。截图要人眼核对后再写进验收记录。

## 合并

所有 Task 完成后向用户汇报，由用户决定：

- 是否在合并前跑一次全量（两段串行，按 CLAUDE.md 规则）；
- 合并方式（rebase 到当时的 main，还是 merge）。main 上有别的会话改过 `quickref.py` 和 `time-domain-guide.html`，rebase 时要逐处核对冲突，不要整块取一边。

## 不做（与 Spec §5 一致）

- 按时间戳插值重采样。
- 原生多采样率路径的 Fs 判定（只在验收记录里记一笔与 Spec §0 的张力）。
- 断档、降采样、WWT 导出、采集预检里的中位数。
- 改批处理指纹。
