# 游标取点规则统一 + 12-05 提交评审跟进 Plan

日期：2026-12-05。基线：`main@0af49b1d`，加上工作区里未提交的两处改动：双游标 A/B 空心圆（`ui/pg_canvas/cursor.py`、`tests/ui/test_pg_timedomain_canvas.py`、时域指南、quickref、[吸附与键盘步进 plan](2026-12-05-cursor-snap-and-keyboard-step-plan.md) §2.1），以及「导入进度与取消」速查文案压缩。

上游：[吸附与键盘步进 plan](2026-12-05-cursor-snap-and-keyboard-step-plan.md)（下称「步进 plan」）、[2026-12-04 原生采样点与游标读数 Spec](../specs/2026-12-04-native-sample-points-and-cursor-readout-spec.md)。两份都不改；本 plan 的「合同」一节是这次的设计依据。

## 0. 为什么要做

12-05 评审了 `df9f075b` … `0af49b1d` 五个提交，发现以下问题：

| # | 发现 | 证据 | 归属 |
| --- | --- | --- | --- |
| F1 | 「某个 x 上读到的是不是测量点」有 5 份各自实现，规则互相矛盾 | 吸附与步进取**最近点**（`_nearest_cursor_sample`、`_sample_axis`）；单游标读数取**右邻点**（`_collect_single_cursor` 的 `searchsorted(tf, x)`）；双游标差值取**线性插值**（`_interp_cursor_value`）；双游标 `≈` 与 A/B 空心圆按**精确命中**判断（`_measured_dual_cursor_row`、`_measured_at_x`） | 系统性。双游标在 `0af49b1d` 漏画空心圆就出在这里：每个提交按需加一份判定，没有共用入口 |
| F2 | 单游标对非吸附通道读的是右邻点，空心圆也画在右邻点 | 复现：快通道采样点为 0…10，慢通道为 0/4/8，子图模式下竖线停在 5，慢通道显示 t=8 的值（80），圆画在 8。最近点应为 4 | 取值规则早于 `74e35c91`；`74e35c91` 开始画圆，偏差才在屏幕上可见 |
| F3 | 越界读数被截到端点，照样画圆 | `min(searchsorted, len-1)`：x 超出通道末端时，读最后一个点并画圆，圆可能远在视窗另一侧 | 同 F2 |
| F4 | 双游标在普通通道上用插值算差值，但不标 `≈` | 只有共轴 MF4 通道标 `≈`（`read_mode="shared-interpolated"`）。普通通道 A/B 不在采样点上时，显示的值同样是插值 | 早于本轮；吸附只保证指针所在通道精确 |
| F5 | 步进 plan 的 T5 真机验收没有留证据 | `docs/analyzer/verify/` 只有 T0 探针文档，没有按键手感、越界平移、吸附的 Cocoa 截图读数 | 流程 |
| F6 | 「既有红」按当天的 HEAD 认定，同日引入的回归被放过 | `test_quickref::test_secondary_copy_stays_scannable` 在 8.5.0 发版点（`29f1d601`）是绿的，`df9f075b` 把它弄红，步进 plan 却把它列为既有红。工作区里已修 | 流程 |
| F7 | 8.5.0 发版时已有 6 条红没进台账，选测工具也坏着 | 见 T4 表；`scripts/select_test_gate.py` 在 `format_ledger` 报 `KeyError: 'kind'` | 既有 |
| F8 | `requirements.txt` 新增 `wrapt<2`，没写原因 | `c3955f4e` | 小 |

## 1. 待确认的决策

每项都写了推荐做法。按推荐执行时不需要再问。

