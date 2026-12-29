# 时域两点对齐实施计划

2026-12-29 · 基线 `main@7a599a8f`（v8.7.3）· 状态：已实施，`d8278a81`

规格：[2026-12-29-time-two-point-align-spec.md](../specs/2026-12-29-time-two-point-align-spec.md)。本文只写怎么做，规则以规格为准。文中 § 指规格章节。行号会变，按函数名找。

## 1. 顺序

| 阶段 | 任务 | 做完能用什么 |
|---|---|---|
| 一、右侧栏 | T1 | 时间和滤波分成两张卡片，可单独交付 |
| 二、数据 | T2 → T3 → T4 | 代码里设好平移量，图、读数、统计、保存都正确。还没有界面 |
| 三、操作 | T5 → T6 | 点两下就能对齐 |
| 四、收尾 | T7 → T8 → T9 | 其他功能的边界、说明、验收 |

T1 和 T2 互不依赖，可以同时做。其余按顺序做，因为 T3、T4、T6、T7 都要改 `window.py`。

先做完第二阶段再做界面。这个功能最容易出的错是“图对了，读数或统计还是旧时间”，先用用例把数据钉住，再接操作。

## 2. 开工前

- 先 `git status` 对账。写本文时，View 模板相关的 11 个文件有别的会话的未提交改动，其中 `ui/hints.py`、`ui/quickref.py`、`docs/analyzer/user-guide/user-guide.html` 在 T8 要改。等它们落地再动，不吸收、不回退。
- 确认工程版本号 11 还没被占用（`project_io.SUPPORTED_SCHEMA_VERSIONS`）。被占用就顺延，并改规格 §7.2。
- 先读这几条经验：`codex-viewstate-composite-key-tables-stay-in-sync`、`readback-hides-missing-view-write`、`time-view-ownership-follows-object`、`programmatic-view-projection-is-not-user-intent`、`view-deferred-follow-bound-to-origin`、`ultraview-time-capture-ink-and-stable-digest`。

用例命令统一如下。没写目录的用例都在 `tests/ui/` 下。

```bash
TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest <文件> -q
```

**不跑全量。** 每个任务只跑列出的用例，加上 `scripts/select_test_gate.py --files <改动文件>` 选出的边界护栏。全量只在合并或发版验收时由一个协调者跑一次。

## T0 改前基线

不改代码。跑下面的用例，记下已有的红：

`tests/ui/test_inspector.py` · `test_time_filter_panel.py` · `test_time_plot_data.py` · `test_time_curve_bindings.py` · `test_time_filter_overlay.py` · `test_time_range_consumers.py` · `test_time_overview_linkage.py` · `test_time_overview_sources.py` · `test_view_state.py` · `test_time_view_capture_gate.py` · `test_main_window_state_ownership.py` · `test_project_session.py` · `tests/test_project_io.py`

另外在真机记两个数，供 T9 对比：两份 50 万点数据叠加时，单次重画的耗时，以及隐藏再显示一条曲线的耗时。

## T1 拆右侧栏

规则：§4.1。本任务不加「对齐」的内容，只留好位置。

- `inspector_sections/persistent_top.py`：
  - `timeRangeFilterCard` 改名 `timeRangeCard`，去掉“时间范围与滤波”标题。在时域页，时间范围那一行的标签按小节标题的样式显示；嵌入分析页时仍是“分析时间:”。改 `set_range_group_embedded`。
  - 新增 `timeFilterCard`，提供 `filter_card_layout()`。
- `inspector.py`：`FilterPanel` 挂到新卡片。`_place_range_group_for_mode` 现在靠滤波面板的位置决定插在哪（`target_layout.indexOf(self.filter_panel)`），拆开后会得到 −1，改为固定插在卡片最前。
- `_fit_range_group` 的标签列宽和 Tab 顺序改为跨两张卡片计算。`_range_filter_card` 的引用一并核对。
- `ui_kit/resources/qss/inspector/panel.qss`：新卡片沿用同一套规则。

用例：改 `test_inspector.py` 里按旧卡片名写的断言。新增：

- 时域页两张卡片，滤波不在时间卡片里。
- 切到四个分析页再切回来，时间范围仍在卡片最前，滤波开关状态不变。
- 右侧栏在最窄宽度下没有横向滚动。

跑：`test_inspector.py` · `test_time_filter_panel.py` · `test_inspector_time_range_rows.py` · `test_inspector_first_show_layout.py` · `test_inspector_width_cap.py` · `test_analysis_range_layout.py` · `test_time_range_segment_control.py` · `test_frf_time_range_surface.py`

## T2 模型、保存和恢复

规则：§3、§6.10、§7.1、§7.2。

