# 热图标注、计算提示与频响游标实施计划

2026-12-20 · 已实施，平台验收部分完成 · TraceLab v8.6.5 · 基线 `3afce736` · [交互规格与验收示例](../specs/2026-12-20-heatmap-remarks-and-frf-cursors-spec.md)

下文保留实施时的步骤和基线定位。实际执行范围、评审修正和待验项列在末尾。下文源文件相对 `mf4_analyzer/ui/`，测试文件默认相对 `tests/ui/`。每步先补能区分新旧行为的测试或实绘探针，再改对应实现。按步骤执行，已通过且未受后续改动影响的检查不重复跑。

## 0 · 现有路径与保护范围

| 入口 | 基线证据 | 实施约束 |
| --- | --- | --- |
| 热图取点和标注 | `pg_canvas/heatmap_canvas.py:2702` 在矩阵中定位，`pg_canvas/remarks.py:127–210` 共用标签、点和 1 像素虚线 | 只改变主热图的绘制，保留取点、坐标、单位和工程偏移 |
| 计算提示 | `main_window/heatmap_selection.py:342–387` 生成操作说明，`inspector_sections/heatmap_multi_menu.py:144–145` 已按空字符串隐藏 | 从生成处移除冗余状态，保留详情中的目标页 |
| 频率取值 | `pg_canvas/frf_canvas.py:2558–2573,2674–2713,2916–3037`，`frf_overlay_model.py:148–184` | 当前输出吸附，其他对逐一查本对网格。现有单、双游标只绘竖线，仅 A 时没有完整样本 |
| 读数与设置 | `cursor_display_model.py:175–270`，`chart_stack/cursor_display.py:1237–1447`，`chart_stack/stack.py:2940,3110`，`chart_stack/cards.py:1767,1901` | 保留结构化事实和共享读数表。频响卡片单独提供设置，不改变时域和频谱卡片 |

- 开始实施时核对 HEAD、工作区及这些符号。留存截图对应的合成场景，不依赖用户测量文件。临时探针、图像和测量结果存于 `.state/`。基线只跑本步相关用例。

## 1 · 主热图标注（H1）

- 在 `test_pg_remarks.py` 和 `test_pg_heatmap_canvas.py` 建立对照。分别生成深浅色带、连续渐变和两根穿过峰值区的斜线，记录无标注和有标注的真实画布图，证明旧虚线在局部断续、红点与红底难分。加时域、频谱、频响普通标注对照。
- 由 `PgHeatmapCanvas` 在创建 `RemarkArtist` 时显式选择热图外观，普通调用保留默认。优先用同一个 `pg.PlotDataItem` 的 `shadowPen` 和 `pen` 画宽深底线与窄浅实线，沿用 `update_leader` 和原有命中、删除路径。检查 `setData` 后双层仍在。用同一个散点符号或等效单一命中对象绘双色圆点。显式安排标注内部层次，检查拖动、层叠和点击。
- 只在热图分支改变 `format_remark_label` 的强调色、字重、底色和边框，复用单位转义。验证拖动再换肤、色图切换、重算和恢复不会丢偏移、重复画线或引入可保存的样式状态。检查新增图元不参与自动量程。
- 用 `list_colormap_specs()` 枚举实际目录，对每张色图用合成斜坡检查可见性，另用固定明暗色带做 H1 定量判定。按真实设备像素比转换坐标，对比同位置未标注图，计算相对亮度比 `(L亮 + 0.05) / (L暗 + 0.05)`。检查横、竖、斜线以及短线，排除锚点、标签遮挡区和两根线的交叉处。采样只用于测试。对普通曲线图比较同平台同数据的绘制前后结果。
- 定向运行上述两组及 `test_pg_timedomain_remarks.py`、`test_frf_canvas.py` 的 remark 用例。通过 `test_chart_stack.py::test_analysis_copy_image_includes_slice_panel` 和热图画布的 `grab_pixmap` 用例核对整图、标注及切片区域。

## 2 · 时频、阶次计算提示（H2）

- 在 `test_heatmap_tree_selection.py` 走实际的 `HeatmapSelection.project`。覆盖单选首算、重复计算、多选回单选、替换、分屏、原图过期和错误恢复。记录按钮与上一可见控件的间距，确认不留空行。
- 单窗格普通单选生成空 `action`。替换、整页、新建及异常仍按分支生成。复用空操作时已有的过期提示拼接和 `setVisible(bool(action_text))`。不按字符串替换、不隐藏整块预览、不改 `_describe` 内的目标说明。
- 核对 `test_inspector.py:2216–2218` 的直接传参用例，它检验控件透传，不证明产品入口应生成这行文案。可换为真实替换提示并保留透传断言。跑 `test_heatmap_tree_selection.py`、`test_heatmap_focus_ownership.py` 和 `test_inspector.py -k heatmap` 对应用例，补查 `test_heatmap_target_integrity.py` 的转速错误。

