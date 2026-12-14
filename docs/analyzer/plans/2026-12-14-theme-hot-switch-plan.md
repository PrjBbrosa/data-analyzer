# 主题热切换与工具栏切换按钮实施计划

2026-12-14 · 起点 `90b4cc8b` · 前置：[石墨 spec](../specs/2026-12-13-graphite-dark-theme-spec.md) 与[石墨 plan](2026-12-13-graphite-dark-theme-plan.md)（T0–T8 已提交，T9 部分通过）

**一句话**　在博世 Logo 左侧加一个太阳／月亮按钮，点一下整窗即时切换「Precision Light ↔ 石墨」，并记住选择。切换不重启，数据、缩放、选中、Pin 和未保存状态都保留。

## 1. 为什么现在做，改的是哪条决定

- 石墨 spec §3.1 与 D1 定的是「启动时定一次，重启生效，不做热切换」。当时的理由是全局 QSS 重装要 repolish 全部控件，手绘缓存和画布 pen 都要重建，风险高。本计划推翻这条决定，所以 **H0 先改 spec，再动代码**。
- 现状只能冷切换：`theme_choice.active_theme_name()` 首次调用后冻结（[theme_choice.py:58](../../../mf4_analyzer/theme_choice.py)），之后 `select_theme` 换名会直接抛 `RuntimeError`（[theme_choice.py:45](../../../mf4_analyzer/theme_choice.py)）。底部状态栏的「设置」（[window.py:783](../../../mf4_analyzer/ui/main_window/window.py)）只写下次启动的偏好。
- 石墨主题已经完整。T9 已在 Cocoa 与 offscreen 留下两套主题的冷启动截图，所以「热切换的结果应等于冷启动的结果」可以直接当验收判据，不需要另外造基准。

## 2. 改动面（2026-12-14 在 `90b4cc8b` 上实测）

| 类别 | 数量 | 热切换时的问题 |
| --- | --- | --- |
| 读 `ui_kit/themes/active` 的模块 | 约 90 个（含 `acquisition_ui` 7 个） | 都是 `from … import XXX_COLORS`，拿到的是导入时的对象 |
| 模块级常量取自颜色组 | 43 个文件 178 处 | 导入时就把颜色抄成常量，切换后仍是旧值。最多的是 `recent_open_popup.py`（21）、`ultraview_entry.py`（16）、`pinned_cursor_overlay.py`（14）、`cursor_pill.py`（10） |
| 类属性取自颜色组 | 6 个文件 20 处 | 同上（`channel_tree.py` 6、`side_panels.py` 5、`searchable_combo.py` 5 等） |
| 默认参数取自颜色组 | 1 处（`markup/editor.py`） | 同上 |
| 构造时写入的局部 `setStyleSheet` | 30 个文件 97 处 | 只在 `__init__` 执行一次 |
| `setPalette` / `setBackground` | 9 + 7 处 | 包括四个画布与 FRF 宿主的 `PLOT_BG` |
| 标量 `THEME_ID` / `THEME_NAME` / `APP_PALETTE` | 5 个消费者 | 包括 `data_color.py`（曲线显示色）、`toolbar.py`（Logo 文件名）、`preview_sidecar.py`（预览主题标签）、`icons.py`（回退图标目录） |
| 同进程 Cockpit | `open_acquisition_cockpit` 以 `importlib` 在本进程打开窗口 | 全局 QSS 会一起变，Cockpit 必须同步切换，否则会出现一半新一半旧 |

上面的计数口径：AST 扫描 `mf4_analyzer/`（排除 `ui_kit/themes/`），统计赋值右侧引用颜色组名的语句。脚本在 H0 落成 ratchet 测试的起点。

## 3. 设计决定

**D-H1　颜色组改为「同一个对象，原地换值」。** `active.py` 导出的每个颜色组 dict 在进程内只创建一次；切换时 `clear()` + `update()`。这样约 90 处 `from … import WORKSPACE_COLORS` 不需要改导入路径，在调用时读取 `WORKSPACE_COLORS["x"]` 的代码自动拿到新值。标量改为函数：`theme_id()`、`theme_name()`、`app_palette()`；不再导出 `THEME_ID` 这类常量。新增 ratchet 禁止任何消费者导入标量名。

**D-H2　消除导入期快照。** 178 + 20 + 1 处模块级、类级和默认参数里的颜色改成调用时读取，例如改成小函数或在 `refresh_theme()` 里赋给实例属性。新增 AST ratchet `tests/ui_kit/test_theme_live_binding.py`，白名单只许缩小，目标清零。允许的例外只有不随主题变的数据色表（`FILE_PALETTES` 等），必须按符号登记。

