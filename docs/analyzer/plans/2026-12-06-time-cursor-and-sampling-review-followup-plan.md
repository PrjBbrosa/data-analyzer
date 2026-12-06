# 时域游标来源标记 + Batch 断档判级 · 12-06 评审跟进 Plan

日期：2026-12-06。基线：`main@17493794`。工作区里另有未跟踪的 `CSER TTR/` 和 `docs/analyzer/plans/2026-12-01-excel-open-performance-plan.md`，不属于本 plan，不碰。

上游：[12-06 评审](../reviews/2026-12-06-time-cursor-and-sampling-review.md)（下称「评审」）、[游标取点统一 plan](2026-12-05-cursor-sampling-followup-plan.md) §2、[v2 共轴保值对齐 spec](../specs/2026-12-04-mf4-shared-axis-value-preserving-alignment-spec.md) §5–§6、[采样率估计 spec](../specs/2026-12-05-sampling-rate-estimate-spec.md) D4、[滤波时钟准入 plan](2026-12-05-mf4-time-filter-clock-admission-plan.md) §3.1。上游文档都不改。本 plan 的「合同」一节是这次的设计依据。

## 0. 为什么要做

评审拆分后的 8 条发现都已对照代码核实。编号沿用到下文：

| # | 发现 | 根因 | 引入 |
| --- | --- | --- | --- |
| F1 | 导入时合成的行（BLF/ASC 零阶保持与首值回填、TDMS 插值对齐）画实测圆 | `prepare_sample_axes` 在 `measured_mask is None` 时令 `measured = finite`，只有 v2 共轴 MF4 提供掩码 | 本轮 |
| F2 | 计算曲线（滤波伴随、派生通道）画实测圆 | 同上。伴随行的 meta 不带来源信息；`FileData.sample_origin_for` 对派生通道返回 `None` | 本轮 |
| F3 | Batch 降采样跨断档插值，绕过断档拒绝 | `preprocess_batch_signal` 先 `_anti_aliased_downsample`，再对新的均匀轴 `classify_filter_clock` | 本轮 |
| F4 | 原生 MF4 方向键越过绘图区间 | `_keyboard_sample_axis` 用 `query.display_time`，没用裁剪后的 `display_x` | 本轮 |
| F5 | 分屏不同横轴时游标设置读错窗格 | `TimeCard._toggle_cursor_display_popover` 读 `self.canvas`，共享工具栏始终在主卡上 | 本轮 |
| F6 | 稀疏普通曲线的双游标统计为 NaN | `_collect_dual_cursor_rows` 对含 NaN 的区间直接 `np.min/max/mean` | 既有 |
| F7 | 分析重建的来源记录缺 `gap_count` | `prepare_analysis_time_axis` 没把估计器的断档数写进 provenance | 本轮 |
| F8 | 旧「放大显示采样点」关掉后无法再打开 | 浮层去掉了旧开关，`SamplePointSettingsStore.save()` 在生产代码里没有调用方 | 本轮 |

另有两处冗余（评审「执行质量」一节）：GUI 滤波做两次 Nyquist 检查；`next_sample_x` 只有测试在调。

F1/F2 的共同教训：公共取点函数忠实执行了「没有掩码就全部实测」，问题出在上游没给掩码。所以 T2/T3 的验收必须走「导入或主窗口绘图数据构建 → 画布取点」整段路径，只测 `cursor_sampling.py` 不够。

## 1. 待确认的决策

每项都写了推荐做法。按推荐执行时不需要再问。

