# 时域叠加 Y 轴与 macOS 全局样式实施计划

2026-12-18 · 源码已实施，发布包未验 · [修复规格](../specs/2026-12-18-overlay-y-axis-and-macos-style-spec.md) · [Mac 影响排查](../verify/2026-12-18-macos-style-impact.md)

基线 `5d91f169`。T4、T5 的产品改动限于 Cocoa。T0～T3 的绘图修复由 Mac 和 Windows 共用。已完成项和仍待核对的场景按组记录在 [Y 轴验证](../verify/2026-12-18-overlay-y-axis.md) 与 [Mac 样式验证](../verify/2026-12-18-macos-style-impact.md)。下方勾选表示该项已完成，未勾选项包含部分已验场景。

## T0 · 建立失败用例和观察点

- [x] 实施前记录 HEAD、工作区范围、Python、pyqtgraph、Qt、平台、DPR、主题及启动顺序。复用 `tests/ui/conftest.py` 或 `scripts/capture_qss_offscreen_baseline.py::_isolate_qsettings` 隔离设置，证据放在 `.state/`。历史测量不替代当前失败用例。
- [x] 在 `tests/ui/test_overlay_grid_ticks.py` 建独立轴和共轴夹具。取 `t = np.arange(252) / 10`，两条曲线为 `0.1*sin(t)` 和 `0.89*sin(t)`，共轴例将第二条改为 `0.86*sin(t)` 并给两行相同的 `axis_group`。用真实画布 1000×690，等布局完成，保存各句柄的起始范围、主视口和样本副本。
- [x] 从默认 15 逐格经过 `[10,19] × 4 + [10,17]`。经工具栏滑块真实信号和主窗入口验证每一步，不只比较终点。旧实测第二轴达 −6000～28000。另测 `15→16→15`、完整 3～20 往返、仅改 X、同值、预设和重置。预期直接取操作前范围，不要求旧故障数字永远相同。
- [x] 共轴 17 格先执行 Y适应，基线约为 −0.96～1.08。用 `QTest.mouseClick` 分别命中 Y 轴、绘图区、共享 X 轴，捕获真正构建的菜单。用键盘和失焦输入 ±2。记录 `get_ylim()`、`AxisItem.range`、各主刻度和实际绘制文本、网格场景坐标、绑定 View 的范围。增加右侧第二根轴、同名异源、共轴拆分、主副窗及单通道对照。
- [x] 同时在 `tests/ui/test_dialog_with_handle.py` 覆盖打开的 `ChartOptionsDialog` 内直接点“应用”，在关窗前观察。当前基线离屏已复现范围 ±2、标签仍为 −1.05～1.2。先测导航恢复、可见性切换和对数轴。只修本规格内实测违反不变量的路径。

## T1 · 将密度调整与量程拟合分开（S1、S3，A1、A4）

- [x] 保留 `ui/chart_stack/toolbar.py::_TickDensityPopover` 的每步反馈。沿 `ui/main_window/window.py::_update_all_tick_density_pair` → `ui/pg_canvas/canvas.py::set_tick_density` → `tick_density.py::TickDensityController` 明确区分用户密度和自动拟合。时域密度操作采用现成的 `reframe_overlay_y=False` 语义。不要向不支持该关键字的分析画布、测试替身传参。
- [x] 使时域画布和控制器的普通密度调用默认只投影。同步核对所有调用方，保留关键字和兼容入口。需要自动拟合的地方显式表达，包括正常首次构建、`window.py` 完整重绘和 `_view_mixin.py` 仅恢复 X 的路径。增量叠加及已恢复 Y 维持原界，部分恢复时已提交的轴绝不参与二次拟合。检查先绘后应用密度的顺序，避免同一次初绘按两个不同格数连续取整。
- [x] `overlay_axes.py::_repin_overlay_channel_ticks` 负责统一投影。复用现有非拟合分支和 `_fmt_tick`，明确写入两端原值。仅 X 密度变化时不需重建已有 Y 范围。新建轴即使密度值相同也必须有网格和刻度，不按数值相同直接跳过首次投影。
- [x] 在 `tests/ui/test_overlay_grid_ticks.py` 把旧的“改密度必须扩到 12”拆成两条断言。默认 0～10 改为 8 格保持 0～10，步长 1.25。显式自动拟合仍允许 0～12。保留 `_frame_to_nice` 自身、X-only 恢复、自由相位与滚轮漂亮步长测试。旧测试若依赖预先取整，显式建立所需初态，另加非整步长首个滚轮方向测试。
- [x] 不引入“原始 Y 范围”缓存，不修改全局数值取整梯级、共享分析算法或批处理渲染。核对网格数量、刻度精度、密度控件静默同步、全局传播和延迟页未被提前构造。

