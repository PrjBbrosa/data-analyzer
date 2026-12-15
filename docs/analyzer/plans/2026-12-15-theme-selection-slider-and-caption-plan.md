# TraceLab 明暗切换与控件对比度优化计划

2026-12-15 · 控件修复已实施，验收情况见[验证记录](../verify/2026-12-15-theme-selection-slider-and-caption.md) · 源码基线 `e2be7fb2`（[v8.5.2](../../../mf4_analyzer/app_meta.py#L8)）

优先修复切换主题后首次显示的选中块，再处理图表与批处理共用的五条滑轨。标题栏先用包含现有修复的 Lite Modular 验证。滚动条和其他弱对比控件分开验收，避免一次调整全局边框改变整个工作区。

## 1. 三张截图的原因（修改前）

### P1　选中块保留旧底色，文字已换成新主题

图 1 的「游标关」和「Linear」都有白底、浅蓝边和近白字。截图实心色为 `#FFFFFF`、`#CDD8E7`、`#E8ECF2`，与浅色选中底、浅色边框和夜曲选中字相符。按源码色值计算，文字对旧底仅 **1.19∶1**，对正确夜曲底 `#36373B` 为 **10.02∶1**。反向切换也会留下深底，浮光的深蓝字对它只有 **1.21∶1**。

1. 默认动效下，[图表工具栏](../../../mf4_analyzer/ui/chart_stack/cards.py#L1226)和[二选一控件](../../../mf4_analyzer/ui_kit/widgets/segmented_choice.py#L27)把按钮选中底设为透明，文字跟随应用 QSS。按钮下方另有一层随选择移动的背景。
2. [SelectionIndicator 构造时](../../../mf4_analyzer/ui_kit/widgets/selection_indicator.py#L153)就把取色函数的返回值存进 `_style`。它是 QObject。目标隐藏时 [follow 提前返回](../../../mf4_analyzer/ui_kit/widgets/selection_indicator.py#L216)，实际绘制背景的 QWidget 尚不存在。
3. [热切换](../../../mf4_analyzer/ui_kit/theme_runtime.py#L220)遍历现有 QWidget。只有[已创建的背景层](../../../mf4_analyzer/ui_kit/widgets/selection_indicator.py#L105)能代替控制器刷新样式。首次进入隐藏页时，[创建背景层](../../../mf4_analyzer/ui_kit/widgets/selection_indicator.py#L403)没有重新取色，随后按旧值绘制。故障取决于创建和首次显示的顺序。时域通常已显示，「全时段」也已显示，所以看起来正常。

**复现与反证**　macOS 项目运行时，Qt offscreen、Fusion、DPR 2、隔离偏好，实际 MainWindow 和工具栏主题按钮。下面是选中块实心区采样。

| 顺序 | 频谱 Linear | 频谱游标关 | 判断 |
|---|---|---|---|
| 浮光时域，等四个分析页预加载完成，切夜曲，首次进频谱 | 白 | 白 | 与图 1 一致 |
| 浮光时域，频谱图卡还没构建时切夜曲，再进频谱 | 白 | 深灰 | Inspector 已构建，图卡后来才构建 |
| 浮光先访问频谱，返回时域切夜曲，再进频谱 | 深灰 | 深灰 | 已创建的背景即使隐藏也被刷新 |
| 夜曲冷启动，首次进频谱 | 深灰 | 深灰 | 没有旧主题残留 |
| 夜曲时域切浮光，首次进频谱，图卡在切换后构建 | 深灰 | 白 | 反向也出现旧色 |

以[启动预加载](../../../mf4_analyzer/ui/main_window/startup_coordinator.py#L263)的就绪状态和背景层是否存在为条件。复现时用 [peek_analysis_card](../../../mf4_analyzer/ui/chart_stack/stack.py#L475) 观察，读取 `canvas_fft` 会主动建卡，改变测试条件。

### P1　刻度密度横线与面板同色，把手也缺少轮廓

[图表弹层](../../../mf4_analyzer/ui/chart_stack/toolbar.py#L81)有 X、Y 两行，[批处理导出设置](../../../mf4_analyzer/ui/drawers/batch/render_style_popover.py#L101)有 X、Y、字号三行。五条均使用 [TickDensitySurface 的 QSS](../../../mf4_analyzer/ui_kit/resources/qss/charts/popovers.qss#L57)。[夜曲轨道](../../../mf4_analyzer/ui_kit/themes/graphite.py#L1046)、面板和把手内部均为 `#2D2E31`，轨道对面板 **1.00∶1**。仅剩 `#4C4D52` 的把手边线，**1.61∶1**。浮光轨道对白底也只有 1.29∶1，但把手蓝边为 4.12∶1。

图 3 两行除把手外均为面板色，把手可见像素包围盒均为 36 × 22 物理像素，上下轮廓不完整。Windows 11、Qt 5.15.2、Fusion 源码隐藏窗口抓图，DPR 1 和进程模拟 DPR 2 均复现五条轨道消失。DPR 2 时 X 行轨道仍有 151 × 5 逻辑像素，把手 18 × 15，实图为 36 × 30 物理像素，轮廓完整。**缺口成因未证实**。需通过真实按钮打开，在前台核对布局、裁剪和 DPI。仅提高边线亮度不能证明问题已解决。

### P2　Windows 标题栏提前变色有明确版本差异

图 2 的 v8.5.1 在切向浮光 15% 时，原生标题栏已亮，顶部工具栏和画布仍暗。本次观察到虚拟机运行目录指向 `dist/TraceLabAnalyzer8.5.1-lite-modular/`。该 EXE 的 SHA-256 为 `974c006d320c349b841a58f6126263d1355e7ffc02913e8118ed09d5e5a315e3`。只读检查内嵌 `theme_runtime.switch_theme`，第 193 行先调用 `apply_native_frame`，194–195 行才进入样式阶段。此时[遮罩](../../../mf4_analyzer/ui_kit/theme_toggle.py#L28)还在展示旧客户区截图，覆盖不到系统标题栏。截图本身只能证明版本和混色状态，不能单独识别包哈希或领先时长。

当前源码经 `f6a96fd0`、`e2be7fb2` 调整，[工具栏入口](../../../mf4_analyzer/ui_kit/theme_toggle.py#L180)先撤去整窗旧截图并同步重绘客户区，[切换事务](../../../mf4_analyzer/ui_kit/theme_runtime.py#L228)随后更新原生框架。[此前 v8.5.2 Full 验证](../verify/2026-12-15-windows-ui-first-paint-and-live-cursor.md#L44)记录标题栏同次采样变化或晚 0–29.17 ms。本轮 Lite Modular 的前台结果见[标题栏时序](../verify/2026-12-15-theme-selection-slider-and-caption.md#标题栏时序)。同步性与总耗时分开记录，原 3 秒目标仍未全部达成。

## 2. 全局横查

按实际绘制路径检查产品中的四个 SelectionIndicator 创建入口、三处 QSlider 构造点，以及选中态、滚动条、进度条和开关。下表区分已复现问题与需要验证的候选项。

| 范围 | 证据和影响 | 处理 |
|---|---|---|
| 频谱、频响图表工具栏 | 预加载后首次进入，两处「游标关」均实测白底。时域的分屏、游标已正常刷新。[时频和阶次使用普通热图卡](../../../mf4_analyzer/ui/chart_stack/stack.py#L255) | T1 覆盖同组所有选项、分屏和新建图卡 |
| 右侧参数面板 | 实测白底共 12 组。频谱 Linear、计权，时频幅值单位、计权，阶次转速来源、幅值单位、计权，频响估计器、NFFT 模式、幅值、频率轴、相位。计权在首次展开参数时出现 | T1 包含折叠区、禁用转启用和时域常驻控件对照 |
| 批处理 | 批处理停在时域时切主题，首次选频响，五组参数均白底。[动态表单另有计权、布局、X 来源、X 原点](../../../mf4_analyzer/ui/drawers/batch/method_buttons.py#L336)，输入策略、统计范围、切片轴也用同一组件，后几项未逐一复现 | T1 覆盖窗口已开、隐藏重开、切换后新开 |
| 主模式栏、批处理方法栏 | [主栏](../../../mf4_analyzer/ui/toolbar.py#L767)和[方法栏](../../../mf4_analyzer/ui/drawers/batch/method_buttons.py#L293)共用移动背景，各有自己的配色。已显示时实测正常 | T1 保留独立样式和浮光渐变 |
| 关闭或减少动效 | [图表关闭动效](../../../mf4_analyzer/ui/chart_stack/cards.py#L1286)仅清空当前字符串，[样式刷新](../../../mf4_analyzer/ui_kit/theme_paint.py#L28)仍会重放旧模板。实测频响切 OFF 后再换主题，透明选中底规则重新出现，背景层此时已隐藏 | T1 单列静态选中态回归，避免选中底消失 |
| 刻度预设、热图切片方向、采集模式、游标读数模式 | 前三者用静态 QSS，夜曲选中底与轨道仅 1.19∶1，边线对内外分别为 2.42、2.88∶1。[游标读数](../../../mf4_analyzer/ui/chart_stack/cursor_pill.py#L86)另有自己的选中边线。均需检查选中状态可辨性 | T2 不归为动态白底 |
| Inspector、通道列表、最近打开、View 溢出列表 | [全局横纵滚动条](../../../mf4_analyzer/ui_kit/resources/qss/base/surfaces.qss#L48)和[最近打开](../../../mf4_analyzer/ui_kit/resources/qss/analyzer/recent_open.qss#L48)、[View 溢出](../../../mf4_analyzer/ui_kit/resources/qss/analyzer/view_tabs.qss#L217)的把手色均为深灰。Inspector 实测把手为 `#4C4D52`。以面板作底仅 1.61∶1，通用悬停色也仅 2.07∶1 | T3 按透明轨道下的实际底色验收 |
| 主题进度卡、导入、计算、批处理和 DBC 进度 | [主题进度卡](../../../mf4_analyzer/ui_kit/theme_toggle.py#L89)剩余轨道与卡片仅 1.04∶1。导入、计算轨道也用面板色，但有边框和可见填充，其他进度条需看合成结果 | T3 检查起点、剩余长度、忙碌态，不套用可拖动把手 |
| 采集回放、开关 | [回放进度滑条](../../../mf4_analyzer/acquisition_ui/replay_tab.py#L167)走 Fusion 和调色板，[PillSwitch](../../../mf4_analyzer/ui/widgets/pill_switch.py#L174)自行绘制。未证实同类白底 | T3 仅做双主题对照，发现实际失败才局部修正 |

## 3. 实施顺序和通过条件

### T1　先消除旧色和动效状态残留

- [x] 先补失败用例。分别构造「已有控制器、无背景层」「已有背景层后隐藏」「切换后新建」三种状态，覆盖双向切换、往返、首次展开。用隔离设置启动真实主窗口，明确等待预加载完成或显式禁用预加载，避免依赖固定延时。对实际父控件合成图采样背景、文字、边线、外角，不能只检查色表或按钮 palette。
- [x] 在 `SelectionIndicator` 内集中解析样式。首次创建或重建背景层时从现有工厂取当前值，已有层的 `refresh_theme` 复用同一路径。保留固定样式对象的语义。避免全局扫描 QObject、预建隐藏页、每帧重算样式或逐页面补丁。
- [x] 图表关闭动效时仿照 [SegmentedChoice](../../../mf4_analyzer/ui_kit/widgets/segmented_choice.py#L313) 同步清除主题模板。验证 LIGHT → OFF / REDUCED → 换主题 → LIGHT，选中底始终只有一层，禁用、焦点、按下、紧凑布局、切换中动画和销毁重建均正常。选择值、信号次数、View、工程脏标记不变。
- **验证**　先跑 `tests/ui_kit/` 的 `test_selection_indicator.py`、`test_segmented_choice.py`，再覆盖 `tests/ui/` 的 `test_chart_selection_slide.py`、`test_analysis_deferred_charts.py`、`test_batch_method_buttons.py`、`test_batch_header_render.py` 相关用例。跨主题用 `tests/ui_kit/test_theme_hot_switch.py` 和 `test_theme_live_binding.py`。五页首次显示及批处理不能残留上一个主题的实心底和边线。

### T2　恢复连续滑轨、完整把手和清晰选中边界

**实测**　新版本两弹层的五个把手均在控件内部，上下各留 3 个逻辑像素。原截图的缺口成因仍未复现，保留为待确认项。

- [ ] 在两个真实弹层先记录控件、轨道、把手矩形和裁剪区域。图表经 [fit_popover](../../../mf4_analyzer/ui/chart_stack/cards.py#L943)，批处理经 [adjustSize 和锚点定位](../../../mf4_analyzer/ui/drawers/batch/render_style_popover.py#L243)。查明 5 px 轨道、负外边距、边框与实际行高的关系。若把手超界，在共用选择器内保证足够高度和上下留白，保留现有弹层宽度、锚点和圆角。
- [x] 沿用现有轨道和把手主题键，限制在 `TickDensitySurface`。夜曲先试中性灰轨道 `#7F8490`、浅色实心把手 `#E8ECF1`，两者对比分别为轨道对面板 3.62∶1、把手对轨道 3.16∶1。需要新填充键时两套主题同步声明，浮光保持原填充。焦点用既有焦点色，悬停和拖动不可改变尺寸。
- [x] 对静态分段和移动背景统一选中轮廓，保留深色底和亮字。建议先试独立中性边线 `#83878F`，对选中底 3.30∶1、轨道 3.93∶1。避免直接改 `CONTROL_SURFACE_TOP`、`CONTROL_SELECT_LINE` 等普通按钮也使用的键。按[夜曲规范](../specs/2026-12-13-graphite-dark-theme-spec.md#L79)保留强调色使用范围。候选色以实际渲染验收为准。
- **验证**　夜曲有效选中文字 ≥ 4.5∶1，必要轮廓与相邻底、滑轨与面板、把手与轨道均 ≥ 3∶1。浮光保留现有基准，记录低对比轨道，浅色是否重配单列。检查最小、中间、最大、默认值，横线连续、把手上下左右完整，键盘、拖动、数值框、预设和重置同步。图表全局密度与 Batch 导出参数仍相互独立。
- **测试**　`tests/ui/test_chart_stack.py` 的 `tick_density`、`test_anchored_popover_screen_fit.py`、`test_batch_output_panel.py` 的 `render_style` 用例，增加像素与几何断言。主题边界用 `tests/ui_kit/` 下的 `test_theme_contrast.py`、`test_theme_registry.py`、`test_qss_theme.py`、`test_qss_border_shorthand.py`、`test_qss_subcontrol_coverage.py`。

### T3　收尾检查全局相似控件

- [x] 夜曲下分别抓取横纵滚动条静止、悬停和拖动图。把手对实际底色目标 ≥ 3∶1。仅给滚动条分配专用颜色，保留宽度及点击区域，避免调亮全局 `SURFACE_MUTED_BORDER`。核对最近打开、View 溢出和长列表的局部覆盖。
- [x] 进度卡保留切换前主题的取色时机，单独加强剩余轨道或轮廓。检查 0%、15%、接近完成、100% 和忙碌态。先记录其他进度条、回放和开关的实际失败状态，再决定局部改动。切换时不得触发新计算、重绘数据或改变回放位置。
- **验证**　按触及范围选择 `tests/ui/` 的 `test_inspector_scroll_paint.py`、`test_recent_open_popup.py`、`test_view_tabbar.py`、`test_compute_progress.py`、`test_pill_switch.py` 和 T2 对比度检查。采集回放单独进程运行 `tests/acquisition_ui/test_replay_tab.py`。

### T4　复核 Windows 标题栏与交付包

**部分通过**　新 Lite Modular 包的标题栏未在进度早期变色。空工作区一轮网格晚于底色绘出，严格整区时差超标。六曲线工程出现一次退出异常，交付状态保留为候选。

- [x] 保留用户原包。用包含当前修复的独立 Lite Modular 候选做同机对照，记录源码快照、EXE 哈希、实际启动路径、DPI、刷新率和动效。Full、Lite、Lite Modular 分别记录，未测包型不沿用别包结论。
- [x] 从真实工具栏点击，空工作区和带曲线工程双向各 5 次，含冷启动首次，补测批处理窗口保持打开。连续采集标题栏空白处、顶部工具栏、画布和进度卡，逐区对照稳定目标帧。记录标题栏首次稳定时间减客户区首次稳定时间，负值为标题栏领先。按较晚到位的工具栏和画布确认客户区，单列进度卡淡出。遮挡、丢帧或采样间隔不足以判定的轮次补测。
- [ ] 目标为绝对时差不超过两个显示周期（60 Hz 约 33 ms），无进度早期跳色、整窗白闪或持续混色。达标即结束标题栏工作。超标再检查原生 Show 过滤器、客户区发布、窗口重建和系统提交的实际先后，不引入固定等待或事件循环重入。
- **验证**　`tests/ui_kit/test_theme_switch_progress.py`、`test_native_window.py`，复用 T1 热切换结果。检查失败恢复、偏好保存、首次打开及重开窗口。Windows 前台对照用户缩放和另一档 DPI；macOS Cocoa 单独验证选中块、滑轨、圆角及切换。离屏、源码、历史 Full 和新 EXE 结果分列。

## 4. 范围和交付

本轮实施不改分析算法、游标行为、工程格式、导出图片底色、版本号或全局布局。无需新增交互和帮助条目。测试按上述责任范围执行，复用已通过的相同快照结果。临时探针与图片放在 `.state/theme-contrast-1215/`，不提交。逐项复现、修复前后像素、版本和待验项记录在 `docs/analyzer/verify/`，并运行 `git diff --check`。