**D-H3　一个切换事务，一个入口。** 新增 `ui_kit/theme_runtime.py::switch_theme(app, name)`，固定按下列顺序执行，并保证中途不调用 `processEvents`（View 切换重入的教训）：

1. 关掉瞬时浮层，包括 tooltip、悬停卡片、打开的菜单和下拉。
2. `theme_choice` 把当前主题设为 `name`，颜色组原地换值。
3. 安装应用调色板。石墨安装自己的调色板；切回浅色时恢复首次安装前记下的 Fusion 原始调色板，不能留着石墨的调色板。
4. 重新渲染 QSS（图标缓存按主题分目录），然后 `app.setStyleSheet` 一次。仍然只有一份全局表，不做控件局部覆盖。
5. 遍历 `app.allWidgets()`，对实现了 `refresh_theme()` 的控件依次调用。采用遍历而不是逐控件连接信号，这样不新增 `.connect`，也不需要处理已删除 wrapper 的生命周期。
6. 画布只换 pen、背景和叠加层，不重算分析，不触发 `_refresh_visible_data`，也不进 View 恢复结算。
7. UltraView 预览按「主题不符就拒用」的既有规则作废，等画布稳定后重新捕获。
8. 写偏好，记诊断（耗时、刷新的控件数）。

**D-H4　防闪屏。** 切换前对主窗口截一张图盖在最上层，事务结束后移除。动效开启时用约 150 ms 淡出，关闭时直接移除。具体时长按 H6 的 Cocoa 实测确定，不预先写死。

**D-H5　不变的边界。** Batch 输出仍按自己的 `white / transparent / dark` 契约（石墨 spec §3.4）；应用内 HTML 帮助和启动画面仍保持浅色（§5）；ink 判据与 `_INK_AA_*` 常量不动（ink 与底色无关）。`TRACELAB_THEME` 只决定启动时的主题，运行中用按钮切换不受它限制。

## 4. 待你确认的产品决定（下表给出推荐，确认后执行）

| # | 问题 | 推荐 |
| --- | --- | --- |
| P1 | 入口 | 放在工具栏 Logo 正左侧，28 px 图标按钮。去掉状态栏底部的「设置」，因为它目前只承载外观这一项 |
| P2 | 图标表示什么 | 显示「点了会切到哪」：浅色时显示月亮，石墨时显示太阳。悬停提示「切换到石墨」或「切换到浅色」 |
| P3 | 切换手感 | 截图盖层 + 约 150 ms 淡出；关掉动效时直接切换 |
| P4 | 偏好写入失败 | 本次照样切换，toast 提示「未能保存，下次启动仍为 X」 |
| P5 | 已打开的 Cockpit 窗口 | 一起切换。这是必须的，因为它和主窗口共用全局 QSS |
| P6 | 跟随系统外观 | 本期不做，仍放在范围外 |

## 5. 任务

每个任务记录开始和结束时的 HEAD 与脏文件范围，只 stage 自己的文件。运行环境沿用石墨 plan §0 的 `PT` 前缀。新测试登记 `scripts/test_gate_routes.json`，并跑 `tests/test_test_gate_selection.py`。全量测试只在合并验收时跑一次。

### H0　修订 spec，冻结基线（文档 + 测量，不改产品代码）

- 修订石墨 spec 的 §3.1 和 D1：写明「冷启动选择保留，新增运行中热切换」，引用本计划，并注明日期。§4 增加一项「切换耗时」，具体数值在本任务实测后填入。
- 把 §2 的 AST 扫描写成 `test_theme_live_binding.py` 的初始白名单（只许缩小），同时新建「标量导入禁令」测试。这两项是护栏，必须先改 spec 再落测试。
- Cocoa 实测切换成本的下界：选 T9 的标准场景（六条曲线、双游标、Pin、一个 UltraView 画板），只计时 `app.setStyleSheet(同一张表)` 的 repolish 耗时，重复 5 次取中位数，作为 H6 预算的依据。证据放在 `.state/theme-hot-switch/h0/`。
- 确认 T9 的冷启动截图集（浅色 13 + 5 张，石墨 31 个场景）可以按固定状态重放，作为 H8 的比对基准。

### H1　主题注册改为可切换（不涉及 UI）