聚焦验证用 `tests/ui/test_overlay_grid_ticks.py`、`tests/ui/test_tick_density_sliders.py`、`tests/ui/test_tick_label_precision.py`。检查主窗密度事件与 `tests/ui/test_analysis_deferred_charts.py` 的相关用例。

## T2 · 右键编辑正确的轴（S2、S3，A2）

- [x] 在 `canvas.py::_redesign_context_menu_for_viewbox` 确定叠加模式、触发视口、点击区域和有效 Y 句柄。用 `_axis_handle_for_view_box`、实时 `axes_list` 和轴列命中结果解析，唯一轴按共轴归并之后的数量判断。绘图区不能把碰巧接到事件的辅助层当成用户点中的 Y 列。
- [x] 在 `context_menu.py` 的 `redesign_pg_context_menu`、内联面板构建及 `_PgContextInlinePanel` 之间传递可选的 Y 读取与提交能力。区分默认通用行为、明确禁用和指定目标。X 沿用既有入口。无目标时既不能读写网格主视口，也不能回退到 `plot_item.vb`。保留通用菜单对分屏和分析画布的兼容。
- [x] 将禁用行从 Tab 循环排除，键盘、鼠标和辅助说明均能获知“请右键目标 Y 轴”。菜单打开后再次核实画布、句柄成员关系、绑定 View 和 Qt 对象有效性。菜单重建不累积信号或保留失效包装。
- [x] 复用 `ui/_axis_handle.py::get_engineering_ylim/set_engineering_ylim`。校验有限、递增、可表示及对数正值，回读 Qt 实际范围。未改字段用原值，避免 `_format_range_value` 的简写回写。合并 returnPressed 与 editingFinished 的重复提交。拒绝时恢复有效值和提示，不留半次写入。禁止裸写主视口或用静默异常掩盖失败。
- [x] 按规格同步 `ui/hints.py`、`ui/quickref.py`，说明调密度保持量程、多轴时右键目标列和 Y适应的用途。检查现有帮助是否有冲突，不改历史文档或版本。

聚焦验证用 `tests/ui/test_pg_timedomain_canvas.py` 的 inline、context_menu、overlay、Tab 相关用例，补充空值、NaN、±Inf、反向、极小跨度、单端编辑、回车后失焦、菜单期间重绘。对照 `tests/ui/test_pg_line_canvas.py`、`tests/ui/test_pg_heatmap_canvas.py` 的菜单用例和 `tests/ui/test_hints.py`、`tests/ui/test_quickref.py`。既有 `test_inline_y_range_edits_target_triggered_overlay_viewbox` 只核对范围，需扩充刻度与非目标轴断言。

## T3 · 提交后的显示与恢复（S1–S3，A2–A4）

- [x] 在时域画布与 `OverlayAxisManager` 内复用同一条“按最终量程投影”路径。手动输入校验通过后，在写入前停止可能覆盖此次操作的旧吸附动画。写入成功后以回读范围重算刻度、调用 `_realize_overlay_axis_columns` 并检查辅助视口几何，最后按现有机制刷新。无效输入不能打断已有操作。
- [x] `PgAxisHandle.set_ylim` 目前仅触发稠密光栅失效。保留该通知。不要在每次 setter、`sigYRangeChanged` 或通道循环中无条件调用会写回量程的全轴函数。若需合并自动范围的延后更新，只针对仍存活的当前轴，在恢复、清空、重绘和销毁时对称取消。新增协作者方法或状态须遵守 `_CanvasBackref` 声明。
- [x] 右键编辑完成后通过 `visible_range_changed` 走 `_capture_canvas_ranges_for_bound_view`，只捕获绑定的 View。图表选项在 `_commit_valid_draft` 的刷新边界完成显示同步，保留 `chart_options_applied` 对外观和范围的既有捕获。避免只在弹窗关闭时刷新。应用后取消、未应用取消、重置、自动、线性和对数转换分别验证。
- [x] 检查 `ui/chart_stack/toolbar.py::PgNavigationToolbar._restore_view` 对多个通道共享句柄的重复写入。在已完成的历史恢复尾部按需投影一次，守住恢复保护，不重复入栈。密度变化不触发导航。现有工程按复合键保存范围，不持久化临时刻度或误把 0～1 网格当作通道范围。
- [ ] 手动范围和任意密度之后，验证 Y 轴列上的普通滚轮每次平移一格、Shift 两个方向严格缩放且锚点误差不超过半格。检查拖动释放、框选、滤波伴随线、Y适应、全图。对于手动区间先检查拟合调用是否只触及确需适配的轴，禁止无关轴被带动。对数轴用已知正值独立校验。遇到不能表示的标签或范围，不得写成虚假的工程值。
- [ ] 保持 View 恢复顺序为 `restore_visible_xlim(flush=False)` → `restore_visible_ylims` → 既有密度投影 → `settle_view_restore()`，最终几何只结算一次。离散 0 ms、交互 150 ms 计时器及墨量策略不变。核对低密度线与密集光栅、右轴列宽和图片复制结果。