| # | 问题 | 推荐 | 备选 |
| --- | --- | --- | --- |
| D1 | 单游标对**非吸附通道**怎么取点 | **最近测量点**，等距时取左，与吸附、步进同一规则。共轴通道只在测量行之间找最近，插值行不参与。读数不再带 `≈`，并且有空心圆 | 保持右邻点（现状），只把圆移到实际读取的点上 |
| D2 | 最近测量点离竖线很远时（慢通道、稀疏通道） | 照常读最近点，完整模式显示 Δt（原生通道已有这个字段，推广到全部通道），不另设距离阈值 | 超过半个采样间隔就显示「无数据」 |
| D3 | x 超出通道数据范围（早于首点或晚于末点） | 读端点值，标 `≈ 端点保持`，**不画圈**。共轴通道现有的端点保持语义也是这样 | 显示「范围外」，不给数值 |
| D4 | 双游标在普通通道上，A/B 不在采样点时的差值 | **保留线性插值**（差值连续，不随吸附跳变），统一标 `≈`，悬浮说明写「端点插值」。共轴、普通通道用同一个标记 | 改成取最近测量点的差值，与 D1 一致，但差值会随放置位置跳变 |
| D5 | Pin 的读数是否跟着 D1 改变 | **跟着变**：Pin 本来就按 `data_revision` 重新求值，存的是 x，不是读数（T0 要确认这一点）。已保存项目重新打开后，非吸附通道的 Pin 读数可能和以前不同，在 changelog 里说明 | 给 Pin 加「旧规则」兼容标志 |

D1 与 D4 互相独立。如果 D1 选备选（保持右邻点），F1 的统一仍要做，只是统一后的规则是右邻点。

**2026-12-07 修订 D1/D2（用户裁决）**：放大后停在两个采样点之间时，单游标改读**竖线处的线性插值**，标 `≈ 插值`，不画圆。落在测量点上（含吸附）时仍读实测值、画圆。曲线在非有限值处断开时不跨断口插值，回退到最近测量点（等距取左）并显示 Δt；原生 MF4 在段缺口内同样回退。D3 端点保持、D4 双游标差值、D5 Pin 按 x 重新求值均不变。共轴 MF4 的插值行属于所画的线，按插值读。滤波、派生等计算曲线在两点之间同样读线上的值，仍标「计算值」；双游标差值对计算曲线也随之改为插值（与 D4 一致）。实现：`cursor.py` 的 `_single_cursor_sample` 调 `read_at_x(policy="interpolated", bridge_gaps=False)`；用例见 `tests/ui/test_cursor_sampling.py::test_read_at_x_without_bridging_gaps` 与 `tests/ui/test_native_signal_consumers.py::test_ordinary_cursor_interpolates_and_holds_nearest_across_gaps`。

## 2. 合同

### 2.1 一个取点入口

- 新建纯函数模块 `mf4_analyzer/ui/pg_canvas/cursor_sampling.py`（不 import Qt），提供：

  ```text
  read_at_x(times, values, measured_mask, x, *, policy) -> CursorSampleRead
  policy ∈ {"nearest_measured", "exact_measured", "interpolated"}
  CursorSampleRead(t, value, index, measured: bool, mode: "sample" | "interpolated" | "endpoint_hold" | "none")
  ```

  `measured_mask is None` 表示每个有限值都是测量点。时间轴不单调时先排序再查（与 `_interp_cursor_value` 现有行为一致），排序结果按 `(times, mask)` 身份缓存。缓存归 cursor 协作者，沿用 `_measured_sample_axes`，按 `_cursor_data_revision` 失效。
- 「是否测量点」只认 `_measured_rows` 掩码。`_sample_origins` 只用来取原始时间偏移，不再参与判断（`_register_measured_rows` 已保证两者同源）。
- 原生采样通道仍走 `query_native_cursor`，由协作者的 `_cursor_sample(channel_key, x, policy)` 统一转成 `CursorSampleRead`。
- 消费者全部改走 `_cursor_sample`：

  | 消费者 | policy |
  | --- | --- |
  | 吸附 `_snap_cursor_x` / `_nearest_cursor_sample` | `nearest_measured` |
  | 单游标读数与空心圆 `_collect_single_cursor` | D1：`nearest_measured` |
  | 键盘步进轴 `_sample_axis` / `_keyboard_sample_axis` | 共用同一个排序后的测量轴 |
  | 双游标差值 `_collect_dual_cursor_rows` / `_measured_dual_cursor_row` | D4：`interpolated`，并给出 `measured` 标记 |
  | 双游标 `≈` 与 A/B 空心圆 `_measured_at_x` | `exact_measured` |

