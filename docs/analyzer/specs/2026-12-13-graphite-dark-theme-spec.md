# 石墨暗色主题（Graphite）设计规格

2026-12-13 · 已定稿：§6 的 D1–D6 由用户于 2026-12-13 全部按推荐确认 · 前置：[QSS 分模块与主题管理](../plans/2026-12-13-qss-modularization-and-theme-plan.md)（已实施，基线 `876a1a6f`）

视觉方向已由用户选定：[石墨克制版 demo](../ui-prototypes/2026-12-13-graphite-theme-demo.html) 中的「石墨」变体。被否决的方向与理由见 [8 套概念 demo](../ui-prototypes/2026-12-13-dark-theme-concepts.html)：霓虹、辉光、渐变、毛玻璃、Tailwind 默认色组合「电子味 / AI 味」过重。

## 1. 要交付什么

一套与 Precision Light 并列、启动时选定的暗色主题。界面框架、绘图区、游标与标注都转暗。底色是近乎无色相的石墨灰，不是纯黑。批处理导出的图保持白底。

**成功标准**

1. 选石墨启动后，Analyzer、Inspector、Batch、UltraView、Cockpit、常用对话框没有残留的浅色块。例外只有 §5 列出的范围外界面。
2. 选 Precision Light 时，渲染出的样式表文本与改动前**逐字节相同**，截图零像素差。暗色主题不能拿浅色主题的回归做代价。
3. 每对关键前景/背景都满足 §3.3 的对比度门槛，由测试按公式机械检查。
4. 项目文件格式不变。旧项目在石墨下打开，曲线可读；切回浅色后颜色和原来一样。

## 2. 为什么现在做，代价有多大

QSS 模块化已经把模板拆成 65 个分片，主题值集中到了 `ui_kit/themes/`，安装入口只有一个（`stylesheet.load_stylesheet`）。这是能加第二套主题的前提，现在这个前提已经满足。不过离「能换肤」还差一大段。2026-12-13 在 `393bc795` 上实测：

| 位置 | 写死的颜色 | 已经走 token 的 |
| --- | --- | --- |
| QSS 分片 | 949 处（`dialogs/` 225、`analyzer/` 138、`ultraview/` 136、`cockpit/` 113、`charts/` 107、`batch/` 98、`inspector/` 72、`controls/` 45、`base/` 15），另有 26 处 `rgba()` | 639 处，171 种键 |
| Python（`ui/`、`ui_kit/`、`acquisition_ui/`，不含 `themes/`） | 约 520 处六位色串，另有 81 处 `QColor(r, g, b)` | — |
| 绘图层 | 4 个画布直接 `setBackground("#ffffff")`；游标、读数 HTML、空态提示、备注点、钉住游标标签、坐标轴中性色都写死在 `ui/pg_canvas/*` | — |
| 局部调色板 | 7 处 `setPalette`；应用只设了 Fusion，没有设应用级 `QPalette` | — |

所以这项工作的主体是**迁移**：把有主题意义的颜色收进 token。定色板只占一小部分。迁移本身也有长期价值：今后改任何一个界面颜色，都只需要改一处。

## 3. 设计

### 3.1 主题选择：启动时定一次，重启生效

- 新增 `ui_kit/themes/registry.py` 登记可用主题：`precision_light`（默认）和 `graphite`。两者提供**同一组**颜色组：`CONTROL_COLORS`、`SURFACE_COLORS`、`CONTROL_ICON_COLORS`、`VIEW_CHROME_COLORS`、`BATCH_COLORS`、`DBC_COLORS`、`EXPRESSION_COLORS`、`IMPORT_FEEDBACK_COLORS`，以及新增的 `PLOT_COLORS`、`APP_PALETTE`。
- 新增 `ui_kit/themes/active.py`，在首次导入时确定生效主题，之后冻结。优先级：环境变量 `TRACELAB_THEME`（测试和探针用）> QSettings `appearance/theme` > 默认值。未知值记一条 `logger.warning` 后回落到默认主题，不能静默把两套主题的键混在一起。
- 消费者（`control_style.py`、`ultraview_style.py`、`icons.py`、画布）只从 `active` 读取，不再直接 import `precision_light`。现有模块在导入时就把颜色绑定成模块常量，所以生效主题必须在 `ui_kit` 被导入之前确定。`app.py` 和 `acquisition_ui/__main__.py` 都要满足这个时序。
- **不做**运行中热切换。全局 QSS 一变，所有控件都要 repolish；手绘缓存、图标缓存、画布 pen 也都要重建。代价和风险都高（参见 `docs/lessons-learned/test-mainwindow-must-be-owned.md` 记录的全量 repolish 拖慢问题）。
- 读取偏好只用 `PyQt5.QtCore`。`tests/test_startup_import_boundary.py` 的禁入清单（pandas / asammdf / openpyxl / xlrd）保持不变。

