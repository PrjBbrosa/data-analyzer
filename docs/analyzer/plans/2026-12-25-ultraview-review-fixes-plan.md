# UltraView 评审问题修复计划

2026-12-25 · 基线 `c7392844` · 上游：[bug 计划](2026-12-25-ultraview-text-loss-and-view-link-plan.md)、[界面计划](2026-12-25-ultraview-refined-ui-plan.md)、[界面规格](../specs/2026-12-25-ultraview-refined-ui-spec.md)

**状态：任务 1–5 已提交，任务 6 的 macOS 验收已完成，Windows 未验证。** [复验结果](../verify/2026-12-25-ultraview-refined-ui.md)记录了基线、复测范围与平台限制。保留 8.7.1，未发版。

本计划修复对 `d0127c4c..c7392844` 评审后发现的问题。现象都在本机复现过，标了“代码确认”的除外。

| 任务 | 现象 | 根因 | 来源 |
|---|---|---|---|
| 1 | 画布缩小后，文字被裁到看不见 | 文本框跟着缩放，字号和内边距没有 | 改版前就有 |
| 2 | 替换、重新绑定进来的 View 是空卡 | 只有“添加”和“拖入”两条路径会自动补图 | bug 计划任务 5 漏了 |
| 3 | `tests/ui_kit` 有 19 条失败 | 改版留下无用配色，新增了控件内样式 | 本次改版引入 |
| 4 | 石墨主题角标数字看不清，角标盖住图标 | 黄底配黄字，角标太大 | 改版前就有 |
| 5 | 标题被挤掉、说明被截断等小问题 | 见任务 5 | 多数为本次改版引入 |
| 6 | 真机验收与文档 | — | — |

**执行顺序：3 → 1 → 2 → 4 → 5 → 6，每项单独提交。** 任务 3 先做，让样式检查恢复全绿，后面改样式才有依据。

下文 `uv/` 指 `mf4_analyzer/ui/chart_stack/ultraview/`。测试没写目录的都在 `tests/ui/`。运行方式：

```bash
TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q tests/ui/test_ultraview_author_render.py
```

## 1. 文字跟着画布缩放

**经过。** 用文字工具在 100% 下输入一行 14 px 文字。缩到 50% 时下半截被裁掉，缩到 40% 只剩几个点。放大后恢复，数据没丢。“适应内容”常落在 40% 左右，所以很容易碰到。

**根因。** `AuthorPaintLayer.paintEvent()`（`uv/author_layer.py:319`）调用 `draw_author_objects()` 时，网格尺寸已经乘过缩放，字号和 7 px 内边距仍按 100% 画。编辑器用了 `metrics.scale`（`uv/author_widgets.py:415`），所以编辑时字会缩小，提交后又变回大字。

- [x] 绘制文字时统一乘 `metrics.scale`：字号、内边距、便签自动字号的上下限、便签圆角、文字底色圆角、连接线标签框。改在 `uv/author_render.py` 里，不改调用方。
- [x] 位置和尺寸已经缩放过，不能再乘一次。导出时 `metrics.scale` 是 1，导出图应逐像素不变。
- [x] 编辑器内边距同样按 `metrics.scale` 缩放。便签的自动字号由编辑器和绘制共用一个函数；现在编辑器固定用 11 px，绘制按便签大小取 10–22 px，提交时会跳。
- [x] **线宽、箭头和点选范围不变。** `stroke_pick_tolerance_px()`（`uv/author_geometry.py:991`）写明画笔粗细不随画布缩放，橡皮擦也按这个约定命中。
- [x] 旧项目文件不改写，字号仍按 100% 保存。
- [x] 用例：文字、便签（固定和自动字号）、形状文字、连接线标签，在 40%、50%、75%、100%、200% 下，文字墨迹的高宽与缩放成比例，不碰文本框下沿。现有代码上必须失败。
- [x] 用例：同一段文字提交前后，字号和起笔位置相差不超过 1 px。
- [x] 用例：含各类标注的 Board，1× 和 2× 导出图在改动前后一致。

Owner 用例：`test_ultraview_author_render.py`、`test_ultraview_author_layer.py`、`test_ultraview_author_text_slice.py`、`test_ultraview_sticky_slice.py`、`test_ultraview_author_shape_slice.py`、`test_ultraview_author_connector_slice.py`、`test_ultraview_author_export.py`。

