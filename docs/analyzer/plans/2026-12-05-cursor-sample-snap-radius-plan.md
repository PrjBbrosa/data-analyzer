# 游标采样点吸附：加吸附半径 + Option/Alt 临时取消 Plan

日期：2026-12-05。起草时的基线是 `main@0362137a`；执行时的基线是 `main@81c0a9ce`，[游标取点统一 plan](2026-12-05-cursor-sampling-followup-plan.md)（下称「取点 plan」）已在 `2832e7ce` 提交。

上游：[吸附与键盘步进 plan](2026-12-05-cursor-snap-and-keyboard-step-plan.md)（下称「步进 plan」）D1、§2.1。本 plan 修改其中的 D1：原来是「常开，无条件吸附」，现在改为「在半径内才吸附，按住 Option/Alt 时临时不吸附」。本 plan **不加设置开关，也不改游标显示面板**。

**前置条件**：先提交取点 plan 的在途改动。两份 plan 都改 `cursor.py`，两边的改动不能混在同一个提交里。

## 0. 问题

今天上线的吸附规则是：在指针所在的曲线上找最近的测量点，只要这个点在可视范围内就吸过去，**不限制水平距离**。放大以后，两个采样点之间可能相隔几十到几百像素，指针停在两点之间时游标照样跳到点上。结果是单游标竖线、双游标 A/B、P 键固定的 Pin 都只能落在采样时间上，没法停在两点之间。

## 1. 决策

| # | 问题 | 做法 | 理由 / 被放弃的选项 |
| --- | --- | --- | --- |
| D1 | 怎样才能停在两点之间 | 加**吸附半径**：最近测量点离指针的**水平距离** ≤ R 时才吸附，超过就跟手 | 缩小看时，每个像素里都有采样点，行为和现在一样；放大后，靠近采样点会被吸住，两点之间可以自由停放 |
| D2 | R 取多少 | **8 px（逻辑像素）**，定为模块常量 `_SAMPLE_SNAP_RADIUS_PX`，不在界面上暴露。T3 真机上验手感，必要时在 6–12 px 之间调一次，并把理由写在本 plan 末尾 | 不做成设置项 |
| D3 | 设置开关 | **不加**。半径已经解决了主要问题。想停在离采样点不到 R、又不在点上的位置时，按住 Option/Alt（D4），或者再放大一些 | 用户 2026-12-05 裁决 |
| D4 | 临时取消吸附 | 按住 **Option（macOS）/ Alt（Windows）** 时完全不吸附，单游标悬停、双游标的悬停虚线和 A/B 放置都一样。Qt 里两者都是 `Qt.AltModifier` | 用户 2026-12-05 要求 |
| D5 | 按下或松开 Option 时，指针没动 | **按下**：立即用当前指针位置重算一次，竖线跳到指针处。**松开**：竖线不动，进入「自由停放」状态，等指针移动超过 4 px 才恢复吸附。这个 4 px 和步进 plan D7 的抖动阈值一样 | 用户常见的操作顺序是「按住 Option 找位置 → 松开 → 按 P」。如果松开时竖线弹回采样点，P 就固定不到自由位置了 |
| D6 | P 键固定的位置 | 处于自由停放状态（D5）时，P 固定的是竖线当前所在的 x，不再重新吸附。同时按 Option+P 不触发固定，`PinKeyRouter._unmodified` 维持现状 | 「看到哪里就固定哪里」；也避开了 macOS 上 Option+P 会输入 `π`、按键码不确定的问题 |
| D7 | 游标不在采样点上时读什么 | 沿用取点 plan，不另定：单游标读**最近的测量点**，空心圆画在那个点上，完整模式显示 Δt；双游标差值用插值，并标 `≈`。**2026-12-07 修订**：单游标改读竖线处的线性插值，标 `≈ 插值`、不画圆，见取点 plan D1 修订 | — |
| D8 | 键盘步进 | **不受影响**，←/→ 照旧一个测量点一个测量点地走。从自由位置开始按，第一步落到前进方向上的下一个测量点 | — |
| D9 | 原生采样的 MF4 通道 | 同样遵守半径规则和 Option/Alt 取消。12-04 Spec §5.2 原来写的「原生通道总是吸附」由本条改写 | 规则只有一套 |
| D10 | Custom-X | 维持现状，不吸附 | — |

