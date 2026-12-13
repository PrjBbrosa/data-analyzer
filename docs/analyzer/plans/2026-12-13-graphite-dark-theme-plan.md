# 石墨暗色主题实施计划

2026-12-13 · T2 后评审修订版 · [Spec](../specs/2026-12-13-graphite-dark-theme-spec.md) §6 的 D1–D6 保持不变 · 起点 `393bc795`

**交接点**　T0–T6 已完成。T1 为 `5a74d5a5`，T2 为 `19615d26`，T2.5–T6 合于 `7c6df5fd`。各执行记录里的「未提交」描述当时状态。T7 色板、T8 外观入口和石墨品牌资产已完成。T9 已执行可用验收，平移收尾性能门未通过，三个 Windows 冻结包的运行验收仍待完成。证据见文末。

## 0. 总原则

- **浅色门**：沿用 T0 的固定假图标路径，渲染文本 SHA-256 必须为 `d391854753cc6c87f26a040a2903b75528948e3b01584a37c0bd01bf05b7a641`（190,680 字符）。同平台、字体、DPR 和固定状态下，用 `scripts/capture_qss_offscreen_baseline.py --output-dir <目录>` 对比 T0 的 13 张 PNG，要求零像素差。固定路径只用于文本哈希，截图必须使用真实图标。T2.6 新增场景先取浅色基线。禁止覆盖基准来消除差异。
- **执行范围**：每个产品任务记录开始与结束的 HEAD、工作区及变更范围；只处理本任务文件。相同源码和环境可复用上一任务结束时的浅色门。每批先跑 owner，再跑适用边界和浅色门；新测试登记 `scripts/test_gate_routes.json` 并跑 `tests/test_test_gate_selection.py`。不为每批跑全量。
- **运行环境**：`PT` = `TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q`。常规门取消 `TRACELAB_THEME`，主题专测在独立进程显式传 `precision_light` 或 `graphite`，偏好测试另用隔离的 QSettings。不要给依赖浅色基线的整套测试强设石墨。Cocoa 命令不用 offscreen 前缀。证据存 `.state/graphite-theme/`，不提交本机截图。
- **分步取值**：T2.6 先给样板使用真实石墨值，其余键继续占位。T3–T6 保留已验证的真实值，用替代色探针识别接线遗漏；T7 完成全量取值。不得维护另一套演示 QSS 或运行时第二次安装样式表。

## T0　冻结基线

- 冻结 HEAD、脏文件范围、浅色渲染哈希、分片和 Python 字面色清单。去注释后的 65 个分片含 `rgba()` 共 954 处；具体口径与运行记录见文末。
- 截取主窗口各模式空态、通道配置、Batch、导入通知、搜索框、组合框、UltraView 工具栏和独立 Cockpit。此组不能证明带数据绘图或完整 UltraView 画板正确。
- 记录当时已有的整表门和共用控件门结果；已知 DBC 视口失败另见 T1 记录，不得据此豁免新失败。
- 纯记录，不改代码。

## T1　主题注册与启动时选择

- 实现 `mf4_analyzer/theme_choice.py`（导入时仅标准库）与 `ui_kit/themes/active.py`，首次读取冻结。石墨通过 `ui_kit/themes/graphite.py` 提供八组占位色。
- Analyzer 和 Cockpit GUI 入口在加载 GUI 前读取 `appearance/theme`。八组消费者改走 `active`；`ultraview_style.py` 仍有独立色板，接入工作列入 T3，不视为已完成。
- `tests/ui_kit/test_theme_registry.py` 检查键集合、值、冻结、未知值与消费者导入；其入口文本检查不是启动集成测试，T8 补真实入口。
- 验证：`PT tests/ui_kit/test_theme_registry.py tests/ui_kit/test_qss_theme.py tests/ui_kit/test_control_style.py tests/ui_kit/test_icon_cache.py tests/ui_kit/test_ultraview_style.py tests/test_startup_import_boundary.py tests/ui/test_qsettings_isolation.py`，再加浅色逐字节门。
- 注意 `test_qss_theme.py` 现在是靠「在 ui_kit 导入前注入测试色组」来工作的。改完以后要确认这条路径仍然成立，或者改成通过 `TRACELAB_THEME` 加一个测试主题来实现，不能让它静默失去覆盖。

## T2　语义键改名

- 按 spec §3.2，把描述颜色本身的键名改成描述用途的键名。改名表放在本 Task 的提交说明里。浅色取值不变。
- 用 `scripts/inspect_qss.py <旧键>` 查全所有消费者：QSS、Python、图标、测试断言。别名不保留，一次改干净，`render_application_qss` 遇到未知键本来就会直接报错。
- 验证：整表门 + `PT tests/ui_kit/test_theme_registry.py` + 浅色逐字节门。

## T2.5　拆分颜色角色与值类型

**先验证冲突，再拆键。** 按 Spec §3.2 建立「角色 → QSS / 手绘 / 图标 → 状态」对照。检查已有占位符，不只查字面色。使用不同替代色构造失败用例，例如只改勾选底不能改变焦点框，只改主按钮字不能改变普通按钮表面。

1. 拆开主操作底与字、普通操作、焦点线、选中底与字、选中边线、勾选底与勾、开关轨道与滑块、进度条。检查 `controls/button_roles.qss`、`inputs.qss`、`check_indicators.qss`、`input_subcontrols.qss`、`analyzer/toolbar.qss`、`ui_kit/widgets/motion_button.py`、`ui/widgets/pill_switch.py` 和 `ui_kit/icons.py`。同步动画开/关及按下状态。浅色原样，石墨允许单独指定「打开」主片和箭头的普通操作外观，不改点击行为或角色尺寸。
2. 在现有合并入口接入独立 QSS 透明色组，保留原始 `rgba()` 文本。分别验证小数 alpha、整数 alpha、非法值、缺键和跨组冲突；HEX 专用消费者仍要求六位颜色。同步 `test_theme_registry.py`、`test_qss_theme.py` 和诊断哈希。替代色测试改为验证用途隔离，不删除原有图标缓存与手绘检查。
3. 既有导入检查补齐直接 `import` 和 `from … import`，覆盖新增组。验证两主题独立加载，同一任务中不得绕开冻结把模块重新赋值来模拟切换。
4. 若同一选择器同时控制「打开」和「计算」，仅拆颜色键仍无法区分。需要新规则时只在石墨整表生成时加入限定选择器，浅色不输出额外字符。仍走同一安装入口，禁止控件局部覆盖。用两个真实按钮同时出现的截图验收，不以 MotionButton 演示代替。

**通过条件**：替代色只改变目标区域；浅色文本、像素、尺寸无变化。验证：整表门 + `tests/ui_kit/test_motion_button.py`、`tests/ui/test_pill_switch.py`、`tests/ui/test_toolbar.py`、`tests/ui/test_inspector.py` 的相关用例 + UI 边界 + 浅色门。

## T2.6　真实 Qt 石墨样板（批量迁移前的决策点）

- 固定窗口、字体、DPR、测试数据与状态，先截浅色。通过实际 `MainWindow`、工具栏、通道树、Inspector、画布与真实绘制路径接入一小组正式角色，必要时提前迁移对应 T3/T4/T6 消费者并登记，不重复实施。未覆盖区列清单。禁止用 HTML、整图滤镜、局部覆盖样式冒充结果。
- 至少两张带数据场景：① 两个来源含同名通道、三条曲线叠加、双游标、读数与 Pin；② FFT 计算页同时显示「打开」、主操作、勾选框、焦点框、下拉选中项。补动效开关与禁用状态。样板可用明确指定的测试数据色，不提前改变存档；完整颜色映射与项目往返仍由 T6 验收。
- 对比 Demo 的灰阶分层、选中行左线、焦点、唯一主操作、中性勾选与开关、纯色无辉光、曲线/读数可辨识。测量关键区域颜色和实际几何，图标、文字、边框不能靠亮块统计验收。记录同场景浅色、石墨、局部差异和待调项。
- **放行**：浅色门、样板区域对比度和控件状态通过，并在 Cocoa 前台复核视觉方向后进入 T3。未具备前台证据标 `partial`，先处理样板差异，不等到 T7 才判断方向。后续若为样板外部分引入新状态，T7 再统一复核。
- 验证：T2.5 涉及的控件 owner + `tests/ui/test_pg_timedomain_canvas.py`、`tests/ui/test_pg_line_canvas.py`、`tests/ui/test_pinned_cursor_capture.py` 相关用例；涉及画布跑绘图边界，另跑浅色门。保留样板场景供 T7 重放。

## T3　QSS 迁移（逐目录）

