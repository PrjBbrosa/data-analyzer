# 全量测试耗时与 90% 段错误：执行报告

- 日期：2026-12-06（工作在 2026-12-05 完成）。执行者：Claude。
- 触发：[`2026-12-05-cursor-sampling-test-record.md`](../verify/2026-12-05-cursor-sampling-test-record.md)。主体全量跑到约 90% 用了 2 h 59 min，最终没有跑完。
- 计划与完整读数：[`2026-12-05-full-suite-mainwindow-leak-plan.md`](../plans/2026-12-05-full-suite-mainwindow-leak-plan.md)。本报告是结论摘要，证据细节以计划 §2、§6 为准。
- 所有计时都是本机 offscreen 读数，只用来比较量级，**不是性能验收**。

## 1. 结论

| 问题 | 归属 | 状态 |
| --- | --- | --- |
| 全量越跑越慢，90% 处要 3 小时 | **测试侧**：测试里裸建的 `MainWindow()` 没交给 qtbot，永久泄漏 | 已修，`7e957c1e` |
| 跑到第 14,040 条（约 90%）时段错误 | **产品侧潜伏 bug**：`AnalysisComputeWorker.run` 缺 `@pyqtSlot()`，干净 HEAD 同样会崩 | 已修，随本报告提交 |

修复后主体全量 **48 min 35 s 跑完**，采集 UI 38 s 跑完，没有崩溃、没有超时、没有新增红。

## 2. 慢：MainWindow 跨用例泄漏

**机制。** MainWindow 在 PyQt 下不能靠 GC 回收：`StartupCoordinator`、`CommandCoordinator` 这些 C++ 子对象反向强引用窗口，还有大量 `functools.partial` 绑着窗口方法。所以 `MainWindow()` 之后如果不 `qtbot.addWidget`，整棵约 1,000–2,700 个控件的窗口树会一直活到会话结束。之后每次全局样式操作（`setStyle`、加载或清除 app QSS）都要把所有存活控件重新 polish 一遍。原记录 83% 处的原生采样 694/694 都落在 `QApplication::setStyle`，与这个机制一致。

**规模。** 14 个测试文件、131 个测试函数漏登记，全量累计泄漏 179 个窗口。最大的是 `test_project_session.py`，泄漏 84 个，位于 77%，正好是全量从 75% 起骤然变慢的位置。

**因果对照。** 同一组文件跑到同一进度：回收本条建的窗口用 77 s，不回收用 796 s。

**修复（`7e957c1e`，只改测试和测试基础设施）：**
- 14 个文件在每个 `MainWindow()` 后补 `qtbot.addWidget`。`test_dialogs.py`、`test_dialog_with_handle.py` 的 `ChartOptionsDialog` 及其画布也补了登记。
- `tests/ui/conftest.py` 包了 `MainWindow.__init__`，在 teardown 后删掉本条用例自己建的残留窗口，并让该条失败、报出 nodeid。只管本条，不扫全局顶层控件。
- 回归测试（有界子进程）与安装棘轮放在 `tests/ui/test_qt_fixture_lifecycle.py`。CLAUDE.md 加了护栏，并新增 lesson `test-mainwindow-must-be-owned.md`。

## 3. 崩溃：PyQt 全局 last-sender 悬空

**最小复现。** 两条用例，确定性复现：先跑 `test_analysis_jobs.py::test_service_parallel_sections_do_not_block_each_other`，再跑 `test_ultraview_mode_integration.py::test_ultraview_fast_close_reopen_keeps_single_sheet`。

**机制。**
- `AnalysisJobService` 用 `thread.started.connect(worker.run)` 启动工作线程，但 `run` 是普通 Python 方法。
- PyQt5 经槽代理调用这种方法。代理把发送者写进一个**进程级全局**变量，调用结束后恢复旧值。
- 两个分析分区并行时，两个线程交错地保存和恢复这个全局值，最后它停在一个随即被 `deleteLater` 删掉的 QThread 上。
- PyQt5 的 `QObject.sender()` 返回的就是这个全局值。之后 `window._forget_tool_dialog_if_current` 在槽之外调用 `sender()`，就解引用了悬空指针。

**为什么以前没发现。** 修复泄漏之前，全量慢到跑不到 90% 就被人停了。原记录停在第 14,011 条，崩溃点在第 14,040 条。

**修复。** 给 `AnalysisComputeWorker.run` 加 `@pyqtSlot()`，让 Qt 直接调用元方法，不经代理。同文件其他槽本来就有装饰器。产品里只有这一处是 `QThread.started` 连到未装饰的方法。`_forget_tool_dialog_if_current` 没有改动：生产中它只经 `destroyed` 信号触发，那时全局 sender 是正确的。

