# 每屏张数与曲线标注外观实施计划

2026-12-20 · [规格](../specs/2026-12-20-rows-per-screen-and-quiet-remarks-spec.md) · [首轮外观原型](../ui-prototypes/2026-12-20-annotation-quiet-labels.html)

**B 方案已实现并完成定向复测。** Windows 偶发长帧原因仍未确定，结果以 [验证记录](../verify/2026-12-20-rows-per-screen-and-quiet-remarks.md) 为准。任务 0–8 记录首轮基线，任务 9–12 落实首轮复审，任务 13 覆盖实际操作中发现的边界情况。模块相对 mf4_analyzer/ui/，测试相对 tests/ui/。

| 任务 | 规格 | 依赖 | 主要文件 |
|---|---|---|---|
| 0 固定基线 | — | — | — |
| 1 张数计算 | §1.2 | 0 | `pg_canvas/subplot_viewport.py` |
| 2 图标与面板 | §1.1、§1.3 | 1 | `chart_stack/cards.py`、新增 `chart_stack/rows_popover.py`、`ui_kit/icons.py` |
| 3 标注外观 | §2 | 0 | `pg_canvas/remarks.py` |
| 4 自动摆放 | §3 | 3 | 新增 `pg_canvas/remark_placement.py` |
| 5 悬停预览 | §4 | 4 | `pg_canvas/curve_hover.py` |
| 6 峰谷取点 | §5 | 5 | `pg_canvas/hover_sampling.py`、`annotations.py`、`line_canvas.py` |
| 7 浏览条色点 | §6 | 3 | `pg_canvas/subplot_scrollbar.py` |
| 8 说明与验收 | §8 | 1–7 | `hints.py`、`quickref.py`、帮助页 |
| 9 单击与双击 | §4 | 5、6 | `curve_hover.py`、两类画布 |
| 10 采集与文字 | §2–4、§8 | 3、4 | `remark_scene.py`、`remark_placement.py`、`remarks.py` |
| 11 分屏与导航 | §1、§6 | 1、2、7 | `cards.py`、`subplot_viewport.py`、`subplot_scrollbar.py` |
| 12 集成复测 | §8 | 9–11 | 帮助、测试、验证记录 |
| 13 单击、裁剪与退出复查 | §1、§2、§4、§6、§8 | 12 | `curve_hover.py`、`remarks.py`、分屏与退出测试 |

运行方式：

```bash
TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q tests/ui/test_time_subplot_viewport.py
```

## 0. 固定基线

- [x] 本计划建在尚未提交的时域与频谱交互改动之上（`curve_hover.py`、`hover_sampling.py`、`cards.py` 等）。先确认那批改动已单独提交，再开工，避免混在一个提交里。未提交时停下来问用户。
- [x] 记录 `HEAD` 和 `git status`。跑任务 1–7 列出的测试，记下已有失败。不跑全量，也不跑整个 `tests/ui`。
- [x] 用同一份合成数据在 macOS 真机渲染下存一组改前截图：分屏 4 / 8 / 16 通道、叠加 8 通道、FFT 上下图、频响，各有 3 个标注，浅色与石墨各一套。

## 1. 张数计算

- [x] 在 `subplot_viewport.py` 写纯函数 `rows_per_screen(available, count, floor, choice)`，先写参数化测试，覆盖规格的整张表、各门槛 ±1 px、大字体、有标题、`count` 为 0 或 1、固定 N 大于总数、固定 N 放不下后再变高。
- [x] `SubplotViewport.minimum_row_height` 换成 `rows_choice`（`"auto"` 或整数），`set_minimum_row_height` 换成 `set_rows_choice`。`layout()` 用新函数得到张数，行高 = 可用高度 / 张数。同步 `_owned_names`。
- [x] 保留定位锚点、单次布局结算、固定轴带和滚动闲置机制。增加 `preview_rows(choice)` 与 `end_preview()`：预览不发 `subplot_anchor_changed` 和 `subplot_position_settled`，还原时回到原锚点。
- [x] 改写按 108 / 124 / 144 参数化的两个旧用例 `test_scroll_capacity_uses_available_height`、`test_scroll_threshold_is_stable`，保留临界 ±1 px 和滚动条宽度断言。
- [x] 测试：`test_time_subplot_viewport.py`、`test_time_subplot_axis_band.py`、`test_time_subplot_cursor_scope.py`、`test_time_subplot_scroll_capture.py`、`test_pg_canvas_backref_invariants.py`。

## 2. 图标与面板