- 先加 `tests/ui_kit/test_qss_literal_ratchet.py`，去注释后按分片冻结 HEX 与 `rgba()` 次数，覆盖新文件。T0 参考：base 7 → controls 49 → analyzer 143 → inspector 70 → charts 110 → dialogs 217 → batch 98 → cockpit 113 → ultraview 147。以 T2.6 后实际剩余数起步，不把已迁移项加回。旧 `test_qss_palette_ratchet.py` 同时要求相等，按每批实际剩余的不同 HEX 数下调上限。
- 按用途拆分或复用，不按 RGB 批量替换。保留浅色值拼写和原有层叠顺序。检查渐变端点、选中行边线、局部覆盖和禁用态；石墨边线不得挤压内容。将 `ui_kit/ultraview_style.py` 的框架色接入当前主题，保留 `ULTRAVIEW_PALETTE` 与 `ULTRAVIEW_QSS_TOKENS` 接口，区分数据色。
- 每批验证：整表门 + 对应控件/高风险组合门 + 浅色门；石墨以实际状态和替代色检查本批区域。Cockpit 单独进程跑采集门。最终分片计数均为 0。

## T4　Python、手绘及静态资源

- 新增 `tests/ui/test_python_color_literal_ratchet.py`，按 Spec §3.6 归类。T0 清单之外专查 `Qt.white/black`、RGB 元组、HTML、局部样式、`fill()`、渐变、阴影和位图。数据色表、兼容解析表和 §5 豁免按符号登记；`quickref_panel.py` 与启动页首期不迁移。绘图、复制和缓存项明确移交 T6，不因扫描未命中而跳过。
- 按清单依次处理弹窗/菜单/tooltip、通道树、View、Batch 手绘、Inspector、游标浮层、标注、UltraView、Cockpit，覆盖七处局部 `setPalette`。检查 `glass_tooltip.py`、`import_notice.py` 和 UltraView 的 `canvas_host.py` / `compositor.py`，同时消除石墨下的装饰渐变、阴影、辉光与玻璃效果。手绘缓存按实际色值区分。
- 用实际工具栏尺寸检查 `assets/branding/bosch_hasco_logo.png` 暗底文字；若不可读，采用允许的深底品牌版本或提交待决项，不直接反色商标。验证正常缓存和不可写缓存的箭头/勾选 PNG。静态回退若需分主题，保持浅色资源路径，补齐打包清单和冻结包检查。
- 验证：`scripts/select_test_gate.py --files <file>` 对应 owner（未命中手动补齐）+ 高风险组合门相关项、`tests/ui/test_toolbar_branding.py`、`tests/ui_kit/test_icon_cache.py`、UI 边界、浅色门；资源变动加 `tests/test_packaging_imports.py`，采集门独立运行。

## T5　应用级 QPalette

- 在 `stylesheet.load_stylesheet` 中，Fusion 就绪后、安装 QSS 前，仅石墨调用一次 `app.setPalette(build_app_palette(APP_PALETTE))`。实现 Spec §3.5 全部角色。分别检查 Analyzer 后装 tooltip 样式代理和独立 Cockpit 后的有效调色板，浅色不安装。
- 独立进程先验证无应用 QSS 的裸 `QTableView` / `QTextBrowser`，再走生产安装路径验证 Active、Inactive、Disabled 角色及实际 viewport、弹层与链接像素。单测不能把已受全局 QWidget 规则影响的控件当成裸控件。
- 验证：`tests/ui_kit/test_theme_registry.py`、`tests/ui_kit/test_control_style.py`、`tests/ui/test_combo_popup_shell.py`、`tests/ui/test_glass_tooltip.py` + 采集门 + 浅色门。

## T6　绘图、持久化与图片边界

四步分别运行对应 owner 和浅色门；画布改动带绘图边界。先给当前失败路径加回归用例，不能用只有空画布的截图证明完成。

### T6a　先隔离颜色读写

- 用真实 `PgLineCanvas`、带 fid/channel 的频谱和预览，模拟存储 `#2563EB`、pen `#86AAF1`，只改标题。修复前 `_commit_chart_options` 会生成额外 `line_colors`。沿 `ui/_axis_handle.py` → `dialogs/chart_options.py` → `pg_canvas/line_canvas.py` → `_analysis_mixin.py` → `analysis_view_state.py` 核对来源、覆盖、显示和回写。显式改色与重置按存储值处理，不从 pen 读回显示色。
- 两个独立主题进程，用同名不同来源、已有自定义色和未覆盖曲线，验证浅→石墨→浅：无操作保存、只改标题/网格、改色后取消、确认改色、清除覆盖。按复合身份比较 `colors`、`tab_color`、`chart_appearances.*.line_colors`，检查缺省项不被新增，确认改色只改目标。T6b 接入真实映射后重跑该往返。
- 验证：`tests/ui/` 下 `test_axis_handle.py`、`test_chart_options_capability.py`、`test_view_appearance_isolation.py`、`test_analysis_view_state.py`、`test_pg_line_canvas.py`、`test_project_session.py` 相关用例 + 主窗状态归属门。

### T6b　数据色与绘图

- 实现 Spec §3.4 的纯映射。先检查五套默认色板、View 与轴组色、旧算法碰撞对、自定义灰阶、近灰、高饱和及已有输入格式。记录碰撞与近色报告，人工校准默认石墨色；颜色身份不随缩放、显示顺序或隐藏邻线改变。单测浅色恒等、色域、对比度、灰阶顺序、缓存隔离和非法输入，复核不同来源同序号曲线实图。
- 迁移四个画布（`canvas.py`、`line_canvas.py`、`heatmap_canvas.py`、`frf_plot_host.py`）、`ui/_axis_handle.py`、轴组、网格、游标与 HTML、切片、空态、备注、Pin、框选、标注和过期提示。检查 `dense_raster.py` 直接使用通道行颜色的路径，比较矢量→光栅→回退、改色、重绘和切 View 后的曲线/轴/图例/树/读数。同步 UltraView 数据层及 Cockpit 迹线。保留热图 colormap、ink、AA、定时器和 View 单次结算。
- 验证：新增中立映射单测 + `tests/ui/` 下 `test_pg_timedomain_canvas.py`、`test_pg_line_canvas.py`、`test_pg_heatmap_canvas.py`、`test_frf_canvas.py`、`test_slice_panel.py`、`test_pg_dense_raster.py` 对应组（含 View 恢复、ink、AA 和 paint-timer）+ T6a 往返 + 采集门。

### T6c　UltraView 预览跨主题恢复

- 在 `chart_stack/ultraview/preview_sidecar.py` 的非权威预览元数据记录主题。旧记录缺字段按浅色处理；未知或不匹配时不得发布。同步恢复与 `main_window/ultraview_capture_coordinator.py` 的分批队列都检查，含复制及再次保存，防止旧图先闪现再替换。
- 测同主题复用、浅→石墨、石墨→浅、缺字段、未知值、损坏条目和切项目时队列失效。不可重抓时显示主题空态；可用画布稳定后重新捕获。核对 PNG 像素、项目成员和数据不变，保留原有摘要、完整性检查与原子写入。
- 验证：`tests/ui/` 下 `test_ultraview_preview_sidecar.py`、`test_ultraview_preview_store.py`、`test_ultraview_capture.py`、`test_ultraview_project_session.py` + 主窗状态归属门。

### T6d　屏幕复制与 Batch 输出隔离

- `chart_stack/stack.py::_combined_split_pixmap` 用两张 `#202124` 图输入，修复前 8 px 拼缝为纯白。检查 `capture_explicit_export_pixmap` 的单窗、双窗、分析页含切片、游标、Pin 和标注，采样拼缝、补边与背景。两套主题各检查复制和共用路径的显式保存，尺寸与位置不变。
- GUI 的 `OutputPanel.get_outputs()` 保持白底；底层 Batch 单独传三种背景，比较两套 UI 主题下同一输出配置的实际 PNG 背景、alpha 与曲线。不能只看几何 parity，不把应用主题引入 Batch 渲染器。
- 验证：`tests/ui/test_chart_stack.py`、`tests/ui/test_pinned_cursor_capture.py`、`tests/ui/test_batch_output_panel.py`、`tests/test_batch_render_qt.py` 的 PNG 主题用例、`tests/test_batch_qt_render_parity.py`、`tests/test_batch_render_import_boundary.py`。

## T7　完整取值与视觉验收工具