## 3 · 先固定频响每对输出的取值（F1）

- **评审优先项，见 S4.3。** 先复现 X→Y→X 逐次舍入漂移、窄网格 Z 将 B 钳到 40、幅值缺失掩盖其他有效指标。区分用户放置和重投影，覆盖各侧独立锚点、越界禁止固定、切回恢复和仅 A 后切换。多输出完整读数验证末项为当前、同名、频率及溢出可达性。

- 扩展 `test_frf_overlay.py` 的 `_cursor_pairs()` 场景，按规格 S4 的手算表验证 30.2、52、29.2、25→61 及逆序。增加有斜率且三指标各异的样本，防止平坦曲线掩盖取错索引。比较每个输出的复合键、实际 Hz、数值、单位和有符号差值，不能只比输出数量。
- 冻结单对与当前输出的有限频率吸附语义。另测非当前输出覆盖边缘内外、等距、单点、空网格、无效频带、同频 A/B、仅相位或相干性缺失、全缺失。当前输出有频率但指标无效时保留频率。非当前输出不越过无效网格，缺 B 不影响 A。
- 复用 `FrfCursorPoint`、`FrfCursorSample`、`FrfPairCursorReading` 与 `FrfLiveCursorFacts`。在 `set_cursor_frequency` 和 `set_dual_cursor_frequencies` 组织一次取值，当前点直接供参考线、当前对和读数使用，其余对按 `_visible_draws()` 和 `_pair_reading_point` 求值一次。保持 `pair_cursor_readings` 现有调用兼容，复用签名下的共用实现，避免重复查找当前点。兼容字符串从同一结果生成，检查 `_format_dual_delta` 的二次求值。
- 仅 A 时也要投影 A 圈。保持 `awaiting_b=True`、`sample=None` 和现有等待文案，用这次取得的 A 点与各对 A 读数绘制，不能把上次完整双游标带进缓存。关闭和失败分支原子清除不再有效的线、圈和表。
- 先跑 `test_frf_overlay.py` 的 nearest、cursor、focus、compact 用例及 `test_frf_cursor_layout.py`，确认旧读数、隐藏页过滤、无效值、单位和等待状态仍成立。

## 4 · 三图吸附点与幅值极值（F1、F3）

- 用 `test_frf_canvas.py` 与 `test_frf_overlay.py` 检查实际绘图对象。按输出键、A/B 侧、指标逐一比较散点坐标和读数。分别走线性和对数横轴、dB 和线性幅值、展开和折返相位、低相干淡化。既检查坐标转换，也检查画布截图中的圆心、线、对比边和重合点。
- 由 `PgFrfCanvas` 持有标记。按子图复用批量散点，同一层带 A/B 身份，使用固定屏幕直径、透明中心、`ignoreBounds=True`，不拦截拖动、标注、曲线选择与滚轮。横轴经 `_hz_to_view_x` 转换一次。读数缺失或坐标不可画时不提交该点，空集隐藏。不得每次移动都创建图元、重建曲线或刷新图例。
- 极值只查当前输出已绘幅值，在 A/B 闭区间内对有限值求最大最小，使用物理频率处理反向和并列。测试空区间、全无效、单点、常量、缺口、端点、反向、切换当前输出。首次实现可按双游标事件更新，单游标移动不扫描频段。极值的显隐与圆圈、表格过滤分别测试。
- 覆盖 `_hide_frequency_cursor_items`、`_project_frequency_cursors`、`_reproject_live_cursor`、`_after_pair_display_change`、`set_display_params`、`clear` 和销毁。测试两条几乎重合的曲线、超过八个输出的重复颜色、同名异源、隐藏和恢复当前项、同键新结果及分屏。断言三张图在同一次更新中一致，旧画布不能写入新画布。
- 跑本步新增用例及 `test_frf_output_change_refit.py`、`test_frf_faded_render.py` 相关用例。比较固定输入下连续移动前后的图元数、取点次数和重算调用，图元数稳定，FRF 重算为零。真实交互耗时留到原生窗口检查。

## 5 · 设置入口与表格投影（F2、F3）

