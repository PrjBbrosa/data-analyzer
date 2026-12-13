# 石墨暗色主题实施计划

2026-12-13 · 执行中 · [spec](../specs/2026-12-13-graphite-dark-theme-spec.md) §6 的 D1–D6 已确认（全部按推荐） · 起点 `393bc795`

## 0. 总原则

- **浅色主题逐字节不变是每个 Task 的硬门。** 每个 Task 前后，都要在 `TRACELAB_THEME` 未设置的情况下，记录渲染样式表的 SHA-256，并用 `scripts/capture_qss_offscreen_baseline.py` 截图做零像素对比。一旦有差异，就停下来定位，不能靠「看起来一样」放行。
- **先迁移，后取值。** T1–T6 只把颜色搬进 token，石墨的取值在这期间先用占位值，例如整套中灰，目的只是证明每个消费者都确实读到了 token。T7 再填真正的石墨色。这样迁移漏掉的点会以「浅色块」的形式暴露出来，而不会被一套差不多的暗色掩盖。
- **验证范围按仓库的测试门禁走。** 每个 Task 只跑下面列出的 owner 用例和边界护栏，不跑全量。全量只在 T9 合并验收时跑一次，按 CLAUDE.md 分两段、串行、在前台执行。工作区可能有 Codex 会话同时在改，所以每个 Task 开始和结束都要对一次 `git status`，只 stage 本 Task 的文件。
- 命令前缀统一为 `TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q`，下文简称 `PT`。证据放 `.state/graphite-theme/`。

## T0　冻结基线

- 记录 HEAD、脏文件范围、浅色渲染文本 SHA-256、65 个分片各自的字面色计数（总数 949）、Python 字面色按文件的计数（约 520 处六位色串 + 81 处 `QColor(r,g,b)`）、7 处 `setPalette` 调用点。输出写到 `.state/graphite-theme/t0-inventory.json`。
- 截一组浅色基线：主界面、通道配置、Batch、导入通知、搜索框、组合框、UltraView、独立 Cockpit。场景沿用 QSS 模块化 T0 那一组。
- 先跑一遍下面「整表门」和「共用控件门」，把既有红登记下来，并与 `docs/analyzer/reviews/2026-08-15-post-v8-batch-review.md` §6 核对，分清哪些红不是本次引起的。
- 纯记录，不改代码。

## T1　主题注册与启动时选择

- 新增 `mf4_analyzer/theme_choice.py`（主题 id 登记、选择与冻结；只用标准库，位于 `ui_kit` 之外，因为导入任何 `ui_kit` 子模块都会先执行 `ui_kit/__init__` 并读取颜色）和 `ui_kit/themes/active.py`。按 spec §3.1 的优先级解析主题，首次导入后冻结。新建 `ui_kit/themes/graphite.py`，先用占位值把所有颜色组填满。
- 把 `control_style.py`、`ultraview_style.py`、`icons.py` 以及其他直接 import `themes.precision_light` 的地方，都改为从 `active` 读取。`app.py` 和 `acquisition_ui/__main__.py` 要在第一次 import `ui_kit` 之前读取偏好。QSettings 的 org/app 沿用 `recent_files.SETTINGS_ORG/SETTINGS_APP`，新键为 `appearance/theme`。
- 新增测试 `tests/ui_kit/test_theme_registry.py`，覆盖：两套主题的键集合完全一致；值都是合法颜色；未知主题名会写 warning 并回落到默认值；`active` 冻结后再改环境变量也不生效；除 `registry`/`active` 外，没有模块直接 import 某个具体主题。最后一条用 AST 检查。
- 验证：`PT tests/ui_kit/test_theme_registry.py tests/ui_kit/test_qss_theme.py tests/ui_kit/test_control_style.py tests/ui_kit/test_icon_cache.py tests/ui_kit/test_ultraview_style.py tests/test_startup_import_boundary.py tests/ui/test_qsettings_isolation.py`，再加浅色逐字节门。
- 注意 `test_qss_theme.py` 现在是靠「在 ui_kit 导入前注入测试色组」来工作的。改完以后要确认这条路径仍然成立，或者改成通过 `TRACELAB_THEME` 加一个测试主题来实现，不能让它静默失去覆盖。

## T2　语义键改名

- 按 spec §3.2，把描述颜色本身的键名改成描述用途的键名。改名表放在本 Task 的提交说明里。浅色取值不变。
- 用 `scripts/inspect_qss.py <旧键>` 查全所有消费者：QSS、Python、图标、测试断言。别名不保留，一次改干净，`render_application_qss` 遇到未知键本来就会直接报错。
- 验证：整表门 + `PT tests/ui_kit/test_theme_registry.py` + 浅色逐字节门。