### 3.2 语义键按用途命名

在加第二套主题之前，先把描述颜色本身的键名改成描述用途的键名。否则在暗色主题里，「PALE_BLUE」这个键取的是深色值，名字会误导后来的维护者。改名只改名字，浅色主题的取值不变，渲染文本逐字节不变。T2 实际改了 9 个键：`CONTROL_ACCENT_DARK` → `CONTROL_ACCENT_STRONG`、`SURFACE_ACTION_BLUE` → `SURFACE_APPLIED_ACCENT`、`SURFACE_SELECTED_PALE_BLUE` → `SURFACE_SELECTED_BG`、`SURFACE_BLUE_GREY_BORDER` → `SURFACE_GROUP_BORDER`、`SURFACE_COOL_BG` → `SURFACE_ROW_DIVIDER`（它其实一直被当作行分隔线用）、`SURFACE_COOL_BORDER` → `SURFACE_CHIP_BORDER`、`SURFACE_ACCENT_PALE_BG` → `SURFACE_ACCENT_TINT_BG`、`SURFACE_WARNING_DARK_TEXT` → `SURFACE_WARNING_STRONG_TEXT`、`SURFACE_DARK_TEXT` → `SURFACE_EMPHASIS_TEXT`。今后新增键也按这个规则命名，`tests/ui_kit/test_theme_registry.py` 会拦截含颜色词的键名。

### 3.3 石墨色板

锚点取值来自 demo，已通过 demo 内置的 WCAG 计算：

| 角色 | 值 | 角色 | 值 |
| --- | --- | --- | --- |
| 窗口 | `#26272A` | 正文 | `#E3E1DC` |
| 面板 | `#2D2E31` | 次要文字 | `#A3A19B` |
| 浮层、菜单 | `#36373B` | 弱化文字 | `#827F79` |
| 输入框 | `#292A2D` | 强调（线、焦点） | `#7A9CC6` |
| 绘图区 | `#202124` | 主按钮底 | `#4F6E96`，字 `#FFFFFF` |
| 分隔线 | `#3C3D41` | 选中行 | 底 `#33383F`，字 `#E8ECF1`，左边线用强调色 |
| 强分隔线 | `#4C4D52` | 警告、危险 | `#C9A25E`、`#D98A7E` |
| 网格 | `#2C2D30` | 坐标轴文字 | `#8D8B86` |
| 游标 | 正文色 | 游标 A / B | `#7A9CC6` / `#D9A066` |

**规则**（与 demo 一致，评审时逐条核对）：

- 底色近乎无色相：HSL 饱和度 ≤ 6%。
- 强调色低饱和，一屏只出现在四处：当前 tab、选中行的左边线、焦点框、唯一的主按钮。勾选框、开关、进度条一律用中性灰。
- 不用渐变、辉光、毛玻璃、`box-shadow` 装饰。圆角沿用现有尺寸契约，不放大。
- 浅色主题里的「浅底深字」语义块（警告、信息、成功），在暗色主题里改成「深底 + 左边线或文字着色」，不再反色成大块亮底。

**对比度门槛**（新增 `tests/ui_kit/test_theme_contrast.py`，两套主题都要跑）：正文/面板 ≥ 7:1；次要文字/面板 ≥ 4.5:1；弱化文字、禁用文字/面板 ≥ 3:1；主按钮字/主按钮底 ≥ 4.5:1；游标、网格以外的绘图元素/绘图区 ≥ 3:1。网格只设上限（≤ 1.5:1，不能抢数据）。浅色主题现有取值里如果有不达标的，登记为既有例外，名单只许缩小，不顺手改浅色的外观。

### 3.4 绘图层

- 新增 `PLOT_COLORS` 组，包括背景、网格、坐标轴线、坐标轴文字、游标线、游标 A/B、读数框底/边/字/弱化字、空态提示字/边、备注点、过期标记、钉住游标标签各状态、框选与缩放矩形。四个画布的背景、`_axis_handle.PG_AXIS_NEUTRAL_COLOR`、读数 HTML 里的 `<span style="color:…">` 全部改成从这一组读取。浅色主题的取值等于现在写死的值。
- **数据色存浅色、显示时适配**。`_palette.FILE_PALETTES`、`view_state._PALETTE` 和项目文件里的 `colors` / `tab_color` 都保持原值，项目 schema 不升级。新增纯函数 `display_color(stored_hex, theme)`，放在 GUI 中立的位置（拟放 `mf4_analyzer/render_profile.py` 旁的新模块，不 import Qt）：
  - 浅色主题：原样返回。
  - 石墨主题：转到 OKLCH 后把亮度提到 ≥ 0.74、色度压到 ≤ 0.11，色相不变，结果缓存。

  它同时覆盖默认色板和用户自选色，也就不需要维护一张槽位映射表。所有**画出来**的数据色都经过它：曲线 pen、图例色块、通道树色标、View tab 色点、坐标轴组色。**写回**项目和 `_ChannelKeyDict` 的永远是存储值，所以「显示色」不会被当成身份或存档。
