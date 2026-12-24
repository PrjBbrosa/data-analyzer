# 参数栏：坐标轴独立折叠、计算按钮常驻 Plan

2026-12-23 · 第 2 版（加入 R12）· 状态：T1–T5 已完成，2026-12-24 合入 `main`，Windows 未验证 · 分支 `feat/inspector-axis-fold` · 基线 `567a8dfb`（v8.7.0）
目标效果：[可操作原型](../ui-prototypes/2026-12-23-inspector-axis-fold-pinned-action.html)（用户 2026-12-23 确认）

**目标**：参数栏只滚动参数，计算按钮始终可见；坐标轴单独成一张默认折叠的卡片；当前用不到的转速来源不显示。只改界面，不改计算、预设、项目文件和 View 状态。

## 1. 结果（验收以此为准）

| # | 结果 |
|---|---|
| R1 | 五个页面的主按钮（计算 FFT / 时频图 / 阶次图 / 频响、绘图）在一张独立的“动作卡片”里，固定在底部。上面的内容怎么滚动、折叠，按钮的屏幕位置都不变 |
| R2 | 动作卡片与上方卡片同宽、同边框、同圆角；没有横贯整栏的分隔线。内容从它下面滚过；滚到底时，与上一张卡片的间距是 8 px |
| R3 | 使用说明在动作卡片**外面**，右下角，五页位置相同 |
| R4 | 动作卡片里只放：不能计算的原因或状态、需要确认的勾选项（频响“单位未核实”）、主按钮、ⓘ、“查看计算进度” |
| R5 | FFT、时频、阶次页的“坐标轴设置”是单独一张卡片，默认折叠，标题右侧有摘要 |
| R6 | 频响页“显示与可信度”可折叠，默认折叠，标题右侧有摘要；不再另拆坐标轴卡片 |
| R7 | 阶次页选“转速通道”时不显示手动转速；选“手动 RPM”时不显示转速通道和 RPM系数。两者的标签都是“转速:”，切换时该行和 Fs 行的位置、大小不变；隐藏的值保留 |
| R8 | 时域页的“横坐标”是最后一张卡片，默认折叠，标题右侧有摘要；外层“图表设置”折叠标题去掉 |
| R9 | “时间范围 / 分析时间”是普通一行，“开始/结束”是下一行；标签和输入框与同卡片其他行左对齐；卡片底部没有多余空白 |
| R10 | 频响页“在时域查看”在信号卡片最下面 |
| R11 | 展开卡片后，如果内容在可见区外，滚动到刚好可见；点 ⓘ 滚到有效事实；提醒没有完整露出时，动作卡片显示“有 N 条提醒”和“查看”；已经露出时不显示（2026-12-24 修订） |
| R12 | 当前选项下用不到的行不显示，隐藏的值保留，切回来原样恢复：①“开始/结束”只在“指定范围”时显示；② FFT 页“重叠率”只在平均模式不是“单帧”时显示；③ 频响页“NFFT”只在“手动”时显示。**例外**：范围处于未启用草稿、无效、需要复核（`_range_intent_kind` 为 `draft` / `invalid` / `review`）时，即使选着“全时段”，“开始/结束”也要显示，因为状态文字说的就是这两个值 |

R12 由用户 2026-12-23 追加决定。代价：全时段时不再在面板上回显起止时间（FFT 预览可见时间、时域视窗范围），这些在图的横轴上能看到。

> 2026-12-24 修订（用户决定）：时域“横坐标”不再折叠（取代 R8 的折叠部分），标题右侧仍显示已生效的横坐标；五页的“起止时间”始终显示，“全时段”下只读（取消 R12 ①及其例外）。其余折叠和按需显示不变。

