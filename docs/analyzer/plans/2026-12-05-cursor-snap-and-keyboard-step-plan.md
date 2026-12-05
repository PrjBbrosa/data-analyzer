# 单游标吸附原始点位 + 键盘步进 Plan

日期：2026-12-05。基线：`main@c3955f4e`，加上工作区里未提交的「单游标测量点空心圆」改动（`ui/pg_canvas/cursor.py`、`ui/quickref.py`、`tests/ui/test_pg_timedomain_canvas.py`）。

上游合同：[2026-12-04 原生采样点与游标读数 Spec](../specs/2026-12-04-native-sample-points-and-cursor-readout-spec.md)。本 plan 做的是它 §5.2「吸附」的推广，以及 §9 留下的「逐记录步进」后续项。该 Spec 是历史文档，不改；本 plan 的「合同」一节就是这次的设计依据。

## 0. 需求

1. **吸附**：单游标悬停时，竖线落在**原始点位**上，不停在两个点之间。现在只有原生采样（多采样率 MF4）会吸附；MF4 共轴与普通文件不吸附。
2. **键盘**：←/→ 移动单游标，↑/↓ 调整移动步长。

## 1. 待确认的决策

下面每项都写了推荐做法，按推荐做法执行时不需要再问。

| # | 问题 | 推荐 | 备选 |
| --- | --- | --- | --- |
| D1 | 吸附要不要开关 | **常开**，与原生模式一致。数据很密时，最近的原始点在一个像素以内，看不出吸附；放大后才会有逐点跳的手感 | 在「游标显示设置」加开关，默认开 |
| D2 | 吸附到哪条通道的点 | **指针所在通道**：子图取指针所在行里纵向最近的曲线；叠加模式取拾取半径内最近的曲线。都没有时不吸附 | 固定吸到「当前激活通道」 |
| D3 | 共轴 MF4 通道的「原始点位」 | **只认测量行**，跳过插值行和端点保持行。吸附后该通道的读数总是不带 `≈`，并且有空心圆 | 共轴网格的每一行都算 |
| D4 | 步长的单位 | **按参考通道的原始点数**，阶梯为 1 / 10 / 100 / 1000 点，默认 1 点。↑ 放大一档，↓ 缩小一档，到头不再变 | 按时间（1 ms / 10 ms / 100 ms / 1 s）；或按像素 |
| D5 | 参考通道（步进沿哪条通道数点） | **最近一次吸附的那条通道**；没有吸附过时，用叠加模式的选中通道；再没有就用第一条可见通道 | 只用激活通道 |
| D6 | 按键在什么时候生效 | **指针在时域画布的数据区上方、且单游标开着时**生效，与 P 键同一套命中判定（`PinKeyRouter._compute_hit` 的做法）。焦点在文本输入框、或者有模态框 / 弹出层时不拦截 | 只在画布拿到键盘焦点时生效（要先点一下图） |
| D7 | 键盘移动后鼠标轻微抖动 | 键盘接管后，指针**累计移动不超过 4 px 时忽略悬停**，超过后交还给鼠标 | 只要鼠标动就交还 |
| D8 | 游标走出可视范围 | **平移视图**，保持窗口宽度不变，让游标停在可视范围内侧 10% 处；到数据首尾就停住 | 停在可视边缘，不平移 |
| D9 | 当前步长显示在哪 | 键盘接管期间，在游标读数浮窗的标题行 `t=…` 后面显示灰字「步长 10 点」；鼠标接管后隐藏 | 状态栏临时消息 |
| D10 | 范围 | **只做单游标、时域、时间轴**。双游标 A/B 的键盘移动、Custom-X、频谱 / 阶次 / 频响画布都不在这一轮 | 把双游标一起做（移动最近一次放置的 A 或 B） |

D6 有一个已知代价：焦点停在通道树、指针又恰好停在图上时，↑/↓ 会移动游标，不会移动通道树的选中项。理由是用户手在图上，意图是操作图。如果你更在意通道树，就选备选做法。

## 2. 合同

### 2.1 吸附（推广 12-04 Spec §5.2）