- 热力图、彩图的 colormap 由用户选择，不跟随主题。石墨下绘图区底色和 colormap 最低端不一样，这是预期效果。
- 批处理导出（`batch_render_qt/_theme.py`）**不跟随**主题，保持白底，用于报告。`tests/test_batch_qt_render_parity.py` 比较的是数据范围、视图中心、墨迹不重叠这些几何事实，与颜色无关，所以不受影响。
- **ink 成本判据不变**。ink 计算的是垂直墨迹量，与底色无关；`dense_raster` 的光栅底是透明的（`image.fill(Qt.transparent)`），不会把白底烘进缓存。但 AA 的视觉效果和深底上的细线可见度需要在 Cocoa 真机上看一遍，`_INK_AA_*` 等常量不动。

### 3.5 Qt 原生部分

- 石墨主题在 `load_stylesheet` 之前给 Fusion 装一个应用级 `QPalette`：Window、Base、AlternateBase、Text、WindowText、Button、ButtonText、Highlight、HighlightedText、ToolTipBase、ToolTipText、PlaceholderText、Link，以及 Disabled 组，全部从同一组 token 派生。这样 QSS 没覆盖到的角落（滚动条凹槽、未样式化的表格、富文本链接）也是暗的。浅色主题**不装**，维持现状，保证逐字节不变。
- 现有 7 处局部 `setPalette` 改成从 token 取色。
- macOS 原生文件对话框、颜色选择器跟随系统外观，不跟随应用主题。这在文档里写明，不做强制。

### 3.6 护栏（沿用仓库的棘轮写法）

- **主题键一致**：两套主题的每个颜色组键集合完全相同，值都是合法颜色。缺键直接失败，不能回落到浅色。
- **QSS 字面色棘轮**：按分片冻结写死色值的出现次数，只许减少。迁移完成的分片记为 0。现有 `test_qss_palette_ratchet.py` 的 208 种上限继续有效。
- **Python 字面色棘轮**：AST 扫描 `ui/`、`ui_kit/`、`acquisition_ui/` 里的六位色串和 `QColor(r, g, b)` 字面量，按文件冻结，只许减少。白名单只放**数据色**模块：`_palette.py`、`view_state._PALETTE`、`colormaps/`、`ui_kit/themes/`、`ultraview_style.ULTRAVIEW_PALETTE` 里的图层数据色，以及 `batch_render_qt/`。
- **浅色回归**：浅色下渲染样式表的 SHA-256 在每个 Task 前后都要相同，截图零像素差（`scripts/capture_qss_offscreen_baseline.py`）。
- **石墨覆盖**：在 `TRACELAB_THEME=graphite` 的独立进程里，对代表场景截图，统计「亮度 > 0.85 的像素块」。允许的亮块只有 §5 的范围外界面和用户内容，用来机械地抓漏网的浅色块。

## 4. 量化预期

- QSS 写死色值从 949 降到 0；Python 侧可主题化的字面色降到 0，只剩白名单里的数据色。
- 浅色主题外观零变化。
- 启动成本：样式表安装次数还是 1 次；石墨只多一次 `setPalette`。`display_color` 带缓存，曲线重绘不额外分配。`scripts/benchmark_timedomain_interaction.py --assert-standards` 在两套主题下都必须过，上限不放宽。

## 5. 首期范围外（写进用户文档）

启动画面与速查面板的「晴空」玻璃风格（`qt_panel_style.py`，受启动导入边界约束）、应用内 HTML 帮助页、批处理导出图、macOS 原生对话框。它们在石墨下保持浅色，是有意为之。

## 6. 产品决策（2026-12-13 用户确认，全部采纳推荐）

| # | 问题 | 结论 |
| --- | --- | --- |
| D1 | 入口放在哪，怎么生效 | 设置里加「外观：Precision Light / 石墨」，提示重启后生效。首期不跟随系统、不热切换 |
| D2 | 绘图区跟不跟着暗 | 跟着暗（`#202124`），这是选石墨的意义所在 |
| D3 | 画布右键「复制图片」出来是什么底色 | 跟随屏幕（暗底）。需要白底图走批处理导出。以后如有需要，再加一个「复制为白底」选项 |
| D4 | 旧项目里的自定义曲线颜色怎么处理 | 存储不动，显示时用 `display_color` 自动提亮。切回浅色后完全复原 |
| D5 | 启动画面、速查面板、帮助页 | 首期保持浅色（§5），另立后续 |
| D6 | 版本 | 功能完整后再决定是否占用 8.5.1 的更新记录；中途各 Task 不升版本 |
