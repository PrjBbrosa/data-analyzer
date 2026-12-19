# 时域 View 归属与写回加固实施计划

2026-12-19 · 基线 `efe18a41` · 状态：V1–V5、C1 已修复，macOS 聚焦验收通过，Windows 未验证 · [规格](../specs/2026-12-19-time-view-ownership-hardening-spec.md)

## 执行约束

- 按 Task 0 → 5 串行，改动集中在同几个文件，不并行。Task C1 独立，可另开会话。
- 动手前核对 `HEAD` 与工作区。`window.py`、`_view_mixin.py` 若有别的会话的在途改动，先停下说明，不吸收、不回退。
- 每个 Task 只跑自己的聚焦用例和边界护栏，不跑全量。
- Task 1 与 Task 2 分阶段验证，保留各自结果。本次不提交、不推送。
- 命令统一用 `TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest … -q`。

## Task 0 先写会失败的用例

新增 `tests/ui/test_time_view_ownership.py`，真实 `MainWindow`，4 个 View 各用不同通道和缩放。窗口必须交给 `qtbot.addWidget`，确认框用桩替换。

| 用例 | 断言 |
| --- | --- |
| 重排当前标签 → 勾选 / 切换 / 保存并读回 | 只有当前 View 改变，工程文件内容正确 |
| 重排非当前标签 → 切换 | 所有 View 不变 |
| 合并且副栏焦点 → 重排 | 内容不变，焦点仍在原 View |
| 合并 → 删除其他 View / 删除副栏 View / 关闭其他 | 留下的 View 不变。主栏 0 删除聚焦副栏 1 时无 active_changed，仍须退合并、恢复主栏勾选，下一次勾选生效 |
| 合并 → 关闭全部 View | 得到干净的空白 View |
| 合并 → 关闭全部文件，保留与不保留 ID 各一次 | 空白 View 没有通道、文件和缩放 |
| 关闭部分文件 → 勾选另一文件的通道 | 写进当前 View（基线已通过，用来防回归） |
| WWT 复用空白 View、打开工程后立即勾选 | 写进当前 View（防回归） |
| 四个分析页调密度，单栏及合并副栏焦点各测一次 | 仅原焦点 View 的密度及对应画布改变，切回核对，主副初值不同 |
| 四个分析页设左轴 → 回时域 | 左轴生效，通道与缩放不变 |
| 分析页直接触发通道显隐处理 | 时域 View 不变，工程不标记为已修改 |

**完成条件**：每个缺陷至少一个用例因目标断言失败，记录防回归项和原本通过的分支。补测 test_project_session。

## Task 1 归属绑定对象（S1、S2）

文件：`main_window/_state_holders.py`、`window.py`（仅 holder 接线）、`_view_mixin.py`（`_on_view_split`）、`_channel_scope_mixin.py`（`transfer`）。

1. `ViewFocusState` 保存对象引用和 manager，三个序号改为现查属性，`bind` 按对象判断焦点是否仍在窗格对内。新增 `owner(role)` 和 `transfer(old, new)`。
2. 在 `window.py` 创建 `view_manager` 后、首次 `bind` 前接上 manager。
3. `_remove_file_from_all_time_views` 替换 View 时立即 `transfer`。
4. `_on_view_split` 仅在新伙伴非空且主副引用均未变时直接返回，且判断必须早于写回。
5. 归属为 `None` 的写回路径一律放弃。逐个核对 `_focused_view_idx` 为空时回退到 `active` 的读取点：只读用途可保留，写入用途改掉。
6. 改写 `test_main_window_state_holders.py` 中 8 项整数语义用例，改用真实 `ViewManager`。保留原意图：焦点跟随、副栏离开后回到主栏、属性读写一致。另加重排、删除、原地替换三项。

**验证**：Task 0 中的重排、合并、关闭类用例转绿，防回归项仍绿；再跑下方「聚焦集合 A」。

**回退**：本 Task 可单独撤销，不影响工程格式。

## Task 2 单一写回入口（S3、S4）

文件：`_view_mixin.py`、`window.py`、`_project_io_mixin.py`。

