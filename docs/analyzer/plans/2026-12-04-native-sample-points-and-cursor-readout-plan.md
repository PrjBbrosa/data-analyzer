# 多采样率 MF4：采样点显示与游标读数精简 Plan

日期：2026-12-04。合同见 [Spec](../specs/2026-12-04-native-sample-points-and-cursor-readout-spec.md)，下文的 §x 都指 Spec 章节。基线：`main@8bf655d3`。

执行顺序：T4（修 bug，独立且最小）→ T0（探针）→ T1 → T2 → T3 → T5 → T6 → T7。T4 不依赖 T0，可以先合；T2 及之后都以 T0 的结论为准。

## 验证约定（适用于全部 Task）

- 默认只跑本 Task 的 owner 用例加下列护栏，不跑全量；全量只在 T7 合并验收时跑一次，按 CLAUDE.md 的两段串行规则执行。
- 改 `ui/pg_canvas/` 时的护栏：`tests/ui/test_pg_canvas_backref_invariants.py`、`tests/ui/test_no_lambda_signal_connections.py`、`tests/ui/test_import_boundaries.py`、`tests/ui/test_pg_timedomain_canvas.py::TestInkBudget`、`::TestViewRestoreSettlement`、`::TestDiscreteSettle`。
- 改 `ui/main_window/` 时另加 `tests/ui/test_main_window_state_ownership.py`。
- 命令前缀统一为 `TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest`。
- `scripts/select_test_gate.py` 当前在 `format_ledger` 处 `KeyError: 'kind'`，没修好之前按本节手工选测。
- 每个新反例都要先在未修复代码上红一次，再修复。
- offscreen 结果不算视觉或性能验收（CLAUDE.md「验真机渲染」）。

## T4 · 单游标标记生命周期（Spec §6，P2）

**改动**：在 `ui/pg_canvas/cursor.py` 新增私有 `_retire_single_cursor_markers()`，内部调用 `_hide_native_sample_markers()`，由以下五处调用：
- `set_dual_cursor_mode`（开、关两个分支）；
- `set_cursor_visible(False)`；
- `reset_cursor_state`；
- `restore_placement`（含空载荷分支）；
- `hide_live_cursor_items`。

不改 A/B 保存逻辑。

**owner 用例**：`tests/ui/test_native_signal_consumers.py` 新增一组参数化用例。用原生文件 hover 出单游标标记，再分别走五个入口，断言每个标记 `isVisible() is False` 且数据为空。另加一条：模式切换前后 `snapshot_placement()` 不变。

**护栏**：pg_canvas 组。

**完成条件**：先把 Codex 复现的「切双游标仍可见」写成反例，确认它在修复前为红。其余四个入口如果修复前就是绿，在提交说明里写明「源码可见但实际已被其他路径清理」，并保留用例。

## T0 · 只读探针（Spec §4.1、§7）

产出 `docs/analyzer/verify/2026-12-04-native-sample-points-probe.md`，不改产品代码。

1. **NaN 与 symbol**：`PlotDataItem.setData(x, y, connect="finite", symbol="o")` 在 y 含 NaN 时，pyqtgraph 是跳过该点，还是报警告/画到原点？如果不跳过，T2 改为按有限掩码另给 `symbolBrush` 列表，或者把 NaN 位置的 symbol 设为空。
2. **包络稀疏路径**：确认 `positions_envelope` 在 `n_vis <= 2 * pixel_width` 时原样返回切片（`small_visible` 分支）。这只是佐证；T2 无论结论如何都绕开包络。
3. **真机成本**（Cocoa，dpr 2.0）：用 `scripts/probe_aa_ink_budget.py` 的做法新写 `scripts/probe_sample_points.py`，测 1 / 8 / 24 通道 × 每通道 250 / 1000 / 2000 点，比较「实线 / 点 + 虚线」的单帧 paint 时间和拖动帧时间。据此确认或修正 §4.1 的 8 / 6 px 与 2000 点上限，结果回写 Spec §4.1。
4. **视觉区分**：真机截图对比点线模式原始曲线和滤波 companion 虚线，判断是否需要改用 DotLine（§4.2）。

**验证**：纯测量 Task，不需要跑 pytest。产出是测量文档、截图和脚本。

## T1 · 启用判定与契约（Spec §3）

**改动**：
- 新建 `mf4_analyzer/ui/sample_point_policy.py`：`SAMPLE_POINT_SOURCES` 与 `sample_points_supported(file_data)`；不依赖 Qt。
- `window.py` 构建原生行处（`appearance_meta["native_query"] = binding` 附近）写入 `appearance_meta["sample_points"] = sample_points_supported(fd)`。滤波 companion 行不写这个字段。

