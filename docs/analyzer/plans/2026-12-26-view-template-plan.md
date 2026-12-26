# 时域 View 模板实施计划

2026-12-26 · 基线 `main@91fdce4c` · 状态：已按规格 §11 实现，首轮验收见 §6，复审修复见 §7

规格：[2026-12-26-view-template-spec.md](../specs/2026-12-26-view-template-spec.md)。本文只写怎么做，规则以规格为准。文中 § 指规格章节，行号以基线为准，实施时按函数名找。

## 1. 顺序

| 阶段 | 任务 | 做完能用什么 |
|---|---|---|
| 一 | T0–T7 | 存、套用、四种状态、更新、管理、导入导出 |
| 二 | T8–T9 | 套用到多个文件、打开文件自动套用 |
| 收尾 | T10–T11 | 清理旧代码、帮助、验收 |

T0 已完成。先冻结接口，然后并行开发，集成顺序为 T1 → T2/T3 → T4 → T5–T9 → T10/T11。模型负责人处理 T1/T2/T7，控件负责人处理 T5/T6 和相关样式，建图负责人处理 T3/T8/T9（含多文件窗口）。协调者持有 T4、接线、选测路由、说明和最终验收。各自只跑聚焦用例。

## 2. 开工前

- `git status` 对账。2026-12-26 时 `ui/hints.py`、`ui/quickref.py`、`ui/layout_probe.py`、`tests/ui_kit/test_qss_scope.py`、`docs/lessons-learned/INDEX.md` 有别的会话的未提交改动。先等它们落地，或只提交自己的部分，不吸收、不回退。
- 先读这几条经验：`readback-hides-missing-view-write`、`time-view-ownership-follows-object`、`programmatic-view-projection-is-not-user-intent`、`frozen-windows-defer-new-view-activation`、`view-restore-range-and-ticks-need-full-transaction`、`codex-viewstate-composite-key-tables-stay-in-sync`、`codex-channel-config-host-geometry-render`。

用例命令统一为：

```bash
TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest <文件> -q
```

不跑全量。全量只在合并或发版验收时由一个协调者跑一次。

## T0 改前基线

跑受影响的聚焦用例并记下已有的红，不跑全量：

`tests/ui/test_channel_config.py` · `test_channel_config_bar.py` · `test_channel_config_manager.py` · `test_channel_config_transfer.py` · `test_view_channel_scope.py` · `test_time_view_capture_gate.py` · `test_main_window_state_ownership.py` · `test_import_registration_contract.py`

另做两项实测，结果写回本文，决定后续做法：

1. **纵轴范围来回一次的误差。** 用 `restore_visible_ylims(…, fit_y_divisions=…)` 恢复，再读 `get_visible_ylims()`，覆盖分屏、叠加、共轴、对数轴、几种刻度密度。得到比较容差。如果误差不稳定，纵轴比较改用“套用时写入的值”作基准，先改规格 §6.5。
2. **共轴组号的形式。** 确认 `ChannelTree.merge_axis_group` 产生的组号，与 WWT 导入的组号不会和模板写入的冲突。

**T0 结果**：基线 139 passed。offscreen 画布用 0.123–56.789 经过 X/Y 恢复、刻度和 settle，分屏、叠加、共轴 × linear/log × 5/15/23 三档共 18 组，最大绝对误差 0。共轴不同范围由画布取并集。用户组为正整数字符串，WWT 为 `window-…-axis-…`，模板用独立前缀并根据排序后的成员主名生成稳定组号。

## T1 模型与存储

文件：新建 `ui/view_template.py`（数据类部分）、`ui/view_template_store.py`。

- 冻结数据类：`ViewTemplate`、`TemplateChannel`、`TemplateXAxis`、`TemplateLayout`、`KeepFlags`。未知字段放在 `extra`，写回时原样带上。滤波用 `view_state.normalize_time_filter` 规范化，不另写一份。
- 校验：名称非空、折叠后不重名；至少一个通道；同一名称只属于一个通道；开着的项目必须有内容。
- `ViewTemplateStore`：`list/get/default_id/new_draft_id/commit_snapshot`。提交是先全部校验，再一次写入，失败回滚；做法照 `ChannelSelectionConfigStore.commit_snapshot` 和 `_persist_snapshot`。
- 迁移按 §8.1。旧格式的读取函数搬到存储模块，只读。
- 容错按 §8.3。不认识或损坏的条目存在 `_opaque`，每次提交都写回。