- 补全 `graphite.py` 各组，取消按浅色键自动生成的占位值。按 Spec §3.3 以 hover 略亮、按下略暗为起点，最终以对比度和状态辨识为准。新增 `tests/ui_kit/test_theme_contrast.py`，验证真实角色组合、透明叠加、菜单/选中行弱化字、按钮各态和网格。浅色既有未达标项按具体颜色对登记，只许缩小。
- 新增 `scripts/probe_theme_coverage.py`：重放 T0 和 T2.6，加密集图、热图切片、完整 UltraView 画板与旧项目恢复、Batch 弹层、Cockpit 实时卡片、菜单/tooltip。报告相对亮度 > 0.85 的连通块位置、面积和所属控件，按限定区域标记白字、用户内容等允许项。再按角色对比基底/文字/边线/图标，抓中亮度浅块、暗底黑字、错误强调和消失的图标。用故意残留浅块、缺箭头和低对比文字的反例证明能报警。
- 修订 `scripts/probe_ui_chrome.py` 的 `_text_ink_right` 和步进箭头检测：原先按绝对深色像素判断，暗底可能误报间距或让空白箭头通过。改按局部底色差或有/无字形差分。两主题都用正反例验证，保留原几何门槛。
- 验证：整表、共用控件、高风险组合、独立采集、浅色门 + 两主题对比度与探针正反例。石墨无未解释亮块、缺失图标或未处理近色组合。留存自动差异清单，人工只复核代表场景和异常。

## T8　入口与文档

- 在现有设置菜单加「外观：Precision Light / 石墨」，用 `ui_kit/menu_button.py` 工厂。写入 `appearance/theme` 后提示重启，明确当前与待生效值，写入失败要反馈。不得运行中重装 QSS。
- 隔离设置，分别启动 Analyzer 和独立 Cockpit 的 GUI 入口。验证默认浅色、保存后重启、切回、环境覆盖、无效偏好及无效环境值与有效偏好共存。检查实际生效主题和控件像素，不只查源码顺序。
- 同步 `mf4_analyzer/help/TraceLab-使用说明.html`、`docs/analyzer/user-guide/user-guide.html`、`ui/hints.py`、`ui/quickref.py`，说明重启、范围外项目、复制与 Batch 输出差异；`docs/analyzer/user-guide/qss-maintenance.md` 写明角色、两主题和护栏。D6 未决定前不升版本。
- 验证：`tests/ui/test_menu_button_contract.py`、`tests/ui/test_qsettings_isolation.py`、`tests/ui/test_hints.py`、`tests/ui/test_quickref.py`、`tests/test_help_content.py`、`tests/ui_kit/test_theme_registry.py`、`tests/test_startup_import_boundary.py` + UI 边界、浅色门。

## T9　最终验收

- 同一稳定快照分别记录浅色门、石墨覆盖、样板前后对照、项目往返、预览恢复和复制/导出结果。可复用未受后续修改影响的证据。逐项注明平台、主题、DPR、数据、状态和未验证项。
- Cocoa 真机：两主题各跑修订后的 `scripts/probe_ui_chrome.py` 的 `menu-buttons`、`subcontrols`；前台检查 AA 细线、曲线区分、双游标、读数、Pin、弹层和品牌。两主题各跑 `scripts/benchmark_timedomain_interaction.py --assert-standards`，不放宽门槛。
- 仅合并验收时由一个协调者负责一次全量。先核对已有结果、pytest 进程与工作目录；稳定快照上按默认环境先 `--ignore=tests/acquisition_ui`，完成后独立进程跑 `tests/acquisition_ui`，串行、前台执行。前后记录 HEAD 和脏文件范围；快照变化、崩溃或中断标 `UNVERIFIED`。不再按主题重复跑全量。
- Windows Full / Lite / Lite Modular 新冻结包分别验证两主题启动、重启偏好、正常及只读图标回退、带数据工作区与复制。不可用项标 `UNVERIFIED`，不得用源码或 offscreen 结果代替。

## 聚焦验证索引

| 门 | 用例 |
| --- | --- |
| 整表 | `tests/ui_kit/` 下 `test_qss_*.py`、`test_stylesheet_parses`、`test_control_style`、`test_icon_cache`，以及新增的 `test_theme_registry`、`test_qss_literal_ratchet`、`test_theme_contrast` |
| 共用控件 | `tests/ui_kit/` 下 `test_menu_button`、`test_search_field`、`test_segmented_choice`；`tests/ui/` 下 `test_menu_button_contract`、`test_combo_popup_shell`、`test_qmenu_density`、`test_glass_tooltip` |
| 高风险组合 | `tests/ui/` 下 `test_batch_header_render`、`test_batch_method_buttons`、`test_surface_layering`、`test_view_tabbar`、`test_inspector` 与 `test_ultraview_chrome` 中和样式相关的用例；`tests/ui_kit/test_ultraview_style.py` |
| 采集 | 单独进程跑 `tests/acquisition_ui/test_visual_stylesheet_contract.py` |
| UI 边界 | `tests/ui/test_no_lambda_signal_connections.py`、`tests/ui/test_import_boundaries.py`；涉及 QSS 加 `tests/ui_kit/test_qss_border_shorthand.py`，涉及主窗加状态归属门 |
| 主窗状态归属 | `tests/ui/test_main_window_state_ownership.py` |
| 绘图边界 | `tests/ui/test_pg_canvas_backref_invariants.py`、`tests/test_signal_no_gui_import.py`、`tests/test_batch_render_import_boundary.py`；涉及 UI 导入加 UI 边界 |

索引只选本批相关项，新增用例从创建时起纳入。已通过且输入未变的门不重复跑。

## 风险与回退

- 启动选错主题：复核实际导入链与设置来源；AST 只检查导入写法，不能证明时序。
- 浅色差异、显示色写回或旧预览串色：停在当批，保存最小复现与差异，修复后复跑受影响门。不覆盖基线，不自动回退他人的提交。
- 石墨视觉未达标：先区分取值、角色共用、层叠、手绘与缓存。只有纯取值问题才局限于 `graphite.py`；角色冲突退回对应任务，不以调色掩盖。

## 执行记录

### 2026-12-13 · T0、T1（T1 已提交 `5a74d5a5`）

- **T0 基线**：HEAD `393bc795`。浅色渲染样式表（图标路径替换为固定假路径）SHA-256 为 `d3918547…b7a641`，共 190,680 字符，连跑两次结果一致。字面色清单：QSS 954 处（含 `rgba()`，已去注释），`ui/`、`ui_kit/`、`acquisition_ui/` 的 Python 字符串字面量里有 946 处六位色值（含 `themes/` 和数据色模块，比 spec §2 里「约 520」的口径宽），另有 81 处 `QColor(r,g,b)`、7 处 `setPalette`。13 张 offscreen 截图；整表门与共用控件门共 552 条全部通过。证据位于 `.state/graphite-theme/`，探针脚本是 `.state/graphite-theme/theme_probe.py`。
- **T1 实现**：`theme_choice.py` 的优先级为 `TRACELAB_THEME` > `select_theme` > 默认值，首次解析后冻结，冻结后再选不同主题会抛 `RuntimeError`，未知主题名会写 warning 后回落。`themes/active.py` 按主题 id 导出 8 个颜色组和 `THEME_NAME`。`themes/graphite.py` 暂用两档占位灰。`control_style`、`icons`、`layout_diagnostics`、`file_navigator`、`import_notice` 改为从 `active` 读取。`app.py` 和 Cockpit 演示入口在加载 GUI 之前调用 `select_theme(read_theme_preference())`。新增 `tests/ui_kit/test_theme_registry.py`（15 条），并登记到 `qss_sheet` 路由。
- **T1 验证**：浅色渲染 SHA 与 T0 相同；13 张截图 SHA 与 T0 逐张相同。聚焦门 831 条通过、1 条失败；采集契约 2 条通过；门禁路由测试 27 条通过。唯一的失败是 `test_dbc_choice_dialog.py::test_long_dbc_candidates_and_conflict_details_fit_viewport`，在未改动的 `393bc795` 临时 worktree 上同样失败，属既有红，与 QSS 模块化计划 §6 的记录一致。石墨占位截图证实，目前只有已经接入 token 的少量控件变灰，其余界面仍是浅色，等待 T2–T6 迁移。

### 2026-12-13 · T2（已提交 `19615d26`，基于 `5a74d5a5`）