新建 `ui/time_alignment.py`，不依赖 Qt。只放纯函数：

| 函数 | 作用 |
|---|---|
| `normalize_alignment(raw)` | 校验、去掉 0 和非有限值，全空返回 `{}` |
| `shifts_for(state, files)` | 每个来源的平移量，按物理文件补齐 |
| `with_shift(state, files, fid, value)` | 返回新的对齐内容，同一物理文件的来源写相同的值 |
| `drop_sources(state, removed)` | 移除文件；移除基准时换新基准，并返回共同的移动量 |
| `remap_alignment(raw, fid_map)` | 恢复工程时换文件 ID |
| `move_remarks(remarks, deltas)` | 按来源移动备注 |

接入：

- `ViewState` 末尾加字段。`to_dict` 在空时不写这个键，`from_dict` 走 `normalize_alignment`。
- 三处一起改，漏一处就会丢数据：`project_io.remap_view_fids`、`_channel_scope_mixin._filter_time_view_state_for_removed_fids`、`from_dict`。
- `project_io._payload_schema`：有平移量时返回 11，放在最前面判断。
- `time_reveal.TimePicture._intent` 加上这个字段，否则并排图会误用移动前的画面。
- `capture_view` 和 `capture_controls_into` **不碰**这个字段。

用例：新建 `tests/ui/test_time_alignment.py`

- 保存、重开后平移量和基准不变，文件 ID 换过也对。
- 没有对齐的工程，保存内容和版本号与改前逐字节相同。
- 表格文件的工程存成 11 后重开，数据和采样策略不变。版本 6 以上会走另一条恢复路径，要专门验证。
- 移除移动过的文件、移除基准、只剩一份，三种结果符合 §6.10。横坐标是时间和是通道各验一次。
- WWT 拆出的来源先后加入，平移量相同。
- 损坏的内容当作没有对齐，并有提示。
- 复制 View 后，改副本不影响原 View。

跑：新文件 · `test_view_state.py` · `test_view_state_isolation.py` · `test_view_channel_scope.py` · `test_project_session.py` · `test_project_restore.py` · `tests/test_project_io.py` · `test_time_view_capture_gate.py` · `test_view_template_store.py`

## T3 构图

规则：§7.3。

- 从 `channel_edit_log._shift_time` 抽出平移和精度检查，放进 `io/signal_access.py`，例如 `shifted_clock(time, delta)`，精度不够时返回 `None`。`_shift_time` 改用它，报错不变。
- `time_plot_data.build_time_plot_data` 加 `time_shifts=None`：
  - 在循环开头算一次 `source_range`，范围筛选和滤波的 `requested_range` 都用它。
  - 通道横坐标的单位投票那一段也按来源换算范围。
  - 时间横坐标时，只把画图的 X 换成平移后的时钟。
- `time_curve_bindings`：加一个函数，用平移后的时钟重建 `NativeQuery`，平移量进 `revision`。`build_native_display_binding` 收到的查询和 `display_x` 必须来自同一条时钟。
- 平移后的时钟放进一个小缓存，键为来源时钟和平移量，每个来源只留最近一条。文件关闭或对齐清空时释放。
- `window._build_time_plot_data` 按 `view_idx` 从 View 取平移量传入，不读控件。
- `window._plot_time_on_canvas`：平移量按画布记录，变化时调用 `canvas.invalidate_envelope_cache(...)`，并加入 `render_context_key`。做法照 `_last_filter_state_by_canvas`。
- `window._time_axis_label` 加 §4.3 的说明文字。

用例：扩充 `test_time_plot_data.py`，另在 `test_time_alignment.py` 里用真实画布验证

- Y 和滤波后的 Y 与不平移时逐位相同，X 恰好差平移量。
- 指定范围的边界正好落在采样点上，时间取 0.1 这类不能精确表示的数，滤波不被拒绝。
- 表格、原采样率 MF4、带失效段的 MF4、不等间隔时钟各一份。
- 平移后，单游标、双游标、固定读数的值等于平移后的曲线。连续改两次平移量，读数不停在旧值上。
- 隐藏再显示一条曲线，不退回整图重建。
- 不传平移量时，返回的数组仍是原来的对象，没有复制。

跑：`time_plot_data` 这条选测路由的全部用例 · `test_time_alignment.py` · `test_cursor_sampling.py` · `test_pinned_cursor_facts.py` · `tests/test_channel_edit_log.py` · `test_channel_editor_recipes.py`

## T4 范围、统计、缩略图、导出

规则：§6.1、§6.3、§6.4、§6.6。