用例：新建 `tests/ui/test_view_template_store.py`

- 旧键 v1、v2 都能读成“只管通道”，ID 和时间不变；只读取不写任何键。
- 首次保存写新键；此后旧键变化不影响新键；旧键始终逐字节不变。
- 未知字段、损坏条目、高版本条目在一次保存后仍在。
- 整体版本更高时拒绝写入。写入失败时内存和设置都恢复。
- 重名、一个名称属于两个通道、空通道、开关开着却没内容，都拒绝。
- 删除自动套用的模板后 `default_id` 清空。

护栏：`tests/ui/test_import_boundaries.py`、`tests/test_broad_except_ratchet.py`。旧文件的宽泛捕获额度是 (2, 1)，新文件争取为 0，至少不超过原额度。

## T2 投影与比较

文件：`ui/view_template.py`（纯函数部分）。

- `physical_groups(fids, files)`：分组规则与 `file_navigator.add_file` 相同，即有 `label_suffix` 的按 `filepath` 归组。导航栏也改为调用它，避免两份规则。
- `project_template(template, fids, files) -> TemplateProjection`：对上的键、每个文件的缺项、横坐标名称、滤波、排布、纵轴。§4、§6.2 全部在这里实现。
- `apply_projection(state, projection) -> ViewState` 返回独立候选副本，原对象不变。
- `compare(state, projection) -> TemplateStatus`：状态种类、不同项（项目、模板值、当前值）、缺项。
- `capture_template(state, files, keep, *, name, template_id)`、`update_from_view(template, state, files)`：§5.3、§6.4、§6.6。
- 画布纵轴键用 `[fid, fd.get_prefixed_channel(名称)]` 和加 `time_plot_data.filter_suffix` 的滤波名正向生成，再去匹配。不解析显示文字。
- 摘要文字（“低通 10 Hz”等）只在一处生成，菜单、弹出框、保存框共用。

用例：新建 `tests/ui/test_view_template_projection.py`

- 单文件、两文件、同名通道、WWT 拆分来源通道不相交、不参与的参考文件。
- 主名称优先；一个文件用主名称、另一个用也认的名称；两者都在时不重复。
- 横坐标：按 §6.2 在匹配 Y 的来源上检查，覆盖拆分文件仅兄弟来源有 X、部分来源缺 X、显式标题和别名平局；全部没有时保留原来的；固定来源的转换和拒绝。
- 滤波停用时频率不同也算一致；启用时只比较有效参数。
- 共轴：组号不同、分组相同算一致；跨文件合用一根轴；只剩一条曲线的组不算差异。
- 更新：缺的通道保留，也认的名称归原通道，没勾的去掉。
- **性质测试**：固定种子随机生成 200 组模板、View、文件，`compare(套用后, projection)` 只能是一致或缺。再套用一次，结果不变。
- 性能：4 文件 × 500 通道 × 50 模板通道。用例只防数量级退化；5 ms 目标用脚本在本机实测。

护栏：`tests/ui/test_import_boundaries.py`。

## T3 View 链接与工程文件

改动在 `ui/view_state.py`。`project_io.py`、`view_bridge.py` 已能原样保留链接，用往返和来源重映射用例验证。

- `ViewState.template_link: dict | None = None`，放在最后一个字段，保持位置参数兼容。`to_dict` 在没有链接时不输出这个键；`from_dict` 容忍缺失和格式不对。
- `is_reusable_blank_view`：有链接的不算空白。
- 不改 `_payload_schema`。
- `capture_controls_into` 不碰这个字段；`remap_view_fids` 原样带过。
- UltraView 预览摘要按字段逐个列出（`ultraview_capture_coordinator.py:1682` 附近），不会自动带上新字段，不用改，只加用例看住（§7.3）。

用例：扩充 `tests/ui/test_view_state*.py` 中现有的往返用例、`tests/test_project_io.py`、`tests/ui/test_legacy_project_samples.py`

- 没有链接时，保存内容与改前逐字节相同，版本号不变。
- 有链接时版本号仍不变；保存后重开，链接还在。
- 旧工程打开后不变脏。复制 View 带链接。
- 改链接不使 UltraView 预览过期。

同时在 `2026-12-22-stability-consolidation-spec.md` §5 的表里加一行：

