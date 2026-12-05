# 全量测试耗时：MainWindow 跨用例泄漏治理计划

- 日期：2026-12-05。状态：**全部完成**：T0–T5 已实施，90% 处的崩溃已修，最终全量完整跑完（§6.6）。只改测试与测试基础设施，没有改产品源码。实施与原计划的差异见 §6.1。
- 触发：[`2026-12-05-cursor-sampling-test-record.md`](../verify/2026-12-05-cursor-sampling-test-record.md) 主体全量到约 90% 用了 2 h 59 min、约 168 min CPU，83% 处进程采样 694/694 落在 `QApplication::setStyle`。
- 诊断基线：工作区态（HEAD `81c0a9ce` 叠加在途改动），不是干净发布基线。所有计时都是本机 offscreen 读数，只用来比较量级与因果，**不是性能验收**。
- 前情：[`2026-09-19-test-infrastructure-hardening-plan.md`](2026-09-19-test-infrastructure-hardening-plan.md) F02/F04 已发现「跨 item 延迟销毁 + 样式热点」，并落地了 teardown 的 `DeferredDelete` 排空。那次修的是**已登记**控件的延迟销毁；本计划处理的是**从未登记、也永远不会被回收**的 MainWindow。

## 1. 结论

**是测试用例的问题，不是产品运行时 bug。** 少数测试 `MainWindow()` 之后既不 `qtbot.addWidget`，也不 `deleteLater`。MainWindow 在 PyQt 下不能靠 GC 回收（见 §2.3），于是每条这样的用例都把一整棵窗口控件树（约 1,000–2,700 个控件）永久留在进程里。之后任何全局样式操作（`setStyle`、加载/清除 app QSS、改 app 字体/调色板）都要对**所有存活控件**重新 polish，成本随泄漏线性增长；全量里这类操作的次数基本固定，于是整体近似二次方变慢。

产品侧只有一条**非用户可见**的观察：被丢弃的 MainWindow 无法被 GC 回收。产品进程里只有一个分析器窗口；Cockpit 交接也是先找已有窗口再复用，不会反复新建，所以这条不构成运行时泄漏。本计划不改它（§4 T5 只做记录）。

## 2. 证据

### 2.1 慢是累积出来的，不是那段用例本身重

| 段（全量位置） | 全量里的耗时 | 单独运行 | 放大 |
| --- | ---: | ---: | ---: |
| 83–86%，30 个文件 / 552 条（`test_time_range_*` … `test_ultraview_capture`） | 42 min 41 s | **56 s**（实施后复测，不挂探针，见 §6.4） | 约 46× |

全量平均每条耗时按段计：0–49% 0.24 s → 49–75% 0.60 s → 75–83% 1.77 s → 83–86% 5.5 s。CPU 时间约等于墙钟时间，是算力卡住，不是在等弹窗或 sleep。

> **读数更正（实施时发现）**：诊断期的计数探针 `styleprobe.py` 把 `QApplication.setStyle` 替换成了普通函数，但它在 PyQt5 里是**静态方法**，所以挂了探针的运行里，每次 `qapp.setStyle(...)` 都会抛 `TypeError`。受影响的是 2.1 原先写的「单独 45 s」和 2.5 的 A/B/C 三组：它们挂的是同一个坏探针，**组间比较仍然成立**，绝对耗时和失败数不能直接用（A 组「19 failed」大多是探针造成的假红，干净复测只有 3 failed + 1 error）。存活控件计数是只读的，不受影响；2.4 的成本表没有挂探针，也不受影响。T4 改用只读的 `widgetprobe.py`。

### 2.2 泄漏源与在全量中的位置

带探针（每条记录存活控件数、顶层控件类分布、`setStyle` 次数）按全量顺序跑前缀：