- **机械护栏**：新增 `tests/ui/test_cursor_sampling_single_entry.py`，用 AST 扫描 `ui/pg_canvas/cursor.py`，禁止出现 `np.searchsorted` 和 `_interp_cursor_value` 调用（只允许在 `cursor_sampling.py` 里）。白名单从 0 起，只许保持为 0。

### 2.2 呈现

- 空心圆只画在 `measured=True` 的读数上。插值、端点保持、范围外都不画。
- `≈` 的含义统一为「显示值不是一个测量点」，共轴与普通通道相同。悬浮说明区分「插值」「端点保持」。
- 完整模式下的 Δt（测量点时间 − 竖线时间）推广到全部通道。

## 验证约定（适用于全部 Task）

- 只跑本 Task 的 owner 用例加护栏，不跑全量。全量只在 T6 合并验收跑一次，按 CLAUDE.md 两段串行执行，跑前跑后各记一次 `HEAD` 与脏文件范围。
- pg_canvas 护栏：`tests/ui/test_pg_canvas_backref_invariants.py`、`tests/ui/test_no_lambda_signal_connections.py`、`tests/ui/test_import_boundaries.py`、`tests/ui/test_pg_timedomain_canvas.py::TestViewRestoreSettlement`、`::TestDiscreteSettle`。
- 游标 owner 用例：`tests/ui/test_pg_timedomain_canvas.py -k "cursor or ring or snap or measured"`、`tests/ui/test_cursor_sample_step.py`、`tests/ui/test_pinned_cursor_interaction.py`、`tests/ui/test_pinned_cursor_architecture.py`、`tests/ui/test_native_signal_consumers.py`。
- 命令前缀：`TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest`。
- **既有红按 merge-base 认定**（F6）：一条红只有在 `29f1d601`（8.5.0）或本 plan 基线的 merge-base 上也红，才算既有。认定时用 `git worktree add --detach <dir> <rev>` 复跑那几条，venv 用绝对路径 `/Users/donghang/Downloads/data analyzer/.venv/bin/python`，并把复跑的 rev 写进证据。
- 每个新反例先在未修复代码上红一次，再修复。
- offscreen 结果不算视觉验收；空心圆位置与键盘手感在 Cocoa 真机验（T5）。

## T0 · 提交在途改动与只读探针

1. 把工作区的两处改动分成两个提交：「双游标 A/B 空心圆」与「quickref 导入行压缩」。只 stage 这几个文件，`CSER TTR/` 和 `2026-12-01-excel-open-performance-plan.md` 不碰。
2. 只读探针，结论写进本 plan 末尾的「探针结论」，不改产品代码：
   - Pin 在项目文件里存的是 x 还是读数（`ui/project_io.py`、`ui/chart_stack/pinning/`）。这决定 D5 是否成立。
   - 除表 2.1 外，还有哪些地方按 x 取时域通道值：`grep -rn "searchsorted\|_interp_cursor_value" mf4_analyzer/ui`，逐个判定是否属于游标语义（例如导出、标注、UltraView 的读数）。
   - 时域通道的 `tf` 是否可能非单调。确认 `_channel_is_monotonic` 的来源，以及游标路径今天在非单调数据上的行为（单写一个反例脚本）。

## T1 · 纯函数 `cursor_sampling.py`（§2.1）

- 实现 `read_at_x` 与 `CursorSampleRead`，带排序缓存键。
- 用例 `tests/ui/test_cursor_sampling.py`（纯 numpy，不起 Qt）：三种 policy × {普通、带掩码、全插值、非单调、空、全 NaN、越界左、越界右、等距取左、精确命中插值行}。
- `scripts/test_gate_routes.json` 加路由：`ui/pg_canvas/cursor_sampling.py` → 上述用例 + `test_cursor_sampling_single_entry.py`。
- 护栏：`tests/test_signal_no_gui_import.py` 不适用（模块不在 `signal/`），改由本用例 import 时断言 `PyQt5` 不在新模块的依赖里。

## T2 · 消费者迁移（行为不变的部分先走）