**owner 用例**：新建 `tests/test_sample_point_policy.py`。
- `source_kind/layout` 为 `mdf/native` 时为 True。
- legacy MF4（无 native layout）、BLF、CSV、WWT 的 FileData，以及缺失 metadata 时都为 False。
- 断言该模块不 import PyQt5。

另在 `tests/ui/test_native_signal_consumers.py` 断言：原生 MF4 原始行带 `sample_points=True`；companion 行与非原生行没有这个键，或其值为 False。

**护栏**：`test_main_window_state_ownership.py`；`test_import_boundaries.py`（新模块放在 `ui/` 层，不被 `ui_kit` 引用）。

## T2 · 点线层与渲染器接入（Spec §4、§7）

**改动**：
- 新建 `ui/pg_canvas/sample_points.py`：`SamplePointLayer`（普通对象，不继承 `_CanvasBackref`）。
  - 持有每个通道的模式状态和滞回。
  - `decide(ck, binding, xlim, width_px) -> bool`：用 `searchsorted` 求 `N_vis`。
  - `raw_slice(binding, xlim)`：返回带左右各 1 条 halo 的原始切片和有限点掩码。
  - `forget(ck)` / `clear()`。
- 画布 `__init__` 创建 `self._sample_points`。通道移除、画布重建、`plot_channels` 重绑时调用 `forget` / `clear`，挂在现有的同类清理点上，例如 `_line_ink_state` 被清的位置。
- `renderer._refresh_visible_data`，对 `sample_points=True` 且开关打开的行：
  1. 在光栅快路径判断**之前**调用 `decide`。点线模式下跳过快路径，并 `deactivate_channel`。
  2. 在 `range_key` 末尾追加模式位。
  3. 点线模式下用 `raw_slice` 代替 `positions_envelope`，ink 照常测量。
  4. `setData(..., connect="finite")` 并设置 symbol（按 T0 结论处理 NaN）。
  5. 退出点线模式时 `setSymbol(None)`。现有单点 `point_marker` 分支优先，行为不变。
- `_raster_backend_eligible(ck)`：处于点线模式时返回 False。

**owner 用例**：在 `tests/ui/test_pg_timedomain_canvas.py` 新增 `TestSamplePointLayer`。
- 放大前是实线、无 symbol；放大后有 symbol，且 symbol 坐标逐一等于原始记录。
- 包络会降桶的构造下仍只出现记录点。
- 失效段与复位处：无跨线、无点。
- 两个通道不同采样率时各自独立切换。
- 滞回：在 7 px 附近来回缩放不切换。
- 回到全览后 setData 坐标与改动前路径一致。
- 点线模式下 `_raster_backend_eligible` 为 False，且无 dense raster 条目。
- `range_key` 随模式变化。
- View 恢复期间 `_refresh_visible_data` 仍恰好调用 1 次（复用 `TestViewRestoreSettlement` 的计数手法）。

**护栏**：pg_canvas 组全部。`test_pg_canvas_backref_invariants.py` 必须不改仍绿；如果红了，说明状态写到了宿主，改代码，不改白名单。

## T3 · 线型、开关与兼容回归（Spec §4.2、C1）

**改动**：
- 进出点线模式只经 `_dense_raster.native_pen_for / set_native_pen_style` 改线型，并记住原线型以便恢复。companion 虚线逻辑（`canvas.py` 中 `want_dash`）不动。
- 开关「显示采样点（放大时）」：在现有入口里选一个落位，放哪里写进提交说明。QSettings 键名为 `time_domain/sample_points`，默认 True。切换时只让点线状态和 range_key 失效，然后走一次常规刷新。

**owner 用例**：
- `TestSamplePointLayer` 补充：退出后 pen 的 style、width、color 与进入前完全一致；companion 的 pen 不受影响；开关关闭后与改动前路径逐项一致。
- 兼容回归（C1）：legacy MF4、CSV、BLF（若有合成夹具）和 Custom-X 视图，都放大到同样的稀疏程度，断言无 symbol、pen 未变。
- `tests/ui/test_qsettings_isolation.py` 不改仍绿；新键不得读写开发机的真实偏好。

**护栏**：pg_canvas 组；QSS border lint（`tests/ui_kit/test_qss_border_shorthand.py`，仅在开关控件涉及样式时）。

## T5 · 单游标读数精简与吸附（Spec §5）