聚焦验证用 `tests/ui/test_dialog_with_handle.py`、`tests/ui/test_chart_stack.py` 的导航和图表选项、`tests/ui/test_channel_axis_groups.py`、`tests/ui/test_view_switch_integration.py`、`tests/ui/test_wwt_initial_view_contract.py` 相关用例。覆盖 `TestViewRestoreSettlement`、`TestDiscreteSettle`、绘制计时保护及滤波可见性。涉及持久化时再选 `tests/ui/test_view_bridge.py`、`tests/ui/test_project_session.py` 和外观隔离测试。

## T4 · 保留基础样式和提示行为（S4，M1）

- [x] 在新进程用生产加载顺序建立失败探针。先固定排查记录中的零宽、四组重叠和实际点击区域，留作 T5 的修复前对照。记录 Qt 平台、版本、主题、提示代理真实 `baseStyle()`、QSS 外层、提示时延、调色板、表单增长策略与矩形。不可仅断言 `objectName()` 或只给测试应用加载 QSS。
- [x] 仅在 Cocoa 已加载应用 QSS 时，用 `QStyleFactory.create("Fusion")` 提供由提示代理独立持有的基础样式。保留 `app.py` 及探针的启动与事件过滤器顺序。Windows 保留实际验证过的基础样式和原过滤器持有方式。
- [x] 覆盖重复安装、代理已销毁、应用退出。QSS 外层使 `isinstance(app.style(), _TooltipWakeStyle)` 不足以识别已安装代理，须按当前应用和存活实例处理。禁止重复包装、重复过滤，同一请求只弹一张提示。保持普通 350 ms、强调 0 ms、原有消退延时和鼠标透传。
- [ ] 把启动顺序落实到产品与对应生产探针共用的初始化边界，或用明确的顺序一致性检查防止漂移。核对 `scripts/probe_ui_chrome.py::_make_app`、`scripts/probe_import_notice.py`、`tests/ui_kit/test_app_palette.py` 中的 Analyzer 分支。保留不装提示的对照与独立 Cockpit 路径。避免全局强制复选框补偿、替换主题算法或改动系统设置。
- [ ] 浮光和夜曲分别冷启，各自切到另一主题再切回。验证 `ui_kit/theme_runtime.py` 保留已有调色板、过滤器和 Windows 样式表重装逻辑，已存在与新建控件都要检查。若全局调整引入未解决的跨平台回归，独立回退该调整，保留 T5 表单保护并对已证实相交的控件局部试验 `WA_LayoutUsesWidgetRect`。局部方案不能把 M1 标为通过。

聚焦验证用 `tests/ui/test_glass_tooltip.py`、`tests/ui_kit/test_app_palette.py`、`tests/ui_kit/test_theme_hot_switch.py`、`tests/ui_kit/test_theme_switch_progress.py`。将 Cocoa 验证扩入 `scripts/probe_ui_chrome.py`，新增检查须保留已有命令兼容，在构造窗口前隔离设置。记录非正常退出，不以退出前截图判断成功。

## T5 · 批处理输入和紧凑选项（S4，M2、M3）

