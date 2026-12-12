# UI 外观护栏：原生子控件 × QSS 冲突 + 悬停浮层盖住光标 —— 计划

**状态**：已写计划，尚未实施（2026-12-12）。本文只改文档，不动产品代码。
**起因**：用户报了两个问题，并问「怎么现在还有这类 UI 问题」——
① 状态栏右侧「软件说明」（书本图标）和版本按钮（云下载图标 + `v8.5.1`）的
tooltip 弹出来盖住鼠标；② 配置管理的「导出 ▾」按钮右下角多出一个大号深色 V 形箭头。
**证据**（本地，不入库）：`.state/ui-chrome-probe-2026-12-12/`——Cocoa 真实平台
（`platformName == "cocoa"`，非 offscreen）下的按钮渲染 PNG、tooltip 几何 JSON
与三个探针脚本。

---

## 1. 两个问题的根因

### 1.1 tooltip 盖住光标：自定义玻璃 tooltip 拿了一条 1 px 线当锚点

两个按钮都是 `QToolButton` + `setToolTip`（`ui/main_window/window.py:785-806`），
放在**状态栏**里。全局 tooltip 不走原生 `QToolTip`：`app.py:390` 装了
`ui_kit/glass_tooltip.py` 的应用级事件过滤器，有 `toolTip()` 的控件一律交给它来显示。

- `glass_tooltip.py:216-223`：锚点 = 控件**底边中点再往下 5 px**
  （`mapToGlobal(QPoint(w/2, h+5))`），定位只看控件几何，**不看光标**。
- `glass_tooltip.py:164-173`：把这个点包成一个**高 1 px 的矩形**
  `IntRect(x - w/2, y, w, 1)`，交给 `plan_geometry(position="below", gap=0)`。
- `dialog_geometry._popover_frame`（:271-294）：放在下方放不下就翻到上方，
  `above_y = anchor.top - gap - frame_h`。可 anchor 只是控件底下那条线，
  **不是控件本身**，翻上去以后浮层下沿正好压在「控件底 + 5 px」，
  也就把整个按钮和按钮上的光标一起盖住了。
- 状态栏贴着窗口底边。窗口最大化或靠近屏幕底部时，下方一定放不下，
  所以必然翻上去、必然盖住按钮。

**Cocoa 真机实测**（`tooltip_geometry.json`，可用工作区 `0,34 1470×922`，
窗口铺满可用区）：

| 按钮 | 按钮全局矩形 | tooltip 矩形 | 盖住按钮中心（光标）？ |
|---|---|---|---|
| 软件说明 | 1378,932 28×22 | 1356,919 72×29 | **是** |
| 版本 v8.5.1 | 1412,932 57×22 | 1326,902 136×46 | **是** |

雪上加霜的是，`_GlassTooltipPopup` 没设 `Qt.WindowTransparentForInput` /
`WA_TransparentForMouseEvents`。浮层盖住光标后会吃掉鼠标，按钮收到 Leave，
120 ms 后浮层隐藏，接着按钮又收到 Enter……于是可能出现闪烁循环。
lessons `codex-hover-popup-horizontal-clamp-before-flip` 记过**完全同类**的事故
（89-95 次 hover/show/hide 每秒），但当时只修了 `inspector_sections/presets.py`
这一处；共享的玻璃 tooltip 形状一样，却没跟着修。

### 1.2 导出按钮多出来的大 V：全局 `QToolButton` QSS 规则 × 未声明的 `::menu-indicator`

- `ui/widgets/channel_config_manager.py:437-442`：`QToolButton` +
  `setPopupMode(InstantPopup)` + `setMenu(...)`，文字写的是 `"导出 ▾"`。
- `ui_kit/style.qss:908-920` 有一条全局 `QPushButton, QToolButton { border…;
  border-radius…; padding… }`。只要类型规则写了盒模型属性，Qt 就把**整个控件**交给
  `QStyleSheetStyle` 来画。QSS 没声明的子控件则回退到基础样式的默认绘制，
  位置和尺寸都用默认值。带菜单的 `QToolButton` 的 `::menu-indicator` 默认画在
  **右下角**，在 macOS 基础样式下就是那个粗大的 V。
