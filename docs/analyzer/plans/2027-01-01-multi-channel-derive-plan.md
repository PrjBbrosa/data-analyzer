# 编辑通道 · 同一来源的多通道计算执行计划

2027-01-01 · 第一阶段已在工作树实现，Windows 验收未完成 · 基线 main `81c6c44b`

[产品及数值合同](../specs/2027-01-01-multi-channel-derive-spec.md) · [离线 Demo](../ui-prototypes/2027-01-01-multi-channel-derive.html) · [实施与验收记录](../verify/2027-01-01-multi-channel-derive.md)

本计划只覆盖第一阶段。完成目标是同一逻辑来源内任意 2–24 路快捷计算及按引用绑定的自定义公式，包括原生多时钟、项目重算和旧版兼容。单输入表达式继续可用。跨来源选取、软件发版、提交和推送单独决定。勾选表示相应工作已落实。跨平台实窗验收仍有未验项，实际执行顺序、证据范围及限制见验收记录。

## 1. 次序、边界和成功条件

按 T0 → T1 → T2 → T3 → T4 → T5 → T6 → T7 顺序推进。先冻结现有行为，再使从配方到重放的路径可验证，最后开放 UI。每步先增加能区分错误实现的失败用例，做最小改动后运行所列用例。共享验证放在 T7 做一次，未变化的用例复用结果。路径均相对仓库根目录，下文模块路径省略 `mf4_analyzer/`。

| 阶段 | 输出与依赖 | 对应 Spec |
|---|---|---|
| T0 | 现状基线、固定输入和兼容判据 | A1、A2、A6 |
| T1 | 变量绑定、表达式、快捷展开、纯数值合同 | S2、S4，A2–A5 |
| T2 | 可逆编解码和按代际追踪的依赖 | S6，A4、A9 |
| T3 | N 路共享准备、对齐和资源预检 | S4–S5，A5–A7、A11 |
| T4 | 编辑日志重放、工程格式与保存保护 | S6，A9–A11 |
| T5 | 三栏交互、检查和提交 | S1–S3，A1–A4、A8、A12 |
| T6 | 联通主窗口、下游与用户说明 | A8–A12 |
| T7 | 针对性回归、实机检查与交付记录 | A1–A12 |

## 2. 分步实施清单

### T0 · 建立可重复的起点

- [x] 记录分支、HEAD、工作树范围，复核 `ui/project_io.py` 当前最高 schema、`_payload_schema` 和交互保存入口。若 v12 已占用，统一更新提案、版本判断、样例和测试，不能复用冲突编号。阅读与表达式安全、原生多钟相关的项目经验。
- [x] 以现有 tests/ui/test_channel_editor_expression.py 和 tests/ui/test_channel_editor_recipes.py 的离屏夹具复现，三列输入直接写 A+B+C 目前报未知 C，分步暂存可重用。比较 Spec A2 的手算值、旧两步结果与新单条结果。不得用两步重采样结果当多钟期望值。
- [x] 固定两个老路径。快捷除法以 [1,4] ÷ [0,2] 得 [0,2]，自定义 A/B 得 [NaN,2]。保留旧 `mean(A)` 广播、重复绑定、原始 A/B 配方 round-trip 和双时钟 v1 的最快平手、相位、缺口和重放结果。
- [x] 准备少量合成表格与 `tests/_helpers/mf4_factory.py` 原生分组数据，含同名不同来源、A/B 同轴 C 异轴、三时钟不规则段、派生再引用。使用临时目录和隔离 QSettings，不写用户工程。记录与本任务有关的既有失败。

基线仅跑受影响用例。T0 结束后能够分别复现限制和现有成功路径，并能描述新增测试为何失败。

### T1 · 变量与数学规则

