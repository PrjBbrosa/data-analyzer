# TraceLab 桌面端 QSS 分模块与主题管理实施计划

2026-12-13 · 已实施 · Windows 冻结包验收 `UNVERIFIED` · 对照基线 `39c36b56`

## 1. 推荐方案与日常用法

**按控件和业务组件维护 QSS，按语义维护主题值，按显式清单拼成一份应用样式。** 开发时直接改源文件，重启即生效。Analyzer 与 Cockpit 保留同一个 `load_stylesheet(app)` 入口。第一阶段保持 Precision Light 的外观、控件尺寸、交互和启动方式不变。

| 想调整的内容 | 以后从哪里改 | 必须保护什么 |
| --- | --- | --- |
| 文件卡片的导入警告图标再柔和一点 | 主题的 `IMPORT_BADGE_WARN_INK`，由 Python 图标读取 | 通知卡、DBC 警告和错误态不跟着变 |
| 导入通知“查看详情”的悬停底色或内边距 | 颜色改导入语义值，间距改 `analyzer/import_notice.qss` | 普通按钮、其他弹窗不受影响 |
| 全应用主操作色 | 主题中的 `CONTROL_ACCENT` 及有意联动的状态色，先查消费者 | QSS、手绘选中态和图标一致，独立业务色不被替换 |
| 所有普通输入框圆角 | `controls/inputs.qss` 和对应下拉区域，改动前查组合框补偿规则 | 右上、右下角完整，紧凑输入框和弹出容器正常 |
| 只改 Batch 方法栏或 UltraView 工具岛 | `batch/methods.qss` 或 `ultraview/islands.qss`，配色走所属域 | 主工具栏、Inspector、Cockpit 不变 |
| 新主题 | 增加同一组语义键的取值，复用组件结构和状态规则 | 不复制整套 QSS，不改变图表数据色和导出预设 |

**为什么这样选。** 只给大文件加目录，仍允许一次编辑影响所有界面。每个页面自行 `setStyleSheet` 会增加局部覆盖层，公共控件更难统一换肤。分文件本身也不提供 Qt 作用域隔离。真正限制影响范围的是选择器归属、顺序约束、主题键的消费者清单和真实控件回归。沿用原生 QSS 和现有占位符，无需 SCSS、构建前生成文件、运行时文件监听或新的样式框架。

## 2. 现状和可复核的风险

以下路径以仓库根目录为基准，行号对应上述快照。执行前重扫。

- `mf4_analyzer/ui_kit/style.qss` 有 6,375 行。按 `tests/ui_kit/_qss_parse.py` 统计，1,068 个规则块、1,456 个不同选择器、579 个 objectName，42 个选择器重复出现，集合与现有重复白名单一致。去注释后还有 951 处六位十六进制色值、151 种占位符。不要按行数平均拆分或自动合并重复项。
- 同一功能跨段。Batch 在 365–943 和 1628–1677，Cockpit 在 1678–2183 和 4700–4709。3214–3224 是 Inspector 的按钮规则，紧跟 DBC；5091–5095 明确要求共享分段按钮在 Inspector 之后。134、4913、4939 展示了搜索图标与对话框通用按钮的优先级冲突。文件名排序会破坏现有约定。
- `mf4_analyzer/app.py:385–390`、`mf4_analyzer/acquisition_ui/__main__.py:98–102` 都在 Fusion 后加载样式。`ui_kit/stylesheet.py:38–61` 读文件、合并普通控件和 UltraView 值、替换图标、安装样式与两个事件过滤器。当前文件缺失会直接返回。`icons.py:1576–1597` 的通用替换函数会保留未知键，`tests/ui_kit/test_stylesheet_parses.py:34–45` 还会把未知键当作假图标，可能漏掉拼写错误。
- 只拆 QSS 管不到全部颜色。静态扫描 `mf4_analyzer/**/*.py` 有 40 个文件、113 个 `setStyleSheet` 调用点，含应用安装、清空和合法局部样式。另有 QPainter、QPalette、qtawesome 和模块导入时生成的字符串。最近的警告徽标在 `ui/file_navigator.py:41` 用 `#956b37`，通知图标在 `ui/widgets/import_notice.py:34` 用 `#b45309`，闪烁和卡片又在 QSS 的 2273、2944 行。二者需要保持不同强度。
- **已有偏差**。直接调用 `tests/ui_kit/test_qss_palette_ratchet.py:43–60` 的统计函数得到 212 种，上限 208。按 Git 快照复算，`42b41260` 从 208 增至 214，`5ad5054d` 降到 212。余下四种位于 DBC 和文件行的 3019、3088、3090、3114、3183、3212 行。静态核算不等于跑过 pytest。
- [8 月方案 §3.5](../specs/2026-08-15-qss-consolidation-spec.md) 当时保留单文件以保护级联。本计划单独处理源文件组织与跨组件约束，延续旧方案的顺序、注释、存活性和色板约束。历史文档不改。