| 操作 | 可以变 | 必须不变 |
|---|---|---|
| 套用、恢复模板 | 有焦点的 View | 其他所有 View、文件列表、分析页 |
| 更新、删除、导入模板 | 左下角状态 | 所有 View 的数据、控件、图面和保存内容 |

护栏：`tests/ui/test_multisource_operations.py`、`tests/ui/test_ultraview_page.py`、`tests/ui/test_time_view_ownership.py`。

## T4 套用、恢复、撤销

文件：新建 `ui/main_window/view_template_coordinator.py`；改 `_channel_scope_mixin.py`、`window.py`、`_view_mixin.py`、`_project_io_mixin.py`。

- 协调器持有存储、撤销记录、刷新计时器。窗口只有一个引用。
- `apply(template_id)` 按 §6.1 的步骤。用现有 `_snapshot_focused_view_readonly`，收紧 `test_time_view_capture_gate.py`，不在确认前改原对象。模态框返回复核目标和输入，增加换焦点、复用 ID 和取消测试。
- 风险估算传目标状态的模式和滤波：`_estimate_current_time_overlay_risk(mode, rows, time_filter=目标滤波)`，不能用屏幕上旧的滤波。
- 横坐标变化时要作废的缓存，从 `window.apply_time_xaxis_spec` 抽成一个函数，两处共用。
- 写入后直接 `_replot_canvas_for_view(idx, canvas, preserve_xlim=False)`。横坐标未变时快照已带当前缩放，改变时投影清空范围。由恢复事务结算一次，避免再次恢复。不要发  `navigator.channels_changed.emit()`。那个信号会触发 `_ch_changed` 再读一次控件，用旧控件覆盖刚写入的横坐标和滤波。概览条原来靠这个信号刷新（`time_overview_coordinator.py:76`），改为显式调用它的 `schedule`。
- `restore()` 是对链接的模板再套用一次。
- 撤销按 §6.3。比较“有没有再改过”时只排除可见范围。覆盖后加备注、旧撤销回调、模板已更新、存储失败等场景。
- WWT 绑定 View 按 §7.4 转为新建 View。

状态刷新统一为 `schedule_refresh()`，合并到 0 ms，销毁和正在绘制时不执行。触发点：

| 触发 | 位置 |
|---|---|
| 勾选、共轴 | `_ch_changed`，现有调用点改名 |
| 加入、移出、关闭文件 | 来源变更后通过 `_project_view_controls`，新建时由 `_publish` 刷新 |
| 切 View、切分屏焦点、工程恢复 | `_project_view_controls` 末尾 |
| 分屏/叠加 | `_on_plot_mode_changed` |
| 横坐标 | `apply_time_xaxis_spec` |
| 滤波 | `_sync_focused_view_time_filter` |
| 图表设置 | `_on_canvas_chart_options_applied` |
| 纵轴缩放 | `_capture_canvas_ranges_for_bound_view`，仅当模板开着纵轴范围 |
| 改通道 | `_apply_channel_edits` |
| 模板保存 | 协调器自己 |

工程修改标记按模板事务验证，取消时保持原状，撤销后与工程基准重新比对。

用例：新建 `tests/ui/test_view_template_apply.py`

- 换数据：通道、横坐标、滤波、排布与模板一致，状态为“一致”，且只重画一次。
- 开关关掉的项目保持原样。没有匹配时不变、不重画、不变脏。
- 风险确认取消后，View、工程标记、控件都不变。
- 横坐标没变时保留缩放，变了时重新取范围。横坐标变化后没有旧包络。
- 撤销后 `to_dict()` 与套用前相同；之后改过设置则拒绝；View 被删、文件被关则拒绝。
- 分屏时只改有焦点的一侧。
- 触发点逐个测：改一项，下一轮事件循环后状态正确。
- 正在绘制时套用被拒绝，不会重入。

现有 `tests/ui/test_view_channel_scope.py` 的 10 条配置用例（选择、保存、套用、管理）逐条迁移，断言意图不减。`test_apply_emits_one_change_and_replots_once` 改为断言只重画一次，并写明原因。

护栏：`test_time_view_capture_gate.py`、`test_main_window_state_ownership.py`、`test_no_lambda_signal_connections.py`、`test_view_switch_reentrancy.py`（:364 按名字引用了旧方法）、`test_time_view_random_operations.py`。随机操作加入“套用、恢复、撤销”三种。

## T5 左下角、菜单、两个弹出框