- [x] 在 `signal/expression.py` 集中提供可用别名、规范化和引用提取。保留 `evaluate`、`referenced_names`、`check_channel_expression` 原调用方式。由检查器遍历已引用的合法变量并报告缺项，继续使用现有受限语法树、函数元数和检查结果对象。不要按子串替换变量。
- [x] 在 `signal/channel_recipe.py` 一处生成快捷展开式，UI 显示和保存取同一个结果。使用有序变量，不按最高字母推算数量。A、B、D 的平均应为 (A+B+D)/3。保留原六项两路运算的 `ChannelMath` 路径。新多路数学复用已有求值器，禁止增加第二个运行时解释器。
- [x] 对新配方实现一维、长度、实数、布尔、精确整数、空轴、单点、标量广播、无效掩码、部分和全部失效规则。用实际引用确定输入和统计，区分旧 A/B 分支。只读输入快照，不能就地改源。24 路快捷展开应在已有表达式复杂度限制内。
- [x] 在 tests/signal/test_expression_check.py、tests/signal/test_expression.py、tests/signal/test_channel_recipe.py 覆盖 A2–A5。含大小写、保留名、条件表达式、跳号别名、未引用的错长通道、mean 与逐点平均、max/min、幂及参数误用，保留 `test_numpy_out_argument_is_not_an_expression_feature`。

退出条件为数学期望来自手算向量，不能只比两条共用算法的路径。旧求值 API 与旧除零行为均通过。

### T2 · 配方和日志依赖

- [x] 扩展 `signal/channel_recipe.py` 的 DeriveEntry 及其工厂、inputs、summary、to_dict、derive_from_dict、evaluate_derive。以不可变有序绑定和新 alignment 描述新类型，保留旧构造器参数与 CrossClockIntent v1。为公共轴、原生源、上游派生各做一份小型 JSON 往返夹具。无效绑定、未知字段、版本、重复别名、错轴、缺方法均明确拒绝。
- [x] 以实际引用选择旧/新配方。单独使用 D 也要保留 D。测试额外空行不会抬高版本、只写 D 能正确重放。新类型不依赖 UI 的模式序号或界面字符串，使用 `unit` 记录最终单位。
- [x] 在 `io/channel_edit_log.py` 检查 record_remove、_blocked_by_remaining、_used_after、fold_entries 及两条 replay 路径。验证 C 或 D 是唯一上游时保留其定义，删除未用结果可折叠，删除后同名重建按当前代际解析。断开上游、仅同名原始列存在时不得误接。
- [x] 在 tests/test_channel_edit_log.py 增加混合旧新配方、重复引用、删除折叠和错误传播测试。核实 `tests/test_signal_no_gui_import.py`，确保纯数值层无 Qt/IO 反向依赖。

### T3 · 共享准备和多时钟对齐

- [x] 从 `io/channel_edit_log.py` 的 read_derive_input、_native_series、prepare_native_cross_clock、evaluate_native_channel 提取新类型需要的共同准备入口。输入是已确认来源、不可变配方、表格与独立轴暂存记录，输出是目标时间、按别名索引的只读数组、段、采样事实、修订及诊断。检查、创建、重放不能各写一份选轴算法。旧入口保留兼容。
- [x] 先走实际引用的直接计算分支。原生逐路查 token、来源修订、表示、axis 和真实时间，公共轴带时间平移逐点比较。单独覆盖长度相同而相位不同、临时派生、上游多段、整数不精确、单位不明，禁止默认猜时钟或补值。
- [x] 在 `io/native_derive_alignment.py` 复用 _valid_runs、_take_values、_fixed_bounds，新增多路交集迭代与计划。扫描最早结束的全部段，一次选轴，先计数再分配。对同钟多路分别保留有效性和方法。保持旧 align_cross_clock 签名和旧结果，不能通过多次两路配对实现。
- [x] 资源预检以真实 dtype、输入数、切段和目标点数计费，明确当前/等待任务与暂存结果占用。用极小测试预算和分配哨兵证明拒绝发生在大复制/分配之前。检查无法前进的步长、计数溢出、全无点、多个区间、重复/回退及掩码。保留旧预算保护。
- [x] 用 tests/test_channel_edit_log.py 以及 tests/test_multi_derive_alignment.py 验证 A6 的四种精确结果。加入三路起止错开、多变量共用同一路但方法不同、固定相位穿越缺口、段内无目标时刻、含缺口 cumsum、最快平手和 24 路。逐项比较 time、values、validity、segments、sampling，确认轴、单位和派生 revision 可重建。重新运行原双路对齐样例和 tests/test_native_import_boundaries.py。

### T4 · 工程读写、身份和降级保护