| 位置 | 改法 |
|---|---|
| `window._build_time_statistics` 及两个子函数 | 范围减去该来源的平移量 |
| `window._do_export_excel`、`_do_export_wwt`、`_load_native_export_series` | 同上。写出的时间列不变 |
| `plot_risk.estimate_time_overlay_risk` | 同上，否则点数估算不准 |
| `window._time_data_extent`、`_update_time_source_range_limits` | 把焦点 View 平移后的范围并进输入框上下限，允许负数 |
| `time_overview_coordinator._extent_of`、`_curve` | 只在 `mode == "time"` 时加平移量，并写进曲线缓存的 `token` |
| `pg_canvas/cursor._time_single_cursor_row` | “原始时间”一项减去平移量。平移量经曲线的 `meta` 传给画布 |

用例：扩充 `test_time_range_consumers.py`、`test_time_overview_linkage.py`

- 图上、统计、Excel、WWT 取到的是同一批采样点。
- 左移后，起止时间能显示和输入负数，缩略图能拖到负时间。
- 同一条曲线在时域页的缩略图是平移后的，切到频谱页是原始的，来回切三次都对。
- “原始时间”显示文件里的时间。

跑：上面两个 · `test_time_overview_sources.py` · `test_time_range_deferred_plot.py` · `test_inspector_time_range_rows.py` · `test_time_plot_axis_consistency.py`

## T5 图上选点

规则：§4.3、§5.1、§5.3。

新建 `ui/pg_canvas/align_pick.py`。它只管图上的事：选点、画竖线圆圈和连线、画淡影、发信号。它不知道 View，也不算平移量。

```python
picked = pyqtSignal(object)     # (来源, 时间, 值, 采样间隔)
hovered = pyqtSignal(object)    # 同上；没有命中时为 None
```

- 事件接在 `canvas.eventFilter` 最前面，没启用时直接放行。按下到松开移动不超过 4 px 才算单击，否则交给平移。
- 选点用 `hover_sampling` 里的曲线收集和 `SampleBudget`，不另写一套查找。和悬停读数有三处不同：不吸附峰值；可以限定来源；保持值曲线要用它真正的采样点（悬停读数会跳过这种曲线）。
- 覆盖层对鼠标透明，在 `on_plot_layout_settled` 里定位，不用 0 ms 计时器决定位置。
- 淡影在开始移动时记下，缩放停稳后重算一次包络。它不进 `_channel_lines`，这样自动缩放、读数和悬停都不会碰到它。
- 加进画布的协作者要符合 `test_pg_canvas_backref_invariants.py`，状态留在自己身上，不写穿到宿主。

用例：新建 `tests/ui/test_align_pick.py`

- 真实的按下、移动、松开事件：单击得到点，拖动只平移，滚轮只缩放。
- 分屏、叠加、多条纵轴、鼠标在空白处。
- 只显示滤波后曲线时，得到滤波后的值。
- 启用期间，游标、备注、框选、双击不响应；停用后恢复原来的状态。
- 淡影不改变 Home 的范围和统计。

跑：新文件 · `test_pg_canvas_backref_invariants.py` · `test_curve_hover_remark.py` · `test_pinned_cursor_interaction.py` · `test_canvas_contract.py` · `test_pg_timedomain_canvas.py`

## T6 面板和流程

规则：§4.2、§5。

- 新建 `inspector_sections/time_align.py`：`TimeAlignPanel`，只显示状态、发出用户意图。按钮、输入框用现有控件（`CompactDoubleSpinBox`、现有的主次按钮样式），不新增一套。
- 新建 `main_window/time_align_coordinator.py`：`TimeAlignCoordinator(QObject)`，持有这一次对齐的全部状态，不给 `MainWindow` 加散的属性，不扩 `window.py`。
  - 记住的是 View 对象，不是序号或 ID。
  - 开始时存一份平移量和备注。每次修改都从这份原始备注算新位置，不在上次结果上累加，避免误差积累。
  - 修改：算新值 → 写 View → 合并到一轮事件重画一次 → 更新面板和文件卡。
  - 合并用的计时器执行前，先核对 View 和画布仍是发起时的那个。
  - §5.4 的各种结束方式走同一个函数。
  - 撤销用 `window.toast(..., actions=(("撤销", ...),))`。
- `file_navigator.py`：文件行加一个标签，由外部推送文字，文件行不持有 View。标签带辅助名称。
- 面板的显示从 View 投影，投影不发出编辑信号。

用例：新建 `tests/ui/test_time_align_flow.py`，用真实 `MainWindow`，窗口交给 `qtbot`