- 吸附、键盘步进轴、双游标 `≈`、A/B 空心圆改走 `_cursor_sample`。这一步**不改变任何读数**；现有用例必须原样通过，不许改断言。
- 删除 `_measured_at_x`、`_nearest_cursor_sample` 里的重复逻辑。`_sample_axis` 只保留缓存外壳。
- 落地 §2.1 的 AST 护栏。此时单游标读数和双游标差值两处还没迁，暂时列进白名单，T3 迁完后清零。

## T3 · 行为变更：单游标最近点（D1–D3）与双游标 `≈`（D4）

- 先写反例并确认在 T2 代码上为红：
  - F2 复现场景：慢通道读 t=4，圆在 4。
  - 越界：x 超出末端时读端点值、标 `≈`、不画圈。
  - 普通通道双游标 A 不在采样点时差值带 `≈`。
  - 共轴单游标：最近测量点跨过插值行。
- 迁移 `_collect_single_cursor`、`_collect_dual_cursor_rows` / `_measured_dual_cursor_row`，AST 白名单清零。
- Pin：`evaluate_single_cursor_sample` 随之改变。按 T0 的结论补一条用例：项目文件里的 Pin 重新求值后，读数等于新规则下的读数。
- 文案同步：quickref「单游标」「双游标」两行（各自 ≤ 160 字，`test_quickref` 看守）、时域指南、使用说明 changelog（D5 的读数变化要写明）。如果 UI 交互有增删，跑 `/update-hints`。
- 护栏另加 `tests/test_help_content.py`、`tests/ui/test_quickref.py`。

## T4 · 既有红分诊（F7）

每条先按「验证约定」确认是否为既有红，再归类为「测试漂移」或「产品回归」。产品回归优先修。分诊结论追加到 `docs/analyzer/reviews/2026-08-15-post-v8-batch-review.md` §6 的既有红台账，每条写明认定用的 rev。

| 用例 | 现象（12-05 读数） | 初判 | 处理 |
| --- | --- | --- | --- |
| `test_pg_timedomain_canvas.py::…HotPathContract::test_real_horizontal_pixel_wheel_does_not_change_y` | `TypeError: pytest.approx() does not support nested data structures` | 测试漂移（pytest 9 不再支持嵌套 approx） | 改成逐元素 approx。断言内容不变 |
| `…SelectionDelta::test_subplot_zero_active_requires_structural_reset_without_mutation[1/2]` | 同上 | 同上 | 同上 |
| `…TestInkBudget::test_quality_status_explanation_order_matches_decision_order` | teardown 报错：`'QualityManager' object has no attribute '_density_status'`，但方法在 `quality.py:1189` | 疑为 monkeypatch 撤销与 `_CanvasBackref` 代理之间的 teardown 交互，不是方法缺失 | 先查 fixture 与 monkeypatch 目标。Ink 判据属于护栏，修测试时不许改判据 |
| `…TestPresentationPaintAcknowledgement::test_acknowledges_once_after_a_completed_final_restore` | teardown 报错：缺 `settle_after_discrete_render`，方法在 `quality.py:878` | 同上 | 同上。离散结算是 CLAUDE.md 钉住的合同，确认产品路径 `canvas.py:2547` 不受影响 |
| `tests/ui/test_hint_nudges.py::test_view_compact_tabs_ranks_between_coaxis_custom_action_and_batch_export` | 第 25 位应为 `batch.recent_files`，实为 `file.import_status_cancel`；结果多出 7 项 | 提示新增后排序合同没跟上 | 用 `git log -S` 找到改变排序的提交，再决定改优先级还是改期望 |
| `tests/test_import_resource_preflight.py::test_sniff_reads_bounded_bytes_even_for_long_line[_decode_lines-262144]` | `read(limit + 1)`，测试只许 `≤ limit`（`176cd5f3`，12-02） | 「多读 1 字节判断截断」是常见写法，测试上限少了 1 | 确认 `_decode_lines` 的截断判定确实依赖这 1 字节，再改测试上限或改实现，二选一并写明理由 |
| `scripts/select_test_gate.py` | `format_ledger` 处 `KeyError: 'kind'` | 工具回归 | 修好，并给 `tests/test_test_gate_selection.py` 补一条覆盖 `format_ledger` 的用例 |