- QSS 里**没有** `QToolButton::menu-indicator` / `QPushButton::menu-indicator`
  的**基线**规则。仅有的两条是 2026-12-12 DBC 对话框随手加的按控件名补丁
  （style.qss:2922 `#DbcChoiceCardMore`、:3037 `#fileRowDbc`），只管那两个按钮。
  所以其余带菜单的按钮全部中招。导出按钮只是因为文字里又手写了一个 `▾`，
  才显得最突兀。

**Cocoa 真机渲染**（`menu_buttons.png` / `menu_buttons_more.png`）：截图里的
「导出 ▾ + 右下大 V」1:1 复现；对照组（同样的 QSS、不带菜单的「导出」）没有这个 V。

---

## 2. 全仓同类风险清单

分级：**高** = 已在 Cocoa 真实渲染或几何下复现的用户可见缺陷；**中** = 机制相同，
真机探针用的是等价的通用控件，或者属于已知 lesson 的同类形状，需在真实控件上确认；
**低** = 一致性或维护风险。

### 2.1 原生子控件 × QSS（菜单指示器 / 步进钮 / 滚动钮）

| 级 | 位置 | 现象 |
|---|---|---|
| 高 | `ui/widgets/channel_config_manager.py:437-442` 导出 | 文字 `▾` + 右下大 V，双箭头（用户截图） |
| 高 | `ui/chart_stack/ultraview/board_toolbar.py:100-112` 导出 PNG | 右下大 V 压在文字尾部 |
| 高 | `ui/chart_stack/ultraview/board_toolbar.py:115-135` 显示 | 同上 |
| 高 | `ui/analysis_section_page.py:472-476` 对比选项（22 px 高） | V 超出按钮框被裁掉一半 |
| 高 | `ui/markup/toolbar.py:174-203` 标注样式按钮（图标按钮） | 图标右下多出一个 V |
| 高 | `acquisition_ui/main_window/_toolbar_mixin.py:126-138` Cockpit 溢出 `≡`（30×30） | V 压住 `≡`，溢出出框 |
| 高 | `ui/widgets/dbc_choice_dialog.py:984-997` DBC 库「N 个文件夹」（`#DbcLibraryRule`，2026-12-12 新增） | 右下大 V 压在文字尾部（`dbc_menu_buttons.png`）：同一天的另外两个 DBC 菜单按钮靠按控件名补丁躲过，这一个漏了 |
| 中 | `ui_kit/style.qss:2922` `#DbcChoiceCardMore`、:3037 `#fileRowDbc` 的按控件名 `::menu-indicator` 补丁 | 现在渲染正常（已在 Cocoa 下确认），但这是「每个新按钮自己记得补一条」的模式，迁到工厂以后应删除 |
| 中（根源） | `ui_kit/style.qss:908-920` 全局 `QToolButton` 规则 | 缺 `QToolButton::menu-indicator` / `QPushButton::menu-indicator` 基线规则，以后新加的菜单按钮默认都会中招 |
| 中 | `ui/chart_stack/ultraview/board_switcher.py:50` `setUsesScrollButtons(True)` | Board 标签溢出时，`QTabBar` 的滚动箭头（`QToolButton` 子控件）吃到全局按钮规则，被画成被裁的圆角胶囊，`<` `>` 错位（`tab_scroll_spin.png`，用的是通用 `QTabBar`；`#ultraViewBoardTabs` 在 QSS 中没有覆盖） |
| 中 | `acquisition_ui/settings_dialog.py:293,315,326,337,614,618` 6 个 `QSpinBox`/`QDoubleSpinBox` | 没走 `ui/widgets/compact_spinbox.no_buttons`，也没有 `compact` 属性。全局 `QSpinBox` 规则（style.qss:64-75）下步进钮只剩一截竖线、没有箭头（`tab_scroll_spin.png` 下半部分，用的是通用 `QSpinBox`） |
| 低 | `ui/widgets/channel_config_manager.py:439` `"导出 ▾"` | 文字里手写的箭头，修复后应改由唯一的箭头来源提供 |
| 低 | `acquisition_ui/main_window/_toolbar_mixin.py:249` 选择器 `QLabel("▾")`；`ui/drawers/batch/task_list.py:78,337` 折叠钮 `"▾"/"▸"`；`ui/pg_canvas/context_menu.py:877` 分体按钮箭头 `"▾"` | 都不是 `setMenu` 按钮，不会叠出双箭头，但箭头的来源有三种（字符 / `Icons.chevron_down` / QSS），`icons.py:1140` 已说明 `⌄` 类字符在回退字体下光栅化不均 |