文件：新建 `ui/widgets/view_template_bar.py`、`view_template_popups.py`、QSS；改 `widgets/channel_tree.py`、`file_navigator.py`。

- 栏高 28 px、与 View 栏对齐、导航栏最小宽度预算，全部沿用 `ChannelConfigBar` 的现有用例。
- 模板名按钮用 `make_menu_button(caret=True)`。菜单带搜索和两行条目，不是 QMenu，参照 `recent_open_popup.py`：popup shell、限制在屏幕内、输入法、键盘。
- 状态位只接收 `TemplateStatus` 并显示，不自己比较。
- 替代通道用现有的可搜索通道选择框。选中后先存模板，再套用通道；存失败则两者都不变。
- QSS：不用 `border:` 简写；新接管的控件类型补进子控件表；旧样式在 T10 删。
- `ui/layout_probe.py` 有旧栏的引用，同步改。

用例：新建 `tests/ui/test_view_template_bar.py`、`tests/ui/test_view_template_popups.py`

- 四种状态的文字、可点、优先级；缺和不同同时存在时弹出框两段都在。
- 点一行只套用一次；搜索、上下、回车、Esc；没有文件时禁用。
- 从 `test_channel_config_bar.py` 迁移几何、省略、缩放比例用例。
- 弹出框贴着左下角向上开，不出屏，窄导航栏下不裁切。
- 选替代：单位不同有说明；已占用的名称不出现；存失败时不变。

护栏：`tests/ui/test_menu_button_contract.py`、`tests/ui_kit/test_qss_border_shorthand.py`、`test_qss_subcontrol_coverage.py`、`test_qss_scope.py`、`test_control_style.py`、`test_combo_corner_radius.py`、`tests/ui/test_combo_popup_shell.py`。

## T6 保存框与管理窗口

文件：新建 `ui/widgets/view_template_dialogs.py`、`view_template_manager.py`。

- 管理窗口在现有 `channel_config_manager.py` 基础上改：保留左右布局、草稿、关闭确认、窗口尺寸处理；删掉批量模式、全选、清除选择。
- “用当前 View 更新”只改草稿，点“保存”才写入。窗口打开期间不改 View。
- 自动套用勾选框在 T9 完成前不显示。
- 保存后不重画，只刷新状态位。

用例：新建 `tests/ui/test_view_template_manager.py`，迁移旧管理窗口用例中仍适用的部分（草稿、放弃确认、搜索和 Esc、紧凑屏幕尺寸、复选框对齐、默认按钮、键盘长按）。新增：

- 开关、去掉也认的名称、用当前 View 更新都只进草稿。
- 保存一次只写入一次，保存前后所有 View 的 `to_dict()` 不变。
- 保存框同名时变为覆盖；横坐标固定来源加多文件时开关禁用。

按名字引用旧窗口的用例要同步：`tests/ui_kit/test_search_field.py`、`tests/ui/test_control_role_migration.py`、`tests/ui/test_standard_desktop_interactions.py`、`tests/ui/test_no_lambda_signal_connections.py`、`scripts/probe_ui_chrome.py`、`scripts/capture_qss_offscreen_baseline.py`。

## T7 导入导出

文件：新建 `ui/view_template_transfer.py`；管理窗口接入。

用例：新建 `tests/ui/test_view_template_transfer.py`

- 新格式往返一致；旧 `.tracelab-config.json` 可导入为“只管通道”。
- 保留、替换、跳过三种处理下的 ID；替换后 View 链接仍有效。
- 自动套用标记不导出。
- 过大、过多、更高版本、名称重复、数值非有限都拒绝，并给出原因。
- 文件内容不含路径、`fid` 或文件名。

## T8 套用到多个文件

文件为 `ui/main_window/view_template_creation.py`、`ui/widgets/view_template_multi.py`，由协调器接入。

- 先生成计划：每个物理文件会建、跳过、还是缺，以及剩余容量。窗口显示计划，确认时用当前数据重算一次；变了就刷新，不提交。
- 创建用 `ViewManager.append_states_atomic`，不用 `insert_states`：后者放不下时会截断。复用空白 View 时传 `replace_first` 和 `before_replace=self._imports.transfer_target`，新状态沿用原 `view_id`。
- 只激活第一个。激活遵守 `view_activation.defer_new_view_activation_after_pointer_release`。
- 撤销整批：只删还没被改过的；用过的留下并说明。原来的空白 View 要恢复。删除走现有 `delete_view`，不弹确认。

