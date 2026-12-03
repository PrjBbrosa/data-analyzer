# MF4 共轴导入：保值对齐（v2）Plan

日期：2026-12-04。合同见 [Spec](../specs/2026-12-04-mf4-shared-axis-value-preserving-alignment-spec.md)，下文的 §x 都指 Spec 章节。基线：`main@8bf655d3`。

本文件的创建不代表已授权修改产品代码。Task 共享 loader 合同，由同一执行者串行完成，不需要多 agent。

执行顺序：T0 → T1 → T2 → T3 → T4 → T5 → T6 → T7。T5（游标）依赖[原生采样点 Plan](2026-12-04-native-sample-points-and-cursor-readout-plan.md) 的 T5 先合入；未合入时 T5 跳过，先做 T6，等它合入后再补 T5。

## 验证约定（适用于全部 Task）

- 默认只跑本 Task 的 owner 用例加下列护栏，不跑全量；全量只在 T7 合并验收时跑一次，按 CLAUDE.md 的两段串行规则执行（先 `--ignore=tests/acquisition_ui`，再单独跑该目录），跑前 `pgrep -fl pytest` 确认没有别的全量在跑，跑前跑后各记一次 `HEAD` 与脏文件范围。
- 命令前缀统一为 `TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest`。
- 改 `io/` 时的护栏：`tests/test_startup_import_boundary.py`、`tests/test_native_import_boundaries.py`、`tests/test_import_transport.py`。
- 改 `ui/pg_canvas/` 时另加：`tests/ui/test_pg_canvas_backref_invariants.py`、`tests/ui/test_no_lambda_signal_connections.py`、`tests/ui/test_import_boundaries.py`。
- 改 `ui/main_window/` 时另加：`tests/ui/test_main_window_state_ownership.py`。
- `scripts/select_test_gate.py` 当前在 `format_ledger` 处 `KeyError: 'kind'`（2026-12-04 复核仍未修），修好之前按本节手工选测。
- 每个新反例都要先在未修复代码上红一次，再修复。
- 工作区常有别的会话的在途改动（截至本文：`ui/chart_stack/`、`ui/pg_canvas/`、`cursor_display_model.py` 等原生采样点相关文件）。只 stage 自己的文件；验证结论注明采样的是提交态还是工作区态。

## T0 · 探针与基线（Spec §1、§4.2、§9）

不改产品代码。

1. 把会话原型（本地 `.state/mf4-shared-axis-v2-20261204/align_v3.py` 与 `peak_probe.py`）整理成入库探针 `scripts/probe_mf4_shared_axis_alignment.py`。
   - 输入：若干 MF4 路径。
   - 输出：每个文件的时钟分组（采样率、抖动、起止时间）；v1 与 v2 原型的原值保留率、最大/p99 时移、冲突丢点数、每通道极值是否保住、轴长；v1 导入耗时与对齐步骤耗时。
   - 合成样本 C1–C4 由脚本自己生成到临时目录（`--output-dir` 必须指向临时目录，不写仓库）。
2. 对本机 `testdoc/` 下全部 MF4 跑一遍，产出 `docs/analyzer/verify/2026-12-04-mf4-shared-axis-v2-probe.md`：
   - 复现 Spec §1 的表；不一致时以探针为准，回写 Spec §1。
   - 统计每个文件的候选覆盖率分布，确认或修正 §4.2 的 0.95 门槛，回写 Spec §4.2。
   - 记录 v1 的导入总耗时与对齐步骤耗时，确认或修正 §9 的 10% 门槛，回写 Spec §9。
3. 找一个 I2 的反例：偏离度规则会丢掉全局极值的输入。写进探针文档，供 T1 用。

**验证**：纯测量 Task，不需要跑 pytest。产出是探针脚本、测量文档和对 Spec 的回写。`testdoc/` 未入库，文档里写明样本路径与本机限定。

## T1 · 对齐内核（Spec §4）

**改动**：新建 `mf4_analyzer/io/shared_axis_alignment.py`，纯 NumPy。

- `select_reference(series) -> ReferenceChoice`：实现 §4.2。`series` 为 `[(time, values), ...]`，返回下标、参考轴（去重真实时间戳）、`reference_reason`。
- `snap_to_axis(axis, time, values) -> SnapResult`：实现 §4.3–§4.4。返回公共轴上的值、`slots`（int32）、`offset_s`（float32）及每通道计数（`snapped_count`、`moved_count`、`collision_dropped`、`duplicate_time_count`、`outside_reference_count`、`endpoint_fill_count`、`max_shift_s`、`p99_shift_s`、`extreme_guard_count`）。
- 非冲突部分向量化；只对冲突段落逐样本处理。
- 实现 §4.5 I2 的极值保护。