已经处理好的对照（可作范式）：`QComboBox::drop-down/::down-arrow`
（style.qss:192-211）、`compact` SpinBox 的四个子控件清零 + `no_buttons`
（style.qss:228-262 + `ui/widgets/compact_spinbox.py`）、`QMenu` 的圆角外壳
`ui_kit/menus.apply_rounded_menu_chrome`，以及上面两条 DBC 按控件名补丁。这些都是
**单点修复**，没有覆盖表来保证下一个子控件、下一个按钮也被声明。同一天的同一个
对话框里，三个菜单按钮补了两个、漏了一个，就是最直接的证据。

### 2.2 tooltip / 悬停浮层 / popup 定位

| 级 | 位置 | 现象 |
|---|---|---|
| 高 | `ui_kit/glass_tooltip.py:164-173,216-223` | 1 px 锚线 + 只看控件几何。贴底控件（状态栏 4 个 permanent widget：`window.py:793,806,821,827`）翻到上方后必然盖住控件和光标；大控件（整张卡片、长输入框）的 tooltip 出现在控件底边中点，离光标很远，翻上去后会盖住整个控件 |
| 高 | `ui_kit/glass_tooltip.py:73-76` | 浮层没设 `WindowTransparentForInput` / `WA_TransparentForMouseEvents`，盖住光标后有 Enter/Leave 闪烁风险（与 lesson 同类；真机闪烁计数待 Task 6 确认） |
| 中 | `ui/drawers/batch/signal_picker.py:295,502-503,738` | 带父对象的 `Qt.Popup` 在首次 `show()` 前直接 `self._popup.move(x, y)`，没走 `dialog_geometry.move_in_screen`。这正是 lesson `parented-qt-popup-move-needs-native-window` 的形状：首次打开可能按父坐标落位。现有 `test_picker_popup_geometry_is_stable_across_filtering` 不测首次落位 |
| 中 | 两套 tooltip 并存 | 控件级 `toolTip()` 走玻璃浮层；`setTabToolTip`、`Qt.ToolTipRole`（combo 项、列表项）、`QAction` 提示和 `view_tabbar.py:469` 的 `QToolTip.showText` 走原生 `QToolTip`，外观和延时不一致。原生按光标定位，不会盖住光标 |
| 低 | `ui/widgets/expression_check_tip.py:37-52` | 自写翻转后再统一夹取，小屏下仍可能压住触发按钮（点击触发，不是悬停，影响小） |
| 低 | 各自手写翻转/夹取：`drawers/batch/render_style_popover.py:248-271`、`widgets/view_overflow_popup.py:237-257`、`widgets/recent_open_popup.py:309-339`、`drawers/batch/signal_picker.py:673-738`、`ui/expression_help.py:342-361`、`chart_stack/ultraview/author_chrome.py:263,282` | 都是点击打开的 `Qt.Popup`，盖住触发按钮的危害小，但同一套锚定逻辑有 6 份实现，修一份不会传到其他几份 |

**正确范式（参照实现）**：`ui/inspector_sections/presets.py:1199-1246` 的预设悬停卡片
拿**整个触发按钮矩形**作锚点，上下都放不下就试左右两侧，并且设了
`WindowTransparentForInput` + `WA_TransparentForMouseEvents`（:104-111）。
玻璃 tooltip 该收敛到这套逻辑。

---

## 3. 为什么这类问题反复出现

1. **QSS 类型规则会接管整个控件，子控件却没人逐一声明。** 全局
   `QToolButton {border…}` 一写，menu-indicator、tab scroller、spin stepper 都退回
   「基础样式默认画法 + 默认位置」。combo 和 compact spinbox 是撞到以后才逐个补上的，
   没有一张「被全局盒模型规则接管的类型 → 必须声明的子控件」覆盖表。
   `test_qss_border_shorthand.py` 管的是 border 简写，不管子控件。
2. **修复落在调用点，共享 helper 没跟上。** 悬停浮层翻转盖住触发器的 bug 修在
   `presets.py`，带父 popup 首次 move 的 bug 修在 recent/overflow 两个 popup。
   lessons 的 `paths` 也只写了这几处。形状相同的 `glass_tooltip.py` 和
   `signal_picker.py` 不在路径里，没有一条合同测试约束「锚点必须是触发器矩形」
   「悬停浮层不得盖住光标」。