> 2026-12-24 第二次修订（用户决定，[对比页](../ui-prototypes/2026-12-24-inspector-action-footer-options.html)）：取代 R2 的边框、圆角和“内容从下面滚过”，R1、R3、R4 不变。
> - 底部按钮没有外框，直接与卡片同宽；上面的提示文字与卡片内文字对齐。下方还有内容时才显示一条细线，这 1 px 始终预留，按钮不移动。
> - 参数卡片后面不再有单独的灰底，卡片之间和最后一张卡片下面就是面板颜色。
> - 按钮只在“点了会改变结果”时用页面颜色，否则是中性色，仍可点。分析页：还没算过、计算参数或信号改过、有未提交的勾选。时域页：滤波与图上不同；切换了全时段/指定范围；手动输入了起止时间；视窗超出已绘制的范围。只改显示的设置和范围内的缩放不算。时域的判断在 `main_window/plot_prompt.py`，分析页在 `_effective_facts.py` 的 `sync_compute_prompt`。

**不做**：不改标签文案（R7、R9 除外）、预设、颜色和控件高度；批处理里的坐标轴设置不变。

**折叠状态**：沿用 8.7.0 的决定——每次打开软件都折叠，不写 QSettings；同一次运行里各页记住自己的状态，切页、切 View 不改变。

## 2. 设计

### 2.1 动作卡片
- `_effective_facts.py` 新增 `make_action_card(host)`：`QFrame#inspectorActionCard`。各 contextual 把原来的 `selection_action` / `lbl_validation` / `chk_confirm_units`、计算行和 `btn_run_details` 放进 `self.action_card`。
- contextual 单独使用时，`action_card` 留在自己的布局末尾，现有的单页测试和 demo 不受影响。
- `Inspector` 把五张卡片取到滚动区外的 `_action_stack`（只计当前页高度，做法同 `_ContextualStack`）。`set_mode` 同步切换。
- 控件的属性名、信号和 objectName 全部保留（`btn_fft`、`btn_ot`、`btn_compute`、`btn_plot`、`btn_facts`、`btn_run_details`、`selection_action`、`lbl_validation`、`chk_confirm_units`）。
- 换父级后，原来靠 `ctx.findChildren(...)` 或 `#frfParamsCard …` 一类祖先选择器生效的样式和分区强调色会失效，要逐项核对。
- R2 的穿过效果：动作卡片上移 6 px 压在滚动区上，并 `raise_()`；滚动内容底部留 14 px。位置必须在布局同一帧里确定，不用 0 ms 计时器。

### 2.2 折叠卡片
- 复用 `_CollapsibleParamSection`（不带 `settings_key`），不另写折叠控件。
- `_make_axis_settings_group` 的返回值和默认样子不变（批处理也在用）；在 contextual 一侧去掉标题、放进折叠卡片 `QFrame#…AxisCard`。
- 摘要：全自动为 `范围自动 · dB`；一个轴手动为 `Y 0–20 · dB`，带该轴单位；多个轴手动为 `X、Y 手动 · dB`。频响为 `dB · 对数 · 展开 · γ² 0.80`。横坐标为 `自动(时间)`、通道名或 `曲线自带`。
- 摘要由现有的值变化信号刷新；切 View、套预设、恢复项目这些**程序写值（可能屏蔽信号）**的路径也必须刷新，不能停在旧值。

### 2.3 折叠与重排
新折叠卡片都接入 `Inspector._settle_page`，首帧不能出现旧高度（见 `test_inspector_first_show_layout.py`）。

## 3. 任务

| 任务 | 内容 | 对应 | 主要文件 | 依赖 |
|---|---|---|---|---|
| **T1** | 动作卡片与固定底部、使用说明外置、提醒入口、ⓘ 和展开后的滚动 | R1–R4、R10、R11 | `inspector.py`、`_effective_facts.py`、`heatmap_multi_menu.py`、各 `contextual_*.py` 的按钮部分、`panel.qss` | — |
| **T2** | 坐标轴卡片、频响折叠、转速二选一、重叠率和 NFFT 按需显示 | R5–R7、R12 ②③ | `contextual_fft.py`、`contextual_fft_time.py`、`contextual_order.py`、`contextual_frf.py`、`_helpers.py`、`collapsible.py` | T1 |
| **T3** | 时域横坐标卡片、时间范围行与对齐、“开始/结束”按需显示 | R8、R9、R12 ① | `persistent_top.py`、`contextual_time.py`、`time_filter.py`、`inspector.py` 的时间范围安放 | T1 |
| **T4** | 帮助、操作速查、底栏提示和更新记录的文案 | — | `help/`、`quickref.py`、`hints.py` | T2、T3 |
| **T5** | 独立审查 + 真机截图验收 | 全部 | 不改产品代码 | T4 |