## 3. 文件、加载和作用域契约

### 3.1 读取和安装分开

建议结构如下。目录表达归属，清单表达顺序。示例省略部分分片。

```text
mf4_analyzer/ui_kit/
  stylesheet.py                    # 现有公开安装入口
  qss_source.py                    # 有序清单、读取、拼接及来源行区间
  resources/qss/
    base/                          # 窗口、底色、文字、滚动条
    controls/                      # inputs、search、buttons、menus、segmented_choice
    analyzer/                      # toolbar、file_rows、import_notice、toast、view_tabs
    inspector/                     # 面板、参数、预设、局部按钮
    dialogs/                       # dbc_choice、channel_config、channel_editor
    charts/                        # 卡片、图表工具栏、标注、提示条
    batch/                         # 输入、预设、方法栏、结果
    ultraview/                     # 页面、工具岛、卡片、菜单
    cockpit/                       # 主界面、监控、复核
  themes/
    precision_light.py             # 默认主题的共享语义色
    import_feedback.py             # 首个独立功能色组，含徽标和通知
  control_style.py                 # 角色、尺寸、兼容导出
  ultraview_style.py               # 独立配色与绘制契约
  icons.py                         # 图标生成、缓存、打包回退
```

1. `qss_source.py` 只用标准库。清单逐项写相对路径，必要时紧邻记录必须在谁之后及原因。用路径推导模块名。保留 `read_qss_template()` 供加载器、诊断、测试和工具共用，另可迭代分片获得路径与行区间。禁止运行时按目录遍历顺序加载。清单只维护一次，不另存生成版 `style.qss`。静态工具需避免经由 `ui_kit/__init__.py` 引入 Qt，可按文件路径加载这个无相对导入的模块。
2. 每个分片包含完整规则、状态组与说明。首次按旧顺序切连续区段，非连续内容在同一目录按功能命名，如 `inspector/panel.qss` 与 `inspector/actions.qss`。原位保留必要的晚生效规则，禁止万能 `overrides.qss`。不为凑一个组件一个文件而挪动规则，也不为每个按钮建文件。
3. UTF-8 读取，沿用旧 `read_text` 的换行语义，保留首尾空白，按原文直接拼接。检查路径在资源目录内、无重复、无空片和缺片，测试检查未登记文件、大小写及结尾换行。缺片、解码错误、键冲突、未知键报相对路径和具体原因，安装前停止，禁止悄悄跳片或装半张表。维持现有上层错误处理，Cockpit 演示入口的日志也要检查。
4. 安装入口先准备完整模板、主题和图标映射，拒绝同名覆盖，再用现有 `render_qss_template` 渲染，断言无残余占位符。每次安装仅调用一次 `app.setStyleSheet`，保留 `install_combo_popup_shell` 和 `install_message_box_button_roles` 的时序与幂等。通用替换函数的签名和宽松语义不变。Qt 的语法错误由真实控件 polish 测试捕获，不在启动时实现第二套 Qt 解析器。

### 3.2 分片边界要能自动检查