- `theme_choice`：区分「启动主题」和「当前主题」，新增 `set_current_theme(name)`；删掉冻结和 `RuntimeError`。启动优先级（环境变量 > QSettings > 默认）保持不变。
- `active.py`：建立稳定的组对象，提供 `_load(name)` 原地换值；标量改成函数。两套主题的键集合必须完全一致，这一点已经由 `test_theme_registry` 看守，切换时还要再校验一次，缺键直接失败。
- 改写 5 个标量消费者，使它们在调用时取值。
- 验证：`test_theme_registry.py`（重写冻结用例为「切换后组对象身份不变、值正确」）、`test_qss_theme.py`、`test_startup_import_boundary.py`，以及浅色逐字节门（哈希 `d3918547…`）。冷启动行为不变。

### H2　消除导入期快照（纯重构，外观零变化）

- 按目录分批处理 178 + 20 + 1 处：`ui_kit` → `ui/widgets` → `ui/pg_canvas` → `ui/chart_stack`（含 ultraview）→ 其余 `ui` → `acquisition_ui`。每批把 ratchet 白名单下调到实际剩余数。
- 只改「什么时候读取」，不改值和层叠顺序。
- 验证：每批跑对应 owner 用例 + `test_theme_live_binding.py` + 浅色门。最后一批完成后，两套主题各重放一次冷启动截图，要求零像素差。

### H3　全局层的切换事务

- 实现 `theme_runtime.switch_theme` 的第 1–5 步与第 8 步（D-H3）。`stylesheet.load_stylesheet` 拆成「首次安装」和「重装」两部分，共用同一个渲染函数。首次安装前记下 Fusion 原始调色板。
- 把 97 处构造时的 `setStyleSheet`、9 处 `setPalette` 和 2 处表格单元 `setBackground` 移进各控件的 `refresh_theme()`，构造函数里也调用同一个方法，保证冷启动和热切换走同一段代码。
- Logo：`toolbar` 的 `refresh_theme()` 按当前主题重新加载并缩放品牌图。
- 新增 `tests/ui_kit/test_theme_hot_switch.py`，在独立子进程中运行，避免污染其它用例的主题状态。依次检查：
  - 浅 → 石墨 → 浅 之后，渲染出的 QSS 哈希回到 `d3918547…`，应用调色板等于切换前。
  - 每个实现了 `refresh_theme` 的控件，热切换后的样式表和调色板与同主题冷启动时构造的结果逐项相同。
  - 切换期间不调用 `processEvents`，也不重入。
- 验证：上述测试 + `test_qss_border_shorthand.py`、`test_qss_subcontrol_coverage.py`、`test_menu_button_contract.py`、`test_no_lambda_signal_connections.py`、`test_main_window_state_ownership.py`（新状态放进 holder，不新增多文件写入属性）+ 浅色门。

### H4　画布与数据色

- 时域、频谱、热图、FRF 四个画布及其宿主实现 `refresh_theme()`：处理背景、网格、坐标轴、游标 A/B、读数框（包括 HTML 里的 `<span style="color:…">`）、空态提示、备注、切片面板、Pin 叠加、框选矩形。
- 曲线 pen 一律从「有效存储色」经 `display_color(当前主题, …)` 重新映射，**禁止从现有 pen 读回颜色**（石墨 spec §3.4 的读回隔离）。同一对象在通道树、View 色点、图例、读数和 Pin 上的颜色要保持一致。
- 检查 `dense_raster` 和其它光栅缓存的键是否包含显示色或主题；不包含的话，切换时让缓存失效。
- 护栏：切换前后，`_refresh_visible_data` 的调用次数为 0，xlim、ylim、选中通道、游标位置和 Pin 都不变；AA 状态不变；离散结算计时器的 `interval()` 仍为 150。
- 验证：`test_pg_timedomain_canvas.py`（含 `TestViewRestoreSettlement`、`TestDiscreteSettle`、`TestInkBudget`）、`test_pg_line_canvas.py`、`test_frf_canvas.py`、`test_pinned_cursor_capture.py`、`test_canvas_appearance_api.py`、`test_pg_canvas_backref_invariants.py`、`test_batch_qt_render_parity.py`，以及项目往返（切换后保存的项目不新增 `line_colors` 覆盖）。

### H5　UltraView、标注、Batch 面板与 Cockpit

- `preview_sidecar`：改成在发布时读取当前主题；切换后已发布的预览立即作废，画板显示当前主题的空态，等画布稳定后重新捕获。仍然不反色旧 PNG。
- `compositor`、`ghost_overlay`、`chrome_*`、标注缩略图、Batch 面板（GUI 侧）以及 Cockpit 的 7 个模块实现 `refresh_theme()`。
- 验证：UltraView 预览相关用例（`test_theme_capture_boundary.py` 等）、markup 用例、Batch 面板用例；Cockpit 在独立进程跑采集门。增加一个场景：Cockpit 窗口打开时执行切换。