T2 与 T3 并行，各用自己的 worktree，只改自己那一列的文件；需要动对方的文件时停下报告。`panel.qss` 和 `tests/ui/test_inspector.py` 两边都可能改，只加改自己的段落，由协调者合并。

### 每个任务的做法
1. 先跑 owner 用例取改前基线，再写会失败的用例，然后改代码。
2. 旧用例如果断言的是被本 plan 明确改掉的布局，改成断言新结果，并在提交说明里列出；其余用例红了就修代码。
3. 不放宽护栏，不加宽泛 `except`、`.connect(lambda …)` 或新的字面颜色；不跑全量。
4. 单独提交，不推送，不合并到 `main`。

### 用例

| 任务 | 新增断言 | owner 用例 |
|---|---|---|
| T1 | 五页：滚动到顶/底、展开/折叠前后主按钮的全局 y 不变；使用说明不是动作卡片的子控件；滚到底间距 8 px；切页只计当前动作卡片高度；单独构造的 contextual 仍能看到按钮；提醒入口计数正确 | `test_inspector.py`、`test_inspector_first_show_layout.py`、`test_inspector_scroll_paint.py`、`test_inspector_width_cap.py`、`test_page_accent_inspector.py`、`test_side_panel_interaction.py`、`test_heatmap_run_lifecycle.py`、`test_heatmap_selection_preview.py`、`test_heatmap_multichannel_entry.py`、`test_frf_inspector_outputs.py`、`test_frf_unit_gate.py`、`test_fft_short_signal_feedback.py` |
| T2 | 三页坐标轴默认折叠且不写 QSettings；摘要在用户改值、切 View、套预设、恢复项目后都正确；批处理的坐标轴组不变；转速两种来源各自可见的行、几何不变、切回后值保留；折叠不影响 `display_params()`；重叠率、NFFT 在用户改选项、套预设、切 View、恢复项目后显隐都正确，隐藏时计算参数不变 | `test_inspector.py`、`test_collapsible_motion.py`、`test_preset_axis_preservation.py`、`test_preset_bar_lifecycle.py`、`test_order_multirate_rpm.py`、`test_order_smoke.py`、`test_frf_inspector_outputs.py`、`test_analysis_view_capture_gate.py`、`test_fft_overlap_input.py`、`test_fft_short_signal_feedback.py`、批处理输出面板用例 |
| T3 | 横坐标默认折叠且在最后；拖入通道、曲线自带横坐标、切 View 后摘要正确；五页时间范围行与同卡片标签列对齐；长小数和分屏后仍放得下；“开始/结束”在五页各自的模式切换、切 View、程序写入范围后显隐正确；草稿/无效/需复核时可见；正在输入时切回“全时段”不丢已提交的值、不误报 | `test_time_xaxis.py`、`test_analysis_range_layout.py`、`test_time_range_segment_control.py`、`test_time_range_analysis_segment.py`、`test_frf_time_range_surface.py`、`test_analysis_time_range_intent.py`、`test_analysis_time_range_confirm.py`、`test_time_filter_panel.py`、`test_inspector.py`、`test_inspector_first_show_layout.py` |
| T4 | — | `tests/test_help_content.py`、`test_hints.py`、`test_quickref.py` |