- [x] 在 `io/channel_edit_log.py` 的 replay、_replay_native、rebase_moved_edits 验证外层来源和每一路绑定，覆盖仅搬家后的嵌套身份重建。派生链按当代上游修订解析，不能全局替换同名字符串。仅成功项进入日志，错误包含变量、输出和原因。沿用 `ui/project_source_match.py` 已有来源核验。
- [x] 在 `ui/project_io.py` 增加内容触发的工程格式分支，优先级高于时间对齐 v11。对齐 SUPPORTED_SCHEMA_VERSIONS、project_document_to_payload、读入校验和 _upgrade_formula。严格区分工程 schema、分析 View 内部 schema 与配方 version。项目不含新配方时维持原内容策略，不能简单提高默认写版本。
- [x] 在 `ui/main_window/_project_io_mixin.py` 检查 _project_save_target_after_format_check、_confirm_multi_output_project_save、_assemble_project_document、_replay_saved_channel_edits。新增 v12 保存保护共用内容判断，不重复弹 v9/v10 警告。验证取消不写盘、另存保留原件、程序化保存不弹窗、重存不重复提示、脏状态与落盘一致。不得改写历史 fixture。
- [x] 先跑 tests/test_project_io.py、tests/ui/test_mf4_native_project_migration.py、tests/ui/test_frf_output_sources.py 中的格式相关用例。同步更新最高版本精确断言并加入新旧读取器测试。扩展 tests/ui/test_project_session.py 的真实保存/打开入口，覆盖 A9–A11、工程中同时存在时间对齐/表格布局/多输出、移动后仍可重算和内容变动时安全跳过。保留 v1–11 读取覆盖及 tests/ui/test_legacy_project_samples.py 的既有工程样本检查。

退出条件为旧读器显式拒绝新工程，旧工程无新操作时不升级，新工程重开逐样点一致且无运行态写入。完成此步前不开放产品入口。

### T5 · 编辑器与后台检查

- [x] `ui/dialogs/channel_editor.py` 负责当前来源、动态行和草稿。保留 combo_a、combo_b 和原六项顺序、CUSTOM_OP_INDEX 兼容入口。新行沿用 SearchableComboBox。让 _populate_channels、_register_new、_drop_combo_names、_on_file_changed、reject 和 hideEvent 对完整行集生效。验证新增、滚动、跳号、重填、重复绑定、删源、确认和取消。
- [x] 按 S1–S2 把中栏改为多通道，加入单位和快捷展开式。切换模式保留手写草稿，禁用不适用的二元快捷，错误提示带变量。检查 `ui_kit/resources/qss/dialogs/channel_editor.qss` 和实际几何，按需调整局部样式，沿用现有颜色和高度。单通道及导出删除仍独立操作。
- [x] 沿用现有设置弹窗和双路兼容入口，多路用按变量列出的方法选择器，避免枚举 2 的 N 次方个组合。_sync_cross_clock_options 按引用集合决定显示，_edit_alignment 支持整组取消。新增/替换/删掉指定钟时测试方法与目标轴是否仍有效。
- [x] 扩展 _expression_context、_start_expression_check、_expression_check_finished 和 `ui/dialogs/_expression_check.py`。构建不可变请求、分离计算指纹和输出标签，保留单运行与最新待处理。确保在 GUI 线程读取组件，后台只计算持有的快照。源或设置变化使旧令牌失效。隐藏/退出销毁后不得发回旧结果。创建完成只登记一次，复用已有暂存和 applied 信号。避免新增 MainWindow 跨文件状态。
- [x] 扩展 tests/ui/test_channel_editor_expression.py、test_channel_expression_check.py、test_channel_editor_recipes.py、test_channel_editor_create_labels.py（同目录）。用受控任务完成顺序验证迟到检查、迟到创建、连点、切换、取消、单位手改及未完成时确定。分别覆盖小数据同步和超过 INLINE_SAMPLES 的异步路径，不依赖 sleep。

### T6 · 主窗口和用户说明