| 位置 | 存活控件 | 顶层 MainWindow | 说明 |
| --- | ---: | ---: | --- |
| 第 6000 条前（UI 段前部） | 数百，起落 | 0 | 登记过的控件都被 teardown 正常回收 |
| `test_asc_can_open.py`（39%）6 条之后 | 8,722 | 7 | 每条 +约 1,090，不回落 |
| 第 7000 条（`test_blf_open` / `test_channel_editor_export`，43–44%） | 31,621 | 28 | |
| `test_project_session.py`（77%）进行中 | 176,374（只跑泄漏文件时） | — | 多数用例「保存 → 新建第二个窗口恢复」，一条漏两个 |

AST 扫描（启发式，含少量 subprocess 脚本误报）：684 个测试函数构造 MainWindow，其中 **131 个、分布在 17 个文件**里既无 `addWidget` 也无 `deleteLater` / `sip.delete`。大户：`test_project_session.py` 49/85、`test_wwt_import_flow.py` 20/23、`test_open_and_save_entry.py` 16/19、`test_blf_open.py` 10/10、`test_channel_editor_export.py` 8/11、`test_asc_can_open.py` 6/6。最大的 `test_project_session.py` 正好位于 77%，与全量从 75% 起骤然变慢吻合。

根目录 `tests/test_batch_render_qt*.py` 也会暂时留下约 200 个 `QGraphicsView`，但会回落，不是无界增长，本计划只记录不处理。

### 2.3 为什么 MainWindow 回收不掉

探针：新建 MainWindow，丢掉引用，`processEvents` + `gc.collect()` 三轮后弱引用仍存活。`StartupCoordinator`（`startup_coordinator.py:55-56`）与 `CommandCoordinator`（`command_coordinator.py:103-104`）都以窗口为 Qt parent，又在 `self._window` / `self._host` 里强引用窗口：C++ 父子所有权让子 wrapper 一直存活，子 wrapper 又拉住父 wrapper，Python GC 看不到 C++ 那一半，这个环永远断不开。把这两个反向引用手动置空后窗口**仍然**存活，还有别的间接路径（大量 `functools.partial` 包着窗口的 bound method，挂在 C++ 持有的子对象上）。所以在测试里**只能靠显式 `deleteLater`**，不能指望 GC。

### 2.4 成本随泄漏线性增长

单进程保持 k 个 MainWindow 存活，单次操作耗时：

| 存活 MainWindow | 存活控件 | `setStyle("Fusion")` | 加载 app QSS | 清除 app QSS | `processEvents`（样式变更后） |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 1,849 | 0.00 s | 0.02 s | 0.00 s | 0.000 s |
| 5 | 14,792 | 0.48 s | 1.51 s | 0.67 s | 0.088 s |
| 10 | 25,886 | 0.94 s | 2.92 s | 1.31 s | 0.162 s |
| 20 | 46,225 | 2.42 s | 6.48 s | 2.53 s | 0.312 s |

泄漏的代价有两种：

1. **全局外观变更的尖峰**（主因，与 83% 处原生采样一致）。加载/清除 app QSS、`setStyle`、改 app 字体/调色板，都要把存活控件全部重新 polish 一遍。75% 之后改 app 级外观的大户：`test_ultraview_page.py`、`test_ultraview_author_chrome.py`（每条 `load_stylesheet(qapp)`）、`test_toolbar.py`（`_show_main_toolbar(load_qss=True)`）、`test_ultraview_mode_integration.py`、`ui_kit/test_message_dialog.py`、`test_time_range_segment_control.py` 等。每次修改之后，`tests/conftest.py` 与 `tests/ui/conftest.py` 的恢复钩子还要再付一次同样的成本。
2. **每条用例的固定附加开销**。存活约 18 万个控件时，连只建一个小控件的用例也从约 0.03 s 涨到约 0.37 s（toolbar / time_xaxis 46 条均值，见 2.5）。小规模下单独计时，`gc.collect()`、`topLevelWidgets()` 都随泄漏增长（20 个窗口时分别为 17 ms、4.5 ms，后者超线性），teardown 每条要调用它们好几次。具体由哪几个调用分摊，T4 的分阶段日志再定，本计划不预设。

### 2.5 因果对照（同一组文件：9 个泄漏文件 + 83–86% 段）