## 2. 合同

### 2.1 吸附判定（`_snap_cursor_x`）

- 选哪条曲线的规则不变（步进 plan D2）：子图模式取指针所在的那一行，叠加模式取拾取半径内最近的曲线。
- 新增两个条件，任意一条不满足就返回 `(x, None)`，也就是跟手：
  1. 调用方没有传 `free=True`。`free` 来自事件的 `Qt.AltModifier`，或者自由停放状态（D5）。
  2. 在目标曲线的 ViewBox 里，`|mapViewToScene(sample.t).x − 指针的 scene x| ≤ R`。scene 与 viewport 的换算必须和 `pick_radius_px` 用同一种，不能拿数据单位去比。
- 不吸附时 `reference` 返回 `None`。这样一次没有吸附的悬停不会改掉键盘参考通道（步进 plan D5）。

### 2.2 修饰键与自由停放状态

- 修饰键从事件本身读：`_handle_cursor_mouse_move` / `_handle_cursor_mouse_press` 收到的是 `QMouseEvent` 时取 `event.modifiers()`。这两个函数今天也接受裸的 `viewport_pos`，此时按「没有修饰键」处理，**不去读** `QApplication.keyboardModifiers()` 这类全局状态，否则测试和实际行为会不一致。
- 按下或松开 Option/Alt 时指针没有移动，就收不到鼠标事件。这种情况由 `PinKeyRouter.eventFilter` 处理：
  - 增加 `Key_Alt` 的 `KeyPress` / `KeyRelease` 分支，命中判定复用 `_compute_hit()`；
  - 命中时间域画布且单游标或双游标开着时，调用画布的新方法 `set_cursor_snap_suspended(bool, viewport_pos=local)`；
  - **事件不消费**，一律 `return False`，以免影响别处对 Alt 的用法（`Alt+1…9` 切 View、`Alt+Up/Down` 调文件顺序、UltraView 的 Option+方向键）；
  - 自动重复的按键事件忽略。
- 自由停放状态用一个具名 dataclass 保存（暂定名 `_FreeHoverState`：`x`、`anchor_viewport_pos`），归 cursor 协作者所有，并在 `_owned_names` 里声明。**不写穿到宿主**，`test_pg_canvas_backref_invariants` 的白名单不能扩大。在以下任一情况下清空：
  - 指针离 anchor 超过 4 px，并且没有按住 Option；
  - 键盘接管；
  - 游标关闭；
  - 数据版本变化；
  - 切换 View。
- `data_x_from_viewport_pos`（P 键落点）在自由停放状态下、指针离 anchor ≤ 4 px 时，直接返回该状态里的 `x`；其他情况照旧走 `_snap_cursor_x`（D6）。

### 2.3 Windows 上的 Alt

项目里没有 `QMenuBar`，单独按下再松开 Alt 不会激活菜单栏。T0 用 grep 再确认一遍，并在 T3 第 4 项记一条风险：本机是 macOS，测不到 Windows 上 Alt 的系统行为，所以写进 Windows 验收清单，由下次打 Windows 包的人验证。

## 验证约定（适用于全部 Task）

- 只跑本 Task 的 owner 用例和护栏，不跑全量。全量留给取点 plan T6 的合并验收，两份 plan 一起跑一次。
- 命令前缀：`TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest`。
- pg_canvas 护栏：`tests/ui/test_pg_canvas_backref_invariants.py`、`tests/ui/test_no_lambda_signal_connections.py`、`tests/ui/test_import_boundaries.py`、`tests/ui/test_cursor_sampling_single_entry.py`、`tests/ui/test_pg_timedomain_canvas.py::TestViewRestoreSettlement`、`::TestDiscreteSettle`。
- 改了 `ui/chart_stack/pinning/` 时，另加 `tests/ui/test_pinned_cursor_architecture.py`、`tests/ui/test_qt_fixture_lifecycle.py`。
- 每个新反例先在未修复的代码上确认为红，再修。
- 见红时先按取点 plan「验证约定」里的 merge-base 规则，确认是不是既有的红。
- offscreen 结果不算视觉或手感验收。手感在 Cocoa 真机上验（T3）。

