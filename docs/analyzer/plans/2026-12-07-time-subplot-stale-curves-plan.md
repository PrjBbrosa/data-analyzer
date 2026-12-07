# 时域分屏残图修复执行计划

2026-12-07 · T0–T2 已执行，T3 部分待验证（见文末执行记录） · 基线 `main@72d794b8` · [行为规格与复现证据](../specs/2026-12-07-time-subplot-stale-curves-spec.md)

目标是在时域画布内消除重复占行，并保证清理中断后能恢复。先用正常操作锁定故障，再验证损坏布局的恢复。所有勾选都代表后续实施工作。

## T0　固定两个失败入口（D1、D3）

- [x] 记录当前 HEAD、工作区和 Qt、pyqtgraph 版本。复核 `TimeDomainCanvasPG` 的布局创建、复用和清理路径。使用项目现有 Qt fixture 隔离 QSettings，测试控件交给 qtbot，临时文件放在 tmp_path。
- [x] 在 `tests/ui/test_pg_timedomain_canvas.py` 复用 `TestTimeDomainCanvasPGSelectionDelta` 的数据行与现有 placeholder 用例。先绘制有效行 A 和占位行 P，再分别尝试 A、A+B、B+C。保证复用测试中的 A 使用同一组数组和渲染上下文。记录返回值、布局占格、原句柄和场景对象，验证拒绝复用前无局部修改。
- [x] 在 `tests/ui/test_session_reset_on_last_close.py` 增加 MainWindow 回归，按下列顺序运行。现有会话 fixture 不适用时，沿用 `test_timedomain_mode_switch_empty_frame.py` 的加载和等待方式。禁止手工往主窗口场景塞旧图来替代复现。

### 主窗口最小复现

1. 第一份 CSV 用 `np.linspace(0, 1, 1000)` 作为 time，含 torque、angle、speed 三列，信号可复用现有 `_three_channel_csv` 的生成方式。第二份 CSV 用 `2000 + np.arange(1000) / 20` 作为 time，A、B 分别为 time 和 time + 1。加载后等待导入完成，确认两来源都已挂入当前 View。
2. 选分屏、默认时间横轴。通过 `inspector.top.set_range_from_span(0.1, 0.7)` 限定时段。勾选第一份的 torque 和第二份的 A。断言生成一行有效数据和一行 `empty_after_time_range` 占位。先验证前提，防止测试悄悄走到其他路径。
3. 一次将勾选集合替换为第一份的 angle、speed。走 Navigator 和 `_ch_changed`，若控件已发出信号则只消费一次。中间不经过全不选。验证两个有效子图、无多余占位、无重复单元格。
4. 全不选，观察清理。关闭指定时段，勾选第一份的 torque、speed、angle，再切到仅第二份的 A。核对可见曲线身份、数据区间和底轴，尤其检查原 0–1 s 曲线是否仍在。
5. 新建空 View，确认全局文件仍在且该 View 没有曲线。再通过 `close_project(already_confirmed=True)` 验证确认后的项目关闭事务。检查文件数、场景和布局，排空事件并等待既有延迟回调后复查。重新导入第一份并再次清空。

**T0 判定**　先在基线上捕获占位转普通分屏错误复用，以及全不选、换源或关闭后残图。分开断言早期占格错误和后续残图，避免第一处失败遮住后面的证据。记录 Qt 警告和清理异常，不依赖特定内存地址或固定残留条数。仅运行新增用例，保留失败证据。

## T1　限制分屏增量复用（D1、D4）

- [x] 修改 `mf4_analyzer/ui/pg_canvas/canvas.py`。检查 `_record_selection_model`、`try_apply_selection_delta` 和 `_try_apply_subplot_selection_delta`。优先从现有布局句柄识别占位，在通用 visibility-only 回退之前做出决定。对传入行在丢失 meta 或按键合并前识别占位。普通空选择的既有返回原因保持兼容。
- [x] 新旧任一布局含占位，返回 `applied=False` 和明确原因。现有 MainWindow 对新结果的 `has_placeholder` 检查可继续作为入口保护。直接调用画布也必须安全。追加前检查实际行与保留句柄的对应关系，包括隐藏行。发现不一致时先退出，复用现有完整重建入口。若必须保存复用资格，由画布初始化、记录和清空，禁止在 MainWindow 再存副本。
- [x] 补首行、中间、末行占位、多个占位、仅占位、占位变有效、同名不同来源及 Custom X 缺列后移除的用例。普通分屏隐藏、恢复和尾部追加断言原 PlotItem、ViewBox 的对象身份。确认重建时范围恢复和最终结算只发生一次。