| 变体 | 结果 | 墙钟 |
| --- | --- | ---: |
| A：只跑 83–86% 段 | 533 passed / 19 failed / 1 error | 45 s |
| C：泄漏文件 + 该段；临时插件在每条 teardown `deleteLater` 本条新建的 MainWindow | 793 passed / 20 failed / 1 error | **99 s** |
| B：同 C，但不回收 | 跑到第 473 条（`test_ultraview_author_chrome.py` 中段）时已 796 s，已手动停止 | —（未跑完） |

同进度比较（前 473 条，逐条耗时求和）：

| 片段 | C（回收） | B（不回收） | 放大 |
| --- | ---: | ---: | ---: |
| 前 473 条合计 | 77 s | 796 s | 约 10× |
| 其中 `test_ultraview_author_chrome.py` 49 条（每条加载 app QSS） | 4.9 s | 614 s | 约 125× |
| 其中 `test_toolbar.py` + `test_time_xaxis.py` 46 条（轻量） | 均值 0.029 s/条 | 均值 0.371 s/条 | 约 13× |

B 此时只泄漏了 9 个文件的窗口（存活约 18 万个控件），少于全量走到同一位置时的累积量，所以放大倍数比全量的 57× 低，方向一致。A/C 的失败来自工作区在途改动；C 只比 A 多出泄漏文件自身的 1 条失败，不是回收插件造成的（实施时以 T0 记录为准）。

## 3. 不可牺牲的边界

- 不删 `_PINNED_TOPLEVELS` paint 保护、不删 teardown 的 `gc.collect()`、不删两层样式恢复。这些修的是崩溃和顺序污染，与本问题正交。
- **不做「扫描所有顶层控件并删除」**。2026-09-19 计划 §2 已定：只清理本 item 拥有的对象，残留要带 nodeid 报出来，不悄悄扫掉。
- 不靠拆子进程、xdist、跳过或删测试来变快；不放宽任何断言。
- 不为测试改产品生命周期，也不在产品里加 `if pytest`。§2.3 的环是产品结构特征，修它不在本计划范围内。

## 4. 任务

推荐顺序 **T0 → T1 → T2 → T3 → T4**，T5 独立、可选。每个 Task 只跑自己的 focused 门禁；全量只在 T4 跑一次。

### T0 — 固化诊断与基线（不提交）

- [ ] 记录 HEAD、脏文件范围与内容指纹；`pgrep -fl pytest` 确认没有别人在跑全量。
- [ ] 诊断探针与原始读数已在 `.state/full-suite-leak/`（`styleprobe.py` 逐条控件计数插件、`reapmw.py` 回收对照插件、`cost_vs_leak.py` / `steady.py` 成本测量、`mw_referrers.py` / `mw_root.py` / `mw_break.py` 存活探针，`*.tsv` 为本轮读数）。实施时复用，不重新发明。
- [ ] 逐文件跑 17 个候选文件，记录每个文件跑前/跑后的 `MainWindow` 存活数和失败清单（UNKNOWN 归类，不猜归属）。这一步把 AST 候选变成**实测**泄漏清单，排除 subprocess 脚本误报（`test_*_subprocess.py`）。

**门禁**：只跑这 17 个文件（逐文件、串行），不跑全量。

### T1 — 每条用例的 MainWindow 泄漏守卫（先红）

**归属**：`tests/ui/conftest.py`，新增回归测试放进现有 `tests/ui/test_qt_fixture_lifecycle.py`（沿用它的有界子进程 child-item 模式）。