## T5 · 真机验收（补步进 plan 的 T5 + 本 plan）

Cocoa 真机，脚本驱动，不交人工清单。截图与读数写进 `docs/analyzer/verify/2026-12-05-cursor-sampling-acceptance.md`：

1. 子图与叠加两种模式，各用一个 MF4 共轴文件（含插值行）和一个两路不同采样率的 CSV：悬停到两个测量点之间，确认竖线、各通道空心圆都落在最近测量点上，慢通道不再出现右邻偏移（F2）。
2. 双游标点 A、B：A/B 上的空心圆位置正确；普通通道不在采样点时差值带 `≈`。
3. 键盘：用 `QTest.keyClick` 发 →×3、↑、→，读出 x 并与原始点序列比对；走出右边界时视图平移、各子图联动。
4. 指针在图上、焦点在通道树时按 ↓，现象符合步进 plan 的 D6。
5. hover 热路径：重跑步进 plan 探针的「24 通道叠加，每通道 15 万点，悬停分发 p95」。新数字不得劣于 1.96 ms 的 10% 以上。

## T6 · 合并验收

- 两段串行全量各跑一次：先 `--ignore=tests/acquisition_ui`，再单独跑该目录。
- 结果对照 T4 更新后的既有红台账。台账外的红算本轮。

执行记录：按用户指示在约 90% 停止主体全量，T6 记 **UNVERIFIED**。采集 UI 和已通过的定向检查，以及 Qt 样式切换热点和各阶段耗时，见[测试记录](../verify/2026-12-05-cursor-sampling-test-record.md)。

## T7 · 杂项

- `requirements.txt` 的 `wrapt<2` 补一行注释，写明是哪个依赖在 wrapt 2 下出什么问题（F8）。查不到依据就删掉这条钉版，重跑 asammdf / BLF 的 owner 用例确认。
- 写一条 lessons-learned（`owners: [codex, claude]`），在 `INDEX.md` 登记：「同一语义（游标取点）按需各写一份，规则漂移后出现可见错位」。Rule 指向 §2.1 的 AST 护栏，checks 写护栏的 pytest 命令。

## 风险

- **读数变化被当成回归**：D1 会改变非吸附通道的显示值和 Pin 读数。T3 的 changelog 与 quickref 必须写明；T0 要先确认 Pin 是否只存 x。
- **hover 热路径**：统一入口增加了一层分派。T5 第 5 项守住。
- **teardown 类红牵扯 `_CanvasBackref`**：T4 只修测试或 fixture。如果发现需要改代理机制，先停下来另开 spec，不在本 plan 里顺手改。

## 探针结论

- 在途提交：`9177cae2`（导入速查）、`0362137a`（双游标空心圆）；相关测试 44 项通过。
- Pin 项目状态由 `project_io._remap_pinned_cursors` 透传并重映射；`pinned_cursor_state._intent_to_dict` 写入 x 或 A/B、绑定与展示意图。恢复时 `PinSampleEvaluator.evaluate_intent` 调用画布取值并带上数据版本。D5 成立。
- 时域取值搜索：`cursor.py` 的吸附、单/双读数、A/B 圆均在本轮；`cursor_keyboard.py` 用已准备的时轴做有方向的索引步进；`time_xaxis.py` 是原生采样查询，仍由其处理缺口和重复时间。其余命中是 `plot_risk.py` 的风险窗口切片、`sample_points.py` 的显示裁剪、`measured_points.py` 的来源行重映射，以及 `canvases.py` 兼容导出。Pin 通过采样适配器复用画布读数；未发现标注、导出或其他面板中需要迁移的独立时域取点调用。
- 画布接收非单调轴。主曲线和 companion 都在 `overlay_axes.py` 创建数据并登记单调性，渲染器以此选择快路径。未修改产品的探针以 `[0, 4, 2, 6]` 作轴，确认画布保留该顺序且标记非单调。x=3 时旧吸附得到 (2, 20)，旧单读数得到 60，旧差值插值函数得到 30。探针位于 `.state/cursor-sampling/probe_nonmonotonic.py`。