- 适用范围：时域 TIME_MODE 下的单游标，三类通道一视同仁：原生采样（已有）、MF4 共轴（只认测量行，D3）、普通通道（每个采样都算）。
- 目标通道按 D2 选。吸附后的 `x` 等于目标通道某个原始点的绘制时间。共轴通道取网格时间 `tf[idx]`，不取原始时间（与空心圆的位置一致）。
- 吸附只在目标点落在当前可视 X 范围内时发生。最近的原始点在视窗之外时（稀疏通道放大到两点之间），不吸附，游标照常跟手。
- Pin（P 键）落点与悬停一致：`data_x_from_viewport_pos` 走同一个吸附函数。
- 双游标（2026-12-05 补）：悬停虚线与点击放置的 A/B 走同一个吸附函数；吸到测量点后，共轴通道的 A–B 差值不再带 `≈`。用例 `test_dual_cursor_hover_and_placement_snap_to_measured_points`。A/B 处每条读到测量点的曲线画与单游标同款的通道色空心圆（插值行、Custom-X 不画），生命周期跟 A/B 区间极值标记走同一个隐藏入口；用例 `test_dual_cursor_rings_measured_samples_at_a_and_b`。双游标下 Pin 端点拖动仍走 Pin 自己的合同，不在本条范围内。
- Custom-X 不吸附（维持现状）。

### 2.2 键盘步进

- ←/→：沿参考通道（D5）的原始点序列移动 `±步长` 个点。共轴通道只数测量行。移动后 `x` 正好落在一个原始点上，读数、空心圆、浮窗走现有的 `_emit_single_cursor_html` 路径，不另写一份。
- ↑/↓：在 1 / 10 / 100 / 1000 点之间切换（D4）。步长按画布记住，切换 View 或重新绘图时保留，关闭单游标时复位到 1 点。
- 按住方向键的自动重复：每次重复走一步，不做加速。读数刷新沿用 hover 的 33 ms 节流，最后一步必须刷新（松键时补一次）。
- 键盘接管状态：记录「接管后的 x、参考通道、接管时的指针位置」。悬停在 4 px 以内时不改 `x`（D7）；超过后清掉接管状态，回到跟手。
- P 键在键盘接管状态下固定的是**键盘所在的 x**，不是指针下的 x。
- 越界：按 D8 平移视图，必须走现有的 X 范围设置入口，保证多子图联动，并经过 `schedule_idle_quality`；不得绕开 View 恢复结算的合同。

### 2.3 状态归属

新增状态放进 cursor 协作者自己持有的一个具名 dataclass（暂名 `_KeyboardCursorState`：`held_x`、`reference_key`、`anchor_viewport_pos`、`step_level`），在 `_owned_names` 中声明，不写穿到画布宿主。共轴测量行的索引缓存（`np.flatnonzero(mask)`）按 `_cursor_data_revision` 失效，同样归 cursor 协作者所有。

## 验证约定（适用于全部 Task）

- 只跑本 Task 的 owner 用例加护栏，不跑全量。全量只在合并验收（T5）跑一次，按 CLAUDE.md 的两段串行规则执行。
- pg_canvas 护栏：`tests/ui/test_pg_canvas_backref_invariants.py`、`tests/ui/test_no_lambda_signal_connections.py`、`tests/ui/test_import_boundaries.py`、`tests/ui/test_pg_timedomain_canvas.py::TestInkBudget`、`::TestViewRestoreSettlement`、`::TestDiscreteSettle`。
- 改 `ui/chart_stack/pinning/` 时另加 `tests/ui/test_pinned_cursor_architecture.py` 和 `tests/ui/test_qt_fixture_lifecycle.py`。
- 命令前缀：`TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest`。
- `scripts/select_test_gate.py` 当前在 `format_ledger` 处报 `KeyError: 'kind'`，修好之前按本节手工选测。
- 已知既有红（2026-12-05 撤掉改动复跑确认）：`test_pg_timedomain_canvas.py` 中 `test_real_horizontal_pixel_wheel_does_not_change_y`、`test_subplot_zero_active_requires_structural_reset_without_mutation[1/2]` 失败，`TestInkBudget::test_quality_status_explanation_order_matches_decision_order`、`TestPresentationPaintAcknowledgement::test_acknowledges_once_after_a_completed_final_restore` 报错；`test_quickref.py::test_secondary_copy_stays_scannable`（「导入进度与取消」一行 182 字）、`test_hint_nudges.py::test_view_compact_tabs_ranks_between_coaxis_custom_action_and_batch_export` 失败。不要算到本轮头上。
- 每个新反例先在未修复代码上红一次，再修复。
- offscreen 结果不算交互或视觉验收；按键路由与吸附手感必须在 Cocoa 真机上验（T5）。