### H6　切换按钮与事务编排

- `ui_kit/theme_toggle.py::make_theme_toggle_button`：图标按钮，图标由 `icons.py` 按当前主题生成，tooltip 走 `glass_tooltip` / `plan_hover`，并设置可访问名称；信号用绑定方法连接。点击时按钮在事务结束前处于禁用状态，忽略连点。
- 放进 `toolbar` 右侧区域、Logo 左边，右侧区域总宽保持固定，使模式栏仍然居中（上一轮离屏测量在 1080、1200 和 1440 px 下通过）。
- 移除状态栏的「设置」和 `appearance_menu.py`，相应改写 `test_appearance_settings.py`。
- 截图盖层与淡出（D-H4），并接入动效开关。
- 在 Cocoa 上，以 H0 的标准场景实测完整切换耗时和首帧，把结果写进 spec §4 作为门槛；把盖层移除前后各一帧截图对比，确认没有白闪或半新半旧的中间帧。
- 运行 `/update-hints`，同步滚动提示和操作速查。
- 验证：`test_toolbar.py`、`test_glass_tooltip.py`、`test_hover_placement.py`、`test_menu_button_contract.py`、新按钮的 owner 用例，以及 `scripts/probe_ui_chrome.py`（在 Cocoa 上于修改前后各跑一次）。

### H7　文档

- 使用说明的「外观」一节改为说明新按钮，并说明：设置了 `TRACELAB_THEME` 时它只影响启动主题，帮助页和 Batch 输出不跟随主题。
- 在 `help/` 的 changelog 中把本功能记到 8.5.1。本计划不升版本号；升版时按 CLAUDE.md 列出的扇出面统一处理。
- 如果实施过程中遇到了根因可复用的坑（例如快照漏网、调色板没有恢复），写一条 `docs/lessons-learned/theme-*` 条目并登记到 INDEX。

### H8　验收

- **热切换等于冷启动**：每个场景各跑一次「浅色启动 → 切到石墨」和「石墨启动 → 切到浅色」，与同主题冷启动的截图比较，要求零像素差，任何差异都必须逐项解释。场景包括浅色 13 + 5 张和石墨 31 个场景，Cocoa 与 offscreen 都要跑。
- **状态保留**：在已加载两个文件（含同名通道）、已缩放、有双游标和 Pin、有未保存修改、开着 UltraView 画板和 Cockpit 的工作区里，执行「浅 → 暗 → 浅」。之后逐项比对数据、View 标签、xlim/ylim、选中项、Inspector 参数和脏标记。
- **反复切换不泄漏**：连续切换 20 次后，`allWidgets()` 数量、MainWindow 实例数和 RSS 都应回到第一次切换后的水平。
- **性能**：`scripts/benchmark_timedomain_interaction.py --assert-standards` 在两套主题下的读数不比切换前差。注意 T9 的 `pan_settle` 在切换前已经超出门槛，这是既有问题，需要单独记录，不能算在本计划头上，也不能借本计划放宽门槛。
- **Windows**：在三个冻结包里各执行一次切换。若虚拟机仍然无法启动，就记为 UNVERIFIED，不能写成通过。
- **合并验收**：按 CLAUDE.md 的要求，串行跑两段全量测试一次。

## 6. 风险与回退

| 风险 | 应对 |
| --- | --- |
| 漏掉的快照或构造时写死的颜色导致「半新半旧」 | D-H2 ratchet + H3 的「热切换 = 冷构造」逐控件比对 + H8 截图判据，三道检查 |
| 全量 repolish 耗时长或闪屏 | H0 先测下界；采用截图盖层；把门槛写进 spec。如果 Cocoa 实测无法接受，回退为「按钮写偏好并提示一键重启」，按钮和入口仍然保留 |
| 测试之间互相污染主题状态 | 热切换用例全部放在独立子进程；常规门不设置 `TRACELAB_THEME` |
| 切回浅色时残留石墨调色板 | 首次安装前保存原始调色板，切回时恢复；由 H3 的调色板相等断言看守 |
| 读回 pen 颜色导致存档被写入覆盖色 | H4 规定只从存储色映射，并用项目往返测试看守 |

各任务可以单独回退：H1–H2 是不改变外观的重构，可以独立合入；H3 起的功能在 H6 之前没有入口，未完成时对用户不可见。

## 7. 执行记录（2026-12-14）

P1–P6 全部按推荐执行。H0–H7 由 Codex 完成大部分，额度用尽后 Claude 在同一工作区接着做完 H5 的漏网项和 H8。以下结论都在**工作区态**上采样，HEAD 仍为 `90b4cc8b`，尚未提交。