3. **现有测试只断言包含，不断言避让。** `tests/ui/test_glass_tooltip.py::
   test_long_tooltip_stays_inside_injected_work_area` 只验证「浮层在工作区内」，
   而盖住光标恰恰是「留在工作区内」的副产物。
   `test_extension_manager_command.py` 只断言帮助按钮没有 `MenuButtonPopup`，
   不看渲染。
4. **offscreen 不当视觉验收，可也没有 Cocoa 探针兜底。** CLAUDE.md 禁止拿 offscreen
   截图做视觉验收，但目前 Cocoa 侧没有「控件外观」探针，只有画布性能和渲染一致性探针。
   结果没有任何自动化环节会去看按钮长什么样。
5. **箭头的来源不唯一。** 文字字符、`Icons.chevron_down`、QSS 子控件三种来源并存。
   作者以为文字 `▾` 就是全部，看不到 QSS 回退又画了一个。

---

## 4. 设计合同（各 Task 共同遵守）

- **C1 菜单按钮唯一入口**：新增 `ui_kit/menu_button.py::make_menu_button(parent,
  text, menu, *, caret=True, object_name=None)`，内部做这几件事：设
  `InstantPopup`、`setMenu`、`apply_rounded_menu_chrome(menu)`，并把
  `menuCaret="true"|"none"` 属性设上后 repolish。`ui/` 和 `acquisition_ui/` 不再
  直接调 `setPopupMode` / 按钮的 `setMenu`。`QAction.setMenu` 是子菜单，不在约束内。
- **C2 箭头只有一个来源**：QSS 基线 `QToolButton::menu-indicator,
  QPushButton::menu-indicator { image: none; width: 0px; }`（**默认隐藏**，以后忘了走
  工厂也不会画出大 V）；`[menuCaret="true"]` 显式打开，图片用 `ensure_icon_cache`
  生成的 chevron PNG（与 combo `::down-arrow` 同一图标缓存），用
  `subcontrol-position: center right` 并给右侧留 padding。按钮文字**不得**含
  `▾▼⌄` 字符。
- **C3 悬停浮层定位唯一入口**：`ui_kit/hover_placement.py::place_hover_popup(popup,
  trigger_rect_global, cursor_global)`，规则依次是：
  a) 触发器高度不超过 `_BUTTON_LIKE_MAX_H`（暂定 48 px）时拿**整个触发器矩形**作锚点，
  否则拿光标周围的光标外接矩形（16×20）作锚点；
  b) 先夹 X，再选下方或上方（沿用 lesson 的顺序）；
  c) 上下都放不下就试左右两侧；
  d) 兜底：可以压住触发器，但**不得包含光标点**，最后再贴光标右下偏移；
  e) 浮层一律 `WindowTransparentForInput` + `WA_TransparentForMouseEvents`。
  玻璃 tooltip 与预设悬停卡片都走它。
- **C4 子控件覆盖表**：`style.qss` 里凡是被全局盒模型规则接管的类型，必须声明表内
  子控件（初版：`QToolButton::menu-indicator`、`QPushButton::menu-indicator`、
  `QTabBar::scroller` + `QTabBar QToolButton`、`QSpinBox/QDoubleSpinBox::up-button/
  ::down-button`、`QComboBox::drop-down`）。表在测试里，只许增加类型，不许删条目。

---

## 5. 任务

> 验证范围按 CLAUDE.md「测试门禁」：每个 Task 只跑 owner 用例 + 列出的边界护栏；
> **不跑全量**。改前基线 = 同一组 owner 用例在改动前的结果。命令统一用
> `TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest … -q`。
> 视觉结论一律来自 Task 6 的 Cocoa 探针，offscreen 结果只算结构断言。

### Task 1：QSS 基线 + 菜单按钮工厂（C1、C2）

**Files:** Modify `mf4_analyzer/ui_kit/style.qss`（menu-indicator 基线 + `[menuCaret]`
规则）、`mf4_analyzer/ui_kit/icons.py`（缓存里加 chevron PNG 占位符，按需）；
Create `mf4_analyzer/ui_kit/menu_button.py`、`tests/ui_kit/test_menu_button.py`。