以上未写目录的文件都在 `tests/ui/`。改了 `panel.qss` 的任务加跑 `tests/ui_kit/test_qss_*.py`、`test_stylesheet_parses.py`、`test_theme_hot_switch.py`。
**护栏**：`tests/ui/test_import_boundaries.py`、`test_main_window_state_ownership.py`、`test_no_lambda_signal_connections.py`、`test_python_color_literal_ratchet.py`、`tests/test_broad_except_ratchet.py`。

## 4. 真机验收（T5）

协调者用同一份脚本在 Cocoa 下渲染改前（`567a8dfb`）和改后的真实 `Inspector`，与原型对照：
- 五页 × 默认 / 全部展开 / 滚到中间 / 滚到底，浅色和石墨两套主题；阶次页两种转速来源；面板高 540、720、900。
- R1、R2、R7、R9 用控件的实际坐标断言，不靠目测。
- Windows 上的字体和缩放不在本机验证范围内，记为未验证。

## 5. 风险

| 风险 | 处理 |
|---|---|
| 摘要停在旧值，折叠后用户看不出坐标轴是手动的 | T2、T3 对每条程序写值路径各写一条用例 |
| 换父级后样式、强调色、Tab 顺序或禁用状态丢失 | T1 逐项核对；T5 截图 |
| 隐藏的行带着无效或未提交的值，用户看不到原因 | R12 的例外规则；T3 逐个状态写用例 |
| 首帧用旧高度，切页闪一下 | 接入 `_settle_page`，跑首帧用例 |
| 主目录有其他会话在改代码 | 全程在独立 worktree；合并前再核对 `main` |
| 横坐标折叠后，首次使用者看不到拖放提示 | 提示保留在卡片里；帮助页和操作速查已有说明 |

## 6. 执行记录

- **T1** `723fc395`：owner 用例与护栏通过。`tests/ui_kit/` 有 6 条 QSS 用例红（`test_qss_duplicate_selectors` 1、`test_qss_scope` 4、`test_qss_selector_liveness` 1），执行者在基线 `aee525c4` 上复现了同样 6 条。提示和“查看计算进度”都放在按钮上方，卡片只向上长高。Windows 未验证。
- **T3** `1d9812aa`：横坐标折叠卡片、时间范围普通行、起止时间按需显示。用户可见文案由“开始: … – 结束”改为“起止时间: … – …”，因为对齐后输入框变窄，原写法会把小数截没。摘要只显示已生效的横坐标。
- **T2** `8bc762cb`：坐标轴折叠卡片（`axis_card.py`）、频响显示卡片折叠、转速二选一、重叠率和 NFFT 按需显示。摘要在手动范围无效时写“范围无效”。
- 基线 `aee525c4` 上 `test_segmented_choice` 另有 1 条红（8.7.0 起参数段默认折叠，用例没有先展开），T2 已修。
- **T4** `bcaaa0e0`：帮助、操作速查、底栏提示、上手指南和 3 个脚本跟进新布局。面板截图未重拍。
- **合并后修复** `b384fedd`：频响从多个输出切回一个时，页面不再撑高一帧。
- **T5 真机核对**（Cocoa，未显示到屏幕）：五页、两套主题、面板高 540/720/900，每套主题 419 项坐标断言通过（R1–R3、R7、R9、R12 ①）。
- **T5 独立审查**：复现 1 个问题并已修——重叠率无效时点计算，原因和输入框可能都在可视区外；现在原因在动作卡片里，输入框滚到可见。另记 1 个低风险项未改：窗口对象被强制删除后再写横坐标状态会抛异常，没有找到真实触发路径。
- **聚焦测试**：合并后四组约 3560 条通过；6 条 QSS 既有红，名单与基线一致。`test_time_subplot_axis_band` 有 1 条在机器过载时失败过一次，之后单独跑两次通过。没有跑全量。
- **合入 `main`**（2026-12-24）：先并入 `281ea980`，无冲突。该提交新增样式片段后没更新主题测试的样式指纹，合并时一并更新。