**改动**：
- `time_xaxis.py`：`NativeCursorReading` 保留结构化字段。`text` 只在 `none` / `multiple` 时承载说明，`sample` 状态不再拼整句。
- `cursor.py::_native_single_cursor_row`：`diagnostic` 只在无值或 multiple 时赋值；填好 `sample_time`、`sample_delta_s`、`record_indices`。HTML 不再追加灰色整句。
- `ui/chart_stack/cursor_display.py`：
  - mini / 数值模式：`≈` 前缀，tooltip 显示 Δt；
  - 完整模式：多一行 `记录 #n · 时间 · Δt`；
  - multiple 显示 `×N`。
- 吸附：原生 TIME_MODE 下，`_handle_cursor_mouse_move` 先确定目标通道（子图取所在行；叠加模式用 `_select_overlay_channel_from_scene_pos`），把 x 换成该通道最近有效记录的时间，再画线、出读数。非原生和 Custom-X 不走这条路。
- 单游标标记改为通道色空心圆环（Spec §5.3）。

**owner 用例**：
- `tests/ui/test_native_signal_consumers.py`：
  - 读数行数等于通道数，没有重复的「状态」行；
  - 「≈」只出现在非目标通道；
  - 完整模式含记录号、采样时间、Δt；
  - 「无数据」与 multiple（重复时间）照常显示；
  - 吸附后游标线 x 等于目标通道的记录时间；
  - legacy 行读数不变。
- `tests/ui/test_cursor_pill_formatting.py` 与 `tests/ui/test_cursor_display_settings.py`：mini / full 投影快照。

**护栏**：pg_canvas 组；`chart_stack` 改动另跑 `tests/ui/test_chart_stack.py` 中与游标 pill 相关的用例（用 `-k cursor` 选，不跑整个 `tests/ui`）。

## T6 · 发现性与文档

- 执行 `/update-hints`，同步 `ui/hints.py` 与 `ui/quickref.py`：
  - 时域条目补充「多采样率 MF4 放大后显示采样点，可在 X 关闭」；
  - 游标条目补充「≈ 表示最近记录与游标时间不同」，并去掉过时描述。
- 用户指南只在描述多采样率的段落补一句，不升版本号。升版是发版流程的事。
- **验证**：`tests/test_help_content.py`、`tests/ui/test_hints.py`、`tests/ui/test_quickref.py`。不涉及运行时逻辑，不需要跑画布用例。

## T7 · 真机与合并验收（Spec A1–A6、R1、R2）

1. Cocoa 真机：用匿名多采样率 MF4（至少两个通道且采样率不同，包含失效段）。按 A1–A6 截图，保存到 `docs/analyzer/verify/`。
2. 性能：用 `scripts/benchmark_timedomain_interaction.py --assert-standards` 和 T0 的探针脚本，在 24 通道下跑全览与 160 ms 窗口的拖动；对照 `docs/analyzer/specs/2026-07-26-plot-performance-standards.md`。**不放宽上限**。超标就回到 T0 下调阈值。
3. Windows Lite：同一组操作，单独记录结果。冻结包构建按当次实际版本填写。
4. 全量门禁：一次，两段串行，跑前跑后记录 `HEAD` 与脏文件范围。遇到红先对照 `docs/analyzer/reviews/2026-08-15-post-v8-batch-review.md` §6 的既有红清单。
5. 把实施记录回写到本 Plan 末尾。没做的项写明 UNVERIFIED，不写「通过」。

## 实施记录（2026-12-04，Claude，基线 `main@8bf655d3`，工作区未提交）

验证结论采样的是**工作区态**。期间另一会话在同一工作区提交了 `86c38246`（MF4 共享轴对齐 spec/plan），并改着 `io/loader.py` 等文件，与本计划无交集。