- [ ] 基线规则默认隐藏；`menuCaret="true"` 时箭头居右、垂直居中、右 padding 足够。
- [ ] 新测试是结构断言：用 `QStyle.subControlRect(CC_ToolButton, opt,
  SC_ToolButtonMenu)` 断言 `caret=False` 时宽度为 0、`caret=True` 时箭头矩形在按钮
  右侧且垂直居中；文字里不含箭头字符；`menu()` 带上了圆角外壳。
- **Owner:** `tests/ui_kit/test_menu_button.py`（新）、`test_control_button_render.py`、
  `test_stylesheet_parses.py`、`test_icon_cache.py`
- **边界护栏:** `tests/ui_kit/test_qss_border_shorthand.py`、
  `test_qss_duplicate_selectors.py`、`test_qss_selector_liveness.py`、
  `test_qss_palette_ratchet.py`、`tests/ui/test_import_boundaries.py`（`ui_kit` 不得
  import `ui`）、`tests/test_startup_import_boundary.py`（`icons`/`stylesheet` 新增
  import 不得把重 IO 库拉进首帧）
- **真机:** Task 6 `menu-buttons` 子命令。

### Task 2：迁移 9 个带菜单按钮（依赖 Task 1）

**Files:** Modify `ui/widgets/channel_config_manager.py:437-442`（去掉 `▾`，
`caret=True`）、`ui/chart_stack/ultraview/board_toolbar.py:100-135`（两个都用
`caret=True`）、`ui/analysis_section_page.py:472-476`（`caret=True`，22 px 高要单独
核对箭头尺寸）、`ui/markup/toolbar.py:174-203`（图标按钮，`caret=False`）、
`acquisition_ui/main_window/_toolbar_mixin.py:126-138`（`≡` 溢出钮，`caret=False`）、
`ui/widgets/dbc_choice_dialog.py:220-224,531`（`⋯` 更多，`caret=False`）与
`:984-997`（N 个文件夹，`caret=True`）、`ui/file_navigator.py:248-265`（文件行 DBC
芯片，`caret=False`）；删除 `style.qss` 中 `#DbcChoiceCardMore` / `#fileRowDbc`
的 `::menu-indicator` 补丁。

- [ ] `caret` 取值是产品决定，按上面的初值落地，Task 6 截图出来后在验收里确认一次。
- **Owner:** `tests/ui/test_channel_config_manager.py`、`tests/ui/test_ultraview_page.py`、
  `tests/ui/test_ultraview_page_wiring.py`、`tests/ui/test_analysis_view_comparison.py`、
  `tests/ui/test_analysis_comparison_tabs.py`、`tests/ui/test_markup_toolbar_wiring.py`、
  `tests/ui/test_markup_editor.py`、`tests/ui/test_dbc_choice_dialog.py`、
  `tests/ui/test_file_navigator.py`（文件行 DBC 芯片）、`tests/acquisition_ui/test_visual_shell.py`、
  `tests/acquisition_ui/test_toolbar_overflow_priority.py`
- **边界护栏:** `tests/ui/test_no_lambda_signal_connections.py`（只许缩小）、
  `tests/ui/test_import_boundaries.py`、`tests/ui_kit/test_qss_selector_liveness.py`
  （`#channelConfigHtmlExport` 等选择器仍然存活）
- **真机:** Task 6 `menu-buttons` 对 9 个真实控件逐个出图并做像素判定。

### Task 3：菜单按钮 AST 棘轮（C1 机械化）

**Files:** Create `tests/ui/test_menu_button_contract.py`；Modify
`scripts/test_gate_routes.json`（`ui_kit/menu_button.py`、`style.qss` 路由到新测试）。

- [ ] AST 扫描 `mf4_analyzer/ui/`、`acquisition_ui/`、`ui_kit/`：
  `.setPopupMode(` 只许出现在 `ui_kit/menu_button.py`；`.setMenu(` 只许出现在工厂里，
  或者接收者是 `QAction` 型名字（初版白名单：`_toolbar_mixin.py` 的
  `_mode_segment_action`）。白名单**只许缩小**。
- [ ] 字符串常量里出现 `▾▼⌄` 且用作 `setText` 实参或按钮构造实参时冻结为白名单
  （初值：`task_list.py` 折叠钮、`context_menu.py` 分体箭头、`_toolbar_mixin.py`
  选择器 `QLabel`），只许缩小。
