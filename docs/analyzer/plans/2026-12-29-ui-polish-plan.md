# 主界面质感优化实施计划

2026-12-29 · 基线 `main@d8278a81`（v8.7.3）· 状态：实施中，12-30 审查修订

规格：[2026-12-29-ui-polish-spec.md](../specs/2026-12-29-ui-polish-spec.md)。本文只写怎么做，规则和数值以规格为准。文中 § 指规格章节。行号会变，按函数名和规则名找。

## 1. 怎么用这份计划

**每个模块都是一次完整的交付**：单独开工、单独验收、单独提交、单独撤回。要执行哪个，把“通用流程”和那个模块的一节交给执行者就够了。

| 模块 | 大小 | 风险 | 需要你先定 | 主要文件 |
|---|---|---|---|---|
| [M0 位置对照工具](#m0-位置对照工具) | 中 | 低 | | `scripts/` |
| [M1 强调色](#m1-强调色收敛) | 小 | 低 | | `view_tabs.qss`、`view_tabbar.py`、`toolbar.py` |
| [M2 字重字号](#m2-字重和字号) | 大 | 中 | | 最多 57 个样式文件和约 27 个 Python 文件 |
| [M3 圆角边线](#m3-圆角和重复边线) | 中 | 低 | | 样式文件 |
| [M4 图表工具栏](#m4-图表工具栏) | 中 | 高 | D1 | `chart_stack/cards.py`、`chart_stack/toolbar.py` |
| [M5 文件列表](#m5-文件列表) | 小 | 低 | | `file_navigator.py`、`file_rows.qss` |
| [M6 普通提示](#m6-普通提示移到底栏) | 小 | 低 | D3 | `widgets/toast.py`、`window.py` |
| [M7 读数卡阴影](#m7-读数卡阴影) | 小 | 中 | | `chart_stack/cursor_pill.py` |
| [M8 曲线配色](#m8-默认曲线配色) | 中 | 中 | D2 | `_palette.py`、`data_display_color.py` |

顺序随意。如果全做，我建议：M0 → M5 → M1 → M3 → M4 → M2 → M7 → M6 → M8。先用小模块把检查流程跑顺，M2 涉及面最大，放在 M4 后面，M8 会改变旧项目的样子，放最后。

**不要同时开两个模块。** 它们会改到同一批主题文件，并行会互相覆盖。做完一个提交一个。

## 2. 通用流程

每个外观模块都照这个走，下面各节不再重复。

1. **对账。** 在独立工作树 `codex/ui-polish` 核对分支、HEAD 和 `git status --short`。同一工作树若有重叠改动先停下说明。其他工作树只读对照，禁止吸收或回退。主工作树另有对齐徽标、撤销提示、图标及模板工作，合并前逐段核对并在合并结果重验。模块内可分派不同文件，协调者独占主题合并、Cocoa 验收与提交。
2. **记改前基线。** 跑本节列出的用例，记下已有的红。拍一次改前位置，存到 `.state/ui-polish/<模块>/before/`。
3. **先写用例，确认它在改前是红的。** 尺寸、位置、焦点这类规则都能写成用例。
4. **改代码。** 只改本节列出的部位。发现别处也不好看，记下来，不顺手改。
5. **拍改后，核对位置。** 清单外有移位就是没做完，不能靠放宽清单通过。确实该动的，先改规格，再改清单。
6. **看真机图。** 两套主题、三种窗口、五个分析页。发现和规格不符就回到第 4 步。
7. **给出对比页。** 前后图放进一张页面，存到 `.state/ui-polish/<模块>/compare.html`，请用户看这一张。
8. **跑用例。** 本节列出的，加上选测工具选出的边界护栏。
9. **提交。** 只提交本模块的文件，一个模块一次提交。推送等用户说。

命令：

```bash
# 用例。没写目录的都在 tests/ui/ 下
TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest <文件> -q
```

```bash
# 选出边界护栏
.venv/bin/python scripts/select_test_gate.py --files <改动文件>
```

```bash
# 位置对照，M0 完成后可用
TMPDIR=/tmp PYTHONPATH=. .venv/bin/python scripts/check_ui_geometry.py capture --out .state/ui-polish/<模块>/after
```

```bash
TMPDIR=/tmp PYTHONPATH=. .venv/bin/python scripts/check_ui_geometry.py compare .state/ui-polish/<模块>/before .state/ui-polish/<模块>/after --allow scripts/ui_geometry_allow/<模块>.json
```

M0 已完成。两次拍摄间产品和工具没有变化时，复用上个模块的 after 作为 before。截图输出目录必须全新。允许清单是数组，结构为 `{"scene":"*/main-*","path":"*/_FileRow#fileRow[1]","max":{"y":4},"reason":"第二张文件卡下移"}`，新增或删除用 `change` 的 `added` 或 `removed` 替代 `max`。仅星号是通配符，未使用的条目报错。方向和精确值另由模块测试锁定。

**不跑全量。** 全量只在合并或发版验收时由一个协调者跑一次。

所有改样式的模块，都要加跑这一组：

`tests/ui_kit/test_stylesheet_parses.py` · `tests/ui_kit/test_qss_border_shorthand.py` · `tests/ui_kit/test_qss_subcontrol_coverage.py` · `tests/ui_kit/test_qss_literal_ratchet.py` · `tests/ui_kit/test_qss_duplicate_selectors.py` · `tests/ui_kit/test_qss_selector_liveness.py` · `tests/ui_kit/test_qss_palette_ratchet.py` · `tests/ui_kit/test_theme_registry.py` · `tests/ui_kit/test_theme_roles.py` · `tests/ui_kit/test_theme_contrast.py` · `tests/ui_kit/test_theme_hot_switch.py` · `tests/ui_kit/test_qss_theme.py` · `test_python_color_literal_ratchet.py` · `test_theme_refresh.py`

下文称为“样式组”。

### 遇到这些情况就停

- 需要放宽现有护栏才能通过。
- 需要改 `CONTROL_HEIGHTS`、画布布局或读数卡的定位逻辑。
- 参数栏的标签列或输入框左边线发生移动。
- 必须依赖另一个还没做的模块。这说明边界划错了，先改规格 §5。

## M0 位置对照工具

规则：§6。不改产品代码。

**文件**

- 新增 `scripts/check_ui_geometry.py`、`scripts/ui_geometry_scenes.py`、`scripts/ui_geometry_compare.py`
- 新增 `scripts/ui_geometry_allow/`，放各模块的允许清单
- 新增 `tests/test_ui_geometry_check.py`
- `scripts/test_gate_routes.json` 登记归属

**步骤**

1. 把 `scripts/capture_qss_offscreen_baseline.py` 里能共用的部分直接导入使用：隔离偏好设置、关掉光标闪烁、停动画、搭建批处理和 View 模板窗口。不复制第二份。
2. 写 `capture`。控件路径用“类名#对象名[同级序号]”逐级相连。屏蔽鼠标和键盘事件，避免拍图时误点改变状态。做对比稿时就发生过一次。
3. 写 `compare`：分别列出移位、改大小、新增、消失。支持允许清单，没有命中的条目报错。
4. 场景按 §6 的表。每个主题和窗口大小单独一个进程，单次控制在一分钟左右，可以并行跑两三个。
5. 默认用真机平台。加 `--offscreen` 时在结果里标明“只能当草稿”。

**用例**（用小控件，不启动主窗口）

- 同一个界面拍两次，差异为零。
- 移动 1 像素、改高 1 像素、多一个控件、少一个控件，都会报出来。
- 清单允许 `y` 方向 4 像素时，移动 4 像素通过，5 像素不通过，横向移动不通过。
- 清单里写了不存在的控件，失败。
- 新增或消失的控件不在清单里，失败；在清单里，通过。
- 输出目录在 `docs/` 下时拒绝写入。

**验收**：在没有改动的树上拍两次，全部场景差异为零。个别场景不稳定就找出原因，不能直接排除。

**提交**：`test(ui): 增加控件位置对照工具，改样式时拦住计划外的移位`

**撤回**：直接还原这次提交，不影响产品。

## M1 强调色收敛

规则：§7。

**文件**

- `ui_kit/themes/precision_light.py`、`graphite.py`、`workspace.py`
- `ui_kit/resources/qss/analyzer/view_tabs.qss`、`toolbar.qss`、`status_bar.qss`
- `ui/view_tabbar.py`、`ui/toolbar.py`、`ui_kit/icons.py`

**步骤**

1. 新增 `VIEW_TAB_SELECTED_BG`、`VIEW_TAB_SELECTED_EDGE`、`VIEW_TAB_SELECTED_TEXT`，两套主题都加。`view_tabs.qss` 里 `#viewTabs::tab:selected` 和重命名输入框改用它们。`SURFACE_ACTIVE_*` 的值不动。
2. `VIEW_TAB_HOVER_*`、`VIEW_TAB_MARKER_GAP` 只有 View 标签在用，直接改浮光的值。
3. `_marker_color()` 改成按分区取 `page_ink(self._section_key)`，没有分区时用等值的主题后备色。它现在读的键名叫 `WORKSPACE_VIEW_TAB_DROP_MARKER`，核对没有别处使用后删除这个键。
4. 关闭动效时也画下方的线：`_marker_display_rect()` 现在直接返回空矩形，改成返回最终位置，不做动画。随后 `paintedMarker` 这个开关和对应的样式规则就没有用了，一起删掉。
5. `toolbar.py`：删除 `_make_mode_zone_divider()` 和两个蓝块。`mode_zone_layout` 左右边距补上原来蓝块加间距的宽度（各 20），让区域总宽不变。同时删除三条相关样式。保留原有左右各 6 px 的基础边距，即总边距各 26 px。
6. 版本号按钮只改颜色。字号归 M2。
7. `Icons.eye_open()` 改用新的颜色键。`eye_closed()` 不变。
8. `PLOT_PILL_MODE_CHECKED_TEXT` 改浮光的值。

**新增用例**

- 五个分区的 View 标签下方的线，颜色等于各自的页面色；动效开和关都一样；切换主题后跟着变。
- 页签区的宽度和五个按钮的位置，与改前记录的数值相同。
- View 模板弹层和表格识别窗口的选中色没有变化。

同步 `test_chart_stack.py::test_cursor_pill_toggle_qss_has_distinct_full_and_mini_rules` 的读数卡颜色。迁移 `test_view_marker_activation.py`、`test_view_tabbar.py`、`test_toolbar.py` 对旧属性和分隔控件的断言，验证最终标记像素、动画中断和页签位置。清单仅登记 §7 指定的四个控件删除。

**跑**：`test_view_marker_activation.py` · `test_view_tabbar.py` · `test_view_tabbar_mount.py` · `test_toolbar.py` · `test_page_accent_workspace.py` · `test_channel_widget.py` · `test_cursor_pill_formatting.py` · `test_surface_layering.py` · `tests/ui_kit/test_themed_icon_sites.py` · 样式组

**允许移位**：无。

**提交**：`style(ui): View 标签跟随页面色，去掉页签两侧蓝块和零散的亮蓝`

## M2 字重和字号

规则：§8。涉及面最大，按目录分三步做，但**合成一次提交**，避免中间状态字号不齐。

**文件**

- `ui_kit/resources/qss/` 下的 `controls`、`analyzer`、`charts`、`inspector`、`batch`、`dialogs`。写本文时，600 及以上的字重分别有 2、29、19、17、26、29 处，要归并的字号有 0、8、4、2、22、10 处。
- Python 里写死的字重：先用下面的命令列出来，再逐个判断归属。

```bash
grep -rnE 'font-weight: ?[0-9]+|setBold\(True|setWeight\(' --include='*.py' mf4_analyzer/ui mf4_analyzer/ui_kit
```

- 不碰：`#fileRow` 及其子规则、`ultraview/`、`cockpit/`、`toast.qss`、图表工具栏规则、`markup/`、导出图和画布刻度。

**步骤**

1. 写检查用例 `tests/ui_kit/test_type_scale.py`：扫描样式文件，字重只许 400、600，字号只许 11、12、13、15。例外写在表里，每条带原因，并核对例外确实存在。此时应当是红的。
2. 改 `controls`、`analyzer`、`charts`，拍图核对。
3. 改 `inspector`、`batch`，拍图核对。这两处最挤，重点看批处理的小徽标和参数栏的说明文字。
4. 改 `dialogs`，逐个打开核对。
5. 处理 Python 里的字重。读数卡的列宽是按文字量出来的，量宽度用的样式和显示用的样式要一起改，否则数字会被截断。
6. 选中不变宽：
   - `segment`、`chart-choice`、分段控件按钮，用粗体量出的宽度作为最小宽度，在建立按钮、改文字、改字体时更新。
   - `chart-choice` 在图表工具栏里，本模块不改它的字重，跳过。
   - View 标签先试 `::tab:selected` 单独加粗。只要相邻标签会移动或文字被截，就两种状态都用 400。
7. 每个例外都要在原因里写清为什么放不下。

**新增用例**

- 上面的检查用例。
- 依次选中每个页签、每个分段选项，其他按钮的位置不变。
- 参数栏在最窄宽度下没有横向滚动，标签不被截断。
- 读数卡在“数值”和“完整”两种模式下，所有数字完整显示。

**要改的现有用例**：`test_inspector.py` 和 `test_surface_layering.py` 里写死了字重和字号，按 §8 更新。`test_cursor_pill_formatting.py` 里的 `650` 改为新值。改的是数值，不删断言。

**跑**：`tests/ui_kit/test_type_scale.py` · `test_inspector.py` · `test_inspector_axis_fold.py` · `test_inspector_width_cap.py` · `test_inspector_first_show_layout.py` · `test_surface_layering.py` · `test_cursor_pill_formatting.py` · `test_cursor_table_layout.py` · `test_cursor_layout_stability.py` · `test_toolbar.py` · `test_view_tabbar.py` · `test_batch_method_buttons.py` · `test_batch_input_panel.py` · `test_batch_toolbar.py` · `test_view_template_manager.py` · `test_view_template_popups.py` · `tests/ui_kit/test_control_height_scale.py` · `tests/ui_kit/test_segmented_choice.py` · `tests/ui_kit/test_message_dialog.py` · 样式组

**允许移位**：文字控件的 `w`，以及同一行后续控件的 `x`。不许有 `y` 和 `h`。

**收尾**：将新增检查写进 `AGENTS.md`，对照共享约定，不改其他代理的指令。

**提交**：`style(ui): 字重收成两档、字号收成四种，加粗只留给标题和选中项`

**Windows**：提交说明写“Windows 未验证”，请用户看参数栏和批处理两处。

## M3 圆角和重复边线

规则：§9。

**文件**：`ui_kit/resources/qss/` 下除 `ultraview`、`cockpit` 以外的目录（仅同步 `cockpit/measurements.qss` 两个下拉框的局部外圆角，避免与共享箭头不对称）；Python 里写死的圆角（用 `grep -rnE 'border-radius|drawRoundedRect|radius ?=' --include='*.py' mf4_analyzer/ui mf4_analyzer/ui_kit` 列出）。

**步骤**

1. 写检查用例 `tests/ui_kit/test_radius_scale.py`：只许 0～3、4、6、10，例外登记在表里。再加一条：圆角不超过规则里写明的固定高度的一半。
2. 按 §9 的表替换。跳过 `#fileRow`、`toast.qss`、图表工具栏规则。
3. 成对的地方一起改并核对：打开和保存的左右两半、图区卡片和底栏、下拉框和它的弹层、分段控件的外圈和里面的选中底板、`SelectionIndicatorStyle` 的 `radius`。选中底板由 Python 画，和样式里的按钮圆角不一致时会露出边角。
4. 分段控件外圈和通道树外线改透明，线宽保留。
5. 同步更新 `test_combo_corner_radius.py` 的外框常量 7 → 6，箭头区按外框减边框得到 5。检查内圆角的派生关系，保留像素断言，禁止把 5 泛化到其余控件。

**新增用例**：上面的检查用例；分段控件选中底板的圆角等于按钮的圆角。

**跑**：`tests/ui_kit/test_radius_scale.py` · `test_surface_layering.py` · `test_view_tabbar.py` · `test_toolbar.py` · `test_channel_widget.py` · `tests/ui_kit/test_combo_corner_radius.py` · `tests/ui_kit/test_segmented_choice.py` · `tests/ui_kit/test_selection_indicator.py` · `tests/ui_kit/test_selection_signature.py` · `tests/ui_kit/test_control_height_scale.py` · 样式组

**允许移位**：无。

**收尾**：护栏清单同 M2。

**提交**：`style(ui): 圆角收成三档，去掉分段控件和通道树的重复边线`

## M4 图表工具栏

规则：§10。先确认 D1，没有答复就按样式 1。

**文件**

- `ui/chart_stack/cards.py`、`ui/chart_stack/toolbar.py`、`ui/chart_stack/_helpers.py`
- `ui_kit/resources/qss/charts/toolbar.qss`、`toolbar_choices.qss`、`navigation_button.qss`
- `ui_kit/themes/precision_light.py`、`graphite.py`

**步骤**

1. 新增颜色键 `CHART_GROUP_BG_TOP`、`CHART_GROUP_BG_BOTTOM`、`CHART_GROUP_EDGE`、`CHART_TOOL_HOVER_BG`、`CHART_TOOL_COPY_INK`，两套主题都加。
2. 在 `PgNavigationToolbar` 上加 `set_tool_groups(groups)`，每组是一串控件。用弱引用保存，控件被销毁后自动忽略。
3. 重写它的 `paintEvent`：先调用父类，再按每组可见控件的范围画容器。夜曲没有渐变，走 `decorative_effects()` 判断。
4. 按钮显示、隐藏、移动时要重画。工具栏已经把事件过滤器装在宿主上，优先用布局完成后的统一更新，不给每个按钮再装一个过滤器。
5. 图标按钮的 `32` 收成一个常量 `_TOOL_BUTTON_SIZE = 28`，替换 `_style_toolbar`、选项、复制、刻度密度、标注、清除标注六处。
6. 分隔线换成占位控件。`_tick_density_sep`、`_copy_sep`、`_time_separators`、`_frequency_controls_separator` 都有代码引用，其中 `_time_separators` 参与“显示或隐藏时域控件”。保留这些名字，只改成透明占位，并在主页和平移之间新增一个。
7. 改样式：按钮去框，悬停、按下、焦点、选中、不可用逐个写清。给 `:focus` 留可见的边线。
8. `set_copy_feedback()` 的平时颜色改用新键。
9. “分屏/叠加”和游标按钮：未选中 400，选中 600，用粗体宽度做最小宽度，切换时不移动。
10. 同步收紧复制按钮的 30 px 最小高度和边框，锁住宿主 34 px 高。保留已有 NoFocus 控件，焦点像素用实际可聚焦按钮验收。验证禁用图标和滚动箭头阈值，更新 `test_chart_stack.py` 旧禁用边框断言，画布 y/h 不变。
11. 时间轴重建提示 `timeAxisProvenanceChip` 出现在最左边，不属于任何组。确认它出现时容器跟着右移，不会罩住它。

**新增用例**，放在 `test_chart_toolbar_groups.py`

- 五个页面的分组内容符合 §10.1。
- 容器范围等于组内可见按钮的范围加两侧各 2 像素，高 32。
- 选中“双游标”后，选中底板的像素在容器之上。这是对比稿踩过的坑。
- 隐藏时域控件后，右侧不留空容器。
- 逐个选中右侧按钮，其他按钮不移动。
- 键盘焦点落在图标按钮上时，边线像素和平时不同。
- 普通档和紧凑档切换、主题来回切换后，容器范围仍然正确。
- 左侧整体宽度不超过改前。

**要改的现有用例**：`test_chart_card_construction.py`（按钮 32 改 28，构造顺序表加入新占位）、`test_chart_stack.py`（三处 32）。`test_chart_toolbar_spacing.py` 的判断不改，它应当直接通过。

**跑**：`test_chart_toolbar_groups.py` · `test_chart_card_construction.py` · `test_chart_toolbar_spacing.py` · `test_chart_stack.py` · `test_surface_layering.py` · `test_page_accent_workspace.py` · `test_toolbar_i18n.py` · `test_menu_button_contract.py` · `test_no_lambda_signal_connections.py` · `tests/ui_kit/test_selection_indicator.py` · 样式组

**真机重点看**

- 时域并排两栏共用一条工具栏，左右切换焦点后验证操作目标。
- 窗口拉到出现左右滚动箭头时，容器被裁切的样子可以接受。
- 时频和阶次页没有右侧控件，右侧干净。
- 拖动窗口边框时，容器和按钮同时移动，不滞后。

**允许移位**：`#chartToolbar` 内部的 `x`、`y`、`w`、`h`。工具栏外任何控件不许动，画布的位置和大小也不许动。

**提交**：`style(charts): 图表工具栏按用途成组，按钮不再逐个加框`

## M5 文件列表

规则：§11.1。

**文件**：`ui/file_navigator.py`、`ui/widgets/channel_tree.py`、`ui_kit/icons.py`、`ui_kit/resources/qss/analyzer/file_rows.qss`、两套主题。

**步骤**

1. 新增 `FILE_CARD_EDGE`、`FILE_CARD_SELECTED_BG`、`FILE_CARD_SELECTED_EDGE`、`FILE_CARD_HOVER_EDGE`、`ICON_CLOSE_QUIET`、`ICON_CLOSE_ACTIVE`。焦点沿用原来的键。
2. `#fileRow` 三条规则改颜色和圆角。焦点规则不动，`test_focus_ring_is_visible_for_keyboard_focus` 看守它。
3. 间距 2 → 6。仅改 spacing 在 Cocoa 1440×900 会把第二张卡从 70 压到 69，第三张只下移 7。保留原布局分配高度，让新增间距先用尾部空白，再由滚动内容吸收，验证滚到底可见。1100×760 实测原内容高 196，需 204。1440×900 原可视高度 221，新增间距后恰差 1 px。按 §11.1 仅在此临界高度借用 1 px 底部留白，保证末卡下边框完整。
4. `Icons.close_file()` 的平时状态用新键，悬停状态（`QIcon.Active`）用 §11.1 指定的红色。键盘焦点时 Qt 不会自动切换到悬停图标，在 `_FileRow` 里处理焦点进出。
5. 通道树移出图标只在悬停行显示，跨列时刷新，进入动作格变红，离行清除。验证移出当前 View 和关闭文件仍是不同操作。
6. 列头改为“通道、点数、显示”。各分析页第三列的文字不动。

**新增用例**

- 三张卡片时，第 2、3 张分别下移 4 和 8，高度不变。
- 关闭图标平时是灰色，悬停和键盘焦点时变红，移开后恢复。
- 选中、悬停、焦点三种状态的边线互不相同。

**跑**：`test_file_navigator.py` · `test_channel_widget.py` · `test_channel_tree_single_point_group.py` · `test_widgets_misc.py` · `test_page_accent_workspace.py` · `tests/ui_kit/test_themed_icon_sites.py` · 样式组

**允许移位**：第二张起的 `_FileRow` 及其内部控件，只许 `y`，另按 §11.1 允许文件滚动内容容器 `h` 精确补足短缺，临界时 fileScroll 和视口 `h` 各增 1。列头文字宽度不影响列宽，列宽是固定的。

**提交**：`style(files): 文件卡拉开间距，关闭按钮平时用灰色，列头统一中文`

## M6 普通提示移到底栏

规则：§11.2。D3 已确认，仅无按钮的 `info` 移到底栏，`success` 保留浮层。

**文件**：`ui/widgets/toast.py`、`ui/main_window/window.py`、`ui_kit/resources/qss/analyzer/toast.qss`、两套主题。

**步骤**

1. `Toast` 增加可选的 `quiet_area_provider`，返回提示可用的矩形。不提供时，行为和现在完全一样，其他几个使用者不受影响。和 `margin_provider` 一样用 `as_weak_callable` 保存，否则会造成窗口无法回收。
2. `show_message` 判断等级和按钮，决定用大提示还是底栏提示。每次显示都重新判断，不留上一次的状态。
3. 样式用属性区分，比如 `placement="status"`。不在 Python 里拼样式。
4. 主窗口提供底栏滚动提示的可用矩形，避开快捷帮助、plotRiskLabel、计算进度、帮助和版本按钮。
5. 窗口缩放、底栏重排、进度和风险标签单独显隐时同步更新。无空间或底栏不可见时退回大提示。无按钮提示原本穿透鼠标，须实测省略时能悬停查看全文。保留动作提示原路径，合并时复核另一工作树的 action_margin_provider 和 dismiss_action。

**新增用例**

- 无按钮的普通信息显示在底栏内，不与横轴、View 标签重叠。
- 成功（含已加载、已复制）、警告、错误、带按钮的提示位置不变。
- 先显示普通提示再显示错误，错误用大提示；反过来也对。
- 计算进度显示时，两者不重叠；窄窗口下文字省略，全文在悬停提示里。
- 批处理和通道编辑的提示位置不变。

**跑**：`test_toast_placement.py` · `test_main_window_toast_placement.py` · `test_compute_progress_integration.py` · `test_drop_import.py` · `test_import_recovery_followup.py` · `test_channel_editor_export.py` · `test_batch_drop_import.py` · `test_wwt_import_flow.py` · `test_surface_layering.py` · `test_main_window_smoke.py` · 样式组

**允许移位**：`#toast` 及其内部控件。

**提交**：`style(ui): 普通信息移到底栏，不再压住横轴`

## M7 读数卡阴影

规则：§11.3。

**文件**：新增 `ui/chart_stack/pill_shadow.py`；`ui/chart_stack/cursor_pill.py`；浮光和夜曲主题各加一个阴影颜色键。

**步骤**

1. 先沿用 `scripts/probe_overlay_sync.py --live` 的双游标场景，在探针中分开统计交替放置 A/B 和拖动读数卡，从输入到重绘完成。按 §11.3 在同一台 Cocoa 机器上串行测量，保存原始样本。以下仅作额外平移检查，不能用于门槛判定。

```bash
TMPDIR=/tmp PYTHONPATH=. .venv/bin/python scripts/benchmark_timedomain_interaction.py --assert-standards
```

2. 写阴影控件：不接收鼠标，不接收焦点，放在读数卡后面，父控件和读数卡相同。阴影图按“尺寸、像素比、主题”缓存，只留最近几张。
3. 跟随读数卡：在读数卡自己的移动、缩放、显示、隐藏处理里直接同步，不用计时器，不用信号排队。
4. 父控件改变时一起换。固定读数卡会被移交给不同的画布。
5. 读数卡销毁时一起销毁。
6. `decorative_effects()` 为假时不创建。切换主题时创建或移除。
7. 核对复制和导出：`stack._composite_cursor_pill_onto`、`grab_presentation_pixmap`。前后图片的哈希必须相同。

**新增用例**

- 阴影始终在读数卡正下方一层；两张固定读数卡重叠时，下面那张的阴影不盖住上面那张。
- 移动读数卡后，不经过事件循环，阴影位置已经正确。
- 隐藏、合并 View、切换页面后，没有留下孤立的阴影。
- 复制图片前后哈希相同。
- 夜曲下没有阴影控件。

**跑**：`tests/test_overlay_sync_probe.py` · `test_pill_shadow.py` · `test_cursor_pill_formatting.py` · `test_cursor_layout_stability.py` · `test_pinned_cursor_geometry.py` · `test_pinned_cursor_panels.py` · `test_pinned_cursor_lifecycle.py` · `test_pinned_cursor_capture.py` · `test_pinned_cursor_architecture.py` · `test_theme_capture_boundary.py` · `tests/ui_kit/test_resize_session.py` · 样式组

另外跑真机同步探针：`scripts/probe_overlay_sync.py`。

**允许移位**：无。新增的阴影控件写进清单的“允许新增”。

**停止条件**：帧耗时多出 1 ms 以上（§11.3），或复制图片有任何像素变化。

**提交**：`style(cursor): 读数卡加淡阴影，和曲线分开层次`

## M8 默认曲线配色

规则：§11.4。D2 已确认，旧项目默认色跟随新配色，手动色保留。

**文件**：`scripts/search_file_palettes.py`、`mf4_analyzer/batch_render_qt/_builder.py`、相关回归用例、`mf4_analyzer/_channel_palette.py`、`mf4_analyzer/ui/widgets/channel_tree.py`、`mf4_analyzer/ui/data_color.py`、`mf4_analyzer/_palette.py`、`mf4_analyzer/data_display_color.py`、`scripts/report_graphite_data_colors.py`、`tests/test_data_display_color.py`。

**步骤**

0. 先用手动 `#1064b1` 等于新默认值的样例复现 `get_channel_color_overrides` 误删。按 FilePaletteColor 与显式字符串的来源区分，覆盖切 View、两主题、保存重开及显式重置，不能改项目格式。
1. 写搜索脚本 `scripts/search_file_palettes.py`，固定随机种子，约束按 §11.4 的表。前两组的前三色固定为已认可的六色。
2. 输出 5×8 的颜色表和每项的最差值。达不到的条件如实列出，由用户取舍，不自行放宽。
3. 替换 `FILE_PALETTES`，重做 `_GRAPHITE_CALIBRATED`，删掉失效的 `_LIGHT_CALIBRATED` 条目。重算冲突扩展色，并复核前 50 色 OKLab 距离、对比度和两主题扩展色色相。
4. 出对比页：1、2、3、5 个文件叠加，时域、频谱、频响，两套主题，批处理导出图。界面频响按输出对独立取色，作为不变对照。实拍发现深底批处理直接使用新白底色时，最低对比度只有 1.72∶1。按导出背景在第一组中取相应颜色，补测白底、透明、深底及批处理频响。
5. 用旧色表保存一个同时含默认色和手动色的项目，再用实际新色表重开。验证默认色更新、手动色保留，手动色恰好等于新默认色时也不丢失。
6. 在 `README.md` 待发布更新中说明旧项目的配色变化。

**要改的现有用例**：先列出和默认配色真正有关的用例，约 40 个测试文件里出现过旧颜色，大多数只是随手用的示例色，不要批量替换。

```bash
grep -rlE 'FILE_PALETTES|get_color_palette|_palette_default|get_channel_color_overrides' tests --include='*.py'
```

**跑**：`tests/test_data_display_color.py` · `tests/test_batch_render_qt.py` · `tests/test_batch_render_qt_frf.py` · `tests/test_batch_qt_render_parity.py` · `test_channel_widget.py` · `test_channel_widget_setters.py` · `test_file_navigator.py` · `test_view_state_isolation.py` · `test_recolor_navigator_swatch_sync.py` · `test_pg_multifile_samename_curves.py` · `test_view_template_thumb.py` · `test_chart_color_readback.py` · `test_project_session.py`

**允许移位**：无。

**提交**：`style(charts): 默认曲线换成低饱和配色，拉开不同文件的颜色`

## 3. 全部做完后

这一步只在九个模块都提交后做一次，由一个协调者完成：

1. 从规格的基线和当前树各拍一次全部场景，确认总差异等于各模块清单之和。
2. 更新对比页，和D1 选定的方案（默认样式 1）逐处对照。
3. 请用户在 Windows 上看：图表工具栏、参数栏、批处理、文件列表。
4. 规格头部的状态改为“已实施”，写明各模块的提交号和没验证的平台。
5. 有值得留的经验，按模板写进 `docs/lessons-learned/`。现在已知的两条是：Qt 5 样式表的字重要除以 8；同级控件叠放时容易盖住选中底板。

## 4. 执行记录

| 模块 | 状态 | 提交 | macOS | Windows |
|---|---|---|---|---|
| M0 | 已验收 | `339ebbc7` | 两轮 156 场景、27,360 对控件和 PNG 一致 | 不适用 |
| M1 | 已提交 | `9215b8d4`、`60d98e7d` | 563 项通过，另复测选中字色。仅删除两组蓝块和子控件 | 未验证 |
| M2 | 已提交 | `df283c65` | 1,583 项通过，补测 68 项。无纵向变化，采集和 UltraView 12 张像素一致 | 未验证 |
| M3 | 已提交 | `243c2c4c` | 859 项及 2 项采集样式检查通过。156 场景无移位 | 未验证 |
| M4 | 已提交 | `e4da9a87` | 样式 1，90 个主界面像素变化限于工具栏，66 个其他场景一致 | 未验证 |
| M5 | 已提交 | `4648499c` | 394 项通过。卡片位移 0/4/8 px | 未验证 |
| M6 | 已提交 | `2ad41929` | 502 项通过，3 项跳过。156 张静态图一致，另拍两主题各 8 种提示。成功、警告、错误、带按钮及隐藏底栏时的浮层矩形均不变 | 未验证 |
| M7 | 已完成 | `ca6ee9bb` 计时探针，阴影见本次提交 | 改前改后交替各测两次，A/B p95 9.79～9.81→10.19～10.38 ms，拖动卡片 1.01～1.02→1.49 ms。8 组导出及复制图哈希一致，夜曲无阴影 | 未验证 |
| M8 | 已提交，D2 已确认 | 本次 M8 提交 | 定向检查 589 项通过，确认 D2 后补测 49 项通过，180 项慢测未选。156 场景无移位，28 组画布与导出对比，含 8 组频响画面完全一致。旧项目手动同色、切换 View、两主题、重开及显式重置通过 | 未验证 |

### 12-30 验收说明

- 在 macOS Cocoa 上使用合成数据复拍。每个模块的 156 场景对照均无清单外移位。图像与定向测试是不同证据。未验证 Windows 打包版。
- 主题来回切换在 1440×900 的主窗口仍有少量图标和文字像素与冷启动不同。基线 `814ffc38` 的 5,184,000 个设备像素中有 2,453 个不同，M6 和 M8均为 2,501 个。M8的 193 个可见控件在切换前后的几何、字体和字重相同。保留此差异，不能据此认定像素完全相同。
- M7 阴影起初因拖动读数卡增幅 27.9% 超过 5% 上限而撤下。用户同意在风险低时采用，复测只多约 0.5 ms，门槛改为绝对值后恢复。
- 九个模块合在一起的整体对照已补做：156 个场景相对基线 `814ffc38` 的变化全部落在 M1、M2、M4、M5 清单之和以内，清单外 0 项。
- 收尾补了两处：顶栏“打开”是浅底按钮，字重改为 400，与“保存”“批处理”一致（§8.1）；用鼠标点文件的关闭按钮再取消后，图标恢复灰色，只有键盘聚焦、悬停和按下时为红色（§11.1）。
- M8的前两组各取前三色，正常和红绿色觉缺陷模拟最小色差分别为浮光 19.59 / 10.29、夜曲 17.40 / 9.49。涉及第 3～5 组的组合中，只有浮光的第 2、3 组同时达到 15 和 8 两项目标。调整了 27 对冲突的扩展色，5 组前 50 色在两主题下最小 OKLab 距离为 0.04556。深底批处理 8 色最低对比度复测为 6.20∶1。
- 复核 `main@62dc48b6` 与分支 `2ad41929` 的共同改动，逐文件三方预检发现 `main_window/window.py`、`widgets/toast.py`、`inspector/panel.qss`、`docs/lessons-learned/INDEX.md` 有文本冲突。合并时须保留下一步操作关闭撤销提示的行为，并复测文件卡、图标和参数区。未实际合并。