## T0 · 只读探针

1. 确认取点 plan 的改动已经提交。
2. `grep -rn "QMenuBar\|menuBar()" mf4_analyzer` 结果为空（§2.3）。
3. 列出 `_snap_cursor_x` 和 `data_x_from_viewport_pos` 的全部调用方，确认哪些调用拿得到 `QMouseEvent`，哪些只有 `viewport_pos`。
4. 查 quickref 和帮助页怎么写平台相关的按键：quickref 里同时出现了 `Option+方向键`（第 848 行）和 `Alt+1…9`（第 368 行），两种写法并存。本 plan 统一写成「Option（Windows 为 Alt）」，除非探针发现已有的平台标签函数。
5. 用 pyqtgraph 现有的 ViewBox / 场景事件确认：Option+点击、Option+移动没有默认行为，也就是不会触发拖动、缩放或右键菜单。

## T1 · 吸附半径（§2.1、D1、D2、D7–D10）

- 先写反例，并确认它们在当前代码上为红：
  - 子图模式，放大到两点相隔 100 px，指针停在中间：竖线在指针处，单游标读最近的测量点，空心圆画在那个点上。
  - 同一场景，指针离某个点 5 px：吸到该点。
  - 双游标在两点之间点 A：A 落在指针处，差值带 `≈`。
  - 原生采样 MF4 通道遵守半径规则。
  - 从自由位置按 →：落到右侧下一个测量点。
  - 缩小看（每像素多于 1 个采样）时，行为和现在一致。
- **会受影响的现有用例**：`test_dual_cursor_hover_and_placement_snap_to_measured_points`、`test_snap_does_not_follow_an_ineligible_point`，以及步进 plan 里其他和吸附有关的用例。逐条核对指针离目标点的水平像素距离：
  - 在 R 以内的，必须原样通过；
  - 超出 R 的，属于 D1 有意改变的行为，可以把指针移进半径，也可以改断言，但每一条都要在提交说明里写明。
- owner 用例：`tests/ui/test_pg_timedomain_canvas.py -k "snap or ring or measured or cursor"`、`tests/ui/test_cursor_sample_step.py`、`tests/ui/test_pinned_cursor_interaction.py`、`tests/ui/test_native_signal_consumers.py`，另加 pg_canvas 护栏。

## T2 · Option/Alt 临时取消与自由停放（§2.2、D4–D6）

- 先写反例，并确认它们在 T1 的代码上为红：
  - 带 `AltModifier` 的 mouseMove，指针离点 2 px：不吸附。
  - 指针不动，router 收到 `Key_Alt` 的 KeyPress：竖线跳到指针处；收到 KeyRelease：竖线不动。
  - 松开 Option 后，指针在 4 px 内抖动：竖线不动；移出 4 px：恢复吸附。
  - 松开 Option 后按 P：Pin 的 x 等于自由位置。
  - 双游标按住 Option 点 A：A 落在指针处。
  - router 处理 Alt 时返回 `False`（不消费），`Alt+1` 切 View 照常生效。
  - 键盘接管、关闭游标、切换 View 都会清掉自由停放状态。
- owner 用例：在 T1 的基础上，加上 `tests/ui/test_pin_key_router*.py`（以 T0 实际找到的文件名为准）和 pinning 护栏。

## T3 · 文案与真机验收

- 文案：
  - quickref 的「单游标」「双游标」两行：把「吸到测量点」改成「靠近时吸到测量点，按住 Option（Windows 为 Alt）不吸附」。每行不超过 160 字，由 `test_quickref` 看守。
  - 时域指南、使用说明的 changelog：写明 D1 的行为变化和 D4 的手势。
  - 跑 `/update-hints`，把 Option 手势加进滚动提示。
  - 护栏：`tests/test_help_content.py`、`tests/ui/test_quickref.py`、`tests/ui/test_hint_nudges.py`（它在取点 plan T4 的既有红表里）。