**owner 用例**：新建 `tests/test_shared_axis_alignment.py`。
- C1–C4 的确定性用例：峰值作为测量点出现。
- T0 找到的 I2 反例：先在只有偏离度规则时红，加保护后绿。
- 性质测试：固定随机种子，生成 3–6 个时钟（不同采样率、相位、抖动、重复时间戳、NaN 样本、部分覆盖），逐条断言 I1–I7。
- 参考轴选择：覆盖率门槛、平手规则、无合格者时的回退。
- identity：时间戳完全一致时，输出与输入逐位相同。
- 最坏情况性能：10:1 降采样、20 万点，耗时上限按 T0 的结论设定，用例标 `@pytest.mark.slow`。
- 模块边界：子进程 import 该模块后，`sys.modules` 里没有 `pandas`、`asammdf`、`PyQt5`。

**护栏**：io 组。

## T2 · 接入 loader（Spec §4.1、§7、§8 回退）

**改动**（`mf4_analyzer/io/loader.py`）：
- 新增模块常量 `MF4_SHARED_ALIGNMENT_POLICY`，默认 `"shared-rate-snap-v2"`。保留 v1 实现，常量为 `"shared-longest-axis-v1"` 时走原逻辑。
- `_prepare_mdf_time_series`：新增参数控制重复时间戳处理。v2 只统计 `duplicate_time_count`、不丢弃。`prepare_shared_time_series` 保持 v1 行为不变（Spec §3）。
- `_load_mf4_channels`：v2 下用 `select_reference` 选参考轴，用 `snap_to_axis` 生成每列；单点、无重叠、全跳过等规则不变（09-23 §2.2 第 3–6 条）。
- `mf4_alignment`：按 §7 增加字段，`policy` 跟随常量。
- `_mf4_alignment_warnings`：按 §7 分级。文案先实现最小版本，T6 定稿。
- DataFrame 写 `attrs["sample_origin"]`（§5.1），identity 列用 `{"kind": "all"}`。

**owner 用例**：`tests/test_mf4_loader.py`。
- 写死 `shared-longest-axis-v1` 的断言：v1 锚点改为显式 monkeypatch 常量为 v1 后断言原行为；默认断言改为 v2。
- 新增：用 asammdf 生成 C1–C4 的 MF4，断言峰值、诊断字段、`sample_origin` 结构与列名一致。
- 新增：单时钟文件 v1 与 v2 的 DataFrame 逐位相同（Spec A4）。
- 新增：重命名通道的 `sample_origin` 键跟随最终列名。

另改 `tests/test_batch_runner.py`、`tests/test_acquisition_capture_backends.py` 中写死的 policy 字面量。只改字面量与新增字段，不放宽其他断言。

**护栏**：io 组；`tests/test_mf4_native_fidelity.py`（原生路径不受影响）；`tests/ui/test_mf4_import_flow.py`。

## T3 · 传输与 FileData 绑定（Spec §5.2、§5.3）

**改动**：
- `io/import_transport.py`：确认 attrs 内的 int32/float32 数组能往返；不能时补 dtype 白名单，不放宽其他校验。
- `io/source_adapters.py`：读取 attrs 的两处（`:281`、`:555` 附近）把 `sample_origin` 交给 `FileData`。它不进入 `source_metadata`。
- `io/file_data.py`：新增不可变 `SampleOrigin` 和 `FileData.sample_origin_for(name)`。处理 §5.3 的生命周期：重命名、派生通道（返回 `None`）、删除、手动重建时间轴（`offset_at` 返回 `None`）。
- `io/import_limits.py`：输出预算估计计入来源标记的字节数。

**owner 用例**：
- `tests/test_import_transport.py`：带 `sample_origin` 的 DataFrame 往返后数组 dtype、形状、只读性与原值一致；超预算时在分配前拒绝。
- 新增或扩展 FileData 的用例：`sample_origin_for` 的命中、未命中、派生通道、时间轴重建后的偏移失效。
- `tests/ui/test_mf4_import_flow.py`：经真实导入子进程打开 C1 样本后，`FileData.sample_origin_for` 可用。

**护栏**：io 组；`tests/ui/test_project_session.py`（项目恢复不写入、不读取来源标记）。

## T4 · 统计面板与区间统计（Spec §6）