**T1 门槛**　T0 两组转绿，正常路径不进入异常恢复。运行下列命令。后文命令使用同一项目环境。

```bash
export TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=.
.venv/bin/python -m pytest -q \
  tests/ui/test_pg_timedomain_canvas.py::TestTimeDomainCanvasPGSelectionDelta \
  tests/ui/test_pg_timedomain_canvas.py::test_subplot_placeholder_keeps_empty_row_out_of_channel_data \
  tests/ui/test_pg_multifile_samename_curves.py::TestMultiFileSameNameCurvesSurvive \
  tests/ui/test_main_window_smoke.py::test_custom_xaxis_slots_keep_workspace_order_and_overlay_skips_placeholders \
  tests/ui/test_session_reset_on_last_close.py
```

## T2　清理失败时恢复可用布局（D2、D3）

- [x] 先在画布测试中让真实布局成功移除第一项后中断，覆盖重复占格对应的 KeyError 和找不到布局项的 ValueError。另测清理返回后仍有残项、无关异常和恢复自身失败。此组测试独立于 T1，保证即使正常复现已被阻断也能验证恢复。
- [x] 收窄 `TimeDomainCanvasPG.clear` 在 `_glw.clear()` 周围的异常处理。仅针对可辨认的布局错位恢复，结合异常位置、布局状态和残项判断，禁止吞掉任意 KeyError、ValueError 或 RuntimeError。异常路径记录一次带堆栈的诊断。恢复失败时保留原异常链，阻止继续绘制。
- [x] 首选在原 `_WheelDeltaGraphicsLayoutWidget` 中替换损坏的中央 GraphicsLayout。先用最小探针验证旧中央项及其子图离场、旧引用可释放。pyqtgraph 0.14.0 构造时把 `addPlot`、`addItem`、`removeItem`、`clear` 等方法绑定到原 `ci`。替换时同步中央项、`ci` 和原布局的全部代理，恢复 2 px 边距与间距，验证安装过程中触发的 resize 不会访问旧句柄。必要时只在 `mf4_analyzer/ui/pg_canvas/viewbox.py` 的该控件内封装。避免直接篡改 pyqtgraph 的 rows/items 字典。
- [x] 保留现有定时器代次、辅助轴、栅格、标签与游标清理顺序。验证旧布局脱离后，空提示添加与移除、再次分屏绘制、切到叠加、滚轮缩放、再次 clear 和 full_reset 均作用于当前布局。确认旧代回调不会恢复旧图或引用已销毁的 Qt 对象。

**T2 门槛**　故障注入时恢复一次且可观测，正常路径零恢复。未知异常及恢复失败可由测试捕获。运行新增恢复用例，并复跑受清理改动影响的 T0 主窗口序列及下列边界。

```bash
.venv/bin/python -m pytest -q \
  tests/ui/test_pg_timedomain_canvas.py::TestOverlayAuxViewBoxTeardown \
  tests/ui/test_pg_timedomain_canvas.py::TestViewRestoreSettlement \
  tests/ui/test_pg_timedomain_canvas.py::TestDiscreteSettle \
  tests/ui/test_timedomain_mode_switch_empty_frame.py \
  tests/ui/test_wwt_initial_view_contract.py::test_wwt_restore_keeps_progress_writes_outside_suppressed_canvas \
  tests/ui/test_pg_canvas_backref_invariants.py
.venv/bin/python -m pytest -q tests/ui/test_pg_timedomain_canvas.py -k 'paint_timer or frame_paint_backstop'
```

## T3　验收与交付（D1–D4）

