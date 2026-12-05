# 2026-12-05 游标采样测试记录

游标抽查、Pin 恢复、相关护栏与 Cocoa 脚本验收均有通过结果。按用户指示在约 90% 停止主体全量，T6 记 **UNVERIFIED**。

## 定向检查与 Cocoa

| 检查 | 结果 | 耗时 |
| --- | --- | ---: |
| T0 在途改动，双游标空心圆和导入速查 | 44 通过 | 1.11 s |
| 主定向检查，含游标、Pin、MF4 原生读数、T4 既有红修复、护栏与 asammdf/BLF | 481 通过，504 按定向条件排除 | 42.89 s |
| Custom X 与打包导入边界 | 30 通过、1 跳过 | 1.28 s |
| Cocoa 实际主窗口，MF4 和 CSV 各跑分屏及叠加 | 4 组通过，合计 1 个脚本用例 | 4.66 s |
| Cocoa 悬停热路径，24 通道 × 150,000 点 | 分发 p95 1.92 ms，计划上限 2.156 ms | 每组 60 次计时移动 |

旧实现上的 4 个游标行为反例均失败。旧项目的 Pin 在 0.123 s 原来取右邻的值 13，修复后取 0.120 s 测量点的值 12。原生采样缺口与重复记录、共轴测量掩码、Custom X 的分支行为都有各自的定向检查。Cocoa 的逐场景数据、截图及性能条件见[验收记录](2026-12-05-cursor-sampling-acceptance.md)。

## 两段全量的结果

两段测试使用以 `0362137a` 为基底、仅复制本轮文件的独立 worktree。运行前后的 HEAD、脏文件范围和文件哈希一致。全量由原计划 T6 要求触发。

| 检查 | 结果 | 耗时 |
| --- | --- | ---: |
| 主体首次收集 | 隔离 worktree 缺扩展管理器专用 `.state/extension-manager-tuf`。pytest 在收集阶段退出，随后接入现有的专用环境 | 21.23 s |
| 采集 UI 全量 | 372 通过、2 跳过、1 失败 | 38.55 s |
| 采集 UI 唯一失败在 8.5.0 发版点复跑 | `test_review_handoff.py::test_analyzer_load_file_delegates_to_load_one` 在 `29f1d601` 同样失败。断言期望调用旧 `_load_one` 入口，当前入口实际走异步导入 | 0.70 s |
| 主体接入专用依赖后 | 到约 90% 时按用户指示停止。SIGINT 投递后进程仍在运行，随后用 SIGTERM 结束，退出码 143 | 约 2 h 59 min |

首次主体收集退出后，采集 UI 跑完。主体修正收集环境后实跑一次，到约 90% 停止。主体日志中已有失败标志，但 pytest 未生成最终汇总及完整节点名，主体失败尚未分诊。T4 计划内的既有红已在定向阶段对照 `29f1d601` 并处理，见[分诊台账](../reviews/2026-08-15-post-v8-batch-review.md#2026-12-05-游标跟进分诊)。

## 主体耗时在哪里

| 主体累计进度 | 累计墙钟时间 |
| --- | ---: |
| 约 49% | 30 min 18 s |
| 约 75% | 1 h 10 min 56 s |
| 约 83% | 1 h 47 min 36 s |
| 约 86% | 2 h 30 min 17 s |
| 约 90%，收到停止指示 | 2 h 58 min 44 s |

主体进程在收到停止指示时已累计约 **168 min CPU 时间**。约 83% 处做了 1 秒 macOS 进程采样，主线程的 694 个样本全部落在 `QApplication::setStyle(QString const&)` 及其下游，其中 628 个位于同一条 Qt Widgets 内部调用路径。调用栈包括 Qt 事件分发和 PyQt 包装。全程耗时分布和触发样式切换的具体测试仍待定位。

Qt 样式是会话级状态，现有测试在两处做样式快照与恢复。[tests/conftest.py](../../../tests/conftest.py#L38) 的 `_restore_app_style` 覆盖整个测试根目录，[tests/ui/conftest.py](../../../tests/ui/conftest.py#L650) 的 `_restore_item_app_style` 覆盖 UI 测试。Qt 样式变化会向现存控件传播样式事件。后续可从慢段的用例级 setup、call、teardown 时长开始，在两个恢复入口记录 `setStyle` 的调用次数、耗时及当时的存活控件数，用于区分样式切换频率与控件数量两个因素。

> **后续定位（同日）**：主体变慢的原因是测试里裸建的 `MainWindow()` 永远不会被回收，存活控件越积越多，全局样式变更时要把它们全部 repolish。修复后主体完整跑完只要 48 min 35 s。约 90% 处还有一个与本次游标改动无关的 PyQt sender 段错误，也已修复。详见 [MainWindow 泄漏治理计划](../plans/2026-12-05-full-suite-mainwindow-leak-plan.md) §6。

本地证据保存在 `.state/cursor-sampling/`。包括[主体日志](../../../.state/cursor-sampling/integration-main.log)、[采集 UI 日志](../../../.state/cursor-sampling/integration-acquisition.log)、[进程采样](../../../.state/cursor-sampling/integration-stack.txt)与[运行前](../../../.state/cursor-sampling/integration-before.txt)及[运行后](../../../.state/cursor-sampling/integration-after.txt)快照记录。