## T3　QSS 字面色迁移（按目录分批，每批一次提交）

- 先加 `tests/ui_kit/test_qss_literal_ratchet.py`：按分片冻结写死色值的出现次数（含 `rgba()`），只许减少；迁移完成的分片钉成 0。
- 批次顺序按被依赖程度从底层往上：`base/` 15 → `controls/` 45 → `analyzer/` 138 → `inspector/` 72 → `charts/` 107 → `dialogs/` 225 → `batch/` 98 → `cockpit/` 113 → `ultraview/` 136。每批把字面色换成已有的语义键，或者在所属颜色组里新增一个键。**禁止**全局按 RGB 值批量替换：两处 RGB 相同，在暗色下可能需要不同的值。新增键要能说清它的用途，并且同步登记到 graphite 的占位组里。
- 同一 RGB 只有在「用途相同」时才合并成一个键。`test_qss_palette_ratchet.py` 的 208 种上限，只会因为合并而下降，不会上升。
- 每批验证：整表门 + 该目录对应的高风险组合门（见下表）+ 浅色逐字节门 + 在 `TRACELAB_THEME=graphite` 下截一张占位图，确认这批区域已经整体变成占位灰。

## T4　Python 侧界面框架色迁移

- 先加 `tests/ui/test_python_color_literal_ratchet.py`：用 AST 冻结 `ui/`、`ui_kit/`、`acquisition_ui/` 里按文件统计的字面色数量，只许减少。白名单按 spec §3.6 只放数据色模块。
- 按文件迁移。先迁计数多的：`widgets/recent_open_popup.py` 22、`widgets/channel_tree.py` 18、`chart_stack/ultraview/author_chrome.py` 15、`acquisition_ui/widgets/live_cards.py` 15、`quickref_panel.py` 14、`drawers/batch/method_buttons.py` 13、`chart_stack/ultraview/board_aux_widgets.py` 13、`markup/editor.py` 11、`widgets/view_overflow_popup.py` 11、`widgets/ultraview_entry.py` 11、`chart_stack/cursor_pill.py` 9、`view_tabbar.py` 8、`markup/toolbar.py` 8，其余按清单依次处理。7 处 `setPalette` 也改为从 token 取色。
- 画在 QPainter 里的颜色，通过 `control_style.painted_*` 这一族函数或者所属颜色组读取。不要在 paint 路径里临时构造颜色对象：要缓存，并且缓存的身份要包含色值。
- `quickref_panel.py` 和启动画面共用 `qt_panel_style.py`，按 D5 首期不迁移，在白名单里写明原因。
- 每个文件的 owner 用例按 `scripts/select_test_gate.py --files <file>` 选出。另外必须带上 `tests/ui/test_no_lambda_signal_connections.py` 和 `tests/ui/test_import_boundaries.py`：新增的 token 读取不能引入 `ui_kit → ui` 方向的反向依赖。

## T5　应用级 QPalette

- 在 `stylesheet.load_stylesheet` 里，只有石墨主题才在 `setStyleSheet` 之前调用 `app.setPalette(build_app_palette(APP_PALETTE))`。浅色主题完全不调用。Cockpit 的入口走的是同一个函数，不需要另做。
- 测试：在独立进程里验证石墨下 `QApplication.palette()` 各角色（含 Disabled 组）等于 token 值，浅色下等于 Fusion 默认值。对一个没有挂 QSS 的 `QTableView` / `QTextBrowser` 截图，确认背景是暗的。
- 验证：`PT tests/ui_kit/test_theme_registry.py tests/ui_kit/test_control_style.py tests/ui/test_combo_popup_shell.py tests/ui/test_glass_tooltip.py` + 浅色逐字节门。

## T6　绘图层

- 新增 `PLOT_COLORS` 组（键见 spec §3.4），浅色取值等于现在写死的值。迁移范围：`pg_canvas/canvas.py`、`line_canvas.py`、`heatmap_canvas.py`、`frf_plot_host.py` 的 `setBackground`；`cursor.py`、`line_canvas.py`、`frf_canvas.py` 的游标色和读数 HTML；`_axis_handle.PG_AXIS_NEUTRAL_COLOR`；`empty_hint.py`、`remarks.py`、`pinned_cursor_overlay.py`、`context_menu.py` 的常量；`overlay_axes.py` 和 `analysis_axes.py` 的坐标轴 pen。
- 新增 GUI 中立的 `display_color(stored_hex, theme)`，不 import Qt，带缓存，单测覆盖：浅色恒等；石墨下亮度和色度落在规定区间；色相误差在 2° 以内；同样的输入多次调用返回同一结果。在所有**绘制**数据色的地方接入它：曲线 pen、图例、通道树色标、View tab 色点、`axis_group_palette`。**写回**路径一律保留存储值。
- 加一条身份护栏：用石墨主题在独立进程里打开一个项目、保存，再在浅色下读回，`colors` 和 `tab_color` 与原文件逐值相同。用例放进 `tests/ui/test_project_session.py`，或者在它旁边新增。
- 验证：`PT tests/ui/test_pg_timedomain_canvas.py tests/ui/test_pg_line_canvas.py tests/ui/test_frf_canvas.py tests/ui/test_project_session.py tests/test_batch_qt_render_parity.py tests/test_signal_no_gui_import.py tests/test_batch_render_import_boundary.py`。View 恢复结算、AA 闸门、ink 预算这几条护栏都在这些文件里。画布上的颜色改动不能影响 `_refresh_visible_data` 只调用一次、以及 AA 曲线在返回时全部关闭这两条断言。