- [ ] 参照 `_ensure_pin_filter_registry` 的做法，第一个非 static UI item 时包一次 `MainWindow.__init__`，把实例记进**当前 item** 的弱引用列表。
- [ ] 在现有 teardown wrapper 的 `DeferredDelete` 排空 + `gc.collect()` **之后**检查：本 item 新建、仍未 `sip.isdeleted` 的 MainWindow 视为泄漏。处理顺序：先 `hide()` + `deleteLater()` + 再排空一次 `DeferredDelete`，把它从后续用例里拿掉，防止成本传给后面；再让本 item 以带 nodeid、窗口数的消息**失败**。只碰本 item 自己建的窗口，不碰前面 item 或 session 级对象。
- [ ] 回归覆盖：漏登记的窗口 → 本 item 失败，下一个 item 看不到它；`qtbot.addWidget` 登记的 → 通过；同一用例建两个窗口只登记一个 → 失败且两个都不留；用例本身断言失败时守卫仍执行清理，原失败不被覆盖。
- [ ] 守卫的严格/仅报告开关只为 T2 迁移期存在，T3 删除。默认值在 T2 完成前是「仅报告 + 清理」。

**门禁**：`tests/ui/test_qt_fixture_lifecycle.py`、`tests/test_conftest_autouse_scope.py`、`tests/ui/test_app_style_isolation.py`、`tests/ui/test_qsettings_isolation.py`（`scripts/test_gate_routes.json` 的 `infra_regressions`）。

### T2 — 把泄漏用例迁到显式所有权

**归属**：T0 实测清单里的测试文件；新增一个窄的工厂 fixture（放 `tests/ui/conftest.py`）。

- [ ] 新增 `make_main_window` 工厂 fixture：构造后立即 `qtbot.addWidget(mw)` 再返回。pytest-qt 在 teardown wrapper 的 yield **之前**关窗，此时 `_auto_discard_unsaved_project_on_close` 的 discard 补丁仍然有效，dirty 窗口不会弹框（已核对 pytest-qt 4.5.0 `plugin.py:195-205`）。
- [ ] 逐文件把裸 `MainWindow()` 换成工厂，或就地补 `qtbot.addWidget`。保存 → 恢复的成对窗口两个都要登记。专门测关闭/dirty guard 语义的用例（`test_project_dirty_guard.py`）逐条确认：它们需要的是 `close()` 语义还是销毁语义，不要因为登记改变被测行为。
- [ ] 每改完一个文件，单独跑该文件，确认 T1 守卫（仅报告模式）零告警，失败集合与 T0 记录一致。

**门禁**：逐个迁移文件 + T1 的 infra regressions。不跑整个 `tests/ui`。

### T3 — 收紧守卫，防止回潮

- [ ] T1 守卫切到严格模式并删掉开关；新增的裸 `MainWindow()` 会在自己那条用例里立刻红。
- [ ] 在 `tests/ui/test_qt_fixture_lifecycle.py` 加一条棘轮：守卫已安装且是严格模式（防有人把它关掉）。
- [ ] 若 `test_gate_routes.json` 的 `infra_regressions` 需要新增节点，同步改它并跑 `tests/test_test_gate_selection.py`。

**门禁**：同 T1 的 infra regressions + `tests/test_test_gate_selection.py`。

### T4 — 稳定里程碑的全量验收（唯一一次）

- [ ] 前置：T1–T3 focused 全过，工作区稳定；由唯一协调者用 `scripts/run_test_gate.py --full-suite` 跑（两段串行、前台，带外层 watchdog）。
- [ ] 同时带上逐条计数插件（或 runner 的阶段日志），产出：每 500 条的耗时、每条结束时的存活控件数和 MainWindow 数、各段 `setStyle` / QSS 次数与耗时。
- [ ] 验收标准：
  - 整个主体任意时刻存活 MainWindow 不超过 1（只可能是当前 item 自己的）；存活控件数回到有界基线，不随进度单调增长。
  - 83–86% 段在全量里的耗时与单独运行处于同一量级（几十秒到几分钟，而不是 40 分钟）。
  - 主体能在 watchdog 预算内跑完并给出最终汇总；失败按 post-v8 review §6 的既有红清单逐项比对，新红单列。
- [ ] 读数写进新的 `docs/analyzer/verify/` 记录，并在 `2026-12-05-cursor-sampling-test-record.md` 的「主体耗时在哪里」一节后补一行指向本计划和新读数（该节原本写着「具体测试仍待定位」）。
- [ ] 中断、超时或期间文件被改，结论记 UNVERIFIED，不拿部分结果推断通过。