- [ ] 两个敏感性用例：把一段 `btn.setPopupMode(...)` 源码喂给扫描器必须报红，
  证明扫描器不是空转。
- **Owner:** `tests/ui/test_menu_button_contract.py`（新）、`tests/test_test_gate_selection.py`
- **边界护栏:** 同 Task 2。纯测试和路由改动，不需要真机。

### Task 4：悬停浮层定位收口（C3）——玻璃 tooltip 与预设卡片

**Files:** Create `mf4_analyzer/ui_kit/hover_placement.py`；Modify
`mf4_analyzer/ui_kit/glass_tooltip.py`（事件过滤器把触发器全局矩形和
`event.globalPos()` 传进来，`show_for` 改走 `place_hover_popup`，浮层设透明输入）、
`mf4_analyzer/ui/inspector_sections/presets.py:1199-1246`（`_place_hover` 改调共享实现，
行为保持不变）。

- [ ] `place_hover_popup` 是纯几何加 apply。几何部分做成纯函数
  `plan_hover(available, frame_size, trigger, cursor)`，可以注入矩形来测。
- [ ] 新增参数化纯函数用例，至少覆盖：**本次复现的状态栏场景**（available
  `0,34 1470×922`，trigger `1378,932 28×22` 和 `1412,932 57×22`）、顶边、左右边、
  过小工作区、超大触发器（光标锚）。统一断言：frame 在安全区内；**frame 不包含光标点**；
  只要存在不压触发器的摆法，frame 就不与触发器相交。
- [ ] 把 `test_long_tooltip_stays_inside_injected_work_area` 扩成「在工作区内并且避开光标」。
- **Owner:** `tests/ui/test_glass_tooltip.py`、`tests/ui_kit/test_dialog_geometry.py`、
  `tests/ui/test_hover_card_screen_fit.py`、`tests/ui/test_preset_bar_lifecycle.py`、
  `tests/ui/test_popup_shutdown_subprocess.py`、
  `tests/ui/test_extension_manager_command.py::test_status_help_opens_manual_without_extension_dropdown`、
  新增 `tests/ui_kit/test_hover_placement.py`
- **边界护栏:** `tests/test_startup_import_boundary.py`（`glass_tooltip` 在
  `app.py:390` 启动期安装）、`tests/ui/test_import_boundaries.py`、
  `tests/ui/test_qt_fixture_lifecycle.py`（新测试建的 MainWindow 必须交给 qtbot）
- **真机:** Task 6 `tooltip` 子命令。

### Task 5：子控件覆盖 lint（C4）+ 修 tab 滚动钮与采集 SpinBox

**Files:** Create `tests/ui_kit/test_qss_subcontrol_coverage.py`（复用
`tests/ui_kit/_qss_parse.py`）；Modify `ui_kit/style.qss`（`QTabBar::scroller`、
`QTabBar QToolButton` 复位规则）、`acquisition_ui/settings_dialog.py`（6 个 SpinBox：
走 `no_buttons`，或者给它们补上完整、能看见的 stepper 规则，二选一由真机截图决定，
采集参数输入保留步进钮更顺手，倾向后者）。

- [ ] 覆盖表：类型有全局盒模型规则（border / padding / background）→ 表内子控件
  必须至少有一条规则命中。表只许加类型。
- [ ] 敏感性：从解析后的 QSS 里删掉 `QComboBox::drop-down` 再跑判定，必须报红。
- **Owner:** `tests/ui_kit/test_qss_subcontrol_coverage.py`（新）、
  `tests/acquisition_ui/test_settings_dialog.py`、`tests/acquisition_ui/test_settings_transport_tab.py`、
  `tests/ui/test_ultraview_page.py`（board switcher）
- **边界护栏:** QSS 四件套（border_shorthand / duplicate_selectors / selector_liveness /
  palette_ratchet）、`test_stylesheet_parses.py`、`tests/ui/test_import_boundaries.py`
  （`ui` 不得 import `acquisition_ui`；要从 `acquisition_ui` 复用 `no_buttons` 是允许的方向）
- **真机:** Task 6 `subcontrols` 子命令。

### Task 6：Cocoa 外观探针 `scripts/probe_ui_chrome.py`（视觉验收的唯一来源）

**Files:** Create `scripts/probe_ui_chrome.py`（由
`.state/ui-chrome-probe-2026-12-12/probe_*.py` 正式化）。