- 在 `test_frf_cursor_settings.py` 和 `test_frf_cursor_layout.py` 先写行为测试，以 `test_cursor_display_settings.py` 保护已有设置行为。仅 `FrfChartCard` 增加设置按钮。复用时域按钮位置、弹出层样式、焦点和关闭方式，不把时域统计逻辑加入 `FrequencyCursorCard`。核对频谱不出现该入口，时域保留原选项。分屏只显示所属工具栏的一份入口。
- 在 `cursor_display_model.py` 定义独立的无 Qt 频响显示选项。由 `ChartStack` 持有窗口级偏好，创建新卡片时应用。现存频响画布按各自数据刷新，保持各自游标模式和位置。关闭弹窗、切页、恢复工程、切换焦点均不得把偏好写进分析参数、工程或时域设置。
- `frf_live_primary_html`、`build_frf_cursor_presentation`、`_frf_pair_frequency_note`、`_frf_pair_block` 与 `_frf_presentation` 使用相同选项决定标题、指标行、逐对实际频率和 Δ 列。单对、叠加、完整、数值和提示均覆盖。单对 Pin 调用保留原默认值。检查 `_refresh_cursor_projection` 的缓存标题，关闭 Δf 后标题和输出说明要立即一致，不能沿用旧 HTML。
- 直接切换设置、完整和数值模式时只从缓存事实重建显示。验证至少保留一个指标、部分和全部差值关闭、缺测与隐藏区分、同频零差、长名称和频率精度、仅 A、P 固定后切换、隐藏画布清空。用真实样式绘制读数框，检查窄窗表头与单元格对齐、输出计数、频率行不截断、读数框不越出三图可用区。若现有溢出无法查全，优先复用现有展开或滚动路径。
- 运行本步两组用例及 `test_cursor_single_pipeline.py` 的 FRF 用例。实际改动共享布局时加跑 `test_cursor_table_layout.py`、`test_cursor_table_geometry.py`、`test_cursor_table_modes.py` 相关场景。

## 6 · 生命周期、截图与交付（F4）

- 核对 `pg_canvas/frf_canvas.py` 的 `hide_live_cursor_items`、`iter_transient_overlay_items` 和 `presentation_capture_facts`。单游标圈随临时线剔除，A/B 圈和极值随对应双游标保留。设置改变双游标画面时沿用已有图片失效通知，验证同位置切换圆圈不会复用旧图。不得让单游标移动持续触发 UltraView 重拍。
- 对照 `test_frf_pinning.py`、`test_frf_overlay_ultraview.py`、`test_frf_legend_capture.py`、`test_ultraview_capture_facts.py` 相关场景。核对 P 前后、换输出、隐藏和恢复、切 View、切回时域、关闭分屏和清空。比较画布、复制、保存、UltraView 实际像素及图例位置，弹窗不入图，旧 Pin 不换对。
- 同步 `hints.py`、`quickref.py`、`mf4_analyzer/help/frf-guide.html`、主帮助及 `docs/analyzer/user-guide/user-guide.html` 相关段落。解释「圆圈为何偏离竖线」、每对实际 Δf 和极值范围。查时频、阶次帮助是否引用已移除的常驻提示，保留单选更新当前页的真实行为说明。按改动跑 `test_hints.py`、`test_quickref.py`、`tests/test_help_content.py` 相关用例。
- 共享检查只跑一次。涉及工具栏接线时跑 `test_no_lambda_signal_connections.py`，模块边界跑 `test_import_boundaries.py`，若改 QSS 加 `tests/ui_kit/test_qss_border_shorthand.py`。不新增 MainWindow 状态，不调整抗锯齿阈值，不做全量基线。

定向运行示例，按各步选择用例，已有结果不重复执行。

```bash
TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. \
  .venv/bin/python -m pytest -q tests/ui/test_frf_overlay.py \
  tests/ui/test_frf_cursor_layout.py -k 'cursor or nearest or focus or compact or frf_builder'
```

## 7 · 评审结论与修正

原方案采用一组参考线、各输出独立吸附，适合不同频率网格的叠加。评审后补齐 S4.3、S6 和第 3、5、6 步，以下为修复前的风险与修复后的回归位置。