| # | 问题 | 推荐 | 备选 |
| --- | --- | --- | --- |
| D1 | 导入时合成的行由谁声明来源 | **各导入格式补 `SampleOrigin`，缺省规则不变**。BLF/ASC：`LazyZohFrame` 按需从自己保存的稀疏序列算出来源（§2.1），不经导入子进程传输。TDMS：只把与原始时间戳精确相等的行算作测量行。CSV、Excel、MAT、ZFD、WWT 等每行都是真实记录，不用改 | 把缺省反过来：画布只认显式声明「整列实测」的曲线。更安全，但所有格式都要补声明，否则普通文件的圆圈会一起消失 |
| D2 | 计算曲线（滤波伴随、派生通道）怎么呈现 | **新增读数模式 `computed`**：仍读最近的有效行，不画实测圆，读数标「计算值」。不参与吸附，也不能当键盘步进的参考曲线（步进跟随同屏的源曲线） | 落在源曲线测量时刻上的计算点也画圆，读数另标「计算」。区分更细，但圆圈的含义就不再只是「原始记录」 |
| D3 | Batch 只降采样、不开用户滤波时遇到断档 | **不拒绝，留痕**：在 `sampling` 记录里写 `gap_count`、`max_gap_s`，并加警告「降采样跨越 N 处记录断档，断档内为插值点」。与 spec D4「分析不拒绝，只记录」一致 | 与用户滤波一样拒绝；或按断档分段各自降采样（最准确，输出要变成多段，改动最大） |
| D4 | Batch 开用户滤波且降采样时，判级用哪条时钟 | **在降采样之前对裁剪后的原始时钟判级**：断档、时间复位直接拒绝。准入后在降采样后的均匀网格上按 `target_fs` 滤波，provenance 记原始时钟的判级结果 | 降采样后再判一次（就是现状，正是 F3 的漏洞） |
| D5 | F8 怎么让用户恢复「放大显示采样点」 | **游标浮层恢复一行开关**「放大时显示采样点」，放在圆圈开关下面。只在当前窗格是时间横轴、且有支持画点的曲线（目前是原生 MF4）时可用，否则禁用并在悬停说明里写原因 | 一次性迁移：把旧值重置为开、删掉该键，不给界面入口；或放进画布右键菜单 |

D1 和 D2 互相独立。D3 和 D4 互相独立，但都在 T1 里实现。

## 2. 合同

### 2.1 导入合成行的来源（D1）

- **BLF/ASC（`io/blf_format.py`）**：`LazyZohFrame` 新增 `sample_origin_for(name) -> SampleOrigin | None`，用 `(ref_t, t)` 按需计算并缓存：
  - 参考序列（`ref_name`，或满足 `_can_skip_zoh` 的序列）返回 `None`，即整列都是实测。
  - 其他序列：原始样本 `k` 的值从 `slot = searchsorted(ref_t, t[k], side="left")` 这一行开始出现。几个原始样本落在同一 slot 时，只保留最后一个（ZOH 只显示最后一个）。`slot == len(ref_t)` 的样本丢弃。`offset_s = t[k] − ref_t[slot]`。第一个 slot 之前的回填行**不是**测量行，评审里 0.00 s 的反例就出在这里。
  - 与 `_zoh_resample` 共用同一套 searchsorted 语义，两个函数旁边互相注明出处。若 T0 探针发现两者对重复时间戳的处理不同，以 `_zoh_resample` 实际显示的值为准。
- **FileData 绑定**：`sample_origin_for` 在 `_sample_origins` 查不到时，再问 frame 有没有 `sample_origin_for`。轴长、派生、时间轴重建三条失效规则保持不变（spec §5.3）。BLF 不经子进程传 `SampleOriginTable`，`import_transport.py` 不改。
- **TDMS（`io/loader.py` 异时基对齐段）**：插值对齐的通道生成 `SampleOrigin`，`slots` 为 `reference_time` 与 `channel_time` 精确相等的行，`offset_s` 全为 0。随 `frame.attrs["sample_origin"]` 走现有传输路径。共用参考时基的通道不生成（即整列实测）。
- 内存：BLF 每个非参考通道的来源信息约为每个原始样本 8 字节（int32 + float32），只在通道第一次被画或被读时计算。T0 探针在最大的 BLF 样本上实测并记下数字。