用例：新建 `tests/ui/test_view_template_multi_apply.py`

- 每个文件一个、全部叠在一个；拆分来源归为一个文件。
- 已有的跳过；放不下时一个都不建；`views_changed` 只发一次。
- 确认前关掉一个文件，计划刷新而不是报错。
- 撤销整批；其中一个改过则保留。
- 只画第一个，其余切过去时才画。

## T9 打开文件自动套用

文件：`_project_io_mixin.py`（`_import_one_steps`、`_finish_import_attachment`）、`import_coordinator.py`、`view_template_creation.py`、管理窗口勾选框、文件范围菜单的 tooltip。

- 在 `_import_one_steps` 中 `layout_owns_attachment` 之后判断。条件见 §7.1，任一不满足就走原来的加入流程。
- 传入 `replace_fids` 的替换流程不进入自动套用。
- 每个文件加载完就建，不等整批结束，第一个文件的图不变慢。同一次请求里只有第一个切过去；用户中途自己切走后，不再抢焦点。
- 目标 View 被原位替换时 `request.target` 要跟着转移，否则后面的文件会被当作目标已删除而取消。
- 不调用 `_on_source_load_finished`，它在产品代码中已无调用者，只剩测试在用。是否删除另议。

用例：新建 `tests/ui/test_view_template_auto_apply.py`

- §7.1 表格每一行一条。
- 一次打开 3 个：3 个 View，停在第一个。中途切走后焦点不变。
- 一个文件失败，其余照常。取消导入后没有多余的 View。
- WWT 接受排版、拒绝排版两种情况。
- 没设自动套用时，行为与改前相同。

护栏：`tests/ui/test_import_registration_contract.py`、`tests/ui/test_multisource_operations.py`、普通打开文件的现有 owner 用例。

打开速度：设与不设自动套用，各打开同一合成 MF4 五次，记录导入完成耗时和绘图调用。关闭时空白 View 不出图，开启后首个 View 只画一次，两组不能直接推断首图加速比。

## T10 清理与说明

- 删除 `channel_config.py`、`channel_config_transfer.py`、`channel_config_bar.py`、`channel_config_manager.py` 及对应 QSS、旧用例。保留匹配、迁移、导入导出、几何和草稿测试。原来先选配置再点应用、全局选中项和管理窗口批量删除已取消，对应断言由单击套用、按 View 比较和单项删除用例替代。
- 找漏网：`grep -rn 'channel_config\|channelConfig\|ChannelConfig' mf4_analyzer scripts tests tools --include='*.py' --include='*.qss' --include='*.json'`。保留旧键名、旧导入格式和无关的 Vector 硬件配置。另查 `ChannelSelectionConfig`、`config_bar`、控件高度、QSS 重复选择器、宽泛异常额度和测试工具。
- `scripts/test_gate_routes.json` 加 `view_template` 路由，更新引用旧文件的条目；`tests/test_test_gate_selection.py` 同步。
- 确认打包脚本没有写死旧模块名。
- 直接同步 `ui/hints.py`、`ui/quickref.py`。文字用“View 模板”，与 UltraView 的布局模板分开。
- 更新使用说明、`time-domain-guide.html`、`user-guide.html`、README。历史 changelog 不改，`tests/test_help_content.py` 钉着 v7.8 的“通道配置”条目。版本号何时升由用户定。
- 修出可复用的非显然问题时写经验条目。

用例：`tests/test_help_content.py`、`tests/ui/test_quickref.py`、提示相关用例、`tests/test_test_gate_selection.py`、`tests/ui_kit/test_qss_selector_liveness.py`。

## T11 验收

由实施者自动完成，不交给用户逐项检查。

1. **数据脚本** `scripts/probe_view_template.py`：两份通道相同的合成数据，走完规格 §12 的主流程，输出操作次数、重画次数、逐项设置比较。用合成数据，不把实际测量文件或截图放进仓库。
2. **真机截图**（Cocoa）：四种状态、菜单、两个弹出框、保存框、管理窗口、多文件窗口；明暗主题；导航栏最窄和正常宽度。改前改后用 `scripts/probe_ui_chrome.py` 对比其他界面没有变化。offscreen 截图只当草稿。
3. **旧版回退**：用新版保存模板，再用改动前的提交读同一份隔离设置，旧配置仍在且能保存。设置必须隔离，不碰本机真实偏好。
4. **按功能分组执行聚焦用例和相关护栏**。时域随机操作含 slow，跨页多来源运行默认集。单独列出未跑的慢测和平台检查。
5. Windows 打包版：新建 View 时的激活延迟、弹出框位置、125% 和 150% 缩放。没有条件就写“未验收”。
6. 合并时由协调者决定是否跑全量，按仓库规则两段串行。