- [x] `Icons.subplot_rows()`：20 × 20 视口内两块圆角图幅各带一道波形，几何取自原型。在 1× 和 2× 下看波形是否糊成一团，1× 看不清时只保留上图的波形。
- [x] `rows_popover.py`：复用 `CursorPopoverFrame` 的外壳和 `bind_popup_trigger`，实现「自动」行、横条列、底行、移入预览、Esc 还原和方向键。信号只有 `previewed(choice)`、`chosen(choice)`、`cancelled()`。
- [x] `cards.py` 删掉 `_SUBPLOT_HEIGHTS`、`_make_subplot_height_button`、`_select_subplot_height`、`_apply_subplot_height` 及菜单，原位换成新按钮。偏好键改为 `time/rows_per_screen`，非法值按 `auto`。选中后同步同窗口的其他时域卡片，每个窗格各自计算。
- [x] 面板打开时若切到叠加、换 View、窗格退役或改变窗口大小，先还原预览再关闭。不允许留下未确认的张数。
- [x] 用真实鼠标和键盘事件测：移入预览、离开还原、点击生效、Esc、偏好重启后恢复、预览期间偏好文件不变、叠加置灰、双窗格高度不同时张数不同。改写 `test_time_toolbar_subplot_height_follows_split_and_preserves_anchors` 和 `test_time_toolbar_controls_fit_when_inspector_narrows_chart`。
- [x] 测量 16 通道下一次预览的耗时。超过规格门槛就去掉移入预览，改为点击生效，并在规格中记录。
- [x] 测试：`test_chart_stack.py -k "time_toolbar or subplot"`、`test_menu_button_contract.py`、`test_no_lambda_signal_connections.py`、`test_qsettings_isolation.py`、`test_python_color_literal_ratchet.py`，以及 `tests/ui_kit/` 下的 QSS 边框和子控件两个护栏。

## 3. 标注外观

- [x] 在 `remarks.py` 新增 `RemarkLabel(pg.TextItem)`，先画一遍图面底色描边再画正文，移入时才画底色和边框。保留 `remark["text"]`、`textItem`、`sceneBoundingRect`、`setPos` 和位置变化信号，其他画布和命中测试不用改。
- [x] `RemarkArtist` 的非热图分支改用新标签、曲线色圆点和细实线引线。热图分支一行不动，用改前截图证明像素相同。
- [x] `format_remark_label` 拆出取值部分，普通标注与热图各自排版。矮图面并成一行、负号替换都在这里处理。`PLOT_REMARK_DOT` 没有其他使用者后，从两套主题中一并删除。
- [x] 主题热切换时重新取色。首次绘制、滚动和截图时描边不能错位，沿用 `prepare_label`。
- [x] 测试：`test_pg_remarks.py`、`test_pg_timedomain_remarks.py`、`test_pg_heatmap_canvas.py -k remark`、`test_frf_canvas.py -k remark`、`test_pg_line_canvas.py -k remark`，以及 `tests/test_batch_render_qt.py`，确认批处理图不变。

## 4. 自动摆放

- [x] `remark_placement.py` 只做计算，不依赖 Qt 控件：输入点、文字尺寸、图面范围、各曲线每列的上下沿和障碍矩形，输出位置与是否遮挡。用 4 px 占用格加二维前缀和求遮挡面积，向量化打分，再对最好的约 32 个候选检查引线穿线。
- [x] 用小画面与逐像素穷举结果对照。覆盖无曲线、全满、点在四角、标签比图面大、多标注、共轴、双 Y 轴和对数轴。
- [x] 各画布提供「局部范围内的已显示曲线列」和「障碍矩形」。曲线列从当前显示的包络截取，不读原始样本，不触发重绘。取不到时退回固定偏移并垫底色。
- [x] 标注增加 `manual` 状态。只有用户拖动才置为手动并写入 `label_dx` / `label_dy`。改 `annotations.py` 的 `_intent_dict_from_remark` 与 `snapshot_remarks`、`overlay_intent.py`，以及 `line_canvas.py`、`frf_canvas.py` 的快照和恢复，自动位置不写偏移。程序移动标签时不得增加标注修订号，也不得置脏工程。
- [x] 在已有的手势结束和尺寸结算入口上触发一次检查，不新增常驻定时器。位置仍可用就不动。多个标注按创建顺序处理。
- [x] 测试同任务 3，另加 `tests/test_view_overlay_state.py`、`tests/test_project_io.py`、`test_view_bridge.py`、`test_view_state.py`。必须包含：旧工程带偏移打开后位置不变，新工程的自动标注缺少偏移字段，拖动后保存重开位置不变。

## 5. 悬停预览

- [x] `CurveHover` 改用任务 3 的排版和任务 4 的摆放画预览，移除原边框卡片。落点入口以任务 9 为准。
- [x] 落下时把预览的位置交给 `commit_sample`，正式标注直接用它，保证前后不跳。叠加图和多通道频谱去掉通道名后，数值行位置不变。
- [x] 连续移动时，新位置与上一次接近的候选优先，避免标签左右跳动。
- [x] 保留现有的停留、切换、互斥、按键归属、事件取消和取消规则。× 移到标签外侧上角，落下后先移动 6 px 才出现，避免双击误删。
- [x] 测试：`test_curve_hover_remark.py`、`test_hover_sampling.py`、`test_fft_legend.py`、`test_pinned_cursor_interaction.py`。新增「预览与正式标注的数值位置相差不超过 1 px」和「双击不重复标注」，时域与 FFT 各一条。

## 6. 峰谷取点