### 2.2 计算曲线（D2）

- 主窗口构建绘图数据时，滤波伴随行和 `channel_edits.active_derive(ch)` 不为空的通道，在 meta 里写 `"sample_kind": "computed"`。
- 画布登记曲线时，`computed` 曲线不登记 `_measured_rows`，单独记入 `_computed_curves`（归 cursor 协作者，写进 `_owned_names`；`test_pg_canvas_backref_invariants.py` 的白名单不加新的写穿属性）。
- `cursor_sampling.read_at_x` 加 `computed=True` 参数：在有效值轴上取最近点，返回 `mode="computed"`，`measured=False`。
- 吸附候选和键盘参考曲线都跳过 `computed` 曲线。读数标「计算值」，与「≈ 插值」「≈ 端点保持」并列，悬停说明分开写。

### 2.3 Batch 断档判级（D3、D4）

- `preprocess_batch_signal` 在第 5 步（采样）之前，对裁剪后的 `time_arr` 调一次 `estimate_sampling`。结果供下面两处使用：
  - 开了用户滤波：`classify_filter_clock(time_arr, fs)` 前移到降采样之前，不准入就 `raise ValueError(clock.reason)`。准入后，有降采样时 `filter_fs = target_fs`，否则沿用 `clock.fs`。
  - 不开用户滤波、但要降采样，且 `gap_count > 0`：`sampling_facts` 写 `gap_count`、`max_gap_s`，`warnings` 追加 D3 的文案。
- 原采样（不降采样）路径的行为不变。

### 2.4 分析重建的断档数（F7）

- `prepare_analysis_time_axis` 生成 provenance 时，写入 `gap_count`，取自对本次传入 `axis` 的 `estimate_sampling`（即当前选区，不是整个文件）。只在已经要生成 provenance 的分支计算，均匀轴的快路径不多付成本。
- GUI 四个分析分区和 Batch 走同一个函数，不另写。

## 验证约定（适用于全部 Task）

- 只跑本 Task 的 owner 用例和对应的护栏，不跑全量。全量只在 T10 合并验收时跑一次，按 CLAUDE.md 分两段串行，跑前跑后各记一次 `HEAD` 与脏文件范围。
- 命令前缀：`TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest`。选测可先跑 `.venv/bin/python scripts/select_test_gate.py --from-diff`，但宽目录 fallback 不等于 owner 已覆盖。
- 每个反例先在未修复的代码上红一次（T0 落成 `xfail(strict=True)`），修好后去掉标记。strict 标记保证修好却忘了去标记时会报红。
- 护栏按改动层选：
  - `io/`：`tests/test_startup_import_boundary.py`、`tests/test_import_transport.py`、`tests/test_native_import_boundaries.py`
  - `ui/main_window/`：`tests/ui/test_main_window_state_ownership.py`、`tests/ui/test_no_lambda_signal_connections.py`
  - `ui/pg_canvas/`：`tests/ui/test_pg_canvas_backref_invariants.py`、`tests/ui/test_cursor_sampling_single_entry.py`、`tests/ui/test_pg_timedomain_canvas.py::TestViewRestoreSettlement`、`::TestDiscreteSettle`
  - `ui/chart_stack/`、`ui_kit/`：`tests/ui/test_import_boundaries.py`、`tests/ui_kit/test_qss_border_shorthand.py`（动了 QSS 时）
  - Batch：`tests/test_batch_run_reporter.py`、`tests/test_batch_render_import_boundary.py`
- 既有红按 merge-base 认定，做法同[游标取点统一 plan](2026-12-05-cursor-sampling-followup-plan.md)「验证约定」，并对照 [12-06 全量分诊](2026-12-06-full-suite-known-red-triage-plan.md)。
- offscreen 不算视觉验收。圆圈位置、分屏浮层、键盘手感在 T9 用 Cocoa 真机验。

## T0 · 文档入库、反例落地、只读探针