- [ ] 启动时检查 `app.platformName()`，是 `offscreen` 就**拒绝运行**并退出非零。
  HiDPI flags、`setup_chinese_font()`、`load_stylesheet(app)`、先 `import qtawesome`
  都要跟生产口径一致（同批次对比范式参照 `scripts/verify_overlay_grid_ticks.py`）。
- [ ] `menu-buttons`：构造 9 个**真实控件**（ChannelConfigManager、BoardToolbar、
  analysis compare row、markup toolbar、Cockpit toolbar、DbcChoiceDialog、
  file navigator 行），逐个 `grab()` 存 PNG，
  再做自动判定，不出人工清单：同一按钮 `setMenu(None)` 后再抓一张作对照，
  逐像素 diff，差异像素必须**只落在** `subControlRect(SC_ToolButtonMenu)` 内
  （`caret=False` 时 diff 必须为 0）。输出 JSON 和 sha256。
- [ ] `tooltip`：真实 `MainWindow`（交给收割逻辑）铺满 `availableGeometry`，对状态栏
  4 个 permanent widget 以及工具栏、Inspector 各取样一个控件，用
  `QHelpEvent(ToolTip, center, globalCenter)` 走真实事件过滤器，读浮层
  `frameGeometry` 断言不包含光标点；再抓一次 2 s 内浮层 Show/Hide 的事件计数
  （闪烁回归，lesson 的口径是「卡片确实显示且没有重复 Leave/Hide」）。
- [ ] `subcontrols`：Board 标签溢出、采集设置 SpinBox 出图，对照修前修后。
- [ ] 证据写 `.state/ui-chrome-probe-<date>/`。**修前修后同一批背靠背跑**，基线用
  `git worktree add --detach <scratchpad>/baseline <修前提交>`；PYTHONPATH 分别指向
  两棵树，跨会话的旧图哈希不当基线。
- **Owner:** 探针本身不进 pytest（仓库没有 `scripts/` 冒烟用例的约定）。「offscreen
  下拒跑」用一次手动 `QT_QPA_PLATFORM=offscreen` 调用验证退出码，记进收尾记录。
- **真机:** 这一步本身就是真机验证，结论贴进 Task 7 的收尾记录。

### Task 7：文档与护栏登记

**Files:** Modify `CLAUDE.md`「机械护栏」（新增：菜单按钮棘轮、子控件覆盖表、
悬停浮层避让合同，每条写明看守测试）；`AGENTS.md` 有同一套护栏的平行表述，
由 Codex 侧同步，或者经用户同意后再改；Create
`docs/lessons-learned/qss-type-rule-owns-native-subcontrols.md` 与
`docs/lessons-learned/hover-popup-anchor-is-the-trigger-not-a-line.md`（按
`_template.md`，`owners: [codex, claude]`），并在 `INDEX.md` 登记。把
`codex-hover-popup-horizontal-clamp-before-flip` 的 `paths` 补上
`ui_kit/glass_tooltip.py`、`ui_kit/hover_placement.py`。帮助页 changelog 记入
**8.5.1** 条目（是否同时升版本，先问用户）。

- 纯文档 Task，不需要运行时测试：改的是描述，护栏本身由 Task 3/4/5 的测试看守。
  `tests/test_help_content.py` 只在改帮助页时跑。

---

## 6. 执行顺序与并行

- Task 1 → Task 2 → Task 3 串行（都改 `style.qss` 或依赖工厂）。
- Task 4 与 Task 1–3 **文件不相交**，可以并行；Task 5 改 `style.qss`，排在 Task 1 后面。
- Task 6 的探针脚本可以最先起草（只读），判定结论要等对应 Task 完成后修前修后背靠背跑。
- 合并验收时如果需要全量，按 CLAUDE.md 由一个协调者两段串行跑，本计划不安排全量。

## 7. 非目标

- 不替换原生 `QToolTip` 的那半边（tab / item / action 提示）。§2.2「两套 tooltip
  并存」只记录风险，另开一个计划决定要不要统一。
- 不重写 6 份点击式 `Qt.Popup` 的定位（§2.2 低风险项）。Task 4 的共享函数落地后，
  再按需逐个迁移；`signal_picker.py` 的首次 move 问题先用 Task 6 探针确认，属实再
  单独修（改用 `move_in_screen` 即可）。