- **改名**：用颜色命名的 9 个键全部改成按用途命名，对照表见 spec §3.2，也存在 `.state/graphite-theme/t2-renames.json`。`SURFACE_COOL_BG` 实际一直被当作行分隔线使用，所以改名为 `SURFACE_ROW_DIVIDER`。改动范围：21 个 QSS 分片、`precision_light.py`、`control_style.py`、`pill_switch.py`、`motion_button.py`，以及 2 个测试断言。旧名只在历史 spec/plan 中残留，按规则不改。没有发现动态拼接键名的写法。
- **护栏**：`test_theme_registry.py` 新增 `test_theme_keys_name_a_purpose_not_a_color`，检查所有主题键和 UltraView token 都不含颜色词；用 9 个旧名做反例，全部会被拦下。
- **验证**：浅色渲染 SHA 仍是 `d3918547…b7a641`，13 张截图与 T0 逐张相同。`select_test_gate --from-diff` 选出的 owner 用例，加上 `pill_switch` 的两组用例（该文件在路由表里没有登记），共 1437 条通过、1 条失败；失败的仍是 T1 记录的既有红（DBC 视口），采集契约 2 条通过。没有跑全量。

### 2026-12-13 · T2.5（未提交，基于 `19615d26`）

- **评审**：按 Codex 修订版执行前核对过引用路径与代码断言（`get_color` 读 pen、拼缝 `fill(Qt.white)`、Batch `image_background="white"`、对比度数值、旧映射碰撞），均与代码一致；分目录计数以本修订版为准（合计 954）。
- **拆键**：新增颜色组 `CONTROL_ROLE_COLORS`（主操作底/顶/悬停/按下/确认悬停/边/字，「打开」底/边/字/悬停/按下，焦点线，编辑选区底/字，下拉选中底/字，勾选框框线/底/悬停/勾选底/勾/禁用，开关轨道与滑块开/关，进度块），浅色取值沿用原来的拼写。迁移的消费者：`controls/button_roles.qss`、`message_box.qss`、`dialogs/message.qss`、`dialogs/channel_config.qss` 的主操作，`check_indicators.qss`（顺带迁出 6 个字面色），`inputs.qss` 焦点与选区，`input_subcontrols.qss` 下拉选中项，`batch/results.qss` 进度块，`analyzer/toolbar.qss` 的「打开」，`PillSwitch`、`MotionButton` 主操作和勾选图标。Cockpit「连接」按钮的白字是小写 `#ffffff`，与主操作字的拼写不同，留给 T3 按目录处理。
- **透明色组**：新增 `QSS_ALPHA_COLORS`，原样保留 `rgba()` 文本，接入 `CONTROL_QSS_TOKENS`，但不进入只接受 HEX 的 `CONTROL_THEME_COLORS`。`control_style.parse_qss_rgba` 校验小数 alpha 和整数 alpha，非法值报错并指明键名。本批迁入工具栏「打开」分隔线和 `controls/menus.qss` 的 4 处。
- **石墨覆盖分片**：新增 `qss_source.QSS_THEME_OVERLAYS` 与 `qss_manifest(theme)`。石墨的整表在 `analyzer/toolbar.qss` 之后接入 `themes/graphite/toolbar_open.qss`，把「打开」和箭头改成普通操作配色；浅色整表不含这部分字节。安装仍走一次 `load_stylesheet`。`validate_qss_inventory`（含冻结包校验）覆盖全部分片。诊断主题哈希纳入新组。
- **护栏**：
  - 新增 `tests/ui_kit/test_theme_roles.py`，已登记到 `qss_sheet` 路由。检查四类：每个角色键只作用于自己的选择器；共用 accent 不再影响已拆出的角色；每个键都有消费者；覆盖分片只设颜色、只作用于锚点分片里的 id。另测 rgba 的解析与报错，以及 PillSwitch、MotionButton 和勾选图标的替代色隔离。
  - `test_theme_registry.py` 增加透明色组的键一致性检查；导入检查补上 `import x.themes.y` 写法，并附正反例。
  - `test_qss_theme.py` 的 accent 替代色探针改为验证用途隔离：改 accent 后主按钮像素不变；新增 primary 模式，只有主按钮变化，图标缓存不变。
  - `test_stylesheet_parses.py` 对石墨整表也做 Qt 解析。
  - 变异检查：把勾选底改回 accent 后测试变红。
- **验证**：浅色渲染 SHA 仍为 `d3918547…b7a641`（190,680 字符），13 张截图与 T0 逐张相同（`.state/graphite-theme/t25-light/`）。QSS 字面色从 954 降到 937。石墨像素替代探针（`.state/graphite-theme/t25-open-probe.txt`）显示：改「打开」底色只影响打开和箭头，改主操作边只影响计算按钮，改勾选底只影响勾选框，改焦点线只影响输入框；改共用 accent 时，这五个控件都不变。
- **聚焦门**（`.state/test-runs/20261213T110134-pid91716`，运行前后 HEAD 与工作区指纹一致）：`select_test_gate --from-diff` 选出的 owner，加上 T2.5 指定的 `test_motion_button`、`test_pill_switch`、`test_toolbar`、`test_inspector`，PillSwitch 与 MotionButton 的相关用例，UI 边界、启动导入边界和 QSettings 隔离，共 1729 条通过、1 条失败；失败的仍是 T1 记录的既有红（DBC 视口）。采集契约 2 条通过。另有 4 条测试原先按字面钉死旧的共用键名（消息框主按钮、勾选框、PillSwitch 源码、QMenu 块正则被 `}}` 截断），已改为断言新的角色键，原有用意保留。没有跑全量。
- **未覆盖**：石墨仍是占位灰，真实取值、带数据场景和 Cocoa 前台复核都在 T2.6；Cockpit「连接」等其余共用 accent 的位置留给 T3 按目录拆分。

### 2026-12-13 · T2.6（未提交，基于 `19615d26` + T2.5；12-13 用户看 Cocoa 对照图后确认方向，放行进入 T3）

- **样板脚本**：新增 `scripts/probe_theme_sample.py`（`--output-dir` 必填且拒绝写进 `docs/`；默认 offscreen 草稿，`--cocoa` 真机；主题取 `TRACELAB_THEME`）。1440×900 固定窗口，真实 `MainWindow`、导入子进程、画布和 paint 路径，没有 HTML、图像滤镜或控件局部覆盖。场景：① 两个来源同名「方向盘扭矩」+ 电机扭矩三曲线叠加、双游标、读数卡与 P1 Pin；② FFT 页真实计算（需先 `_attach_files_to_active_context`，否则 View 无文件、计算不跑），含「打开」、主操作、勾选框、焦点环；③ 控件状态：开关开/关/禁用、主按钮可用/禁用、下拉选中项；④ 动效开/关：`POLICY_LIGHT` 与关闭的开关同时切换，取中间帧与终帧。石墨下样板显式指定曲线色 `#8FB3D9 #D9A066 #8CBF8C`，不改存储值。输出 PNG + `manifest.json`（哈希、取样区颜色与几何）；中间帧与时序相关，不作基线。供 T7 重放。
- **接入的角色**（浅色取值均为原字面拼写）：
  - `SURFACE_COLORS` 新增表面词汇：面板底、输入底、正文/次级/说明/徽标/禁用/激活文字、面板边、分隔线、细线、字段边与悬停边、激活边、浅底、静默填充、抬升浅色、悬停浅色、分区底、激活浅底、滚动柄悬停；外加样板区域的图表工具栏、游标弹层、View 标签、通道行选中、通道复选框框线、检视器底、滤波标签等专用键。QSS 迁移范围：`base/surfaces.qss`、`controls/*` 中的样板控件、`analyzer/{toolbar,file_rows,channel_tree,view_tabs,status_bar,workspace,channel_config_rail,file_attachment}.qss`、`inspector/{panel,actions}.qss`、`charts/{cards,toolbar,cursor,stats_strip,toolbar_choices,hints,navigation_button}.qss`。
  - 新增颜色组 `PLOT_COLORS`：绘图底、坐标轴线、游标线/A/B/悬停、读数文字/分隔/弱化/说明、读数卡底/边/高亮与模式切换。
  - **提前迁移的 T3/T4/T6 消费者**（记录在此）：`ui/toolbar.py` 顶栏 paint，`widgets/channel_tree.py` 文字/展开箭头/选中/复选框，`chart_stack/cursor_pill.py` 卡片底边与模式切换 QSS、读数 HTML，`chart_stack/cursor_display.py` 与 `pg_canvas/cursor.py` 读数 HTML 和游标线，`pg_canvas/canvas.py` 与 `line_canvas.py` 的画布底和 A/B 游标，`_axis_handle.PG_AXIS_NEUTRAL_COLOR`，`inspector_sections/{persistent_top,collapsible,time_filter}.py` 局部样式，`analysis_section_page.py` 对比行底与上边，`ui_kit/combo_popup_shell.py` 下拉视图。
  - 第二个石墨覆盖分片 `themes/graphite/combo_item_selection.qss`（锚点 `controls/input_subcontrols.qss`）：Qt 的下拉菜单委托按 `QComboBox::item` 规则画选中行，否则退回输入框的文本选区色；浅色两者相同，石墨把下拉选中（`#33383F`）与输入框文本选区（`#3D5170`）分开。覆盖契约相应放宽：无 id 的规则只能改锚点已在选择器开头样式化的控件类型，仍只许颜色属性。
  - `graphite.py` 改为 `_REAL` 真实值 + 其余键占位灰；未知键报错。