1. 提交评审修订稿和本 plan，只 stage 这两个文件。
2. 评审拆分后的 8 条发现的反例落成 `xfail(strict=True)` 用例，各自放进 owner 文件：
   - F1：`tests/test_blf_loader.py`（错开 50 ms 的两条 CAN 消息，在 0.00 s 读 `Speed`，断言 `measured=False`）、`tests/test_asc_can_loader.py`（同构）、`tests/test_tdms_loader.py`（两组异时基通道）。另在 `tests/ui/test_pg_timedomain_canvas.py` 加一条整段路径用例：BLF → 主窗口绘图数据构建 → 画布单游标，断言不画圆。
   - F2：`tests/ui/test_pg_timedomain_canvas.py`（4:1 MF4 快慢通道加低通，伴随曲线在 10 ms 处不画圆；派生通道同样）。
   - F3：`tests/test_batch_preprocess.py`（评审的 1 kHz / 1,000 点 / 第 501 点加 1 s：①降采样加低通，必须拒绝；②只降采样，`sampling.gap_count == 1` 且有警告；③只选断档一侧，成功）。
   - F4：`tests/ui/test_cursor_sample_step.py` 或 `tests/ui/test_time_curve_bindings.py`（原生 MF4，区间 0.25–0.75 s，末点向右不越界）。
   - F5：`tests/ui/test_split_per_pane_controls.py`（两个方向对调横轴）。
   - F6：`tests/ui/test_pg_timedomain_canvas.py`（`[0, NaN, 2, NaN, 4]`，Min=0、Max=4、Avg=2；全 NaN 区间为空态）。
   - F7：`tests/test_analysis_time_axis.py`（provenance 含 `gap_count == 1`）。
   - F8：`tests/ui/test_cursor_display_settings.py`（旧值为关时，界面上能重新打开）。D5 选了备选的话，按备选改写这条。
3. 只读探针，结论写进本 plan 末尾的「探针结论」，不改产品代码：
   - 最大的 BLF 样本（`testdoc/` 下按文件大小取）：信号数、原始样本总数、按 §2.1 计算全部来源信息的耗时和内存。
   - `_zoh_resample` 遇到重复时间戳显示的是哪个值，与 §2.1「保留最后一个」是否一致。
   - 主窗口绘图数据构建中，除滤波伴随和 `active_derive` 外，还有没有别的计算曲线进入时域画布（例如通道运算、阶次跟踪的派生转速）。`grep -n "companion_of\|active_derive" mf4_analyzer/ui/main_window/window.py`，逐个判定。
   - Batch 里还有没有别的「先改时间轴、后判级」的调用点：`grep -n "classify_filter_clock\|_uniform_grid\|np.interp" mf4_analyzer/batch_*.py`。

## T1 · Batch 断档判级（F3，§2.3）

- 按 §2.3 改 `batch_preprocess.py`。`_anti_aliased_downsample` 的签名不变，断档信息由调用方写进 `sampling_facts`。
- 同步 `tests/test_batch_preprocess.py::test_batch_filter_refuses_a_recording_gap` 的说明，写明三个入口共用同一次判级。
- Owner：`tests/test_batch_preprocess.py`、`tests/test_batch_compute_time_axis.py`、`tests/test_analysis_signal_prepare.py -k clock`、`tests/test_sampling_estimate.py`。护栏：Batch 两条。
- `batch_recipe` 的 `recipe_fingerprint` 不变（spec D7）。续跑旧批次时，已完成的任务照旧跳过；会被新规则拒绝的旧任务不追溯，在 changelog 里写一句。

## T2 · 导入合成行的来源（F1，§2.1）