## 2. 所有放上画布的路径都补图

**经过。** 用没打开过的 View 做四种操作，只有“添加”得到图：

| 操作 | 入口（`ui/main_window/ultraview_coordinator.py`） | 现状 |
|---|---|---|
| 添加、拖到空白处 | `_on_add_ref`、`_on_free_grid_insert` | 会补图 |
| 自由摆放时替换 | `_on_free_grid_replace` | 空卡 |
| 重新绑定 | `_on_rebind_ref` | 空卡 |
| 替换模板格子 | `_on_replace_slot` | 空卡 |
| 从未放置放回 | `_on_place_from_unplaced`、`_on_place_free_grid_from_unplaced` | 没接补图，代码确认 |
| 切换模板时从未放置补位 | `_on_layout` | 没接补图，代码确认 |

- [x] 把“操作前后比较已放置的 View，新出现的交给 `_fill_missing()`”抽成一个方法，上表入口都走它。不另建队列，不改 `_needs_automatic_sync()` 的条件。
- [x] 不触发计算。没有结果的分析 View 仍显示“暂无结果”。
- [x] 操作没有生效（目标不存在、格子已满）时不排队。
- [x] 撤销和重做不补图。撤销只应恢复画布，不应让主窗口切换 View。
- [x] 顺带修正：用户点“更新”时，如果该 View 已在自动补图队列里，就转成手动处理，失败时要显示原因。现在失败没有提示。
- [x] 用例：上表每个入口各一条，放入没显示过的时域 View 后变为最新，主窗口回到原来的 View。另测没有结果的分析 View，计算次数为 0。
- [x] 用例：替换后立刻撤销，不留下排队任务，主窗口停在原 View。

Owner 用例：`test_ultraview_sync_queue.py`、`test_ultraview_capture.py`、`test_ultraview_mode_integration.py`、`test_section_page_transition.py`、`test_time_view_capture_gate.py`、`test_analysis_view_capture_gate.py`。

## 3. 样式检查恢复全绿

**经过。** 同一套 `tests/ui_kit`，`d0127c4c` 上 753 条全过，`c7392844` 上 19 条失败、739 条通过。验收记录没有提到。**修代码，不放宽检查。**

| 失败用例 | 条数 | 原因 | 改法 |
|---|---|---|---|
| `tests/ui_kit/test_theme_roles.py` | 15 | 14 个配色项改版后没人用 | 从 `themes/precision_light.py` 和 `themes/graphite.py` 删除 |
| `tests/ui_kit/test_qss_scope.py`：业务样式归属、对话框范围 | 2 | Board 提示条的样式直接写了共用的 `#toastText`、`#toastAction` | 改用 `QFrame#ultraViewBoardToast` 下的类型选择器 |
| `tests/ui_kit/test_qss_scope.py`：控件内样式 | 1 | 滑块、“100%”按钮、画笔颜色按钮新增了控件内样式；另有 5 条旧额度已经用不上 | 样式移到 `resources/qss/ultraview/`，删掉旧额度 |
| `tests/ui_kit/test_themed_icon_sites.py` | 1 | 小地图按钮直接按当前颜色生成图标；导出标题行是写法触发的误报 | 见下 |

- [x] 删配色前逐项全仓搜索，确认只剩两个主题文件里的定义。
- [x] 提示条改完后，两个主题各截一张。文字、按钮和悬停态的颜色与改前一致。
- [x] 滑块移走样式后，控件只剩 QSS，要同时声明滑槽和滑块子控件，否则会退回系统画法。跑 `tests/ui_kit/test_qss_subcontrol_coverage.py`。
- [x] 小地图按钮：`uv/chrome_islands.py:435` 改用 `themed_glyph()`，颜色在绘制时读取。实测切换主题后颜色是对的，这里只是不符合约定。
- [x] 导出标题行：`uv/compositor.py:454` 写成 `Icons.ultraview_lock().paint(…)`，检查把 `paint()` 的参数当成了颜色参数。先取图标再调用 `paint()` 即可，不改检查，也不在 `BAKED` 登记。
- [x] 完成标准：整个 `tests/ui_kit` 通过，0 失败。不是只跑上面几个文件。

Owner 用例：整个 `tests/ui_kit`、`test_ultraview_board_toast.py`、`test_ultraview_width_slider.py`、`test_python_color_literal_ratchet.py`。

## 4. 左栏角标