## T0 · 前置与只读探针

1. 先提交「单游标测量点空心圆」改动（单独一个提交），作为本轮基线。
2. 产出 `docs/analyzer/verify/2026-12-05-cursor-keyboard-probe.md`，不改产品代码，回答：
   - 指针停在时域画布上、焦点分别在通道树 / 文件区 / 画布 / 右侧设置面板时，←→↑↓ 的 `ShortcutOverride` 与 `KeyPress` 先到谁手里，谁会消费。
   - pyqtgraph `ViewBox` / `GraphicsView` 是否自己处理方向键（以及 `+` `-` 之类）。
   - 主窗口有没有全局 QShortcut / QAction 占用了无修饰的方向键。
   - macOS 按住方向键的自动重复频率，以及 `isAutoRepeat()` 是否可靠。

   结论决定 T3 是扩展 `PinKeyRouter` 还是另开一个过滤器（见 T3）。

## T1 · 吸附推广到共轴与普通通道（§2.1）

**改动**（`ui/pg_canvas/cursor.py`）：
- `_snap_native_cursor_x` 改名为 `_snap_cursor_x`，候选通道从「只有原生查询」扩到所有可见时域通道。每个候选只算一个最近原始点：原生走 `query_native_cursor`；共轴用缓存的测量行索引做 `searchsorted` 取左右两个邻点，比较后取最近；普通通道直接对 `tf` 做 `searchsorted`。然后把这一个点映射到场景，比较纵向距离。仍是 O(通道数 × log n)。
- 加「目标点在可视 X 范围内」的条件。
- `data_x_from_viewport_pos` 跟着改用新函数（Pin 落点一致）。
- 测量行索引缓存按 §2.3 放置。

**owner 用例**（`tests/ui/test_pg_timedomain_canvas.py`，与上一轮的空心圆用例相邻）：
- 共轴：指针 x 落在两个测量行之间、更靠近一个插值行时，吸到最近的**测量行**；该通道读数不带 `≈`，有空心圆。
- 普通通道：吸到最近采样。
- 叠加模式：拾取半径外不吸附。
- 视窗外：最近原始点不在可视范围内时，`x` 不变。
- Pin：`data_x_from_viewport_pos` 与 hover 吸附结果相同。
- 原生采样已有的吸附用例（`tests/ui/test_native_signal_consumers.py`）保持绿。

**护栏**：pg_canvas 组；另跑 `tests/ui/test_native_signal_consumers.py`、`tests/ui/test_pg_cursor_placement.py`、`tests/ui/test_pinned_cursor_capture.py`。

**性能**：hover 是热路径。用 `scripts/benchmark_timedomain_interaction.py --assert-standards` 在真机上对比改动前后，24 通道叠加、单通道 15 万点；不许放宽 `COCOA_LIMITS_MS`。

## T2 · 键盘步进内核（§2.2，不含按键路由）

**改动**（`ui/pg_canvas/cursor.py`，必要时拆出 `ui/pg_canvas/cursor_keyboard.py` 纯函数模块）：
- 公开方法 `step_single_cursor(direction: int) -> bool`、`change_cursor_step(delta: int) -> str`（返回新的步长文案）、`keyboard_cursor_x() -> float | None`。
- 纯函数 `next_sample_x(times, measured_index, x, direction, step)`：在原始点序列上找「当前点 ±step」，到首尾就停住；`x` 不在点上时，先落到行进方向上的第一个点（算一步）。原生、共轴、普通三类各自给出 `times` 序列，函数本身不分类。
- 键盘接管状态与 4 px 交还（D7）：`_handle_cursor_mouse_move` 开头先判断。
- 越界平移（D8）：复用画布现有的 X 范围设置入口，不新写联动。
- 关闭单游标、切双游标、`reset_cursor_state`、`restore_placement` 都清掉接管状态，并入现有的 `_retire_single_cursor_markers` 入口，不另起一处。

**owner 用例**：
- `next_sample_x` 纯函数表驱动：首尾停住、步长大于剩余点数时停在端点、不在点上时的第一步、共轴跳过插值行、空序列。
- 画布级：键盘走一步，读数行和空心圆在新的 x 上；连续 ↑ 到 1000 点后再 ↑ 不变；步长在重新绘图后保留，关闭游标后复位。
- 4 px 内的 mouse move 不改 x，超过后改。
- 越界：游标走出右边界后，视图 X 范围平移、宽度不变，多子图联动一致。
- P：键盘接管时，`keyboard_cursor_x()` 等于游标 x。