1. 新增 `_capture_time_view`，按规格 §4.3 的表逐点迁移，每处保留原有的后续逻辑。
2. `_update_all_tick_density_pair` 按规格 §4.4 从有效时域焦点找对象及画布，分析页只写密度字段。
3. `_on_primary_channel_requested` 在分析页只保存左轴，保留 FFT 预览命中时的提升，未命中也不重绘时域。
4. `_on_time_channel_visibility_changed` 先经入口，被拒绝就返回，不标记修改、不重绘。
5. 底层函数仍通过 `self._view_bridge` 调用，`test_view_switch_reentrancy.py` 依赖这个替换点。`apply_time_xaxis_spec` 还要兼容 `test_task4_cache_invalidation.py` 的精简替身。

**验证**：Task 0 全绿；再跑聚焦集合 A 和 B，可复用未受影响的结果。

## Task 3 随机操作测试（G1）

新增 `tests/ui/test_time_view_random_operations.py`。

1. 按规格 §5 的操作与三条检查实现。常驻跑 5 个固定种子（0–3、19）、每个 30 步，目标总时长 30 秒以内。更多种子标记为 `slow`。
2. 每个种子在有超时的子进程中运行。断言失败和进程崩溃要分开报告。崩溃、超时均失败并保留操作日志，关联 C1，不跳过或更换种子。
3. 检验测试本身有效：在隔离的基线副本运行同一测试，确认归属断言失败，当前树通过。结果写入执行记录。

## Task 4 入口限制与选测路由（G2）

1. 新增 `tests/ui/test_time_view_capture_gate.py`，标记 `static_source`，AST 扫描并冻结白名单。用内存违规代码验证三个入口、别名和同名异文件绕过。
2. `scripts/test_gate_routes.json`：`view_switch` 路由补 `_state_holders.py`、`view_bridge.py`、`_channel_scope_mixin.py` 的归属，并加入三个新测试文件。在已有 main_window 和 project_session 路由中补选相关新测试，确保单改 window.py 或 _project_io_mixin.py 也能选中护栏。不重复登记源文件。
3. 跑 `tests/test_test_gate_selection.py`，再用 `scripts/select_test_gate.py --files` 核对上述源文件能选中新用例。

## Task 5 文档与验收

1. 新增 `docs/lessons-learned/time-view-ownership-follows-object.md` 并登记 `INDEX.md`。要点：归属按对象；归属失效就不写；原地替换要转移；写回只走一个入口。
2. 按仓库约定只补 `AGENTS.md` 的归属规则，不修改 `CLAUDE.md`。
3. 更新日志写进当前待发布版本，版本号以 `app_meta.py` 为准，不因本项升版。
4. 无界面交互变化，`hints.py` 与 `quickref.py` 不改。
5. macOS 真实窗口按规格 §9 第 6 条走查并留证据。能自动化的部分用脚本完成，只把必须人工操作的步骤交给用户。Windows 若未测，写明未验证。

文档部分不跑运行时测试，只跑 `git diff --check`。

## Task C1 绘制崩溃定位（独立）

1. 查找原脚本、种子、堆栈和步骤。在隔离的 efe18a41 副本重放并缩减。缺失时记录缺口，以新序列独立验证，保留可重放命令、环境和退出状态。
2. 在 macOS 真实窗口重放最短序列，判断是否影响用户。会崩溃则提升为最高优先级并先告知用户。
3. 沿合并容器增删、副画布与场景对象的生命周期查根因。没有证据前不加 `try/except`，不关计时包装，不靠延时掩盖。
4. 原定位任务交付缩短序列、影响判断和根因。用户追加授权修复后，在图内标签裁剪处通知 Qt 旧边界，覆盖普通文字与共享图例，保留触发崩溃的种子。

## 聚焦集合

**A（归属）**：`test_time_view_ownership`、`test_main_window_state_holders`、`test_main_window_state_ownership`、`test_view_bridge`、`test_view_channel_scope`、`test_view_manager`、`test_view_manager_bulk_close`、`test_view_state_isolation`、`test_view_switch_integration`、`test_view_switch_reentrancy`、`test_split_container`、`test_split_focus_routing`、`test_split_per_pane_controls`、`test_split_routing`、`test_overlay_primary_view_state`。

**B（写回入口）**：`test_task4_cache_invalidation`、`test_pg_cursor_placement`、`test_time_channel_drop`、`test_analysis_time_isolation`、`test_section_entry_presentation`、`test_project_session`、`test_project_dirty_guard` 的相机摘要与取消关闭用例、`test_no_lambda_signal_connections`。