- 只有基础层与共享控件层允许新增全局类型选择器。业务片的每个逗号分支都要有该域的明确锚点，例如 `QWidget#BatchMethodGroup QPushButton[batchMethod]`。可用已有专属类、精确 objectName、专属动态属性。孤立的 `QToolButton`、通用 `[role="primary"]`、`QDialog QPushButton` 不能进入业务片。
- 用现有 `_qss_parse.py` 做分片与整表两级扫描。先检查专属锚点、裸类型、同一 ID 跨域、重复选择器新增或次数增加。已有跨域例外登记精确选择器、来源、原因和验证用例，只许减少。对话框内的宽泛后代规则即便有根 ID 也要列出嵌套控件风险。静态工具不推断 Qt 的最终匹配结果。
- 把关键顺序写成少量可执行断言，如 Inspector 按钮先于共享分段按钮、UltraView 基础页先于岛层。全表继续执行死选择器、重复、色值、状态边框简写、子控件覆盖、组合框补偿圆角、选中态和尺寸测试。不能用逐片通过替代整表。
- 允许私有弹窗容器去边框、运行时数据色、自绘和动画等必要局部处理。新增静态局部 QSS 优先改用现有角色或专属属性，并按已有 helper 刷新样式。先分类现有调用点，按文件和函数拦新增静态覆盖，避免用总数抵消。保留 `combo_popup_shell.py` 的原生透明外壳和私有容器处理。
- 提供一个轻量查询命令（拟新增 `scripts/inspect_qss.py`），按 ID、选择器或键列出加载序号、文件行号、状态、值来源及可定位的 Python 引用。动态引用标注待核对，不声称算出最终样式。例如运行 `PYTHONPATH=. .venv/bin/python scripts/inspect_qss.py fileRowImportDetails`，应列出闪烁规则、图标构造点和相应用例。查询直接复用清单及测试解析工具，不引入生产依赖。

## 4. 主题怎么管

**主题负责取值，组件负责在什么状态使用哪个值，布局代码负责控件放在哪里。** 保留 `{{TOKEN}}` 语法与 `CONTROL_COLORS`、`CONTROL_QSS_TOKENS`、`ULTRAVIEW_PALETTE`、`ULTRAVIEW_QSS_TOKENS` 现有导出。一个值只在所属主题或专属域定义一次，旧导出从同一只读数据派生。依赖方向为主题数据 → 控件接口 → QSS 与 Python 消费者，主题层不导入业务页面。

- **共用语义**。优先复用现有文字、表面、边线、强调、危险、禁用等键。相同 RGB 但需要独立调整的角色保留独立名称。按功能迁走 `control_style.py:134–214` 中的业务颜色，避免把大 QSS 换成大字典。现有高度档、内外尺寸换算、圆角和间距独立管理，换色不能改变布局。
- **功能色**。先做导入反馈。徽标警告色、通知警告色、信息色、闪烁填充和描边分别命名。QSS 用占位符，Python 图标从同一组值读取。测试中只替换徽标色，验证通知、DBC、普通按钮及几何不变。再换一组强调色验证共享按钮、手绘按钮和图标的一致性。禁止全项目按 RGB 批量替换。
- **覆盖范围**。已有 UltraView 独立色板继续独立。盘点 `icons.py:1221–1243` 的箭头与勾选图标、`widgets/segmented_choice.py` 的模块级字符串、手绘控件、局部 QPalette 和弹窗。图标缓存身份要包含实际色值、字形和尺寸等渲染输入，默认打包回退保持可用。图表曲线、文件识别色、色图、用户自选色和 `batch_render_qt/_theme.py` 的导出主题保持独立。
- **第二主题的准入**。本期只交付默认主题与测试用替代色组。将来优先按启动时选定、重启生效设计，先解决导入期捕获旧颜色、QPalette、手绘、图标缓存与各主题打包回退，再接设置项。每个主题有相同的必需键、合法值、可读的禁用/选中/焦点状态。缺键不得静默混入浅色。深色成品、跟随系统、运行中热切换和持久化各自需要产品决策，本期不开放入口。

## 5. 执行顺序与验收

任务按依赖执行。所有拟新增文件和测试都是后续实施内容。每步先写能暴露问题的用例，再做最小迁移。证据放 `.state/qss-migration/`，不提交截图和生成副本。