**护栏**：pg_canvas 组（尤其 `TestViewRestoreSettlement`，因为越界平移会碰视图范围）。

## T3 · 按键路由与 Pin 衔接

**改动**：
- 按 T0 结论二选一。**默认**：把 `ui/chart_stack/pinning/key_router.py` 的命中判定提取成一个可复用的函数，P 和方向键共用，另起一个 `CursorKeyRouter` 只管无修饰的 ←→↑↓。如果 `test_pinned_cursor_architecture.py` 钉死了「全局只有一个应用级过滤器」，就改成在 `PinKeyRouter` 里按键值分派，并同步更新它的 docstring 和对应的架构测试说明（先改合同再改测试）。
- 命中条件同 P（D6），另加「单游标开着、时域、非 Custom-X、非双游标」。
- `ShortcutOverride` 阶段命中就 accept，避免被别的快捷键抢走。
- Pin：键盘接管时，`PinKeyRouter.physical_x` 对时域画布取 `keyboard_cursor_x()`，取不到时再回退到指针位置。
- 步长文案（D9）：画布发一个新信号，`ChartStack` 转给 `CursorPill`，在标题行显示或隐藏。连接用 bound method，不加 lambda（棘轮）。

**owner 用例**：
- 指针在画布上、焦点在通道树：→ 移动游标，通道树选中项不变；指针离开画布：↓ 交还给通道树。
- 焦点在文本输入框：方向键不拦截。
- 双游标 / Custom-X / 频谱画布：不拦截。
- 键盘接管后按 P：固定点的 x 等于键盘 x。
- 浮窗标题行在键盘接管时出现「步长 N 点」，鼠标接管后消失。

**护栏**：pg_canvas 组 + pinning 组（`test_pinned_cursor_architecture.py`、`test_pinned_cursor_interaction.py`、`test_pinned_cursor_lifecycle.py`、`test_qt_fixture_lifecycle.py`）。

## T4 · 发现性与文档

- 跑 `/update-hints`：`ui/hints.py` 加一条键盘步进的滚动提示；`ui/quickref.py` 的「单游标」行补「←/→ 逐点、↑/↓ 调步长」。注意每行 160 字上限（`test_secondary_copy_stays_scannable`），这一行现在 151 字，放不下就在同组另加一行。
- `mf4_analyzer/help/time-domain-guide.html` 的游标一节补吸附与键盘说明。只改正文，不改版本号。
- 写一条 lessons-learned（如果实施中踩到了非显然的坑，例如方向键被哪个控件抢走），并在 `INDEX.md` 登记。

## T5 · 真机验收

- Cocoa 真机脚本驱动（不靠人工清单）：打开一个 MF4 共轴文件（含插值行）和一个 CSV，分别在子图 / 叠加模式下：
  1. 悬停到两个测量点之间，截图确认竖线落在测量点上、空心圆在曲线上。
  2. 用 `QTest.keyClick` 发 →×3、↑、→，截图并读出 x，与原始点序列比对。
  3. 走出右边界，截图确认视图平移、各子图联动。
  4. 指针在图上、焦点在通道树时按 ↓，确认游标未动之外的现象符合 D6。
- 用户确认手感后，按 CLAUDE.md 两段串行跑一次全量，作为合并验收；结果对照「验证约定」里的既有红清单。

## 风险

- **方向键抢占**（D6）：最大的体验风险。T0 探针先摸清，T3 的用例覆盖「指针在 / 不在画布」两种情况。
- **hover 热路径变重**：吸附从「只有原生通道」扩到所有通道。每通道只映射一个点，T1 用基准脚本守住。
- **非参考通道的读数语义**：目前的单游标读数用 `searchsorted` 取「≥ x 的第一个点」，不是最近点。吸附后参考通道是精确命中；同一共轴网格上的其他通道也精确命中；但**其他文件、不同时基**的普通通道读到的是下一个点，不是最近点。这一轮不改，作为后续候选记录在案。
- **越界平移与 View 结算**：平移必须走既有入口，`TestViewRestoreSettlement` 是护栏。