- [x] 在 `hover_sampling.py` 加 `snap_extremum(curve, index, per_px, radius)`，悬停与顶部标注工具都在选定最近点之后调用。
- [x] 测试单峰、平顶、单调、噪声、窗口边缘极值、缺口、重复时间、无序轴、样本数超上限和 FFT 频点。断言返回的一定是原数组中的样本，且两个入口在同一位置得到同一点。
- [x] 复测悬停合计耗时，覆盖单条与四条百万点。超预算时先缩小窗口，不放宽门槛。

## 7. 浏览条色点

- [x] `SubplotScrollBar.paintEvent` 在滑块左侧画点，数据由 `SubplotViewport` 按行给出。点击命中点时滚到该行，沿用 `reveal`，其他位置保持原有滑块行为。
- [x] 标注增删、换行序、隐藏通道、换 View 后同步。同一行多个标注按横坐标排开，点数超过行内空间时合并成一个。
- [x] 测试：`test_time_subplot_viewport.py`、`test_time_subplot_scroll_input.py`、`test_time_subplot_scroll_session.py`。

## 8. 说明与验收

- [x] 同步 `hints.py` 的 `subplot.height`、`quickref.py` 的「时域子图高度」和「曲线读数与标注」、应用内使用说明、`user-guide.html`。标注相关文字覆盖时域、FFT 和频响指南。跑 `tests/test_help_content.py` 和对应的提示、速查测试。
- [x] `scripts/test_gate_routes.json` 加入新模块和它们的测试，跑 `tests/test_test_gate_selection.py`。
- [x] 用任务 0 的脚本在 macOS 真机渲染下拍改后截图，自动对比：热图与批处理逐像素相同，其他场景确认无边框、无压字、深浅主题颜色正确。结论写进验证记录，不交人工清单。
- [x] 按规格 §8 测量耗时，分别记录首次与稳态、macOS 与 Windows。没有环境的平台写明未验证。
- [x] 新增 `docs/analyzer/verify/2026-12-20-rows-per-screen-and-quiet-remarks.md`，记录采样的提交、命令、结果和缺口。

## 9. 单击标注与事件归属（规格 §4）

- [x] 交互负责人先补真实 viewport 与场景事件测试，再改 curve_hover.py、canvas.py、line_canvas.py 和取点交接。空心点与读数均能固定，去掉快捷图标及其热区，跳过同点重复摆放。保留删除 ×、顶部工具和读数位置。
- [x] 覆盖时域、频谱、下方预览，双击设置、FFT 快点选源、拖动、修饰键、图例、右键、框选、切换、取消、离开宽限和单/双游标硬停。跑 test_curve_hover_remark、test_hover_sampling、test_fft_legend 与相关画布交互测试。

## 10. 图形采集和文字性能（规格 §2–4、§8）

- [x] 摆放负责人补折返长轴、降序、显示几何失效和手动跨高度回归。优化 remark_scene.py 与 remark_placement.py，限制采集和缓存，测实际 64 条显示曲线。跑 test_remark_placement、test_pg_timedomain_remarks。
- [x] 集成负责人优化 remarks.py 的悬停文字绘制，复核深浅主题、1×/2×、关闭入口和手动引线。跑 test_pg_remarks、画布与导出护栏。
- [x] 合计取点、文字测量和避让的耗时。到 8 ms 跳过后续避让，达到 16 ms 放弃本次预览。用模拟时钟验证两条路径，再测 Windows 真实定时器。

## 11. 分屏预览和导航（规格 §1、§6）

- [x] 分屏负责人补外部按下、Esc、跨行间隙、密集标注和密集色点测试。预览无全量求位，取消精确复原，确认才结算。处理最近圆心、聚合提示和滑块优先。跑分屏、工具栏和滚动测试。
- [x] Windows 96 标注移入预览超出 100 ms，改为同窗可见分屏合计达 96 个时只高亮，点击或回车才重排。覆盖 48 + 48 与减至 95 的边界。

## 12. 集成复测

- [x] 同步提示、速查与用户帮助，检查过时入口。合并运行受影响的 Qt、交互、状态、帮助和边界用例，不跑全量。
- [x] 由集成负责人统一测量 Cocoa 与 Windows 源码的完整摆放、悬停整帧和密集预览。对照复审记录，分开报告长帧、首次与稳态、虚拟机与未验证项，更新验证记录。

## 13. 单击、裁剪与退出复查

- [x] 在默认事件限流下，逐步移动到读数两端，核对最终采样值。覆盖短拖、快速标注两个位置、移出图面、换焦点、打开游标及 FFT 选源。相同尺寸的读数移动后，原相对位置可用时跳过候选搜索。
- [x] 按图框和实际显示顺序处理删除。覆盖标签跨行、容差误拦截、键盘焦点滚出、越界导航和双窗清空时撤销预览。
- [x] 原生标注销毁时释放布局及文字缓存。新增 `test_remark_shutdown.py`，检查拒绝关闭、正常关闭、直接退出、待确认标注和标注意图。
- [x] 用 Windows 11 虚拟机对照改前工作区与新实现，记录交互、整帧耗时和主窗口退出后资源持有数。结果见验证记录，保留历史访问冲突的未定位结论。