### T0　冻结现状和影响面

- [x] 记录 HEAD、工作区、原模板与同一图标映射下渲染文本的 SHA-256、顺序、重复次数及色值集合。搜 `style.qss`、`STYLE_QSS_PATH`、`style_qss_path`、`render_qss_template` 和 `setStyleSheet`。当前 27 个测试文件含以 `style.qss` 结尾的字符串常量，逐项区分读文件和构建断言。
- [x] 只跑对应 QSS 基线，登记已红项。用 `QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python scripts/capture_qss_offscreen_baseline.py --output-dir .state/qss-migration/before` 记录主界面、通道配置、Batch；另补导入通知、搜索框、组合框、UltraView 和独立 Cockpit 代表场景。固定平台、字体、缩放、窗口、动画和临时 QSettings。记录模板读取、图标准备和安装耗时，冷暖缓存分开。
- [x] 若在途改动触及同一模板或主题，先重建对照，不覆盖他人工作。只记录未覆盖的原生平台，禁止将历史截图当作本轮通过。

### T1　先收敛读入口，仍使用旧文件

- [x] 增加 `qss_source.py` 与 `tests/ui_kit/test_qss_source.py`，先仅返回旧文件。将生产、静态助手、直接读文件测试、`layout_diagnostics.qss_identity`、基线脚本和 `tools/` 下 `_screenshot_inspector_after_spinbox_button_removal.py`、`_screenshot_preset_hover_card.py` 两处直读迁到同源。让 `scripts/probe_selection_slide.py` 的 `SNAPSHOT_PATHS` 包含清单、所有分片和主题文件，保持运行中源码变动检测。保留测试对原模板、渲染结果、局部根样式的不同语义。诊断保留路径、摘要和字节数字段，切换后用逻辑资源名与拼接内容，另记主题名和稳定色值摘要，不写用户缓存绝对路径。
- [x] 修正解析测试只允许已登记的图标键使用假路径。补齐 `test_control_style.py` 的单图标桩。注入拼错的普通键、图标键、同名键、缺片和坏语法，分别证明严格安装检查与 Qt 解析测试会失败。测试结束恢复样式、消息处理器，释放临时窗口。
- [x] 验收用 `test_qss_source`、`test_stylesheet_parses`、`test_control_style`、`test_icon_cache`、`test_layout_diagnostics`、迁移过的直接读取用例及 `tests/ui/test_import_boundaries.py`。原模板与渲染文本保持相同。

### T2　原位切片，同时切换资源打包

- [x] 先用临时目录演练，原文件仍是唯一输入。下面是快照上的可复核试切起始行，按完整行、前闭后开，最后一段到 EOF。内存试切 44 段，拼接全文相同，逐片解析串联与整表的 1,068 个块顺序一致。把 944 错切为 945 时全文仍相同，分片解析会失配。将此类反例固化进测试。**试切只证明机械边界，实际归属还要按选择器复核**，尤其 970、3413、3941、4167 附近混有多个组件。执行时按锚点重定位，可进一步细分。

```text
1 64 105 154 349 357 365 944 970 1059 1353 1425 1451 1628 1678
2184 2296 2338 2707 2754 2843 2896 2944 2998 3203 3214 3225
3328 3413 3560 3714 3868 3898 3941 4167 4220 4592 4675 4700
4710 5091 5146 5599 6265
```

- [x] 一次切换到清单和分片，移除旧实体，禁止同时保留可编辑的整表。此步保留色值、规则顺序和注释。检验缺失、重复、孤片、跨片未闭合注释/规则、关键顺序反转。与 T0 比原文、渲染文本、逐片规则序列，三者全部相等。长期只锁结构和必要顺序，不把整张表的哈希永久写进测试。
- [x] `tools/build_windows_folder.ps1`、`tools/build_windows_folder_lite.ps1`、`tools/build_windows_folder_lite_modular.ps1` 已通过 `$AddDataQssIconFallbacks` 收集整个 `ui_kit/resources`。复用该目录、校验清单完整，移除旧 `$StyleQss` 文件检查和重复打包参数。保留 `resources/qss_icons`。更新 Modular 测试的模拟仓库和构建断言，检查实际包内相对路径；查漏其他构建及诊断消费者。
- [x] 验收跑 T1 的受影响项、下表整表门、`tests/test_packaging_imports.py`、`tests/test_windows_build_script.py`、`tests/test_windows_lite_modular_build_script.py`。同环境截图自动对比，结构切片预期零像素和几何差异。既有色值超限单列到 T4，不提高上限。