## T7　落石墨取值

- 用 spec §3.3 的锚点，把 graphite 的每个颜色组填完整。派生规则：语义块用「深底 + 着色字或左边线」；hover 比基底亮约 4%，按下态比基底暗约 4%；禁用态降低文字对比度，底色不变。UltraView 的界面框架色同样要给出石墨值。UltraView 里的图层**数据色**属于数据色，走 `display_color`。Cockpit 的 `live_cards` 迹线色同理。
- 新增 `tests/ui_kit/test_theme_contrast.py`，按 spec §3.3 的门槛，对两套主题的关键颜色对做 WCAG 计算。浅色里已经不达标的，登记为既有例外，名单只许缩小。
- 新增石墨覆盖检查脚本 `scripts/probe_theme_coverage.py`：在 `TRACELAB_THEME=graphite` 下截取 T0 的那组场景，统计亮度 > 0.85 的连通块，输出位置和面积。允许的只有 spec §5 的范围外界面和用户内容。
- 验证：整表门 + 共用控件门 + 高风险组合门 + 对比度测试 + 覆盖检查零意外亮块。

## T8　入口与文档

- 按 D1 在应用里加「外观」选项，写入 `appearance/theme`，提示重启生效。入口放在现有菜单体系里，用 `ui_kit/menu_button.py` 的工厂，遵守 `test_menu_button_contract.py`。
- 用户文档：在 `mf4_analyzer/help/` 的使用说明里加一段「外观」，写明 spec §5 的范围外项目，以及 D3 复制图片的行为。`docs/analyzer/user-guide/qss-maintenance.md` 补充「新增颜色时，两套主题都要给值」和本次新增的两条棘轮。
- 有交互变化，所以要用 `/update-hints` 同步 `ui/hints.py` 和 `ui/quickref.py`。
- 按 CLAUDE.md 写一条 lessons-learned，记录「主题在导入期冻结，测试靠 `TRACELAB_THEME` 子进程切换」这个非显然约束，并在 `INDEX.md` 登记。
- 是否升版本按 D6 决定。如果要升，按 CLAUDE.md 的版本扇出清单同步修改。

## T9　验收

- 两套主题各在同一 HEAD 上跑一遍：offscreen 截图、浅色逐字节门、石墨覆盖检查。
- Cocoa 真机：`scripts/probe_ui_chrome.py menu-buttons` 和 `subcontrols` 两套主题各跑一次。目视检查深底上的 AA 细线、游标、读数框、钉住游标标签。`scripts/benchmark_timedomain_interaction.py --assert-standards` 两套主题都要通过，上限不放宽。
- 全量：按 CLAUDE.md，先 `--ignore=tests/acquisition_ui` 跑主体，再单独跑 `tests/acquisition_ui`，串行、前台执行，跑前跑后各记一次 HEAD。见红时先和既有红清单对照。
- Windows Full / Lite / Lite Modular 冻结包：两套主题各启动一次。如果 VM 仍不可用，标记为 `UNVERIFIED`，不能用源码检查代替。

## 聚焦验证索引

| 门 | 用例 |
| --- | --- |
| 整表 | `tests/ui_kit/` 下 `test_qss_*.py`、`test_stylesheet_parses`、`test_control_style`、`test_icon_cache`，以及新增的 `test_theme_registry`、`test_qss_literal_ratchet`、`test_theme_contrast` |
| 共用控件 | `tests/ui_kit/` 下 `test_menu_button`、`test_search_field`、`test_segmented_choice`；`tests/ui/` 下 `test_menu_button_contract`、`test_combo_popup_shell`、`test_qmenu_density`、`test_glass_tooltip` |
| 高风险组合 | `tests/ui/` 下 `test_batch_header_render`、`test_batch_method_buttons`、`test_surface_layering`、`test_view_tabbar`、`test_inspector` 与 `test_ultraview_chrome` 中和样式相关的用例；`tests/ui_kit/test_ultraview_style.py` |
| 采集 | 单独进程跑 `tests/acquisition_ui/test_visual_stylesheet_contract.py` |
| 绘图 | T6 列出的那组 |
| 边界 | `tests/test_startup_import_boundary.py`、`tests/ui/test_import_boundaries.py`、`tests/test_signal_no_gui_import.py`、`tests/test_batch_render_import_boundary.py` |