- [x] 从 ChannelEditorDrawer.applied 跟到 `ui/main_window/window.py` 的 _apply_channel_edits。优先复用已有统一缓存失效、更新导航和按来源重放。确认新结果能画图、供分析选取、被继续引用，在右栏导出时使用正确的独立时间轴和单位。WWT 的轴限制保持现状。单独验证取消无影响、跨组同名不误选、关闭另一个来源不污染当前结果。
- [x] 复用 tests/ui/test_channel_editor_export.py、tests/ui/test_native_derived_followup.py 和新增的编辑器到工程往返测试。只在引入新操作类别或 View 字段时，先更新 [稳定性合同第 5 节](../specs/2026-12-22-stability-consolidation-spec.md) 的操作表。此次预期沿用已有编辑事务，不新增 View 字段。
- [x] 更新 `ui/expression_help.py`、`ui/hints.py`、`ui/quickref.py`、`startup_visual_contract.py` 中现行入口说明及主帮助的操作说明。同步 [用户指南](../user-guide/user-guide.html) 与 [通道指南](../user-guide/channel-axis-order-guide.html) 中相关段落。列出跳号、均值区别、对齐、单位、工程兼容，保留历史更新记录。验证 tests/ui/test_expression_help_popup.py、test_quickref.py、test_hint_nudges.py 等实际受影响条目。

### T7 · 集成验收与停线

实施时在仓库根目录执行。以下是按失败类型组合的示例，先前已通过且输入未变的组无需重复。新增测试文件创建后才运行对应命令。

```bash
export TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=.
.venv/bin/python -m pytest -q tests/signal/test_expression.py tests/signal/test_expression_check.py tests/signal/test_channel_recipe.py
.venv/bin/python -m pytest -q tests/test_multi_derive_alignment.py tests/test_channel_edit_log.py tests/test_signal_no_gui_import.py tests/test_native_import_boundaries.py
.venv/bin/python -m pytest -q tests/ui/test_channel_editor_expression.py tests/ui/test_channel_expression_check.py tests/ui/test_channel_editor_recipes.py tests/ui/test_channel_editor_create_labels.py tests/ui/test_channel_editor_export.py tests/ui/test_native_derived_followup.py tests/ui/test_multi_channel_editor.py
.venv/bin/python -m pytest -q tests/test_project_io.py tests/ui/test_mf4_native_project_migration.py tests/ui/test_legacy_project_samples.py tests/ui/test_project_session.py -k 'schema or derive or channel_edit or multi_expression or format or old_project'
.venv/bin/python -m pytest -q tests/ui/test_multisource_operations.py
.venv/bin/python -m pytest -q tests/ui/test_import_boundaries.py tests/ui/test_main_window_state_ownership.py tests/ui/test_no_lambda_signal_connections.py tests/ui_kit/test_qss_border_shorthand.py tests/ui_kit/test_radius_scale.py tests/ui_kit/test_type_scale.py tests/test_broad_except_ratchet.py
git diff --check
```

- [x] 核对筛选确实收集了新增例和旧工程样本。运行 T4、T6 指定的补充检查。若新增打包模块或信号依赖，增加 tests/test_packaging_imports.py 等相应边界检查。无关全量测试不作默认门槛。
- [ ] 真实 macOS Cocoa 主窗口触发通道树按钮，逐个执行 A1、A2、A6、A8、A10、A12。记录不同尺寸的控件矩形、滚动末行、提示框角像素、弹窗取消、图上断点、对齐后导出时间和实际重开值。另用 Windows 100%/150% 检查裁切与输入法。源码运行、前台和 Full/Lite 冻结包证据分别记录，未运行写明原因。
- [x] 以同一合成数据量对比两路旧基线与新入口，再测 4/12/24 路的耗时和峰值内存，验证小预算拒绝、无额外全表读取、UI 可取消。对可用的实际原生 MF4 补一次只读对照，记录采样事实与验证边界。缺少数据时明确未验证，不能用合成数据替代结论。
- [x] 在实施当日的 docs/analyzer/verify/ 下记录 A1–A12 逐项结果、命令、平台、HEAD、改动范围与未验项。截图、临时工程和本地测量路径仅留 .state/。核对 lesson 状态、文件范围、链接和空白，禁止顺带发布版本。

遇到源数据被写、同名串源、静默丢配方、跨缺口补值、检查与重放不一致、未确认便落盘或版本误降，立即停止开放入口，回到对应阶段加失败用例。回退仅撤本次对应变更。含新配方的工程须保留原件，不能删字段伪装成旧版本。