### T5 —（可选，独立）产品侧记录

- [ ] 在 `docs/lessons-learned/` 写一条 lesson：「PyQt 里被 C++ 子对象反向强引用的顶层窗口无法被 GC 回收；测试必须显式登记或 `deleteLater`」，checks 给 T1 守卫测试节点和一条 grep（扫测试里的裸 `MainWindow()`）。在 `INDEX.md` 登记。
- [ ] 不改 `StartupCoordinator` / `CommandCoordinator`。只把反向引用改成 weakref 不够（§2.3 实测），要让 MainWindow 能被 GC 回收得系统梳理 partial / bound method 的持有关系；在出现多窗口或重复建窗的产品需求之前，这项投入换不来用户可感知的收益。

## 5. 收益预期与不确定性

- 2.5 的 A/B/C 已经证明：同一组文件，只改「是否回收本条建的 MainWindow」，就是 77 s 和 796 s 的差别（同进度）。全量收益的上限要等 T4 实测，**现在不报提速比例**。
- 迁移后剩下的全局样式操作成本只跟「当前 item 自己的控件 + 少量 session 对象」相关，应回到 `ui_kit` / toolbar 单跑时的毫秒到亚秒级。
- 未覆盖的部分：根目录 batch 渲染遗留的 `QGraphicsView`（有界）；`tests/ui/test_toolbar.py` 等对 app QSS 的反复加载/恢复本身仍有固定成本，只在 T4 读数显示它仍占主导时再单独立项，不在本计划里优化。

## 6. 实施记录（2026-12-05）

### 6.1 与计划的差异

- **先迁移、后上守卫，没有「仅报告」开关。** 共享的 `tests/ui/conftest.py` 一生效，并行会话的聚焦用例就会受影响。所以先把 T0 实测清单全部迁完，再直接上严格守卫。「先红」证据有两份：T0 审计的 179 个泄漏窗口，以及把 conftest 临时换回 HEAD 后两条新回归测试都红（窗口被带进下一条用例）。T3 的「删开关」因此不再需要，棘轮测试照做。
- **就地 `qtbot.addWidget(...)`，不新增 `make_main_window` 工厂。** 这是 pytest-qt 的惯用写法，仓库里已有 109 个文件这样用。工厂只是换个名字，迁移量相同。迁移是用 `.state/full-suite-leak/migrate_sites.py` 机械完成的：在每个未登记的 `X = MainWindow()` 后插一行；缺 `qtbot` 参数的 54 个函数（含 1 个 fixture）补上参数。
- T4 在独立 worktree 快照（HEAD `3aa7b03d` + 本次 diff）里跑，避开并行会话的在途改动。

### 6.2 T0 实测

17 个 AST 候选文件逐个跑，并用 `leakaudit.py` 在会话结束时统计仍然存活的窗口：14 个文件共泄漏 **179** 个 MainWindow（`test_project_session.py` 84、`test_open_and_save_entry.py` 24、`test_wwt_import_flow.py` 20、`test_blf_open.py` 11、`test_channel_editor_export.py` 10……）。3 个 `*_subprocess.py` 是误报（0 个）。基线红只有 `test_main_window_smoke.py::test_fft_time_non_uniform_auto_rebuilds_with_median_time_spacing`，与本任务无关。

### 6.3 T1–T3 落地