## 3. 风险

| 风险 | 处理 |
|---|---|
| 控件读回覆盖刚写入的横坐标、滤波 | T4 不发 `channels_changed`；用例断言写入后与投影一致 |
| 套用后立刻显示“N 处不同” | 投影和比较共用一个函数；T2 性质测试 |
| 纵轴刻度取整造成误报 | T0 先测再定容差；默认关 |
| 旧版删掉新模板 | 新键；T11 实际回退一次 |
| 自动套用影响打开速度或抢焦点 | 只画第一个；T9 计时和切走用例 |
| 与其他会话改同一文件 | 开工前对账；`hints.py`、`quickref.py` 放到 T10 |

## 4. 回退

- 界面有问题：阶段一整体回退，旧键没动过，旧配置照常可用。新模板留在新键里，不会丢。
- 只有自动套用有问题：撤 T9。它只在用户勾选后生效，默认不影响任何人。
- 工程文件不需要处理：旧版忽略 `template_link`。

## 5. 提交

按任务隔离改动，本次保留工作区供审阅。提交、推送和升版本另行决定。

## 6. 首轮审查与执行结果

### 已处理的风险

以下位置按实施后的源码定位。前三项为规格遗漏，后两项在实现期间用测试复现。

| 级别 | 触发及影响 | 处理位置 |
|---|---|---|
| P1 | 风险确认期间切换焦点或复用 View ID，可能覆盖另一张图。稍后撤销也可能抹掉新备注 | `ui/main_window/view_template_coordinator.py:107` 复核对象、来源实例、快照和模板库，`:207` 在恢复前再校验 |
| P1 | 拆分来源中只有兄弟来源有 X，按物理文件匹配会误报一致 | `ui/view_template.py:147` 在每个命中 Y 的来源核对 X，按参与文件汇总缺项 |
| P1 | 批量确认后容量变化可能截断建图，导入同时接纳排版和默认模板可能重复加入 | `ui/main_window/view_template_creation.py:199` 重算计划，`:107` 整批发布，`ui/main_window/_project_io_mixin.py:1758` 在普通加入前分流 |
| P2 | 首次切入延迟绘制的 View，控件补写默认刻度和 X，撤销误判为用户编辑 | `ui/main_window/view_template_creation.py:128` 在创建时写入同样的默认值 |
| P2 | 共轴组按序号复用，A/B 组的对数轴会转移到 C/D 组 | `ui/view_template.py:201` 按成员主名集合生成组号，回归用例验证拆组后的轴仍保留原有比例 |

### 验收记录

各组有重叠，结果分别记录。未发布、未升版本。

- 模板及相关界面、打包导入检查为 `289 passed, 1 skipped`。其中包含 200 组固定种子的重复套用检查。缺少构建时生成的 PyInstaller spec，跳过 `tests/test_packaging_imports.py:78`。
- 多来源、导入、所有权、控件回读、激活、UltraView 和选测路由等边界检查为 `380 passed, 1 skipped, 180 deselected`。时域随机操作含慢测为 `20 passed`。未跑分析页和多来源扩展慢测，未跑全量。
- 隔离设置下完成 `91fdce4c → 新版 → 91fdce4c` 回退，旧配置仍能读写，两个旧键均保留。工程重开、分屏及撤销用例通过。
- macOS Cocoa 源码版用 `scripts/probe_view_template.py` 检查两种主题。第二份合成数据手动套用 2 次点击，自动套用 0 次，均只绘图一次。横坐标 MotorSpeed、用户标题「转速」、四阶 10 Hz 低通、原始和滤波曲线、叠加共轴均符合预期。模板栏高 28 px，检查了正常和窄宽度。
- 本机 4 × 500 通道与 50 行模板的投影和比较，三批各十次中最快的一批平均 0.508 ms。offscreen 下打开 2 万点合成 MF4，开关各五次，导入完成中位数分别为开启 423.5 ms、关闭 456.9 ms。开启时绘制一次，中位数 16.0 ms，关闭时空白页未绘制，不据此判断提速。
- 跨界面 Cocoa 对照为 **partial**。62 张同名截图中 61 张逐字节一致。通道编辑器导出区 `layout_export` 报选项不可见和间距 -480。在基线只叠加原有编辑器改动即可复现相同告警及相同截图，未改动该区域。
- Windows 实机、Full/Lite 冻结版、125% 和 150% 缩放及原生弹窗位置均未验收。延迟激活的模拟测试只覆盖逻辑。