### T3　把跨域误改变成可定位的失败

- [x] 增加 `tests/ui_kit/test_qss_scope.py` 和查询命令。用反例验证业务片夹带裸规则、逗号第二支越界、已有重复增加一次、错误顺序、局部静态覆盖都会被拦截。错误给出两个相关文件与选择器。保留私有弹窗、已有特殊绘制的正例。
- [x] 验证只改某一片时测试选择器能带上整表门和所属控件门。若现有 `scripts/test_gate_routes.json` 的 `ui_kit` 路由过宽或漏项，添加具体分片路由并用 `tests/test_test_gate_selection.py` 验证。公共控件或清单变更覆盖跨域代表用例。不要每次运行全部 UI 测试。
- [x] 验收用新增范围测试和下表高风险控件门。补一页简短维护说明，给出查找、加状态、改主题、预览和新增分片的步骤。说明本身仅核对路径、命令与差异。

### T4　接通默认主题，先交付两个可验证样例

- [x] 单独处理 DBC 原有超限。先验证语义，再复用 `SURFACE_WARNING_TEXT` 并给匹配成功、文件行悬停、自动选择各自命名，保留原 RGB。内存替换试算 212 → 208，回填这四个值后文本一致。检查 Python 图标对应色及直读模板的断言。不得为了通过而改近似色或放宽上限。
- [x] 将共用语义色和导入反馈试点接入同一只读主题。迁移后用固定图标映射比较渲染结果，默认色与 T0 一致。后续按模块逐步迁移有主题意义的字面量，数量降低时同步下调上限。独立记录未接入的手绘、局部样式及固定色，禁止宣称全应用已经支持深色。
- [x] 验收跑色板、控件、图标与 UltraView 契约，`tests/ui/test_dbc_choice_dialog.py`、`test_file_navigator.py`、`test_import_notice.py` 的相关用例。新增替代色组测试，在独立进程中于控件模块导入前注入测试色组，避免修改共享映射或污染其他测试。证明改局部键只影响目标，改共享键同时覆盖 QSS 和 Python，且无布局变化。检查缓存命中、失效及只读缓存的打包图标回退。

### T5　集成与回退

- [ ] 用 T0 相同条件输出 after 与 diff，异常逐项定位。原生 Cocoa 前台单独看菜单箭头、下拉圆角、搜索图标、Batch 背景、通知和分段选中态。Windows Full、Lite、Lite Modular 分别用新冻结包从非仓库工作目录启动，核对主题摘要、资源和图标，检查 100%、125%、150% 缩放的代表控件。含 Cockpit 的包另看采集界面。未跑项标 `UNVERIFIED`，源码检查不替代实包。
- [x] 比较同环境冷暖启动分段耗时，确认没有逐控件重装、重复读盘或图标反复生成。检查旧路径没有活跃读者、默认外观无意外变化、选择器无新增越界、色板门恢复、`git diff --check` 通过。按结构迁移、护栏、主题、平台验收分别报告。
- [x] 若切片出现差异，按第一个不同的规则映射回来源，暂停主题迁移。结构回退把清单、资源、读取方和打包契约作为一组恢复到 T1。若仅主题试点出错，单独撤回该组值和消费者，保留已验收的分片。只回退本轮改动，不引入长期双读或静默兜底。

### 聚焦验证索引

命令前缀为 `TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q`。下表简写均为对应目录中的 `test_*.py`。只跑本步涉及的用例，复用同一快照的通过结果。采集测试另起进程顺序执行。