- BLF/ASC：`LazyZohFrame.sample_origin_for`，FileData 增加向 frame 询问的分支。
- TDMS：在对齐段生成 `SampleOriginTable`，写进 `frame.attrs`。
- 把 T0 的 F1 用例转为普通用例，整段路径那条必须通过。
- Owner：`tests/test_blf_loader.py`、`tests/test_asc_can_loader.py`、`tests/test_tdms_loader.py`、`tests/test_sample_origin.py`、`tests/test_import_transport.py`、`tests/ui/test_measured_point_statistics.py`、`tests/ui/test_cursor_sampling.py`。护栏：`io/` 三条加 `pg_canvas` 的 backref。
- 副作用要确认：BLF/TDMS 通道有了来源信息后，`measured_points.measured_statistics` 会让双游标统计只算测量行，这符合 spec §6。用例里写明统计值变化，changelog 也写。

## T3 · 计算曲线（F2，§2.2）

- 主窗口给伴随行和派生通道写 `sample_kind`。画布在 cursor 协作者里登记 `_computed_curves`，`read_at_x` 加 `computed` 分支。
- 吸附和键盘参考跳过计算曲线。读数文案加「计算值」。
- Owner：`tests/ui/test_cursor_sampling.py`、`tests/ui/test_pg_timedomain_canvas.py -k "cursor or ring or snap or measured or companion"`、`tests/ui/test_cursor_sample_step.py`、`tests/ui/test_cursor_snap_radius.py`、`tests/ui/test_pinned_cursor_interaction.py`、`tests/test_channel_edit_log.py`。护栏：`ui/main_window/` 两条、`pg_canvas` 四条。
- Pin：`evaluate_single_cursor_sample` 对计算曲线返回 `mode="computed"`。补一条用例，确认重开项目后 Pin 读数不变（只是标记变了）。

## T4 · 原生 MF4 键盘步进轴（F4）

- `_keyboard_sample_axis` 在有绑定时用 `binding.display_x` / `display_y` 的有效值对（时间横轴下 `display_x` 就是时间）。缓存键加上绑定对象的身份，换绑定后缓存失效。
- 区间裁剪后不能越界；只缩放视窗时，仍能平移到已绘制区间内的下一点。
- Owner：`tests/ui/test_cursor_sample_step.py`、`tests/ui/test_time_curve_bindings.py`、`tests/ui/test_native_signal_consumers.py`。护栏：`pg_canvas` 四条。

## T5 · 分屏游标设置跟随焦点窗格（F5）

- `ChartStack` 提供「焦点窗格的时间画布」解析函数，`TimeCard` 打开浮层时通过它判断横轴。焦点切换、任一窗格换横轴时，若浮层开着，就刷新 `set_time_axis_available`。用 bound method 连接，不加 lambda。
- 圆圈显示偏好仍两侧同步（`test_ring_switch_syncs_split_and_preserves_saved_curve_preferences` 不改断言）。
- Owner：`tests/ui/test_split_per_pane_controls.py`、`tests/ui/test_split_focus_routing.py`、`tests/ui/test_cursor_display_settings.py`、`tests/ui/test_chart_stack.py -k cursor`。护栏：`test_import_boundaries.py`、lambda 棘轮。

## T6 · 双游标统计只算有效样本（F6）

- 普通路径的 Min/Max/Avg 与极值标记用同一个有效值子集。全是 NaN 时 `min_value/max_value/avg` 为 `None`，表格显示空态。文案参照 `NO_MEASURED_POINTS`，用「无有效样本」。
- 同时检查 Pin 的区间统计和 CSV 导出是否走同一函数。不是的话，一起改成共用。
- Owner：`tests/ui/test_pg_timedomain_canvas.py -k dual`、`tests/ui/test_measured_point_statistics.py`、`tests/ui/test_cursor_table_modes.py`、`tests/ui/test_pinned_cursor_facts.py`。护栏：`pg_canvas` 四条。

## T7 · 分析重建写入断档数（F7，§2.4）