## 7. 复审修复

首轮漏跑了主题热切换。补跑 `tests/ui_kit/test_theme_hot_switch.py` 得到 `2 failed, 2 passed`，两种主题都在亮色样式表旧摘要处失败。基线、仅模板改动及当前工作区的样式摘要互不相同。以下用例先复现再修复，各负责人只运行相关测试。

| 编号 | 责任 | 修复与验收 |
|---|---|---|
| R1 | 集成 | 用独立冷启动作为热切换样式对照，保留往返和绘图检查。跑两个主题及首次 FFT 访问 |
| R2 | 模型与控件 | 只管通道的模板可逐项录入 X、滤波、排布、Y。保留未勾选项、缺项和别名，验证保存、放弃、不可提取及重开 |
| R3 | 集成 | 选替代通道局部补共轴和量程。覆盖修改其他设置、存储失败、撤销、单次重画，用真实画布检查 |
| R4 | 模型 | 四种滤波逐项改变有效和无效频率，验证显示选项和阶数 |
| R5 | 模型与控件 | 通道增减、共轴和滤波按实际差异列出，验证多来源和狭窄弹窗，保留完整提示 |
| R6 | 存储与集成 | 旧键和新键中超限旧记录可见、可改、可重开。损坏记录保留且管理窗口提示。验证外部传输边界 |
| R7 | 存储 | 长单位本机保存及往返，外部文件超限提示字段和通道 |
| R8 | 控件 | 非对称勾选导致重新投影改变时给保存提示，对称或不相交通道不误报 |
| R9 | 模型 | 单来源固定 X 与同名通道等价，拆分来源不混淆。时间列可作 X，仍禁止作为普通 Y |
| R10 | 控件 | 管理窗口差异颜色与一致区分，带时区时间转本地，验证明暗主题 |

集成后跑模板相关测试、主题热切换及受影响的样式和架构检查。Cocoa 用合成数据验证窗口、状态和图面。保留其他会话改动，不跑全量。

### 本轮验收结果

R1–R10 已集成。沿用首轮的合成数据和隔离设置，未读取或改写用户实际模板库。

- 聚焦合跑 `430 passed, 22 warnings in 65.73s`。包括九个模板测试文件、通道范围、时域回读、主窗口状态归属、导入边界、信号连接、帮助、QSS 和主题热切换。警告来自 pyqtgraph 调用 NumPy 的弃用接口。
- R1 原失败的两个主题往返及两项首次 FFT 访问均通过。以独立进程冷启动安装的亮色样式表作逐字节对照，包含图标路径，无需把其他会话的样式变更写入固定摘要。
- R2、R6、R7 覆盖旧键和已迁到新键的旧格式。101 条配置全部可见且重开仍是 101 条，超长名称、通道名和单位完整保留。管理窗口从当前 View 逐项录入后保存、重开，原有未勾选和缺失通道不变。损坏记录的原因在首次保存前后相同，外部文件仍执行数量、长度和大小校验。
- R3 先复现替代后共轴变两轴、独立轴回到自动范围、未记录量程时覆盖手动缩放。修复后测试通过。Cocoa 明暗主题均经替代选择信号触发一次绘图，保留一根共轴并显示「一致」，撤销后回到「缺」。
- R4、R5、R8、R9、R10 验证了四类滤波有效参数，明暗主题截图可见「少了 MotorTorque」「MotorTorque 未加入共轴组」、多文件提示及差异色。单来源固定 X 比较一致，显式时间列作为 X 实际出图且显示「一致」。本机显示 UTC 04:00 为 12:00。
- 可用 `TMPDIR=/tmp PYTHONPATH=. QT_QPA_PLATFORM=cocoa TRACELAB_THEME=precision_light .venv/bin/python scripts/probe_view_template.py --out .state/view-template/review-precision_light` 重做主流程与界面核对。深色使用 `graphite` 并更换输出目录。
- 本轮未跑全量、Windows 实机或冻结版。§6 的通道编辑器导出区问题独立存在，未纳入本轮模板修改。