除 `test_time_view_ownership`（新增）、`test_project_dirty_guard` 和 `test_project_session` 外，其余 20 个文件在 `efe18a41` 上为 318 项通过，约 1 分 50 秒。`test_project_session` 的改前结果在 Task 0 补测。

## 主要风险

| 风险 | 防范 |
| --- | --- |
| 原地替换后归属失效，勾选丢失 | Task 0 防回归项、Task 1 第 3 步 |
| 归属自动跟随 `active`，把旧画面写进新 View | 规格 §4.1 明确禁止，随机测试覆盖 |
| 入口拒绝条件过严，漏存用户操作 | 随机测试每次勾选和缩放后核对归属 View；真实窗口保存后读回 |
| 合并焦点行为意外改变 | 仅重排保留焦点，其余维持现状，由合并类用例看守 |
| 新对象引用延长 View 生命周期 | holder 最多持有三个引用，重新绑定即释放；加一项关闭后不残留的检查 |

## 完成定义

Task 0–5 的验证全部通过，规格 §9 逐条有证据；C1 有根因证据、修复前后对照和常驻回归。未执行的验证单独列出，不写成通过。

## 执行记录

### 2026-12-19 · efe18a41 工作树

- **Task 0** 改前工程会话 107 项通过。新增 28 个具名用例分两次运行，24 个命中预期断言，4 个防回归分支已通过。重排后保存读回得到两份 speed，预期 torque 与 speed。V3b 四个分析页均写错主栏。
- **Task 1** 15 个归属用例与 33 个 holder 测试通过，含同 ID 失效、部分关闭转移、删除后释放。复用该阶段未变更的 holder 测试。Task 2 落地后统一运行其余集合 A，213 项通过，68.20 秒。
- **Task 2** 全部 28 个具名用例及 3 个风险用例通过。集合 B 含 3 个工程脏状态用例，185 项通过，55.42 秒。另测 8 个左轴、眼睛回滚、WWT 等场景通过。各组有交叉，不累加。
- **Task 3（修复 C1 前）** 同一套新 G1 在隔离基线中，种子 0、1 发现左轴操作重置缩放，2、3 发现重排归属错位，4 项均失败。工作树常驻种子 0–3 每个 30 步，4 项通过，8.96 秒。额外 slow 种子 4–19 中 15 项通过，19 在 step 28 退出 -11，保留失败，见 C1。
- **Task 4** AST 与路由共 35 项通过。六个源文件分别用 `--files` 核验，均选中归属、随机操作和入口护栏。未扩大已有所有权和信号白名单。
- **Task 5** 补入经验索引、AGENTS.md 和 v8.6.1 帮助页。帮助、导入边界、画布反向引用、恢复结算与画帧保护共 99 项通过。Playwright 在 1280×720 与 1920×1080 均确认新增记录完整可见、历史可滚动。
- **Cocoa 前台** 真实 MainWindow，合成 CSV，Qt 注入拖动事件，主副栏通过标签栏信号合并。重排后保存读回 torque、speed 及各自的 X 范围。聚焦副栏后经频谱页工具栏选择「疏」，等切页覆盖层清除后两栏实际宽 403、402 px，主栏 8×5，副栏 6×5，工程读回一致。带确认与无弹窗删除均退出合并并读回 speed、0.2–0.62 秒。带确认分支关闭弹窗后窗口仍可见，但 Qt 暂未报告激活；无弹窗分支保持激活。
- **C1 · P0（定位阶段）** [步骤、对照和修复记录](../verify/2026-12-19-time-view-c1.md)。原脚本种子 7 在基线离屏复现，新脚本种子 19 在 V1–V5 加固后离屏和 Cocoa 均复现。缩短后的 11 步在两个版本的两种后端均有崩溃记录，当时未改动绘制代码。
- **C1 修复复验** 仅在图内标签文字改变前通知 Qt 父图元的旧边界。两项新测试改前失败、改后通过。G1 种子 19 进入常驻。两套脚本各 20 个种子离屏通过，种子 7（原）、19（新）与短序列在离屏和 Cocoa 各 3 轮均正常退出。聚焦回归 252 项通过。
- **限制** 运行日志和截图在本机 `.state/view-ownership-1219/` 和 `.state/c1-fix/`。Windows 冻结版、实际测量工程及全量套件未验证。未提交或推送。