**经过。** 石墨主题“更新”角标是 `#D9B477` 底配 `#E9C890` 字，对比度 1.22。“未放置”角标用的是同一种字色。角标一位数也宽 22 px，压在 20 px 的图标上，盖住大半。

- [x] `themes/graphite.py:812`、`:815` 两个角标的字色改为深色 `#1E2226`，与同主题的实心按钮一致。两个主题、两种角标的对比度都不低于 4.5。
- [x] 一位数角标收成 14×14，贴按钮右上角，不再内缩 2 px。两位数最宽 20，超过 99 显示“99+”。
- [x] 角标盖住图标的面积不超过四分之一，用例按几何算。
- [x] `tests/ui_kit/test_theme_contrast.py` 加入这两对颜色，防止再出现。

Owner 用例：`tests/ui_kit/test_theme_contrast.py`、`test_ultraview_chrome.py`、`test_ultraview_panel_status.py`。

## 5. 界面小问题

- [x] **卡片标题优先。** 40% 缩放时，过期卡片的标题只剩 25 px（需要 76），显示成“…”。`uv/card_widgets.py:519` 先给“源已变化”和“更新”留位置，再分给标题。改为：标题放不下时先去掉状态文字，状态写进悬停提示，“更新”按钮保留。`uv/compositor.py` 的 `_draw_header()` 用同一顺序，保证导出一致。
- [x] **激光笔说明。** 需要 216 px，只有 150。改成“操作相同，光标为发光圆点”。用例检查两行说明都不超出可用宽度。
- [x] **“演示”按钮。** 图标和文字偏左，右侧空一块。宽度按内容计算，左右留白相差不超过 1 px。左上角 Board 名称离边太近，左边距改为与右侧一致。
- [x] **箭头。** 线的圆头从箭头尖端穿出来。画线时在箭头底边处截止，两端箭头、折线、虚线、很短的线都要测。
- [x] **用词。** 右键菜单和卡片操作的“同步到最新”改为“更新”，“临时放大”改为“放大查看”，与格式条一致。涉及 `uv/card_widgets.py`、`uv/chrome_islands.py` 和 `ui/quickref.py`。`ui/pg_canvas/context_menu.py` 里的“临时放大”说的是图表框选，不改。滚动提示和帮助页没有这些说法。

Owner 用例：`test_ultraview_card_actions.py`、`test_ultraview_card_fit.py`、`test_ultraview_export.py`、`test_ultraview_author_chrome.py`、`test_ultraview_author_connector_slice.py`、`test_ultraview_chrome.py`、`test_quickref.py`。

## 6. 真机验收与文档

- [x] `scripts/probe_ultraview_view_link.py` 增加任务 2 的各个入口。原有 6 项仍须通过。
- [x] `scripts/probe_ultraview_refined_ui.py` 增加 40%、50%、100% 三档文字，以及带角标的左栏，两个主题各跑一次，脚本自动判定，不交人工清单。
- [x] 单独测一次平移和缩放，同时不跑别的测试。中位数不超过基线 `c7392844` 的 1.1 倍。文字随缩放重画，这项要重新量。
- [x] 全部 UltraView 用例、整个 `tests/ui_kit` 和边界用例各跑一遍。改动没有跨出 UltraView 和样式，不跑全量。
- [x] 更新验收记录：写入本轮结果，并补记上一轮漏跑的 19 条失败。
- [x] bug 计划标着“已实施”，但 48 项里有 41 项没勾。逐项对照代码和用例，做了的勾上，没做的写明原因，不能整批打勾。
- [x] 任务 1 的根因写一条 `docs/lessons-learned/`，并在 `INDEX.md` 登记：同一对象的编辑器和绘制要用同一个缩放系数。
- [ ] Windows 100%、125%、150% 缩放。没跑就写“Windows 未验证”，与界面计划 T10 剩下的那项一起做。

边界用例：`test_ultraview_structure.py`、`test_import_boundaries.py`、`test_no_lambda_signal_connections.py`、`test_menu_button_contract.py`、`test_main_window_state_ownership.py`、`tests/test_broad_except_ratchet.py`。

## 不做

- 40% 及以下只显示标题、不显示图。这是原有的分级显示规则，这次不改。
- 画笔和线条粗细随画布缩放。会改变现有手感和橡皮擦的命中范围。
- 改项目文件格式、升版本号。