**改动**：
- `ui/pg_canvas/canvas.py` `get_statistics`：非原生通道有来源标记时，六项统计只在测量点上算。复用 `native_sample_statistics` 的计算口径，不另写一套公式。
- `ui/main_window/window.py` `_plot_time_on_canvas` 的实时统计条：同上。来源标记经现有的 `appearance_meta` 通道传给画布（与 `native_query` 同一处构建），不在画布上新增写穿宿主的属性。
- 双游标区间 min/max/avg：区间内只用测量点；没有测量点时显示「无测量点」。

**owner 用例**：
- `tests/ui/test_pg_timedomain_canvas.py`：构造带来源标记的通道，统计结果等于只在测量点上算的值；无标记的通道结果与现在一致。
- `tests/ui/test_native_signal_consumers.py`：原生通道统计不变。
- 双游标区间统计：区间内有测量点、只有插值点两种情况。

**护栏**：pg_canvas 组；main_window 组。

## T5 · 单游标读数（Spec §6；依赖原生采样点 Plan T5）

**前置**：确认原生采样点 Plan 的 T5 已合入，`CursorDisplayChannel.sample_delta_s` 与「≈」投影可用。未合入就跳过本 Task。

**改动**：
- `ui/pg_canvas/cursor.py` `_collect_single_cursor_payload` 的非原生分支：查来源标记，按以下规则填 `CursorDisplayChannel`：
  - 测量点：`sample_delta_s` 为偏移。
  - 插值点或端点保持点：标为近似，由投影层显示「≈」，tooltip 写「插值点，非测量值」。
- 投影层只复用原生的「≈」逻辑，不新增显示分支。
- 双游标读数行同样标记。

**owner 用例**：`tests/ui/test_cursor_display_settings.py` 与 `tests/ui/test_native_signal_consumers.py`。
- legacy MF4 测量点：无「≈」，tooltip 有偏移。
- 插值点：有「≈」。
- 无来源标记的 CSV/BLF：与现在逐项一致。

**护栏**：pg_canvas 组。

## T6 · 提示文案与发现性（Spec §7）

**改动**：
- 定稿 `_mf4_alignment_warnings` 的三档文案（§7 表）。必须包含：是否丢点、极值是否保留、最大时移、怎么拿到全部原始点。
- `ui/quickref.py:117` 那条 MF4 共轴说明（现为「多采样率合成一条时间轴并重采样。重复时间保留最后值…」）改为 v2 行为。
- 用 `/update-hints` 核对 `ui/hints.py` 与 `ui/quickref.py`。
- 使用说明 `mf4_analyzer/help/TraceLab-使用说明.html` 的 MF4 导入段落同步。该文件当前有别的会话的在途改动：动手前先 `git diff` 看清，只改 MF4 段落。**不升版本号**，changelog 条目留给发版时统一加。

**owner 用例**：`tests/test_mf4_loader.py` 的文案断言（C1 类提示开启多采样率；只有偏移时提示「原始值全部保留」）；`tests/ui/test_hints.py`；`tests/test_help_content.py`。

## T7 · 合并验收（Spec §10）

1. 重跑 T0 探针，把 v2 实现的结果（不再是原型）写进探针文档，对照 Spec A1–A4、R1。
2. GUI 实测：用 C1 样本和 W04 打开，截图记录导入提示、统计面板、游标「≈」。按 CLAUDE.md「验真机渲染」，offscreen 结果不算视觉验收；在 Cocoa 真机上截图。
3. 回归快照：用 `acquisition/regression.py` 对同一文件分别在 v1、v2 下建快照，确认比较时报告「导入策略已变更」，不报数值失败（Spec §8）。这一项需要先在 `regression.py` 里加 `alignment_policy` 字段与比较分支，归入本 Task；owner 用例 `tests/test_acquisition_regression.py`。
4. 全量一次（两段串行），见红先对照 `docs/analyzer/reviews/2026-08-15-post-v8-batch-review.md` §6 的既有红清单。
5. 写 lessons-learned 条目：「共轴导入不得用线性插值替换原始值；参考轴按采样率 + 覆盖率选」。按 `_template.md` 格式，`owners: [codex, claude]`，checks 给 `pytest tests/test_shared_axis_alignment.py`。在 `INDEX.md` 登记。
6. 回写 Spec 头部状态与 §11 待决的结论。

**完成条件**：A1–A6、C1–C3、R1 都有证据；全量结果标明 `HEAD` 与工作区状态。