| 范围 | 直接验证 |
| --- | --- |
| 整表 | `tests/ui_kit/` 下 `test_qss_*.py`、`test_stylesheet_parses`、`test_selection_signature`、`test_control_height_scale`、`test_combo_corner_radius` |
| 共用控件 | `tests/ui_kit/` 下 `test_menu_button`、`test_search_field`、`test_segmented_choice`、`test_control_button_render`；`tests/ui/` 下 `test_menu_button_contract`、`test_combo_popup_shell`、`test_qmenu_density`、`test_channel_config_manager.py::test_manager_search_icons_stay_transparent_chips_under_qss` |
| 高风险组合 | `tests/ui/` 下 `test_batch_header_render`、`test_batch_method_buttons`、`test_surface_layering`、`test_view_tabbar`、`test_inspector` 与 `test_ultraview_chrome` 中对应的样式用例，`tests/ui_kit/test_ultraview_style.py` |
| 采集 | 独立执行 `tests/acquisition_ui/test_visual_stylesheet_contract.py`，另看采集设置数值框箭头与监控卡片 |
| 原生探针 | 移除 offscreen 设置，在 Cocoa 运行 `PYTHONPATH=. .venv/bin/python scripts/probe_ui_chrome.py menu-buttons --out .state/qss-migration/before/menus`。另一次把命令名换为 `subcontrols`，输出子目录换为 `subcontrols`。迁移后两条命令改用 `after` 目录 |

**日常验收示例。** 以后只调整导入提示时，先查 `fileRowImportDetails` 与 `importNotice`，改对应主题键或组件片，跑整表静态检查和导入控件用例。用同一空闲、悬停、聚焦、折叠闪烁场景对比前后图，检查变化仅落在目标区域。只有共享主题、基础规则、加载器或打包修改才扩大到对应边界。

## 6. 2026-12-13 执行记录

- **结构和打包契约。** 按组件细分为 65 个分片。切片阶段的模板全文、渲染文本和 1,068 个规则块与 `39c36b56` 一致。Full、Lite、Lite Modular 脚本在冻结前校验源码清单，在构建后校验 `_internal/mf4_analyzer/ui_kit/resources/qss`。从仓库外执行的资源检查覆盖模拟安装目录和缺片错误。
- **护栏和日常维护。** 新增作用域、跨域 ID、重复次数、级联顺序及局部 QSS 调用点门。测试路由会选整表与变更组件，采集契约用独立的 pytest 命令。操作步骤见 [QSS 维护](../user-guide/qss-maintenance.md)。
- **默认主题。** DBC 收敛后字面色值为 208，原上限为 208。最终默认渲染文本逐字节对齐基线。独立进程确认徽标改色的作用范围，以及共享强调色在普通按钮、Batch 手绘分组和步进图标上的联动。已盘点的其他固定色仍处于各自的绘制路径，例如 UltraView 图层色板、Batch 导出样式、图表数据色、局部弹窗外壳和部分自绘交互色。
- **视觉和启动。** 离屏与 Cocoa 各 13 个场景的像素与几何数据一致。Cocoa 菜单和子控件的 51 张图片逐像素一致。分段探针中冷启动样式安装约 89 → 95 ms，暖缓存中位数约 10 → 16 ms。每次安装调用一次 `setStyleSheet`，暖缓存 PNG 的时间戳一致。数据和截图位于 `.state/qss-migration/`。
- **回归记录。** T0 的整表门确认色板上限失败，最终色板通过。DBC 长冲突详情的滚动断言在基线和迁移后都复现，视口高度 292 px，详情底边为 580 px。采集契约和演示烟测 7 项通过。Windows VM 的两次正常启动都返回 `Operation canceled`，三个冻结包及 100%、125%、150% 缩放验收为 `UNVERIFIED`。
- **复审收口。** 首轮 review 为 PARTIAL，指出 5 项问题：Batch 按下态绕过主题、组合框圆角漏检、对话框作用域漏检、查询工具漏查、主题测试路由过宽。这 5 项已全部修复，并逐项做了反例验证，复审结论为 PASS（Windows 实包除外）。详见 [收口复审报告](../reviews/2026-12-13-qss-modularization-followup-review.md)。