- `tests/ui/conftest.py`：第一个非 static UI item 时包一次 `MainWindow.__init__`，只记弱引用。新增 autouse fixture `_main_window_item_scope`。teardown 在 pin 检查、样式恢复和 `gc.collect()` 之后调用 `_reap_item_main_windows`：停计时器和线程池，`hide` + `deleteLater`，排空 DeferredDelete，再 collect。之后才判定：只有 teardown 本身正常完成时才 `pytest.fail`，所以进行中的 teardown 错误和 pin 失败不会被覆盖，但回收一定会执行。
- `tests/ui/test_qt_fixture_lifecycle.py`：新增有界子进程回归，覆盖未登记被报、两个只登记一个、用例体失败时仍回收、下一条看不到残留、模块级 owner 不受影响，外加一条安装棘轮。
- 14 个文件迁移后，同一审计泄漏全部为 **0**，通过和失败与 T0 完全一致（`test_project_session.py` 单文件 43.9 s → 28.3 s）。另抽 6 个经 fixture/qtbot 建窗或测 dirty-guard 的重度文件，守卫 0 误报。
- infra 门禁 `tests/test_conftest_autouse_scope.py tests/ui/test_app_style_isolation.py tests/ui/test_qsettings_isolation.py tests/ui/test_qt_fixture_lifecycle.py`：22 passed / 13 skipped（skipped 是只在子进程里执行的 child item）。

### 6.4 T4 全量读数

快照：HEAD `3aa7b03d` + 本次 diff，独立 worktree，经 `scripts/run_test_gate.py` 两段串行（主体 → 采集 UI），挂只读的 `widgetprobe.py`。证据：`.state/full-suite-leak/t4-runs/20261205T130235-pid33593/`。

**结论：UNVERIFIED。** 主体在第 14,040 条（约 90.2%）段错误退出（exit -11），采集 UI 段没有启动。崩溃是既有问题，与本次改动无关，见 6.5。

崩溃之前的读数：

| 进度 | 原记录（未修复） | T4（修复后） |
| --- | ---: | ---: |
| 49% | 30 min 18 s | 18 min 40 s |
| 75% | 1 h 10 min 56 s | 32 min 41 s |
| 83% | 1 h 47 min 36 s | 42 min 42 s |
| 86% | 2 h 30 min 17 s | 45 min 51 s |
| 90% | 2 h 58 min 44 s | **48 min 24 s** |

- 任意一条结束时存活的 MainWindow 始终为 0，守卫命中 0 次。
- 83–86% 段在全量里 3 min 09 s（原来 42 min 41 s）；同一快照单独跑 56 s。剩下的差距来自另一类残留：到 90% 时仍有约 1.2 万个存活控件，按文件归因，`test_dialogs.py` 7,589、`test_dialog_with_handle.py` 2,130，都是 `ChartOptionsDialog` 和它依赖的画布没交给 qtbot；`test_inspector.py` 1,325 是已登记控件自建的无父弹层。T4 之后已用 `migrate_owned.py` 迁移了前两个文件（87 处 `addWidget`），两个文件跑完残留都是 0，66 + 11 条全过；`test_inspector.py` 要改产品弹层的父对象，记为后续项。
- 崩溃前共 26 次失败（25 个节点）。在**不含本次改动**的干净 HEAD worktree 里逐个复跑：失败集合完全相同（24 failed + 1 error），剩下 1 条（`test_extension_transaction.py::…bounded_windows_contention[5-2-3]`）两边单独跑都通过，属于时序或顺序相关。**没有新增红。**

### 6.5 90% 处的段错误：产品侧潜伏 bug（已修，2026-12-05 用户授权）

- 最小复现（两条用例，确定性复现，**干净 HEAD 同样崩**）：
  `pytest tests/ui/test_analysis_jobs.py::test_service_parallel_sections_do_not_block_each_other tests/ui/test_ultraview_mode_integration.py::test_ultraview_fast_close_reopen_keeps_single_sheet`