- [x] 自动化逐步比较勾选集合、复合来源键、PlotItem 归属、场景中的有效可见 PlotDataItem 和实际 X 数据。对全清场景还要验证旧对象已离场，隐藏行也已移除。用固定画布尺寸和高对比曲线比对绘图区像素，排除背景、网格与空提示。保留一次重复循环后的结果，检测旧行累积。
- [x] 补关单个来源、关最后来源和比较窗格隔离检查。以两窗格不同来源及范围为前提，清空一侧后核对另一侧的曲线与范围。复核独立记录绑定在普通勾选为空时仍能合法显示。针对新增用例运行对应节点。
- [ ] 在 macOS Cocoa 前台运行 T0，记录全不选、切换 View、关项目、再导入的实际画面。用修复提交新构建的 Windows EXE 重走同一序列，记录提交、包型、版本和结果。若取得照片对应的输入，另按用户操作复测，记录首次异常之前是否出现占位行。若无占位仍复现，单列触发条件和证据，保留待查项。
- [x] 检查 `git diff --check`、变更范围和 lesson 状态。按平台分别报告结果、缺口和异常恢复次数。仅涉及画布时以上述聚焦门槛为准。若实施确实改动 MainWindow 状态，再运行 `tests/ui/test_main_window_state_ownership.py`。文档起草只校验引用、步骤一致性和差异格式，无运行时改动。

完成条件为正常复现路径无残图、故障路径可再次绘制、普通增量复用与窗格隔离通过。前台与原文件证据缺失时按规格列为待验证，不以现有旧 EXE 或 offscreen 代替。

## 执行记录（2026-12-07）

基线 `main@72d794b8`，pyqtgraph 0.14.0 / Qt 5.15.14，macOS。证据在 `.state/test-runs/2026-12-07-stale-curves/`
与 `.state/stale-curves-cocoa/`（本地，不入库）。

- **T0**　主窗口序列 `test_subplot_placeholder_selection_does_not_leave_stale_rows` 与画布用例
  `TestSubplotPlaceholderReuseGate` 在基线上分别失败（主窗口 12 项分步断言：第 3 步 3 个可见 PlotItem
  + `Cell (1, 0) already taken`，之后全不选、换源、新 View、关项目、再导入后均残留 0.1–0.7 s 与
  2000 s 曲线；画布 12/15 失败，3 条护栏型用例在基线即通过）。
- **T1**　`canvas.py` 新增 `_subplot_placeholder_gate`（`subplot-placeholder-layout` /
  `subplot-placeholder-rows`，在任何修改前判定；空请求保持 `subplot-empty-selection-reset`）与
  `_subplot_layout_matches_retained`（`subplot-layout-mismatch`）；`_selection_rows` 保留
  `placeholder` 标记。未改 MainWindow，未新增 MainWindow 状态。T1 门槛 65 passed。
- **T2**　`clear()` 不再 `except Exception: pass`：只认 `GraphicsLayout.removeItem/itemIndex` 内的
  `KeyError`/`ValueError` 或清理后残项，经 `_WheelDeltaGraphicsLayoutWidget.replace_central_layout()`
  恢复一次并记带堆栈 warning、计 `_layout_recovery_count`；无关异常与恢复失败上抛（保留原因链）。
  记录后清 traceback 帧局部变量，旧布局可被回收。`TestLayoutClearRecovery` 8 条在基线全红、修复后全绿；
  T2 门槛 43 + 3 passed。
- **T3**　新增窗格隔离/关单个来源/关最后来源用例与三轮循环用例（含绘图区彩色像素计数）；
  `test_wwt_record_only_plot.py`、`test_time_curve_bindings.py`、`test_session_reset_on_last_close.py`
  49 passed；画布 owner 路由（`select_test_gate.py`）经 `run_test_gate.py` 1361 passed / 1 skipped，
  状态 PASS。`git diff --check` 干净。lesson：
  `docs/lessons-learned/time-subplot-placeholder-reuse-and-layout-clear.md`。
- **Cocoa 前台**　同序列在 Cocoa 平台运行：基线关项目后场景仍有 2 条曲线、绘图区 4771 个彩色像素，
  画面与用户照片 2 一致；修复版全不选 / 新 View / 关项目 / 再清空均为 0 曲线、0 彩色像素，恢复次数 0。
  本机终端没有屏幕录制权限，`screencapture` 与 `QScreen.grabWindow` 取不到窗口内容，像素证据来自
  Cocoa 平台下的控件 `grab()`，**不是**合成器级截屏。
- **复核补充**　分组分屏 + 占位行在基线上走通用 visibility-only 路径（`applied=True`，占位行留在屏上，无 Qt
  警告），补 `test_axis_group_layout_with_placeholder_skips_visibility_only_path`（基线红、修复后绿）。
  另跑视图切换集成、热路径性能、主窗口 smoke、拖入通道、致密位图：223 passed / 1 skipped（gate PASS）。
- **待验证**　Windows 新构建 EXE 同序列；用户原文件与原操作顺序（含首次异常前是否出现占位行）。
  未跑全量（非四种情况之一）。