- 真机验收（Cocoa，脚本驱动，不交人工清单），截图与读数追加到 `docs/analyzer/verify/2026-12-05-cursor-sampling-acceptance.md` 的新一节：
  1. **阶梯图**：用一个含两路不同采样率的 CSV，放大到慢通道相邻两点相隔约 80 px。用 `QTest.mouseMove` 从左点每次 2 px 扫到右点，记录游标 x，画「指针 x 对游标 x」的曲线：两端应各有约 R 宽的平台，中间是斜线。带 `AltModifier` 再扫一遍，整条应该都是斜线。双游标放 A/B 时同样各扫一遍。
  2. **Option 键**：在 Cocoa 上通过真实的按键事件路径发送 Option 的按下和松开（不能直接调用画布方法），读出竖线 x，确认符合 D5。
  3. **热路径**：重跑步进 plan 探针里「24 通道叠加，每通道 15 万点，悬停分发 p95」这一项，结果不得比 1.96 ms 慢 10% 以上。
  4. **Windows**：本机测不了。在 Windows 打包验收清单里加一条「单按 Alt 不激活任何菜单，按住 Alt 悬停不吸附」，并在本 plan 末尾记为未验证。

## 风险

- **改了今天刚上线的行为**：放大后，在两点之间悬停不再吸附，读数改成「最近测量点 + Δt」。T3 的 changelog 和 quickref 必须写清楚。
- **半径手感**：8 px 是经验值，T3 第 1 项的阶梯图就是用来检验它的。
- **Option 键是隐藏手势**：靠 quickref 和滚动提示来让用户发现。如果真机验收后觉得不好找，再考虑在读数浮窗里加一个「已取消吸附」的灰字提示，本 plan 不做。
- **两份 plan 改同一个文件**：按前置条件串行执行，不要同时派给两个 agent。

## 探针结论

执行基线是 `main@81c0a9ce`。取点 plan 已在 `2832e7ce` 提交，前置条件满足。

- 代码库里没有 `QMenuBar`（§2.3）。
- 调用方：
  - `_snap_cursor_x` 有三处调用，分别是悬停、双游标点击和 `data_x_from_viewport_pos`。悬停和点击都能拿到 `QMouseEvent`，`data_x_from_viewport_pos` 只拿到 `viewport_pos`。
  - `data_x_from_viewport_pos` 有两类调用方：一类是 live P（`physical_x(live_pin=True)`）；另一类是 Pin 端点拖动，走 `native_only=True` 路径。
  - 自由停放只作用于第一类，所以只在 `native_only=False` 时生效。半径规则对两类调用都生效。
- quickref 的写法统一为「Option / Alt」，指南和 changelog 写成「Option（Windows 为 Alt）」。没有发现平台标签函数。
- 状态归属的实现与 §2.2 一致：`_FreeHoverState` 归 cursor 协作者所有，并在 `_owned_names` 中声明。清空入口共四处：`_retire_single_cursor_markers`（覆盖关游标、切双游标、View 恢复、Pin consume）、`reset_all_state`、切换到 Custom-X、`invalidate_custom_x_path_cache`（数据版本变化）。另外，键盘接管时 `_hold_keyboard_cursor` 也会清空。
- Alt 松开不需要调用画布：松开时什么都不做，竖线本来就停在原处。所以路由只处理 Alt 的按下事件，并且不消费这个事件。
- 半径保持 8 px。Cocoa 阶梯扫描显示平台宽度符合预期，没有调整。
- 受影响的旧用例：4 条在 base 上为绿、改动后为红，都是因为指针离采样点 17–120 px，超出了半径。修改方式如下，用例原本要验证的内容都保留，前提条件改为显式断言：
  - `test_hover_and_pin_use_the_same_measured_grid_point`、`test_dual_cursor_hover_and_placement_snap_to_measured_points`：把视图缩小，使指针落进半径。这两条要验证的「跳过插值行」仍然成立。
  - `test_keyboard_step_keeps_subplots_linked_and_mouse_handoff_has_a_deadband`：起点从 3.9 改为 3.97。
  - `test_hover_snaps_to_the_pointer_channel_record`：起点从 1.007 改为 1.0085，并补一段「12 px 外跟手」的断言。
  - 另有 `test_ordinary_hover_and_direct_read_use_same_nearest_sample`：单独运行时为红，放在整组里运行却为绿，依赖执行顺序。改为 D7 的正向断言：竖线和 P 键落点都在指针处，读数仍取最近测量点并显示 Δt。