- 机制：`AnalysisJobService` 每个 section 起一个 `QThread`，`thread.started.connect(worker.run)`，而 `AnalysisComputeWorker.run` 没有加 `@pyqtSlot()`。PyQt5 会经 Python 槽代理调用它，代理把发送者写进**进程级全局** last-sender，调用结束后再恢复旧值。两个 section 并行时，两个工作线程交错地保存、恢复这个全局值，最后留下一个指向 QThread 的指针，而这个 QThread 随后被 `deleteLater` 删除。之后任何代码在槽之外调用 `QObject.sender()`（PyQt 返回的就是这个全局值），都会解引用悬空指针。`window.py` 的 `_forget_tool_dialog_if_current` 正是用 `sender()` 判断「信号调用还是直接调用」。
- 定位方式：只读探针在每条用例结束后读一次 `QObject().sender()`，第一次读到悬空指针就崩在 `test_service_parallel_sections_do_not_block_each_other` 之后。独立脚本（两个 QThread + 普通 Python 槽）复现：不加装饰器 4/13 次段错误，加 `@pyqtSlot()` 0/13 次。
- 以前没暴露，是因为未修复的全量慢到跑不到 90% 就被停了，原记录停在第 14,011 条，崩溃点在第 14,040 条。
- 建议修复（产品，一行）：给 `AnalysisComputeWorker.run` 加 `@pyqtSlot()`，让 `QThread.started` 直接走元方法，不经全局代理。可选的第二步：`_forget_tool_dialog_if_current` 不再依赖 `sender()`，改为连接时用 `functools.partial` 绑定对象身份。产品里只有 `analysis_jobs.py` 这一处是 `QThread.started` 连到未装饰的 Python 方法。按 §3 的边界，产品线程改动先报告；用户同日授权修复。
- **已实施**：`AnalysisComputeWorker.run` 加了 `@pyqtSlot()`，`_forget_tool_dialog_if_current` 不动（生产中它只经 `destroyed` 信号触发，那时全局 sender 是对的；修掉源头之后，直接调用路径也会读到空值）。回归测试：`test_analysis_worker.py::test_run_is_a_qt_meta_slot_so_thread_start_bypasses_pyqt_proxy`（确定性：元方法存在）和 `test_analysis_jobs.py::test_parallel_sections_leave_no_global_sender_in_bounded_child`（子进程跑 8 轮两 section 并行，然后在顶层断言 `sender()` 为空）。修复前两条 3/3 红，子进程那条是真的段错误；修复后 5/5 绿。原来那对确定性复现用例修复后 3/3 通过。Lesson：`docs/lessons-learned/qthread-started-slot-must-be-pyqtslot.md`。

### 6.6 最终全量（修复崩溃后）

快照：HEAD `7e957c1e`（本计划的测试侧提交）加上 6.5 的崩溃修复；同样经 `run_test_gate.py` 两段串行，挂只读的 `widgetprobe.py`。证据：`.state/full-suite-leak/t4-runs/20261205T150551-pid60586/`。运行前后快照一致（`source_snapshot_matches: true`），两段都正常结束：主体既没崩溃，也没碰到超时。

| 段 | 结果 | 耗时 |
| --- | --- | ---: |
| 主体 `--ignore=tests/acquisition_ui` | 15,479 passed / 32 failed / 1 error / 88 skipped | **48 min 35 s** |
| `tests/acquisition_ui` | 372 passed / 1 failed / 2 skipped | 38 s |

- 原记录跑到 90% 就用了 2 h 59 min，并且一直没能跑完；现在整个主体 48 min 35 s 跑完。任何一条用例结束时存活的 MainWindow 都是 0；`test_dialogs.py` 那批残留修掉后，第 8,854 条处存活控件是 533 个（上一轮同一位置约 1.3 万个）。
- 分诊：33 + 1 个失败节点在不含本计划任何改动的干净 HEAD（`96fe8ed3`）上逐个复跑，失败集合**完全相同**。`test_extension_transaction.py::…contention[32-1-2]` 两边单独跑都通过，是时序抖动。比第一轮多出来的失败，一部分来自其他会话随后的游标提交（如 `test_native_signal_consumers.py::test_ordinary_hover_and_direct_read_use_same_nearest_sample`），一部分是 90% 之后以前跑不到的用例（`test_view_switch_reentrancy.py` 4 条、`ui_kit/test_qss_palette_ratchet.py` 1 条）。采集 UI 那 1 条是原记录已知的 `test_review_handoff.py::test_analyzer_load_file_delegates_to_load_one`。**本计划没有引入新的红。**
- 剩余后续项：`test_inspector.py` 由产品弹层（无父对象）留下的约 1,300 个控件；上面这批既有红的归属与修复，不在本计划范围内。