- **浅色门**：渲染 SHA 仍为 `d3918547…b7a641`（190,680 字符）；T0 13 张截图逐张相同；样板浅色时域/状态/下拉与改动前 v0 逐张相同；FFT 因 v0 无数据（未挂文件）以 v2 为新基线，之后各轮逐张相同（`.state/graphite-theme/t26-precision_light-v2…v8`）。QSS 字面色 937 → 740（analyzer 57 · base 0 · controls 12 · inspector 43 · charts 53 · dialogs 217 · batch 98 · cockpit 113 · ultraview 147）。
- **石墨度量**（`.state/graphite-theme/t26-contrast.txt`、`t26-geometry.txt`）：26 组对比全部达标（正文/面板 10.39，说明文字/面板 5.26，主按钮 5.25，焦点环/输入 5.06，勾选底/面板 5.26，坐标轴/绘图底 4.73，游标 A/B 5.67/7.03，读数说明 4.60，四条样板曲线 6.00–7.62；禁用文字 3.40 按 WCAG 豁免）。为达标把复选框框线从 `#6B6D72` 提到 `#76787C`、读数弱化文字改 `#8E8B85`。两主题 17 个取样区几何完全一致，截图尺寸一致；动效开/关终帧颜色相同。
- **Cocoa 真机**：`.state/graphite-theme/t26-{precision_light,graphite}-cocoa/`（2880×1800 @2x，PingFang SC 13pt），对照图 `t26-review/`。真机发现 offscreen 未暴露的两处浅块（分析页底栏 `#fbfcff`、「谱参数」标题字 `#111827`）并已修复。
- **未覆盖**（留给后续批次）：BOSCH/博世华域 logo 在暗底上不可读（T6 图片资产）；「已加载」导入提示卡与检视器「拖到横坐标带」提示卡仍为浅色（T4 / import feedback）；P1 卡片未勾选行的圆点取不到通道色（样板数据的 Pin 记录无颜色，回退色未主题化）；图表工具栏禁用图标对比偏低；Pin/关闭小按钮、比较开关、右键菜单、标注、热图、FRF、UltraView、Batch、Cockpit、对话框全部未动；FFT 频率游标线（`#1769e0/#d97706`）未接入。
- **测试改动**：9 条视觉契约测试原先从 QSS 模板按 `}` 切块断言浅色字面值，被 `{{TOKEN}}` 截断（与 T2.5 的 QMenu 密度同因）。新增 `tests/ui_kit/_qss_parse.load_rendered_light_qss()`（模板填入浅色 token，正是 T0 哈希钉住的原表），这些测试改读它，断言本身不变。`test_qss_palette_ratchet` 按提示把不同 HEX 上限 208 → 190。`test_theme_registry` 的透明色检查从「石墨与浅色 alpha 文本相同」（占位期假设）改为「同一 alpha 写法」。`test_theme_roles` 覆盖分片契约放宽见上。
- **聚焦门**（`.state/test-runs/20261213T114251-pid1499`，前后 HEAD 与工作区指纹一致）：`select_test_gate --from-diff` 的 owner ∪ T2.5 清单 ∪ T2.6 指定（`test_pg_timedomain_canvas`、`test_pg_line_canvas`、`test_pinned_cursor_capture/facts/panels`、`test_cursor_pill_formatting`、通道树、分析页、折叠、滤波面板、状态所有权、批渲染导入边界与渲染一致性、signal 无 GUI），共 3572 条通过、1 条失败（仍是 T1 记录的 DBC 视口既有红）；采集契约 2 条通过。没有跑全量。
- **放行**：浅色门、对比与控件状态通过；12-13 用户看 Cocoa 对照图后确认视觉方向，放行进入 T3。

### 2026-12-13 · T3（未提交，基于 `19615d26` + T2.5 + T2.6）

- **棘轮**：新增 `tests/ui_kit/test_qss_literal_ratchet.py`（登记 `qss_sheet` 路由），去注释后按分片数 6 位 HEX 与 `rgb(`/`rgba(`，以 T2.6 后的 740 处 / 44 个分片起步，只许下降，未列出的分片必须为 0；对象名 `#cafeBar` 之类不计（正则后瞻排除）。变异检查：往 `controls/menus.qss` 追加一处字面色立即红。每批同步下调；旧 `test_qss_palette_ratchet` 的不同 HEX 上限 190 → 148 → 121 → 74 → 38 → 0。
- **迁移方法**：按「属性类别 + 选择器 id/属性值 + 子控件 + 状态」给每处字面色起用途键（如 `WORKSPACE_TOAST_SUCCESS_EDGE`、`DIALOG_DBC_CHOICE_STATUS_MISSING_BG`、`COCKPIT_REC_INDICATOR_RECORDING_TEXT`）；与 T2.6 表面词汇同类同拼写的（面板底、正文、说明文字、字段边等 21 个）复用 `SURFACE_*`，渐变端点按位置拆键。浅色值逐字保留原拼写，层叠顺序与选择器不动。同一组件在 `ultraview/page.qss` 与覆盖层 `islands.qss` 取值不同的，覆盖层键加 `_ISLAND`；`LibraryAdd` 的 add/remove 两态拆成 `_ADD_ACTION` / `_REMOVE_ACTION`；属性值里的颜色词（`level="green"/"yellow"/"red"`）改为 OK / CAUTION / FAULT，键名不含颜色词。
- **新颜色组**（`themes/active.COLOR_GROUP_NAMES` 登记，石墨全部占位，T7 取值）：
  - `WORKSPACE_COLORS`（新模块 `themes/workspace.py`）109 键：controls / inspector / analyzer / charts 剩余 165 处。
  - `BATCH_COLORS` 追加 50 键：batch 98 处。
  - `DIALOG_COLORS`（`themes/dialogs.py`）133 键：dialogs 217 处（id 里历史遗留的 `Html` 段不进键名）。
  - `ULTRAVIEW_COLORS`（新模块 `themes/ultraview.py`）104 键 + 透明色 14 键：ultraview 147 处。
  - `COCKPIT_COLORS`（新模块 `themes/cockpit.py`）50 键：cockpit 113 处（Cockpit 分片同在主 manifest，浅色哈希一并覆盖）。
  - 透明色统一进 `QSS_ALPHA_COLORS`（工作区 4、UltraView 14）。四个分区组与 `BATCH_COLORS` 一样并入 `CONTROL_THEME_COLORS`。