- 按 §2.4 改 `analysis_time_axis.py`。GUI 侧显示来源信息的地方（分析结果的悬停说明或导出元数据）如果原本逐项列出字段，就把 `gap_count` 加进去。没有逐项列出的，不新增界面。
- Owner：`tests/test_analysis_time_axis.py`、`tests/test_batch_compute_time_axis.py`、`tests/test_file_data_time_axis.py`、`tests/test_sampling_estimate.py`。

## T8 · 采样点偏好恢复入口（F8，D5）+ 两处冗余

- 按 D5 实现。新开关的可用状态走 T5 的焦点窗格解析函数，不再单独判断。浮层变高后，按 inline-hints plan 的 Cocoa 尺寸核对方法重新量。
- GUI 滤波只在最终采用的 Fs 上做一次 Nyquist 检查（`window.py` 两处合成一处）。行为不变，现有滤波用例原样通过。
- 删 `cursor_keyboard.next_sample_x`，`tests/ui/test_cursor_sample_step.py` 的参数化用例改测 `next_sample_index`，覆盖的边界不减。
- Owner：`tests/ui/test_cursor_display_settings.py`、`tests/ui/test_cursor_sample_step.py`、`tests/ui/test_time_filter_overlay.py`、`tests/ui/test_time_filter_panel.py`。护栏：`ui/main_window/` 两条、`test_import_boundaries.py`。
- 文案：quickref 圆圈/采样点行、时域指南、使用说明 changelog（写明 F1/F2/F3/F6/F8 的用户可见变化）。UI 有增删，跑 `/update-hints`。护栏加 `tests/test_help_content.py`、`tests/ui/test_quickref.py`、`tests/ui/test_hints.py`。

## T9 · 真机验收

Cocoa 真机，脚本驱动，不交人工清单。截图和读数追加到 `docs/analyzer/verify/2026-12-05-cursor-sampling-acceptance.md` 新的一节：

1. BLF（或 ASC）两条错开的 CAN 消息：在首帧之前、两帧之间、帧上各悬停一次，确认只有帧上画圆，前两处读数带 `≈`。
2. 4:1 共轴 MF4 加低通：伴随曲线没有圆，读数标「计算值」；源曲线的圆位置不变。
3. 原生 MF4 设置绘图区间：在末点连按 → 3 次，x 停在区间末点，视图不平移到曲线外。
4. 分屏左时间、右 Custom X：切换焦点，浮层开关和提示跟着切换，两边对调后再验一遍。
5. D5 的开关：旧值为关时打开，放大到能分辨采样点，原生 MF4 出现采样点。
6. hover 热路径：重跑步进 plan 探针「24 通道叠加，每通道 15 万点，悬停分发 p95」，与该探针最新记录相比劣化不超过 10%。BLF 通道第一次悬停多出的计算来源信息耗时单独记一个数字。

## T10 · 合并验收与 lessons

- 全量两段串行各跑一次：先 `--ignore=tests/acquisition_ui`，再单独跑这个目录。结果对照 12-06 分诊后的既有红台账，台账外的红算本轮。
- 写一条 lessons-learned（`owners: [codex, claude]`），在 `INDEX.md` 登记：「来源掩码缺省为全实测：上游没给信息时公共函数静默放行」。Rule 写：新的导入格式或计算曲线进入时域画布时，必须声明来源（`SampleOrigin` 或 `sample_kind`）。checks 写 T2/T3 整段路径用例的 pytest 命令。
- 「判级要在改变时间轴之前」的教训，追加到现有的 `analysis-gate-calibrate-on-real-files` 条目，不另开一条。

## 风险

- **统计值变化被当成回归**：T2 之后，BLF/TDMS 的双游标统计只算测量行，数值会变。T0 的用例和 changelog 先写明。
- **BLF 大文件第一次悬停变慢**：来源信息按需计算，第一次画或读某个通道时多一次 searchsorted。T0 探针给出最大样本的数字。超过 hover 热路径预算时，改为在绘图数据构建阶段计算（不在 hover 里算）。
- **Batch 规则变化**：降采样加滤波跨断档的任务以前能出结果，以后会被拒绝。这是修正，不加兼容开关，在 changelog 写明。