**验证。**
- `test_analysis_worker.py::test_run_is_a_qt_meta_slot_so_thread_start_bypasses_pyqt_proxy`：元方法必须存在。
- `test_analysis_jobs.py::test_parallel_sections_leave_no_global_sender_in_bounded_child`：子进程跑 8 轮两分区并行，再断言 `sender()` 为空。
- 修复前，两条新回归测试各跑 3 次全红，其中子进程那条是真的段错误；修复后各跑 5 次全绿。
- 原复现对修复后 3/3 通过。
- 独立脚本（两个 QThread + 普通 Python 槽）：不加装饰器 13 次里 4 次段错误，加了 0 次。
- 使用该服务的消费者文件和 UI 护栏都跑过，失败只有已知的既有红。
- Lesson：`qthread-started-slot-must-be-pyqtslot.md`。

## 4. 最终全量

快照：HEAD `7e957c1e` 加上崩溃修复。在独立 worktree 里经 `scripts/run_test_gate.py --full-suite` 两段串行运行，挂只读计数探针。运行前后快照一致（`source_snapshot_matches: true`）。证据在 `.state/full-suite-leak/t4-runs/20261205T150551-pid60586/`。

| 段 | 结果 | 耗时 |
| --- | --- | ---: |
| 主体 `--ignore=tests/acquisition_ui` | 15,479 passed / 32 failed / 1 error / 88 skipped | **48 min 35 s** |
| `tests/acquisition_ui` | 372 passed / 1 failed / 2 skipped | 38 s |

累计耗时对比：

| 进度 | 修复前（原记录） | 修复后 |
| --- | ---: | ---: |
| 49% | 30 min 18 s | 18 min 40 s |
| 75% | 1 h 10 min 56 s | 32 min 41 s |
| 90% | 2 h 58 min 44 s | 48 min 24 s |
| 100% | 未跑完 | 48 min 35 s |

- 任何一条用例结束时存活的 MainWindow 都是 0，守卫命中 0 次。
- 83–86% 段在全量里的耗时从 42 min 41 s 降到 3 min 09 s；同一快照单独跑这一段要 56 s。

**失败分诊：没有新增红。** 全部失败节点在不含本次任何改动的干净 HEAD `96fe8ed3` 上逐个复跑，失败集合完全相同。只有 `test_extension_transaction.py::…contention[32-1-2]` 例外，它两边单独跑都能通过，是时序抖动。既有红按文件分布：

| 文件 | 条数 |
| --- | ---: |
| `ui/test_analysis_multiview_integration.py` | 4 |
| `ui/test_view_switch_reentrancy.py`（以前跑不到 90% 之后，第一次暴露） | 4 |
| `ui/test_overlay_grid_ticks.py` | 3 |
| `ui/test_task4_cache_invalidation.py` · `ui/test_mf4_native_project_migration.py` · `ui/test_toolbar_section_contract.py` · `ui/test_inspector.py` | 各 2 |
| `test_loader_resource_limits.py` · `test_project_io.py` · `ui/test_analysis_view_comparison_regressions.py` · `ui/test_frf_main_window.py` · `ui/test_import_coordinator.py` · `ui/test_main_window_smoke.py` · `ui/test_native_signal_consumers.py` · `ui/test_pinned_cursor_facts.py` · `ui/test_pinned_cursor_panels.py` · `ui/test_smart_default_weighting.py` · `ui/test_ultraview_board_hit_routing.py` · `ui_kit/test_qss_palette_ratchet.py` · `acquisition_ui/test_review_handoff.py` | 各 1 |

完整节点清单在 `.state/full-suite-leak/t4b-failed-nodes.txt`。

## 5. 方法上的教训

- 诊断期的计数探针曾把 `QApplication.setStyle` 替换成普通函数。它在 PyQt5 里是静态方法，替换后每次实例调用都抛 `TypeError`，污染了一轮 T4 和早期 A/B 的绝对读数。那些运行已隔离，计划 §2 写了更正。以后写探针只读计数，不替换 Qt 静态方法。
- 全量变慢时，先统计每条用例结束时的存活控件数，再看样式恢复钩子。

## 6. 后续项（不在本次范围）

1. `test_inspector.py` 留下约 1,300 个控件，来源是产品弹层没有指定父对象，修复要改产品代码。
2. 第 4 节列出的既有红需要分别归属和修复，其中 `test_view_switch_reentrancy.py` 的 4 条是第一次在全量里出现。
   **2026-12-06 已处理**：30 条测试侧、3 条产品侧，全部修复，见 `../plans/2026-12-06-full-suite-known-red-triage-plan.md` §7。复跑全量时出现过一次段错误（98%，`tests/ui_kit/test_motion_button.py` fixture 的 `qApp.setStyleSheet`），下一次未复现；当时存活约 2,700 个控件，与第 1 项同类，并入第 1 项一起查。
3. 可选加固：`_forget_tool_dialog_if_current` 不再依赖 `sender()`，改为连接时用 `functools.partial` 绑定对象身份。根因已经修掉，这一项不紧急。
4. 两个 worktree 留在 `.state/full-suite-leak/` 供复用：`snapshot`（`7e957c1e` + 修复）和 `baseline`（干净的 `96fe8ed3`）。不再需要时用 `git worktree remove` 清理。