- **UltraView 框架色接入主题**：`themes/ultraview.py` 新增 `ULTRAVIEW_FRAME_COLORS`（21 个 HEX：画布、实底/软底/浅底、墨色/弱化/静默、品牌、选中五态、成功/警告/危险/危险浅底、碰撞墙、旧注意色）与透明组 `ULTRAVIEW_FRAME_ALPHA`（10 个：画布点/线、三种辉光、表面/霜面/霜边、线/强线；登记 `ALPHA_GROUP_NAMES`，石墨占位保留整数 alpha 写法）。`ultraview_style.ULTRAVIEW_PALETTE` 保留全部小写角色名与顺序，框架角色改读当前主题；分析类别色（time / fft / fft_time / frf / order 及其 wash/line，共 15 个）是数据色，仍在 `ultraview_style.py` 字面保留，归 T6b（原写 T5，有误）。`ULTRAVIEW_QSS_TOKENS` 接口不变。浅色下新旧 `ULTRAVIEW_PALETTE` 逐键逐值、顺序都相同。
- **测试改动**：`test_theme_registry` 的具体主题模块清单改为从 `themes/` 目录推导（新模块自动受「只经 active 读取」护栏约束）；`test_theme_roles` 的角色作用域检查对分区键（`WORKSPACE_ / BATCH_ / DIALOG_ / ULTRAVIEW_ / COCKPIT_` 前缀，一键一组件，不是共享角色）只要求有 QSS 消费者；`tests/ui/test_view_tabbar_mount.py::test_time_bottom_dock_has_compare_row_chrome` 与 T2.6 那 9 条同因（按 `}` 切模板被 token 截断，T2.6 门未选到），改读 `load_rendered_light_qss()`，断言不变。
- **浅色门**：每批后渲染 SHA 均为 `d3918547…b7a641`（190,680 字符）；结束时 T0 13 张截图逐张相同（`.state/graphite-theme/t3-light-t0.log`）；T2.6 样板浅色 5 张与 v8 逐张相同（`t3-precision_light-end`）。
- **石墨检查**：样板 22 个取样区的颜色与几何与 T2.6 v8 完全一致（已验证的真实值没有被迁移波及）；时域/FFT 两张图与 v8 的差异只在 T2.6 记为「未覆盖」的浅块（导入提示卡、速查按钮、DB 参考管理按钮），现在显示占位灰，T4/T7 处理；第一批之后到结束逐像素不变。替代色探针（`.state/graphite-theme/t3_substitute_probe.py` → `t3-substitute.txt`）：四个分区组 396 键无死键，两主题整表无未解析 token；去注释后石墨整表里没有任何「浅色独有」的 HEX 或 rgba（唯一命中 `#f5f8ff` 是 `UV_TIME_WASH` 数据色，与浅色悬停浅底同值，按 T6b 归属列入允许项）。
- **结束状态**：44 个分片字面色全部为 0（`FROZEN_LITERALS = {}`），QSS 里不同 HEX 为 0。
- **聚焦门**（`.state/test-runs/20261213T125932-pid7168`，前后 HEAD 与工作区指纹一致）：`select_test_gate --from-diff` 的 owner ∪ T2.6 清单 ∪ 全部读 QSS 模板的测试（36 个文件）∪ UltraView 色板消费者（`test_ultraview_style/page/chrome/author_chrome/selection_toolbar_contract/card_actions`）∪ 字面色棘轮，共 4055 条通过、1 条失败（仍是 T1 记录的 DBC 视口既有红；浅色整表逐字节不变，与本批无关）；Cockpit 采集门在独立进程跑 `tests/acquisition_ui/test_visual_shell.py` + `test_visual_stylesheet_contract.py`，11 条通过。没有跑全量。
- **未覆盖**：新增分区键在石墨下都是占位灰（T7 取值）；Python 侧手绘与局部样式表里的颜色（导入提示卡、Batch 手绘、tooltip、UltraView 画布/合成器、Cockpit 迹线等）属 T4–T6；UltraView 分析类别色与 FFT 频率游标线属 T6b（原写 T5，有误）；本批没有 Cocoa 截图（只改 token 接线，浅色逐字节不变、石墨已验证区域逐像素不变）。

### 2026-12-13/14 · T4（未提交，基于 `19615d26` + T2.5–T3）

- **棘轮**：新增 `tests/ui/test_python_color_literal_ratchet.py`，扫描 `ui/`、`ui_kit/`、`acquisition_ui/` 的 HEX、`rgba()`、QSS 颜色名、`QColor(r,g,b)`、`QColor("name")`、`Qt.white/black…`、颜色名符号上的 RGB 元组（全透明 4 元组不计）。`EXEMPT` 按「文件 + 符号」登记：`data`（曲线回退色、分组卡类别色、标注编号白字等用户内容）、`compat`（兼容解析表）、`spec5`（速查面板、启动页等 §5 豁免）。`T6_HANDOFF` 登记 19 个绘图/复制/缓存文件；`T6_HANDOFF_SYMBOLS` 登记散在 T4 文件里的 3 个复制/合成点（`AnalysisSectionPage._compose_pixmaps`、`ChartStack._combined_split_pixmap` 的 `Qt.white` 底，`cursor_pill._CURSOR_PREFIX_COLORS` 与画布前缀同值）。登记项必须仍命中字面色，否则测试失败。`FROZEN_LITERALS` 只许缩小，终态 143 处 / 23 个文件，其中 140 处在 T6 文件，T4 范围内只剩上述 3 处。
- **迁移**：分三批共约 70 个文件，按 弹窗/菜单/tooltip → 通道树、View、工具栏、图表卡、Inspector、游标浮层、标注 → Batch 手绘与对话框 → Cockpit → UltraView 与 `ui_kit/icons.py` 的顺序进行。形式为 `GROUP["KEY"]`、`theme_text("…{{KEY}}…")`、f-string 中的 `{GROUP['KEY']}`、`theme_qcolor(GROUP["KEY"], a)`。新增键进对应分区组（WORKSPACE/BATCH/DIALOG/COCKPIT/ULTRAVIEW 与 `QSS_ALPHA_COLORS`），石墨全为占位值，T7 取值。Cockpit 等级色共用 `COCKPIT_LEVEL_OK/CAUTION/FAULT/OFF`。曲线回退色收进 `_color_utils`（`RECORD_/FFT_CURVE_FALLBACK_COLOR`、`PLACEHOLDER_CURVE_COLOR`、`CURVE_PICKER_DEFAULT_COLOR`），View 默认色收进 `view_state.DEFAULT_VIEW_COLOR`，这些是数据色，留给 T6b 的显示映射。`cursor_pill` 与对比行改掉 `.replace()` 兼容链。`test_theme_roles` 统计 consumer 时把 Python 侧 `"KEY"` / `{{KEY}}` 也算上。
- **局部 `setPalette`**：共 8 处：channel_editor、result_details 两处、combo_popup_shell 两处、persistent_top 状态字这 6 处全部改读主题键；tool_rail 两处只设透明，不涉及颜色。
- **去装饰**：`themes.active.DECORATIVE_EFFECTS`（浅色 True、石墨 False）。石墨下关闭的项：UltraView 入口按下阴影、底色渐变与光谱字/下划线渐变（改为光谱中段平涂）；`canvas_host` 底色渐变、三处径向辉光与地平线虚线；`compositor` 导出底的渐变与辉光（与实时画布一致）；`ghost_overlay` / `viewport_feedback` 边缘渐隐带（保留边线）；库卡片选中阴影；导入提示卡阴影；`pill_switch` 轨道/旋钮、`motion_button`、`selection_indicator` 的渐变（改为顶色平涂）；`glass_tooltip` 不透明（alpha 255）。`paint_laser_glow` 是激光指示点的功能性光晕，保留。浅色走原分支。
- **静态资源**：图标缓存文件名本身含色值，正常情况下两主题互不覆盖。缓存不可写时会回退到随包 PNG，原先只有浅色一套。现新增 `icons.packaged_fallback_dir()`：浅色仍为 `ui_kit/resources/qss_icons/`（14 张逐字节不变），石墨用 `qss_icons/graphite/`，由 `generate_packaged_icon_fallbacks()` 在 `TRACELAB_THEME=graphite` 下生成。三份 Windows 构建脚本对整个 `ui_kit/resources` 做 `--add-data`，子目录随包。新增 `test_every_theme_ships_a_complete_fallback_set_in_its_own_colors`：逐主题子进程核对目录与每张 PNG 的主色等于该主题 `_ARROW_SPECS` 色值。**T7 改了石墨箭头色后要重新生成这一套**。
- **待决（logo）**：`assets/branding/bosch_hasco_logo.png` 在 T2.6 的 Cocoa 截图（2880×1800）中，红色 BOSCH 字标可读，黑色「博世华域转向系统有限公司 / BOSCH HASCO STEERING SYSTEMS」在石墨顶栏上几乎不可读。仓库内没有深底品牌版本，按约束不反色，**等用户提供深底版或决定处理方式**（例如浅色衬底片）。
- **踩坑**：迁移脚本对「f-string 与普通串隐式拼接」把 `{GROUP['K']}` 写进了普通串，不插值也不报错（`author_chrome` 5 处、`presets` 4 处）。已修复，并加 token 级扫描（非 f 串中出现 `{X_COLORS[` 即报）复查全部改动文件，结果为 0；另有静态检查确认代码引用的键在主题组里都存在。
- **浅色门**：渲染 SHA `d3918547…b7a641`（190,680 字符）不变；T0 13 张逐张相同；T2.6 浅色样板相同。逐批做了浅色常量等价比对（模块/类常量新旧值相同，差异仅为新增导入与 `#fff`→`#ffffff` 等等值写法）。
- **石墨检查**（offscreen 草稿）：与 v8 相比，`time-overlay` / `fft` 的差异在 Python 侧 chrome 改为占位灰的位置；`states` / `motion-end` 的差异是 pill 开关、动效按钮由渐变改为平涂（已放大目检）。本任务没有 Cocoa 复拍。
- **门禁**：批 2 owner（231 文件）9030 通过，失败已在干净 HEAD worktree 复现为既有红（spectrogram nfft cache key、3 条 fft_time `max_amplitude_bytes`、2 条 channel_editor_export、4 条 chart_card `_ElidedLabel`、DBC viewport）。批 3 owner（207 文件，`select_test_gate --files` ∪ 按模块名反查）5994 通过，2 失败，均为上述 `max_amplitude_bytes` 既有红（测试替身缺参数）。前后工作区指纹一致。资源/主题小门（icon_cache、packaging_imports、qss_theme、toolbar_branding、import_boundaries、两个棘轮、theme_roles/registry、windows_build_script、glass_tooltip、pill_switch）234 通过。采集门 `tests/acquisition_ui` 独立运行 373 通过。
- **未覆盖**：石墨新键全为占位值（T7）；应用级 QPalette（T5）；140 处绘图/复制/缓存字面色与 3 个移交符号（T6）；logo 待决；Cocoa 真机复拍留到 T7 取值后。