## 探针结论

- 最大 BLF，`0kph_50-6.blf`，27,988,880 字节。用同目录树匹配的 DBC 解码得到 3 条信号共 130,878 条原始样本，三条信号共用参考轴。只读探针判断整列实测约 0.16 ms，来源数组常驻 0 字节。该样本没有异时基通道，另用测试中的稀疏 CAN 通道测来源耗时。
- 参考网格 `[0, 1, 2]`、两个记录同在 1 s 时，值 10/20 的 ZOH 输出为 `[10, 20, 20]`。两条记录在同一格起效，只登记最终显示的值。首值回填仍用原第一值。
- 主窗口直接构建的计算行来自通道配方和滤波伴随。旧工程的曲线绑定如果指向活动派生通道，也携带计算来源。独立分析的阶次辅助转速没有接入这里。
- Batch 用户滤波的唯一时钟判级在 `preprocess_batch_signal`。其两条降采样入口共用 `_anti_aliased_downsample`，抗混叠前的正则化插值也在同一路径。
- 执行时以 owner 测试里的可运行反例先采集失败，日志存于 `.state/time-cursor-followup/`，修复后以同一断言验收。回归最终作为普通测试入库。

## 执行记录

- T0 的评审和 Plan 以 `5767b22a` 入库。产品改动以 D1–D5 的推荐方案为准。
- T1–T8 的新增用例覆盖导入来源、Batch 三种采样入口、绘图区间、分屏设置、有效值统计和分析断档记录。第一次 owner 并集为 1606 通过、1 条速查文案失败。补回旧标签后，修改面定向检查 94 通过。另外，派生 Pin 工程重开和旧 Batch 续跑进入单独的验证批次。
- T9 的 Cocoa 操作、截图和悬停耗时见 [验收记录](../verify/2026-12-05-cursor-sampling-acceptance.md#2026-12-06--时域游标来源与采样点偏好)。
- T10 第一次进入主套件的运行受到继承的 `PYTEST_ADDOPTS=-q` 影响，子 pytest 的输出格式改变，已中断。清除环境选项后，这些用例与 Pin、续跑等合计 138 通过。随后全量发现 FRF 缓存键路径附带计算了与断档无关的时钟漂移，违反仅描述时间轴时不分配网格的约定。断档记录改为跳过漂移计算，原 guard 与采样率、重建、Batch 时间轴用例合计 40 通过。最终全量以修复后的快照为准。
- T10 修复后的主套件运行至 98%，在 `test_motion_button.py` 的全局 Qt 样式 fixture 段错误。运行前后 HEAD 与工作区指纹一致，结果为 **UNVERIFIED**。同一位置在本轮之前的全量运行已出现过，见 [全量分诊 §7.1](2026-12-06-full-suite-known-red-triage-plan.md#71-验证)。本次没有定位导致段错误的上游控件。
- 段错误前有一条可复现的本轮失败。A/B 完全在曲线范围外时，“无有效样本”提示被 Pin 视为可用内容。已保留越界 Pin 的不可用状态，并继续对区间内全为无效值的行显示空态。最后改动后，Pin、双游标和崩溃点定向复测 45 通过，崩溃处起的 UI Kit 尾段独立运行 285 通过，采集 UI 独立运行 373 通过、2 跳过。主套件仍保持未通过整轮验收的状态。
- T10 已登记时域曲线来源 lesson，并补充采集时钟在采样变换前判级的规则。日志见 [主套件](../../../.state/time-cursor-followup/full/20261206T112350-pid41938/run.json) · [Pin 定向](../../../.state/time-cursor-followup/pin-after-full.log) · [UI Kit 尾段](../../../.state/time-cursor-followup/ui-kit-tail.log) · [采集 UI](../../../.state/time-cursor-followup/acquisition.log)。