**H8 截图矩阵**（offscreen，两个方向，切换后等 0.6 s 结算再截图；证据在 `.state/theme-hot-switch/h8/claude-matrix/final-*`）。先拿同主题冷启动跑两次做对照，结果逐像素相同，说明剩下的差异都是真实存在的，不是采集抖动。修复后两个方向都只剩 8 项，逐项说明如下：

| 截图 | 定性 |
| --- | --- |
| `extra/dense-raster` | 既有问题，不由切换引入。冷启动的 raster 在 y 轴稳定前（-12.07…267.07）构建，之后 y 轴收敛到 -11.73…266.73，raster 没有重建，只是按数据坐标缩放。热切换按当前几何重建，所以热切换一侧更准确 |
| `extra/ultraview-board` / `-legacy` | 采集时序。冷启动截图时卡片预览还在渲染（只有断续的点），热切换截图时预览已经完整 |
| `sample/fft` / `sample/time-overlay` | 采集脚本造成。`probe_theme_sample.py` 只在启动主题是石墨时才设置 `GRAPHITE_SAMPLE_CURVES` 曲线色 |
| `extra/menu` | 采集脚本造成。菜单选中项不同 |
| `t0/dialog-channel-config-html` | 模态对话框打开期间无法发起切换 |
| `t0/import-badge-flash` | 450 ms 的闪烁比切换事务短，截图时闪烁已经结束 |

由矩阵查出并已修复的问题：
- 各画布的坐标轴、网格、刻度没有重着色：新增 `recolor_axis_frame`。
- 切换后曲线 AA 被关掉：`recolor_curve` 现在保留内层 AA。
- Cockpit 迹线色没有更新。
- Batch 信号选择器的 QSS 模板和箭头。
- 检查器折叠箭头、View 分区锚点、导入提示卡阴影没有跟随主题。
- 模式栏选中按钮的几何：冷启动一侧是旧状态，现在 `_apply_mode` 会 repolish。
- `channel_tree` 在类定义层读取 property 导致 TypeError（Codex 引入）。
- 切换事务遍历期间 GC 回收控件导致崩溃：遍历时关闭 GC。

**H8 其他项**
- 性能（Cocoa）：完整事务中位数 1,655–1,688 ms，门槛 ≤ 1,900 ms 已登记进 spec §4。
- 首帧：盖层移除前那一帧与切换前完全相同，移除后是完整的新主题帧。
- 不泄漏：连续切换 20 次，控件数恒为 3281，MainWindow 恒为 1 个，RSS 从 265 MB 到 268 MB。
- 交互基准：两套主题都不比 T9 差。`pan_settle` 是 T9 已有的既有红，没有放宽门槛。
- **UNVERIFIED**：Cocoa 截图矩阵（只跑了 offscreen 矩阵，Cocoa 只测了耗时和首帧）；Windows 三个冻结包（Lite-modular 打包因环境原因 `os.replace` 拒绝访问而失败，虚拟机未恢复）；状态保留只由 `test_theme_hot_switch.py` 的子进程用例覆盖，没有在真机上逐项人工比对。
- 切换按钮：Cocoa 截图确认两套主题下按钮都在 Logo 左侧，浅色显示月亮、石墨显示太阳。实测发现角色 QSS 的 min-size 会在 polish 时覆盖 `setFixedSize`，按钮实际只有 24 px，现在改为用 `sizeHint` 固定为 28 px（`test_toolbar.py` 看守）。按钮角色由旧别名 `tool` 改为语义角色 `icon`。

**合并验收全量**（`.state/test-runs/20261214T072550-pid1893/`，前后源码快照一致，主体约 51 分钟）：
- 结果：主体 16 failed / 1 error / 16168 passed；`acquisition_ui` 373 passed。
- 12 条 failed 和 1 条 error 在 HEAD `90b4cc8b` 的临时 worktree 上同样复现，属于既有红：`channel_editor_export` 2 条加 1 条 error、`chart_card_construction` 4 条、`dbc_choice_dialog` 1 条、`SpectrogramParams.weighting`、3 条 time-range 测试替身、`selection_signature`。
- 另 4 条由工作区改动引入，跑完全量后已修复并跑聚焦用例确认：
  - `control_role_migration`：按钮改用 `icon` 角色。
  - `searchable_combo` 和 `side_panel_widgets`：颜色常量改为 property 后，测试改成按实例读取。
  - `hint_nudges`：轮播顺序里补上新提示 `toolbar.theme_toggle`。
- 修复后没有重跑全量，所以全量结论对应的是修复前的那份快照。