### 2026-12-14 · T5（未提交，基于 `19615d26` + T2.5–T4）

- **实现**：新增 `ui_kit/app_palette.py`。`build_app_palette(spec)` 把「角色名 → HEX」建成 QPalette：普通角色名写入 Active/Inactive/Disabled 三组，`Disabled.<角色>` 再覆盖 Disabled 组；未知角色或非法颜色直接抛错，不会静默留下浅色角色。`install_app_palette(app, spec)` 在 `spec is None` 时什么也不做。`stylesheet.load_stylesheet` 的第一步调用 `install_app_palette(app, APP_PALETTE)`，此时 Fusion 已就绪、QSS 尚未安装；Analyzer 与独立 Cockpit 两个入口都走这里，各只调用一次。
- **取值**：`themes.active.APP_PALETTE`。浅色为 `None`，即不安装。石墨在 `graphite.py` 中由现有 token 派生，共 28 项：Spec §3.5 的 13 个角色，加上 BrightText、LinkVisited（与 Link 同色，避免出现紫色）、Fusion 斜面用的 Light/Midlight/Mid/Dark/Shadow（新增 `_BEVEL_DARK` / `_BEVEL_SHADOW` 两个常量），以及 Disabled 组 8 项（文字降为 `_TEXT_3`，底色取 `CONTROL_DISABLED_BG`）。
- **有效调色板**（独立进程，`tests/ui_kit/test_app_palette.py`）：
  - 浅色：Analyzer 与 Cockpit 生产路径安装后，三组 13 个角色与 Fusion 原值逐一相同。
  - 石墨：Analyzer 在 `install_glass_tooltips` 用 `_TooltipWakeStyle` 包一层 `setStyle` 之后，调色板仍完整保留；独立 Cockpit 路径也一致；三组逐角色等于 token，`QToolTip.palette()` 同步变化。
- **像素**（独立进程）：
  - 裸控件（无任何应用 QSS）：`QTableView` 交替行等于 AlternateBase；`QTextBrowser` 的三个主色依次为 Base / Link `#7a9cc6` / Text；`QMenu` 是暗色。
  - 生产路径：链接与正文同上，viewport、浏览器底和菜单均为暗色（相对亮度 < 0.25）。
- **浅色门**：渲染 SHA `d3918547…b7a641` 不变；T0 13 张逐张相同；浅色样板相同。
- **石墨样板**（offscreen，与 T4 结束时对比）：只有 `time-overlay` / `fft` 共 202 个像素变化，全部是禁用图标（图表工具栏的后退/前进、Pin 卡片的 ✓）。Qt 生成禁用图标时按 Window 色混合，此前混合用的是 Fusion 浅色，禁用态与启用态几乎一样亮，现在正确变暗。这对应 T2.6「图表工具栏禁用图标对比偏低」一项：改善的是禁用态与启用态的区分，禁用图标本身的取值仍随 T7 调整。
- **门禁**：`select_test_gate --files`（stylesheet / app_palette / 三个主题模块）的 owner ∪ 整个 `tests/ui_kit` ∪ `test_glass_tooltip` ∪ `test_startup_import_boundary`，共 734 条通过；采集门 `tests/acquisition_ui` 独立运行 373 条通过；前后工作区指纹一致。
- **未覆盖**：macOS 原生文件对话框与颜色选择器跟随系统外观、不跟随应用主题，按 Spec §3.5 写进用户文档（随 T8 文档任务处理）；石墨占位键仍待 T7；本任务没有 Cocoa 复拍。

### 2026-12-14 · T6（未提交，基于 `19615d26` + T2.5–T5）

- **T6a 颜色读写隔离**：新增 `ui/data_color.py`（`display_data_color` / `remember_stored_color` / `stored_curve_color`，属性名 `_tracelab_stored_color`）。曲线 item 记存储色，pen 画显示色，编辑器、`_curve_color`、`_PgLineHandle.get_color()` 只读存储色，不从 pen 反读。`tests/ui/test_chart_color_readback.py` 用真实 `ChartOptionsDialog` 覆盖频谱与预览「只改标题不新增 line_colors」、改色与清除覆盖，并用 `_chart_color_roundtrip_probe.py` 跑浅→石墨→浅六种操作。
- **T6b 映射**：GUI 中立的 `mf4_analyzer/data_display_color.py::display_color(theme_id, color)`（lru_cache，不引 Qt、不读偏好）。浅色恒等；石墨保色相，OKLab 明度走单调分段 `(0,.50)(.35,.64)(.80,.93)(1,.97)`，色度只在出 sRGB 色域时二分压缩，C<0.02 的近灰保持中性，非 HEX 原样返回。**解读**：默认色板按 HEX 走同一条连续映射，`_GRAPHITE_CALIBRATED` 预留为空，等实图复核后再人工校准，不凭名称或来源猜。
- **T6b 报告**（`scripts/report_graphite_data_colors.py`）：五套文件色板（跨文件同槽、同文件跨槽）+ View `_PALETTE` + 轴组色共 294 对，0 处新合并，石墨底 `#202124` 上最弱对比 5.09（`#334155→#8292a9`）。OKLab 距离 <0.04 的 4 对列入实图复核：file2 `#ef4444/#f43f5e`、file4 `#f87171/#fb7185`（浅色下本就 <0.04）、slot3 `#f97316/#fb923c`（0.0385）、slot5 `#6d28d9/#7c3aed`（0.0394）。`tests/test_data_display_color.py` 9 条。
- **T6b 接线**：时域曲线/符号/虚线伴随线/轴文字/内嵌标签与成员 HTML（`overlay_axes`、`canvas`、`renderer`）、密集光栅（`dense_raster` 取显示色，缓存键随之区分）、采样环、读数 HTML（`plot_helpers`、`cursor_pill`、`cursor_display` 块色）、备注（点/引线/标签）、通道树色块与拖拽预览、轴组色点、View 标签色点/溢出菜单色块/卡片焦点条、UltraView `_ColorDot`、FRF 三条曲线（淡化线 `preblend` 到 `PLOT_BG`，浅色仍得 `#bfd6f6`）、热图切片曲线、Cockpit 迹线。UltraView 五类分析色：浅色字面不变；其他主题主色走映射，wash/line 由主色混入当前主题实底（`_CATEGORY_COLORS` 登记为 data）。热图 colormap、ink、AA、计时器、View 单次结算未动。
- **T6b 界面字面量**：T6 移交文件里 140 处字面色清零。新增 `PLOT_COLORS` 36 键（空态、极值标记、频域 A/B 游标、阈值线、过期横幅、切片标记与读数、备注点与标签底、标注光标、提示框、分屏线、Pin 系列），石墨给真实值；UltraView 导出合成器 11 键、Cockpit 4 键按 T4 惯例石墨占位、T7 取值。数据回退色收进 `_color_utils`（`UNKNOWN_CURVE_COLOR`、`CURVE_FALLBACK_COLOR`、`REMARK_FALLBACK_COLOR`、`FRF_RESPONSE_COLOR`、`FRF_COHERENCE_COLOR`）。`canvases.py` 删掉无人引用的 6 个颜色再导出。棘轮的 `T6_HANDOFF` 文件表取消；修复中发现 `empty_hint` 与过期横幅以 `mkBrush(*tuple)` 消费填充色，改成 QColor 后同步去掉 `*`。
- **T6c**：sidecar 元数据写 `theme`；缺字段按浅色，未知值或与当前主题不同的条目在 `open_preview_sidecar` 里跳过（`theme_skipped_refs`，记 info 日志，不进「总览布局无法识别」提示），`publish_sidecar_image` 对分批队列再查一次。跳过的图不进 store，再次保存不会带出。
- **T6d**：`ChartStack._combined_split_pixmap` 与 `AnalysisSectionPage._compose_pixmaps` 的拼缝改 `PLOT_BG`（浅色 `#ffffff` 不变）。Batch 不读 GUI 主题，两主题进程渲染 white/transparent/dark 的 PNG 像素哈希相同。两处移走后 `FROZEN_LITERALS` 从 143 清零，`T6_HANDOFF_SYMBOLS` 一并删除。
- **新增测试**：`tests/ui/test_theme_capture_boundary.py` + `_theme_capture_probe.py`（浅色进程内：他主题/未知/非字符串主题条目跳过且无警告、跳过的图不随再次保存带出、分批发布再查主题；独立主题进程：浅→石墨→浅 sidecar 四种组合、两主题拼缝取样与尺寸、Batch 三种背景 PNG 像素哈希在两主题进程一致）。`display_color` 浅色改在缓存外直接返回原对象（原先经 lru_cache 可能返回相等的另一个字符串对象，恒等测试在长序列里偶发失败）。导出光晕键按用途命名（`ULTRAVIEW_EXPORT_GLOW_ATTENTION/BASE`）。
- **门禁**：T6b owner 87 个文件 + 边界护栏首跑 540 失败/90 错误，同一根因（上条 `mkBrush(*QColor)`）；修复后重跑失败过的 34 个文件 1488 通过、1 失败（光晕键含颜色词，已改名）。采集门 373 通过。T6c/T6d owner 26 个文件（sidecar/store/capture/project session、主窗状态归属、chart_stack、Pin 捕获、Batch 输出面板/渲染/parity/导入边界、UltraView 导出与样式、T6a 往返等）1024 通过、1 跳过；新边界测试与棘轮/主题注册/映射单测 44 通过。各次运行前后工作区一致。
- **浅色门**：渲染 SHA `d3918547…b7a641` 不变；T0 13 张逐张相同；浅色样板相同。
- **石墨样板**（offscreen 草图）：`time-overlay`、`fft`、`states`、`motion-end` 变化：曲线、读数圆点、轴文字、View 色点改用显示色并相互一致；未做 Cocoa 真机截图。
- **未覆盖**：近色 4 对与默认色板的实图人工校准（`_GRAPHITE_CALIBRATED` 仍空）；UltraView 导出合成器与 Cockpit 新键、UltraView 类别 wash/line 所依的实底仍是石墨占位（T7）；Cocoa 真机复核 AA 与深底细线（Spec §3.4 ink 条，常量未动）；logo 待用户决定。

