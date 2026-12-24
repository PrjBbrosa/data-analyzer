# TraceLab 8.7.0 两日复审与优化计划

2026-12-24 · 基线 `main@85fe6ef6` · 结论为需要修订。第一至四节是 Codex 的复审，第五节是二次复审的裁决，与前文不一致时以第五节为准。01–09 已实施，结果见第六节；Windows 实包未验证。

优先阻止错误的时间轴、通道身份和波形进入用户判断。保留参数栏的折叠布局、底部常驻操作区和缩略条。普通尺寸下没有发现值得再排一次版的理由。

## 一、按影响排序的发现

### P1 · 可能改变数据含义或误导选段

**01　读取失败并取消后，错误设置仍能作用于下一份表格。**

[批次状态](../../../mf4_analyzer/ui/main_window/_project_io_mixin.py#L809) · [自动失败后重试](../../../mf4_analyzer/ui/main_window/_project_io_mixin.py#L2242) · [写入时点](../../../mf4_analyzer/ui/main_window/_project_io_mixin.py#L2283)

- 两本 Excel 都只有 Torque、Angle，均没有时间列。A 的 Torque 为 0、0，B 为 0 到 11。A 选 Torque 作时间，勾选沿用。真实对话框允许提交，读取器因时间重复拒绝，重试时取消。
- 主窗口异步导入实测只询问了 A 两次。B 自动识别失败后直接以 **1 Hz** 打开，Torque 成了时间轴。原始文件没有被修改。失败的选择在本次读取成功前已写入共享字典。
- 更隐蔽的分支是第一次选错并勾选，第二次纠正却不勾选，原错误仍在共享字典里。此分支由代码推断，需补测。

**02　正式导入截断通道名，后缀不同的通道被改成同名加序号。**

[预览上限](../../../mf4_analyzer/io/table_layout.py#L27) · [共用格式化](../../../mf4_analyzer/io/table_layout.py#L172) · [正式命名](../../../mf4_analyzer/io/table_layout.py#L396) · [正式加载入口](../../../mf4_analyzer/io/loader.py#L2204)

- CSV 手动布局实测，用相同 80 字符前缀加 `_X` 和 `_Y`。预览看不出区别，正式 `load_table` 得到前缀和前缀加 `_2`，两个方向信息均丢失。样本列仍然分开。
- Excel 二次自动识别也调用同一命名路径。影响按名查找、重开与衍生通道匹配，尚未观察到历史工程错绑。修复时须处理已用短名保存的工程。

**03　Excel 换工作表后沿用上一张表的采样率。**

[回填](../../../mf4_analyzer/ui/dialogs/table_layout.py#L234) · [切表](../../../mf4_analyzer/ui/dialogs/table_layout.py#L292) · [取值](../../../mf4_analyzer/ui/dialogs/table_layout.py#L334) · [采样率约定](../specs/2026-12-23-manual-table-layout-spec.md#L15)

- Cocoa 对话框实测，两张表都无时间列。第一张填 777 Hz，切到 Other 后「读取」仍可点，结果为 `sheet='Other', sampling_rate=777.0`。建议值为 None 时控件未清空。
- 如果第二张表的采样率不同，后续时间轴、频谱和阶次都会用错基准。已验证对话框返回值，未把人为构造的错误采样率当作真实测量数据。

**04　全程缩略条把明确的断点画成连续斜线。**

[降采样入口](../../../mf4_analyzer/ui/main_window/time_overview_coordinator.py#L237) · [混合桶处理](../../../mf4_analyzer/signal/envelope.py#L175) · [线段绘制](../../../mf4_analyzer/ui/inspector_sections/time_overview.py#L166)

- 主窗口注册 10001 行合成数据。前 5000 点在 0–4.999 s，值为 0，5 s 有一个 NaN，后 5000 点在 100–104.999 s，值为 1。缩略条只留下 527 点及一条折线，约 95 秒空白被画成爬升。
- 有效值和 NaN 落在同一桶时只保留有效极值。下游再按有限值断线已经太晚。此处确认的是缩略图误导，未证明原始数据、计算或所有主图也受影响。不可据此猜测任意长时间间隔都是丢包。

### P2 · 可见状态与实际操作不一致

**05　频谱和阶次的「自动」摘要在选段后仍报全程值。**

[范围投影](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py#L3305) · [频谱刷新条件](../../../mf4_analyzer/ui/main_window/window.py#L3252) · [阶次刷新条件](../../../mf4_analyzer/ui/main_window/window.py#L3295) · [频谱取样](../../../mf4_analyzer/ui/main_window/_fft_mixin.py#L568)

Cocoa 主窗取 1000 Hz、120000 点。每次拖动松手后等待布局稳定，比较屏幕文字和当前范围重新求出的摘要。

| 操作 | 屏幕 | 同时刻重新求值 |
|---|---|---|
| 频谱单帧，30–60 s | 自动(120000) | 自动(30001)，取数也是 30001 点 |
| 频谱单帧，30–30.5 s | 自动(120000) | 自动(501)，取数也是 501 点 |
| 阶次，30–30.5 s | 自动(4096) | 自动(512)，当前约 9.09 转 |
| 时频，同一短选区 | 自动(256) | 页面已随范围更新 |

采样率没变也可能改变可用点数或圈数。已确认摘要过期，不能据此断言计算结果错误。若用户信任摘要，可能误判频率或阶次分辨率。

**06　预览限制了可选时间列。**

[截取预览](../../../mf4_analyzer/io/table_layout.py#L302) · [填充时间列](../../../mf4_analyzer/ui/dialogs/table_layout.py#L280)

65 列 CSV，Time 在最后。预览知道总列数，但下拉只有「没有时间列」加前 64 列，`findData(64) == -1`。首次手动指定无法选择第 65 列，预览也没有提示怎么找后面的列。自动识别成功的普通 CSV 不受这个入口限制。

**07　时域拖框按 Esc 只停住，无法撤销已经显示的移动。**

[取消手势](../../../mf4_analyzer/ui/inspector_sections/time_overview.py#L409) · [移动和取消](../../../mf4_analyzer/ui/main_window/time_overview_coordinator.py#L312) · [画布收尾](../../../mf4_analyzer/ui/pg_canvas/canvas.py#L4877)

Cocoa 主窗从 30–50 s 拖到 50–70 s，等图面跟上后按 Esc。框、数字和图均停在 50–70 s。时域实时平移已修改 X，取消路径只结束交互。建议明确 Esc 撤销本次拖动。切页、关文件等造成的失效须另行处理，不能向新目标回写旧范围。

### P3 · 视觉细节与无效反馈

**08　长时间戳截去末尾，曲线名只剩省略号。**

[名称分配](../../../mf4_analyzer/ui/inspector_sections/time_overview.py#L511) · [端点格式](../../../mf4_analyzer/ui/inspector_sections/time_overview.py#L537)

Cocoa 实际控件输入边界值，1200×700 主窗，缩略条宽 250 逻辑像素。区间为 1700000001.000100–1700000001.000900 s，文字需 230 px，实际只分到 200 px。右端和单位消失，悬停只说「框住的起止时间」。这是控件级复现，未验证特定格式是否原样传入这个时间原点。

**09　提示“除时间外没有可读的通道”时「读取」仍可点击。**

[返回摘要](../../../mf4_analyzer/ui/dialogs/table_layout.py#L407) · [启用按钮](../../../mf4_analyzer/ui/dialogs/table_layout.py#L397) · [后端拒绝](../../../mf4_analyzer/io/tabular_data.py#L143)

仅含 Time、0、1 三行的 CSV 实测，状态仍为普通摘要，按钮可用。点击后必然再走一次失败流程。只应阻断预览能确定的空表，不能误拒起始行超出预览范围的长表。

## 二、复查项和保留项

- **旧 View 缺参数的兼容风险。** [补字段](../../../mf4_analyzer/ui/analysis_view_bridge.py#L92)和[未显示 View 的补全](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py#L4596)会参考当前控件。合成 schema 6 分析 View 只含 window，分别在固定 NFFT 512、4096 后投影，同一输入再序列化分别得到 512、4096。此行为有兼容注释，仓库 v4–v9 工程样本的 FFT 参数均含 nfft。列为条件风险，不宣称现有工程普遍受损。先找有缺项的实际历史格式，再按字段区分明确继承与应固定的默认值。
- **重新指定布局会替换来源。** [替换路径](../../../mf4_analyzer/ui/main_window/_project_io_mixin.py#L2316)主动移除旧来源并强制关闭，规格已确认勾选不沿用。需验证存在未保存衍生通道、跨 View 引用时的影响。若确实不可恢复，在替换前显示具体影响并允许取消。不要按短名自动迁移。
- **深色频响输入和输出圆点同色。** [Graphite 配置](../../../mf4_analyzer/ui_kit/themes/graphite.py#L1016)明确都用正文色，浅色有蓝橙区分。两套截图与配置一致，文字 x/y 仍可辨认。作为设计取舍保留，不计作新回归。
- 工具栏间距、固定读数、计算按钮常驻、折叠后的常用路径保留。Win10 标题栏、打包后缺组件、真实鼠标连续拖窗和高缩放环境需在对应平台验收。

## 三、分阶段实施

每阶段先将上面的重现转成会失败的定向用例。每项单独可回退，验收不通过时停止该项合入，保留重现输入与日志。预留约四分之一时间做复现差异、调试和复测。以下是建议安排，未授权实施。

| 阶段 | 收益与改动边界 | 风险、停止条件 | 验证方式 |
|---|---|---|---|
| A · 01、03 | 只在当前文件按所选设置读取成功后发布“沿用”设置。失败、取消、改选且未勾选不得留下本次失败值。工作表切换按表隔离采样率，保留明确保存的设置 | 避免清掉上一份已成功且明确允许沿用的布局。若取消后旧来源或其他文件状态改变，停止 | 两张表异频、A 失败后取消、纠正未勾选、B 自动成功优先、成功后 C 复用、保存重开逐点核对时间轴 |
| B · 02、06、09 | 正式命名使用完整原文，预览仍限长。列选择基于物理列总数，超出预览可按列号定位。明确空表给出可操作提示 | 不扩成无界预览。旧工程只在能验证物理列身份时兼容短名，歧义需明确提示。若出现错绑或丢列，停止 | CSV、Excel、表格 ASC，含同前缀异后缀、真重名、空列、第 65 列、仅时间列、首个样本超出 60 行。校验名称、单位、数据、工程重开与编辑回放 |
| C · 04 | 缩略条在缩减前保留明确无效段边界，再按可见宽度合并绘制。沿用现有缓存，保留拖动只画框的收益 | 大量短缺口不能制造无界数量的图元。先限定缩略条，若必须改共享算法，单独评估主图与导出并设置回退点 | 对照原始有限段和实际绘制折线，缺口中间无跨越笔画。覆盖常数、单点、全空、首尾缺口、独立时钟。双主题复跑原探针 |
| D · 05、07、08 | 最终范围提交后按来源、窗格、选区刷新摘要。Esc 仅还原仍有效的原画布和 View。端点过宽改用可读的相对区间或时长，悬停显示准确双端和完整信号名 | 禁止拖动每帧重新读整条信号或自动计算。取消不得写入退出的 View。若出现切焦点串写、按钮跳动或交互明显变慢，逐项回退 | 手输、拖框、双击、预览平移、Esc、切页、分屏对比。比较屏幕摘要、目标 pane 和实际任务输入。复测 1200×700、1400×860、长名和长时间原点 |
| E · 兼容和平台 | 复核旧工程缺项、重新指定布局的依赖提示、帮助和状态栏入口。新增或更名交互同步 hints.py、quickref.py | 不批量改写旧工程或历史格式。平台证据缺失时保留未验证状态 | 同一工程按相反顺序切 View，计算、另存再开。macOS 前台检查，Windows Full/Lite 新包在 100%、150% 缩放复测。Lite 按无音视频导入的边界验收 |

**定向验证入口**（下列为实施时选测范围，不能视作已通过）

- A/B 用 `tests/test_table_layout.py`、`tests/ui/test_table_layout_import.py`、`tests/ui/test_project_replacement_contract.py`。涉及来源变更或重开增加 `tests/ui/test_multisource_operations.py` 和 `tests/ui/test_project_session.py`。
- C/D 用 `tests/ui/test_time_overview_{strip,sources,linkage}.py`、`tests/ui/test_inspector_action_card.py`、`tests/ui/test_source_rate_lifecycle.py`、`tests/ui/test_analysis_view_capture_gate.py`、`tests/ui/test_time_view_capture_gate.py`。若改动中立信号层，增加 `tests/test_signal_no_gui_import.py`，若改画布协作者，增加 `tests/ui/test_pg_canvas_backref_invariants.py`。
- E 用 `tests/ui/test_legacy_project_samples.py`、`tests/ui/test_analysis_view_bridge.py`、`tests/ui/test_quickref_status_hints.py`。实机探针按主题分别运行 `python -m scripts.probe_time_overview --theme precision_light --out DIR` 和 `--theme graphite`。保留既有阈值，另检查表中新增的错误路径。

## 四、复审范围与证据

- 按上海时间 2026-12-24 08:06 开始前 48 小时，`b15940ff..85fe6ef6` 共 96 个提交，其中 84 个非合并提交，319 个文件。按本地 main 可达提交计，Git 作者字段不能单独证明 Claude 归属。以合并后的代码为准，未逐个还原 96 个中间版本。
- 深查表格导入、主窗口和工作表切换、分析参数单向写入、五页参数栏和缩略条。常驻进程、画布与固定读数、构建脚本以定向测试和关键路径抽查为主。没有逐行审计全部文件、运行全量或使用用户项目。
- macOS Cocoa、DPR 2，真实 MainWindow，临时设置和合成数据。仓库探针浅色和深色各 81/81，拖动每步 P95 分别约 5.72、5.75 ms，仅为发送事件到处理绘制的探针耗时。自定义复现使用 Qt 事件、控件取值和窗口抓图，不代表真人鼠标、屏幕合成延迟或 Windows 实包。
- 离屏定向测试第一组覆盖手动表格与常驻读取、分屏采样率、参数栏、固定读数、缩略条、比较视图等 17 个文件，结果为 `604 passed, 682 warnings in 426.88s`。第二组覆盖 Windows 构建策略、View 参数、画布约定、工具栏和重叠率等 9 个文件，结果为 `236 passed, 35 skipped, 86 warnings in 97.81s`。跳过项不计通过，macOS 上的脚本检查不能代替 Windows 实包。
- 本机复核目录为 `.state/review-85fe6ef6/`，仅用于复查，不入库。仓库原探针结果见 `precision_light.json`、`graphite.json`。定向复现见 `probe2.log`（01、02、04）、`check.log`（03、05–09）。自定义脚本记录观测值，未纳入原探针的通过计数。

| 本机截图（相对于复核目录） | 关注位置 |
|---|---|
| `probe2/precision_light-real-gap-panel.png` | 04，0 和 1 两段常数之间的斜线 |
| `check/precision_light-fft-short-panel.png` | 05，0.5 s 选段下仍显示 120000 |
| `check/precision_light-order-short-panel.png` | 05，同一选段仍显示 4096 |
| `check/precision_light-longspan-panel.png` | 08，右端秒数和单位截断 |
| `check/precision_light-one.png` | 09，底部状态和可点击的读取按钮 |

## 五、二次复审裁决（2026-12-24，Claude）

01–09 逐条对照代码，原因全部属实。以下几点修改原计划。

- **04 的范围扩大，修在降采样函数里。** 同一份数据放进真实 `TimeDomainCanvasPG`（离屏，读取绘图数据），主时域图也没有断点：1112 个绘图点里 NaN 为 0，5 s 直接连到 100 s，放大到 4–101 s 仍然如此。主图、频谱页时域预览、批处理导出和缩略条最终都走 `signal/envelope.py` 的 `build_envelope`（`positions_envelope` 遇到 NaN 会回退到它），所以在这里修一次，不在缩略条单独修。触发条件是少量无效行对应很长的时间跨度；均匀采样的长段空值会占满整桶，本来就会断开。
  - 规则：无效段两侧有效点的时间差大于一个像素列时必须断开，更窄的不处理。这样断点数不会超过像素列数。没有 NaN 的数据保持逐点不变，也不增加耗时。
  - 时间戳本身跳变但没有无效行的情况不处理，不猜丢包。
- **02 不做旧短名兼容。** 截断命名随 `281ea980`（2026-12-23 23:03）才出现，新旧名字不同只会按“找不到通道”处理。用例确认不会错绑即可。
- **03 只在换工作表时按表隔离采样率。** 文本文件改分隔符、小数点或编码仍是同一份样本，保留已填的采样率。
- **05 手动输入、勾选范围与拖框走同一条投影路径，一并修。** 只在范围提交后刷新一次，拖动中不刷新。
- **07 只有 Esc 撤销。** 还原拖动开始时的图面范围和开始/结束数字，两者可能不同（指定范围可以比图面宽）。切页、换曲线、隐藏和失去焦点沿用现在的收尾方式。
- **08 放不下时改显示“框住长度 / 整段长度”**，悬停给出完整起止时间，不新增相对时间格式。
- **E 阶段不实施。** 旧 View 缺参数没有真实工程能复现；重新指定布局不保留旧来源，与更换 DBC 及规格一致。Windows 实包仍未验证。

实施分三组，各在独立 worktree，文件互不重叠：表格导入（01、02、03、06、09）· 断点（04）· 摘要、Esc 和端点（05、07、08）。

## 六、实施结果（2026-12-24）

01–09 全部实施。计划之外多改两处：密集曲线的光栅缓存遇到断点时按有限段分别绘制，否则会失去平滑显示；对比 View 的焦点在对照侧时，频谱和阶次摘要按该侧的范围计算。

| 检查 | 结果 |
|---|---|
| 聚焦测试（离屏，226 个文件） | 6879 通过，38 跳过，10 失败；失败的 10 条在 `85fe6ef6` 上相同 |
| 慢用例（含多文件、分析页、时域随机操作） | 381 通过，1 失败；失败的 `test_companion_only_pan_not_slower_than_original_only` 调用了已删除的 `set_gpu_render`，在 `85fe6ef6` 上相同 |
| 第一节的复现脚本（Cocoa） | 各项结果均已正确 |
| `probe_time_overview`（Cocoa） | 浅色、深色各 81/81，拖动每步 P95 约 5.60、5.65 ms |
| `benchmark_timedomain_interaction --assert-standards`（Cocoa） | 3 次通过 |
| `probe_switch_smoothness --scenario section`（Cocoa） | 未过门禁：切到阶次 129.2–133 ms，上限 129 ms；新旧交替各 3 轮，基线 130.6–132 ms，改动后 129.2–131 ms，属既有超标 |

- 既有失败的 10 条：`test_compute_progress_integration.py` 3 条，`test_qss_scope.py` 4 条，`test_hint_nudges.py`、`test_qss_duplicate_selectors.py`、`test_qss_selector_liveness.py` 各 1 条。
- 超过 80 字符的通道名不再截断，修复前保存的项目重开时可能提示找不到这类通道，需要重新勾选。
- 未验证：Windows 实包、全量测试、真实用户文件、依赖 `testdoc/` 的真实文件性能门禁。