| 严重度 | 触发与影响 | 实施结果和证据 |
| --- | --- | --- |
| P1 | 切换当前输出时反复用上一次吸附值，会把 29 → 27.75 → 29 变成 29 → 27.75 → 28。仅 A 时换输出再点 B 也会改写 A。 | 各侧保留放置时的物理频率，换输出、显隐只重新吸附。见 `test_frf_overlay.py:501,646`。 |
| P1 | B 为 61 Hz，切到只覆盖 20–40 Hz 的 Z 会钳到 40，产生虚假的区间差值。 | 保留 61 Hz 参考线，Z 的 B、差值、极值及固定不可用，其他输出仍能读。见 `test_frf_overlay.py:501,583`、`test_frf_cursor_layout.py:431`。 |
| P1 | 用幅值有效性代表整点，会隐藏该频点有效的相干性 0.7。 | 同一频点逐指标处理，圆圈与表格共用结果。见 `test_frf_overlay.py:528,545`。 |
| P2 | 25.000001 和 25.000002 Hz 同显为 25，长名多输出只剩溢出计数，难以核实取值。 | 必要时提高精度，独立频率行，完整模式可滚动到每个输出。见 `test_frf_cursor_layout.py:443,457,479`。 |
| P2 | 按 P 后换肤会重新显示已固定的实时双游标。macOS 原生复选框布局还会使设置项重叠。 | 重绘保持固定状态，按实际控件边界布局。见 `test_frf_pinning.py:83`、`test_frf_cursor_settings.py`。 |

## 8 · 定向验收记录

基于 v8.6.5 源码与合成数据。离屏单测、原生组件窗口和冻结包分开判定。未使用用户工程。

| 场景 | 已验证范围 | 结果或剩余边界 |
| --- | --- | --- |
| H1 · 热图 | 8 张内置色图、浅深主题、固定七色色带、横竖斜线，拖动偏移与重绘、普通标注和复制相关用例 | 4 / 1.5 逻辑像素双层线。色图斜线最低对比度在 macOS 离屏 1× 为 3.58、Cocoa 2× 为 4.36，Windows 源码 1× 为 3.90、2× 为 4.36。固定色带最低 3.53，标签实绘检查最低 8.83。采样截面排除另一标签遮挡。 |
| H2 · 计算区 | 时频、阶次单选及多选、替换、分屏、过期与异常切换 | Cocoa 普通单选按钮上移 22 逻辑像素。Windows 源码两种缩放下热图和提示定向用例各 4 项通过。 |
| F1 · 异网格 | S4 三输出、29.2 Hz 等距、正反向 A/B、部分缺测和越界，逐图核对绘制数据 | X、Y 分别为 +36、+35 Hz，Z 缺 B 无差值。交换后分别为 −36、−35 Hz，Z 仍无差值。 |
| F2 · 设置 | 关、单、仅 A、A/B、差值过滤、当前幅值极值、窗口共享与分屏独立 | macOS 浅深主题原生弹窗 311 × 233，圆角外透明，控件不重叠。Windows 源码 1× 浅色、2× 深色核对弹窗和画布。 |
| F3 · 叠加 | 约 4 Hz 近重合双输出、10 输出末项为当前，窄窗长名与滚动、显隐及无额外重算 | Cocoa 和 Windows 虚拟机原生窗口核对圆圈及表格。完整表可能覆盖曲线，可拖动或切到数值模式。连续移动耗时见下，实体机流畅性待验。 |
| F4 · 固定与图片 | P 固定、显隐与刷新、恢复相关单测、画布抓图、图例和 UltraView 捕获规则 | 原生探针保存了画布图。未逐平台手工核验完整工程往返、系统剪贴板、保存对话框和 UltraView 前台。 |

- 离屏收尾在同一轮运行提示、频响设置、布局、叠加、固定、叠加 UltraView、图例捕获及 UltraView 捕获事实，共 152 项通过。热图分组中标注和复制 68 项、选择 77 项、频谱对照 11 项通过，最后复核标注记录接口 22 项通过。分组有重叠，不累加。
- 共享表格检查和帮助、信号、导入检查初跑分别有一项失败，涉及弹窗背景和旧提示的短标签。修复后失败用例均纳入上述收尾轮，其余已通过组未整组重跑。
- 1170 × 760 原生 ChartStack 窗口，10 输出单游标连续改变 30 次，统计一次设点加处理 Qt 事件的中位数 / P95（毫秒）。Cocoa 2× 浅色 35.93 / 39.23，深色 28.27 / 40.97。Windows 虚拟机 1× 浅色 55.98 / 61.63，2× 深色 75.21 / 86.36。虚拟机可能有可感知延迟，数据不代表实体机帧率。
- 未跑全量套件、Windows Full/Lite 冻结包。探针与截图仅作本地证据，未加入产品。