新增的测试文件要登记到 `scripts/test_gate_routes.json`，并通过 `tests/test_test_gate_selection.py`。

## 风险与回退

- **导入期冻结被绕过**：某个模块在 `active` 确定之前就读取了颜色，T1 的 AST 测试会拦住；漏网的会在 T7 的覆盖检查里表现为亮块。
- **浅色回归**：哪个 Task 触发了逐字节门，就整体撤回这个 Task 的提交，不做局部修补后继续往下走。
- **石墨视觉不满意**：只改 `themes/graphite.py` 的取值，不影响迁移成果。迁移本身对浅色主题是零变化的纯收益，可以单独保留。

## 执行记录

### 2026-12-13 · T0、T1（工作区态，未提交）

- **T0 基线**：HEAD `393bc795`。浅色渲染样式表（图标路径替换为固定假路径）SHA-256 为 `d3918547…b7a641`，共 190,680 字符，连跑两次结果一致。字面色清单：QSS 954 处（含 `rgba()`，已去注释），`ui/`、`ui_kit/`、`acquisition_ui/` 的 Python 字符串字面量里有 946 处六位色值（含 `themes/` 和数据色模块，比 spec §2 里「约 520」的口径宽），另有 81 处 `QColor(r,g,b)`、7 处 `setPalette`。13 张 offscreen 截图；整表门与共用控件门共 552 条全部通过。证据位于 `.state/graphite-theme/`，探针脚本是 `.state/graphite-theme/theme_probe.py`。
- **T1 实现**：`theme_choice.py` 的优先级为 `TRACELAB_THEME` > `select_theme` > 默认值，首次解析后冻结，冻结后再选不同主题会抛 `RuntimeError`，未知主题名会写 warning 后回落。`themes/active.py` 按主题 id 导出 8 个颜色组和 `THEME_NAME`。`themes/graphite.py` 暂用两档占位灰。`control_style`、`icons`、`layout_diagnostics`、`file_navigator`、`import_notice` 改为从 `active` 读取。`app.py` 和 Cockpit 演示入口在加载 GUI 之前调用 `select_theme(read_theme_preference())`。新增 `tests/ui_kit/test_theme_registry.py`（15 条），并登记到 `qss_sheet` 路由。
- **T1 验证**：浅色渲染 SHA 与 T0 相同；13 张截图 SHA 与 T0 逐张相同。聚焦门 831 条通过、1 条失败；采集契约 2 条通过；门禁路由测试 27 条通过。唯一的失败是 `test_dbc_choice_dialog.py::test_long_dbc_candidates_and_conflict_details_fit_viewport`，在未改动的 `393bc795` 临时 worktree 上同样失败，属既有红，与 QSS 模块化计划 §6 的记录一致。石墨占位截图证实，目前只有已经接入 token 的少量控件变灰，其余界面仍是浅色，等待 T2–T6 迁移。

### 2026-12-13 · T2（工作区态，基于 `5a74d5a5`）

- **改名**：用颜色命名的 9 个键全部改成按用途命名，对照表见 spec §3.2，也存在 `.state/graphite-theme/t2-renames.json`。`SURFACE_COOL_BG` 实际一直被当作行分隔线使用，所以改名为 `SURFACE_ROW_DIVIDER`。改动范围：21 个 QSS 分片、`precision_light.py`、`control_style.py`、`pill_switch.py`、`motion_button.py`，以及 2 个测试断言。旧名只在历史 spec/plan 中残留，按规则不改。没有发现动态拼接键名的写法。
- **护栏**：`test_theme_registry.py` 新增 `test_theme_keys_name_a_purpose_not_a_color`，检查所有主题键和 UltraView token 都不含颜色词；用 9 个旧名做反例，全部会被拦下。
- **验证**：浅色渲染 SHA 仍是 `d3918547…b7a641`，13 张截图与 T0 逐张相同。`select_test_gate --from-diff` 选出的 owner 用例，加上 `pill_switch` 的两组用例（该文件在路由表里没有登记），共 1437 条通过、1 条失败；失败的仍是 T1 记录的既有红（DBC 视口），采集契约 2 条通过。没有跑全量。