- 点两下、微调、完成、撤销。先点基准和先点另一份，结果相同。
- 三份文件：依次移动两份；第 1 点点了非基准，第 2 点只能选基准。
- 取消后，`ViewState.to_dict()` 和开始前完全相同，备注也是。
- §5.4 每一行各一条，包括并排时切到另一侧。
- §4.2 五种不可用的原因。
- Esc、← →、Shift。焦点在输入框时方向键不移动曲线。
- 空白、非数字、精度不够的输入。
- 对齐一个 View 后，其他 View 和四个分析页的保存内容不变。
- 过期的撤销不覆盖后来的改动。

跑：新文件 · `test_inspector.py` · `test_time_view_ownership.py` · `test_main_window_state_ownership.py` · `test_no_lambda_signal_connections.py` · `tests/test_broad_except_ratchet.py` · `test_file_navigator.py`

## T7 其他功能的边界

规则：§6.7–§6.9。

- `ultraview_capture_coordinator`：时域内容里加上平移量，**只在不为空时加**，做法同 `subplot_position`。这样已有预览不会全部失效。
- `_frf_mixin._time_view_has_frf_signature`：有对齐的 View 返回 `False`。
- 从时域带入批处理时，有对齐又有指定范围，就给出 §6.7 的提示。批处理代码不改。
- View 模板：不改代码，补用例确认套用、撤销、另存都不碰平移量；套用后又对齐过，模板的撤销会拒绝。
- `tests/ui/test_multisource_operations.py`：加入“对齐”和“清除对齐”两种操作，并把 View 的新字段纳入核对。同时在 `2026-12-22-stability-consolidation-spec.md` §5 的表里加一行：

  | 操作 | 可以变 | 必须不变 |
  |---|---|---|
  | 对齐、撤销或清除对齐 | 焦点时域 View 的平移量、随它移动的备注和图 | 其他 View、所有分析页、来源数据 |

跑：`test_ultraview_capture.py` · `test_ultraview_capture_facts.py` · `test_frf_section_reveal.py` · `test_view_template_apply.py` · `test_multisource_operations.py`（默认种子）· `test_time_view_random_operations.py`

## T8 说明和选测路由

- `scripts/test_gate_routes.json`：新增一条 `time_alignment`，把 `ui/time_alignment.py`、`align_pick.py`、`time_align.py`、`time_align_coordinator.py` 指到三个新用例文件。跑 `tests/test_test_gate_selection.py`。
- 用 `/update-hints` 更新滚动提示和操作速查。
- 帮助里“时间范围与滤波”出现三处，T1 之后就不对了：`help/TraceLab-使用说明.html`、`help/time-domain-guide.html`、`docs/analyzer/user-guide/user-guide.html`。改名，并加一小节两点对齐。截图用 `tools/` 的脚本重拍。
- `CLAUDE.md` 的工程版本列表加上 11。`AGENTS.md` 没有这份列表，不用改。
- 遇到可复用的坑，按模板写进 `docs/lessons-learned/`。
- 版本号不在这里升。

跑：`tests/test_help_content.py` · `test_hints.py` · `test_quickref.py` · `test_quickref_panel.py` · `tests/test_test_gate_selection.py`

## T9 验收

1. 逐条核对规格 §9，写明每条的证据。
2. 新建 `scripts/probe_time_align.py`，在 macOS 真机上用合成数据走完整流程并截图。明暗两套主题，单文件、两份、三份各一次，和原型对照。五个页的右侧栏各截一张。
3. 重测 T0 的两个耗时，再测连续按 ← → 时的单次重画。跑 `scripts/benchmark_timedomain_interaction.py --assert-standards`，不放宽上限。
4. 用用户的真实录制试一次。合成数据的边沿很干净，真实信号上好不好点要看实际效果。
5. 随机操作用例跑满 40 个种子，只跑时域分区。
6. Windows 打包版走一遍。没有条件时写明“Windows 未验证”。

验收前后各记一次 `HEAD` 和未提交的文件。

## 3. 最可能出错的地方

| 位置 | 会怎样 | 哪条用例能抓到 |
|---|---|---|
| 范围和滤波用了两种算法 | 边界差一个点，滤波曲线消失 | T3 边界用例 |
| 原采样率曲线只改了画图的 X | 图移了，游标还是旧读数 | T3 游标用例 |
| 平移量没进缓存键 | 第二次移动后，图或读数停在第一次 | T3 连续改两次 |
| 恢复工程没换文件 ID | 重开后对齐丢失 | T2 往返用例 |
| 缩略图在分析页也加了平移量 | 频谱选的时间段偏了 | T4 来回切页 |
| 用序号找 View | 重排标签后改错 View | T6 归属用例、T7 随机操作 |

## 4. 提交

- 每个任务一个提交，只加自己的文件。
- T1 可以先单独合并。T2 到 T6 一起合并：只有数据没有界面，或只有界面没有保存，都不应该给用户。
- 是否提交和推送由用户决定。