- [x] 先在当前顺序的独立 Cocoa 进程复现目标策略和 RPM 零宽，并在保留 Fusion 的进程比较结果。仅在 Cocoa 下为 `ui/drawers/batch/input_panel.py` 的目标表单显式设置 `QFormLayout.ExpandingFieldsGrow`，复用相邻预处理和输出表单做法。保留 `Ignored` 的可收缩意图、隐藏 combo 的状态所有权、RPM 行的移除和重新插入。先让该保护在原生样式和 Fusion 下独立通过。
- [ ] 288 px 输入面板和 1080×760、1450×850 的真实 BatchSheet，遍历 time、fft、fft_time、order_time、frf 再回 time。空列表和两来源 `{RPM,T}`、`{RPM,X}` 均检查。目标策略与目标信号两端对齐，按钮能显示完整文本。阶次选择器和系数等宽，手动选择 RPM、预设恢复、切换方法后仍能核对。验证真实鼠标输入、键盘操作、策略绑定和通知次数，不能只调用 `.click()` 或读内部变量。
- [ ] 核对 `ui/chart_stack/cursor_display.py::_option_row`、`drawers/batch/chart_statistics_panel.py`、`filter_panel.py` 和 `ui/dialogs/channel_editor.py`。先验证全局修复效果，已达标不再叠加局部补偿。两主题下覆盖选中、取消、混合、焦点与悬停，滚入可视区后检查相邻实框、文字、图标、边界像素和点击归属。控制台报告不得漏掉 isVisible 为真但宽度为 0 的字段。
- [x] 按排查表抽查 DBC 名称输入、时域滤波、输出格式、Inspector 自动范围、图表选项、信号列表、提示框、UltraView 溢出标签及宿主。对两组都存在的 dB 标签交集另行记录，不借此扩大修改范围。

聚焦验证用 `tests/ui/test_batch_input_panel.py` 中 target_policy、rpm、batch_filter 相关用例，`tests/ui/test_batch_chart_statistics.py` 的面板用例，`tests/ui/test_cursor_display_settings.py`、`tests/ui/test_anchored_popover_screen_fit.py`、`tests/ui/test_channel_editor_export.py` 的相关用例。出现输出列或切片变化时再加 `tests/ui/test_batch_output_panel.py` 和 `tests/ui/test_batch_slice_panel.py`。

## T6 · 集成验收与回退

- [x] 运行对应模块的聚焦用例。按涉及范围合并执行以下边界检查一次。只做本文档时无需运行这些实施测试。

```bash
TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q \
  tests/ui/test_pg_canvas_backref_invariants.py tests/ui/test_import_boundaries.py \
  tests/ui/test_main_window_state_ownership.py tests/ui/test_no_lambda_signal_connections.py \
  tests/ui_kit/test_qss_border_shorthand.py tests/ui_kit/test_qss_subcontrol_coverage.py
```

- [ ] Cocoa 新进程执行扩充后的样式探针和现有检查，使用 `TMPDIR=/tmp MPLCONFIGDIR=/tmp PYTHONPATH=. QT_QPA_PLATFORM=cocoa .venv/bin/python scripts/probe_ui_chrome.py all --out .state/ui-chrome-after`。前台 TraceLab 走真实工具栏、右键、图表选项、双 View、批处理和游标面板，检查首帧、稳定帧以及换肤后重开。对照 ±2、17 格的 18 个主刻度、16 条内网格，非目标轴不动，绑定 View 保存重开一致。
- [ ] Windows 单列源码进程、Full 和 Lite 新冻结包结果。验证可用入口下的样式代理、启动退出、两主题往返、提示、批处理、叠加图与右轴，抽查 100% 和 150% 缩放。记录不适用功能和缺少的实机条件，不用 Mac 结果代替。
- [ ] 对 A1–A4、M1–M4 逐项记录平台、输入、前后数值、截图、命令、退出码与未验证项。任一坐标失真、控制项消失、崩溃或重复提交均阻止相应组验收。按组回退，不覆盖用户已保存的范围、设置或源文件。
- [x] 检查 `git status --short`、变更范围和 `git diff --check`。不例行运行整套测试，不把生成截图、QSettings、临时项目或日志加入提交。

文中产品模块相对 `mf4_analyzer/`，测试和脚本相对仓库根目录。聚焦 pytest 使用上面的环境前缀。Cocoa 命令改为 `QT_QPA_PLATFORM=cocoa`，保留项目 Python 和临时路径。