| Task | 结果 | 证据 |
| --- | --- | --- |
| T4 | 完成。`cursor.py::_retire_single_cursor_markers()` 接在五个入口。修复前 8 个参数化反例**全部为红**：五个入口都确实漏了，不只双游标切换 | `test_native_signal_consumers.py::test_single_cursor_sample_markers_retire_on_every_exit` 及 `test_dual_mode_flip_keeps_placement_and_drops_sample_markers` |
| T0 | 完成。NaN 点不绘制；全 NaN 时 pyqtgraph 发 RuntimeWarning，此时不设 symbol。8 / 6 px 与 2000 点按真机测量确认，已回写 Spec §4.1；保持 DashLine | [T0 探针](../verify/2026-12-04-native-sample-points-probe.md) |
| T1 | 完成。`ui/sample_point_policy.py`；`window.py` 只给原始行写 `sample_points`，并且**额外排除 Custom-X**（`applied_x.mode != CHANNEL_MODE`）。去掉这道门禁时，反例测试为红 | `tests/test_sample_point_policy.py`；`test_sample_point_flag_marks_only_native_raw_rows`、`test_custom_x_native_rows_never_draw_sample_points` |
| T2 | 完成。`pg_canvas/sample_points.py::SamplePointLayer`。复位处时间回退，所以注册时按单调段一次性建索引，每帧只在段内二分。偏离计划两处：① 间距按**实际视野**判定，切片取显示缓冲窗口，否则缓冲区多出的记录会压低间距；② 非延迟构建的首帧走 bind 包络，不经 `_refresh_visible_data`，为此加了 `_settle_sample_points_after_bind`，预检到有通道要出点才补一次刷新（密集或非原生图表零额外刷新，有用例看守） | `test_pg_timedomain_canvas.py::TestSamplePointLayer`（16 条） |
| T3 | 完成。开关放在时域工具栏「游标显示设置」浮层新增的「曲线」组，单独存 `time_domain/sample_points`，不并入 `CursorDisplayOptions` 的 JSON；主、副两个时域画布共用一个开关。pen 只经 `set_native_pen_style` 改，原线型由图层保存 | `test_cursor_display_settings.py` 末两条；`TestSamplePointLayer` 的 T3 组；C1 覆盖 native-blf / legacy 表格行 / 纯元组 / Custom-X |
| T5 | 完成，一处偏离 Spec：pill 有既定合同「读数不弹出 tooltip」，所以「悬停 ≈ 看 Δt」不可见，Δt 改由完整模式的小字行承载（mini 只显示 ≈）。真机截图发现并修了三处：小字行原先挤在数值格里逐词折行，改为横跨整行；精确命中时不再显示 `Δt +0 ms`；×N 的逐条清单也改为整行小字。吸附没有复用 `_select_overlay_channel_from_scene_pos`（每曲线映射约 3000 点，在 33 ms 的悬停路径上太贵），改为每个候选通道只映射它的最近记录点；叠加模式沿用同一个 pick 半径。单游标 Pin 经 `data_x_from_viewport_pos` 拿到的也是吸附后的 x | `test_native_signal_consumers.py` 的 T5 组 |
| T6 | 完成。经用户确认，`hints.py` 新增 `time.sample_points` / `time.cursor_near`；`quickref.py` 改「时域」「单游标」「游标显示设置」三行；使用说明在多采样率段落补了一句 | `test_hints.py` / `test_quickref.py` / `test_quickref_panel.py` 绿 |
| T7.1 | Cocoa 真机截图 A1、A2、A4、A5、A6 已做（匿名合成 MF4，含失效段与时钟复位，走产品取数路径）。A3「重启后保持」由 QSettings 往返用例覆盖，没有做真机重启截图 | [截图目录](../verify/2026-12-04-native-sample-points/)；`scripts/capture_sample_points_acceptance.py` |
| T7.2 | 产品路径真机（Cocoa，dpr 2.0，1600×950，subplot，160 ms 窗口拖动）：24 通道全部进入点线模式、3066 个点时拖动 p95 为 22.4 ms，关闭时为 21.9 ms。`benchmark_timedomain_interaction.py --assert-standards` 失败：`pan_settle` 243–246 ms，上限 150 ms。**在未改动的基线代码上两次同样失败**（243.2 / 246.2 ms），属既有红，不是本次引入，未放宽上限 | `verify/.../t7-product-cocoa.json` |
| T7.3 | **UNVERIFIED**：Windows Lite 没有做 | — |
| T7.4 | **UNVERIFIED**：全量第一段跑到 64% 时撞上 60 分钟硬上限被中止，第二段（acquisition_ui）没跑；运行期间 HEAD 也从 `8bf655d3` 变成了 `86c38246`。已跑部分的 10 条红在干净的 `HEAD` worktree 上同样全红，属既有红 | `.state/test-runs/20261203T184545-pid52256/` |

聚焦验证（工作区态，offscreen）：`test_pg_timedomain_canvas.py` + `test_pg_line_canvas.py` 整文件 697 条通过，1 条红；游标、Pin 和 `test_chart_stack.py` 1418 条通过；pg_canvas 护栏组、状态所有权棘轮、QSettings 隔离全绿。那 1 条红是 `TestDiscreteSettle::test_view_restore_with_cheap_memo_lands_aa_on_the_first_frame`，在基线上单独跑也是确定性红，属既有问题。