### 2026-12-14 · T7（工作树，基于 `7c6df5fd`）

- **色板**　17 组共 1,166 个 HEX/RGBA 键已显式定义。选中分段、Batch 方法栏和次级按钮使用等色渐变端点，手绘端同步取色。调整石墨主按钮悬停、dB 参考角标、Cockpit 连接操作、绘图网格和箭头。重新生成 14 张石墨回退图标，其中 10 张二进制发生变化。对比度用例登记了 9 组已有的浅色例外及对应色值。
- **数据色**　按已知文件默认色校准 6 个显示色。来源标记随本次绘图数据传递，显式覆盖继续走连续映射。两主题分别验证两个同名通道使用同一原色时，时域、频谱和时域预览依据来源分别绘制，保存仍以原色和复合身份为准。原 4 组近色在 Cocoa 实图重拍，最终 OKLab 距离为 0.0446、0.0451、0.0453、0.0454。294 对受检组合没有新增合并，最弱曲线与背景为 5.09:1。
- **视觉证据**　`scripts/probe_theme_coverage.py` 每主题每平台 31 张可判定截图，另保留不参与比较的动效中间帧。覆盖 T0、T2.6、密集光栅、热图切片、UltraView 画板及无主题字段的历史预览、Batch 信号弹层、Cockpit 实时卡片、菜单与 tooltip。Cocoa 为 PingFang SC 13 pt、DPR 2，offscreen 为 12 pt、DPR 1。石墨两平台的最终分析报告均无未解释亮块或角色失败。连通块记录设备像素坐标、面积和控件。旧预览在浅色进程复用，石墨进程拒用后由实时画布提供当前主题预览。
- **门禁**　最新 owner 与边界一轮 **1047 通过、1 跳过、1 deselected**。新增曲线重叠反例后探针测试 **7 通过**。独立 Cockpit 合约 **11 通过**。Cocoa 两主题的 14 个菜单按钮与 30 个步进器都通过几何与字形检查。石墨全组合运行中底栏帮助 tooltip 一次未显示，单项重跑通过。浅色固定路径 QSS 仍为 `d391854753cc6c87f26a040a2903b75528948e3b01584a37c0bd01bf05b7a641`，190,680 字符。T0 的 13 张与 T2.6 的 5 张确定性 offscreen 截图零像素差。
- **待决与后续**　现有 BOSCH/博世华域资产的黑字在石墨顶栏上仍难读，沿用 T4 品牌资产待决项。T8、T9、Windows 冻结包与交互性能门尚未执行。证据位于 `.state/graphite-theme/t7-verified-cocoa-graphite/`、`t7-verified-offscreen-graphite/`、`t7-final-gates.log`。

### 2026-12-14 · 石墨品牌、T8（工作树，基于 `7c6df5fd`）

- 新增 `assets/branding/bosch_hasco_logo_graphite.png`。保留 1860×171 的原始构图和中英文字形，左侧文字改用 #E3E1DC，清掉左侧浅底。右侧徽记和红色 BOSCH 字标源自原图。浅色版继续加载原文件。Cocoa DPR 2 下实际顶栏为 190 逻辑像素宽，标识可读，三击入口仍通过测试。配色预览使用内置 ImageGen，提示为「仅把左侧原有中英文字标改为 #E3E1DC，保持透明并保留右侧徽记和红字」。正式资源按原图像素生成，以保留原始字形。
- Analyzer 原有各工作区没有全局设置菜单，外观入口放在状态栏右侧的「设置」。菜单显示当前外观和重启后偏好，写失败会恢复菜单勾选并提示。Analyzer 与独立 Cockpit 共用 `appearance/theme`。现有设置保存后依照启动优先级生效。已同步软件说明、用户指南、QSS 维护、提示与操作速查。版本仍为 8.5.1。
- `scripts/probe_theme_startup.py` 通过 14 个独立 GUI 进程启动检查，使用隔离 INI，覆盖默认浅色、选择后重启、切回浅色、有效环境覆盖、无效偏好，以及无效环境值与有效偏好同时存在。对照实际工具栏像素，并确认保存时运行中的 QSS 和主题保持原值。证据 `.state/graphite-theme/t9/startup-menu-final/report.json`。

### 2026-12-14 · T9（本地验收，部分通过）

| 项目 | 结果 |
| --- | --- |
| Precision Light | 固定图标路径 QSS 哈希为 `d391854753cc6c87f26a040a2903b75528948e3b01584a37c0bd01bf05b7a641`，190,680 字符。T0 的 13 张与 T2.6 的 5 张 offscreen 基线逐像素对比，差异均在新增「设置」按钮的实际边界以内。 |
| 石墨视觉 | Cocoa（DPR 2）与 offscreen 各 31 个可判定场景，均无未解释的亮块或角色失败。Cocoa 复核三色曲线、细线、双游标读数、Pin、热图切片、弹层及品牌。两主题各 15 个菜单按钮和 30 个步进器检查通过。 |
| 项目、预览与输出 | 浅→石墨→浅颜色往返通过。旧 UltraView 预览缺主题字段时按浅色重用，石墨拒用并使用当前主题预览。应用复制拼缝跟随绘图背景，三种 Batch 背景输出在两主题进程的 PNG 像素哈希相同。输出边界及真实 PNG 检查共 13 条通过。 |
| Cocoa 交互性能 | **FAIL**。默认六条曲线，每条 1,188,000 点，合成数据，DPR 2。最终浅色与石墨的 `pan_settle` 分别为 236.6 ms 与 243.1 ms，门槛为 150 ms。独立 `7c6df5fd` 快照复现超限，分别为 360.9 ms 与 242.3 ms。其余标准通过，门槛未变。 |
| Windows 冻结包 | **UNVERIFIED**。Parallels 启动 Windows 11 时报告 `PRL_WARN_TPM_NVRAM_INVALID`，来宾系统未启动。Full、Lite、Lite Modular 的新冻结包、两主题和只读图标运行门均未验证。三个打包脚本均收录完整品牌和图标资源目录。 |

聚焦测试 534 通过、1 跳过。输出边界 13 通过，独立 Cockpit 11 通过。外观菜单的勾选留白调整后，菜单和标识相关测试 21 通过。验收文件在 `.state/graphite-theme/t9/`。全量门留给合并验收。
