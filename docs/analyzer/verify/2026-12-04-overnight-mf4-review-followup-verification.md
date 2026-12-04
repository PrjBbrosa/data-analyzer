# MF4 审查后续验证

日期 2026-12-04。工作区基于 `0324983d`。本地样本在未入库的 `testdoc/` 下，合成回归可在干净检出中运行。

## 共轴导入

- 无落点反例在修复前内核和两种实际 MF4 导入路径均抛 `ValueError`。修复后跳过事件通道，保留参考通道。合成 1 kHz 参考时钟在 4–6 s 缺录，100 Hz 连续通道在轴内补入的 199 个原始测量点全部零偏移。存在覆盖足够的连续次快时钟时，它会优先于断档后的有效覆盖不足 95% 的快时钟。
- 在 36 个本地 MF4 上执行 `scripts/probe_mf4_shared_axis_alignment.py --repeat 3`。先试 2 倍中位间隔，2.W04 多丢 1 点。采用仍能维持其原值保留率的 2.25 倍，5.W04 最大偏移由 8.23 ms 降到 4.39 ms。8 倍中位间隔用于识别记录断档，使容差封顶不把 W04 的普通时钟波动当成新栅格的补点区间。
- 性能列是探针的 v2−v1 导入差值，百分比基于真实子进程路径估计的 v1 总耗时。36 个样本全部打开，2.W04 的 6.3% 低于 10%，最大增量 101 ms 低于 200 ms。测量限当前 macOS 和本地文件。

| 样本 | 旧 v2 保留率 | 现 v2 保留率 | 最大时移，旧 → 现 | 导入增量 |
| --- | ---: | ---: | ---: | ---: |
| 单时钟样本 | 100% | 100% | 0 → 0 ms | — |
| yaundi | 99.9991% | 99.9991% | 4.43 → 4.43 ms | +1 ms |
| 2.W04 | 99.3977% | 99.3977% | 4.28 → 4.28 ms | +35 ms（6.3%） |
| 5.W04 | 99.0199% | 98.9783% | 8.23 → 4.39 ms | +101 ms（13.6%） |

## 游标

Cocoa、DPR 2.0。在产品 MainWindow 打开匿名合成 MF4，使用实际读数面板与 tooltip。图见 [单游标插值读数](2026-12-04-mf4-shared-axis-v2/V6-single-cursor-interpolated-tooltip.png)。自动化同时覆盖端点保持、带偏移的测量点、普通 CSV 和双游标差值。

## 原生跨时钟运算

- 四种计算栅格经项目文件编解码和通道日志重放，保留两路取值方法并复现结果。通道编辑器验证了普通运算、自定义表达式、下拉框关键词搜索和删除输入。Cocoa 在滚动至该区域后实测固定步长与两个下拉控件完整可见。
- macOS 上用真实 2.W04 取约 506.58 Hz 与 100.00 Hz 两路输入。选择最快输入和线性方法得到 153,718 个有限派生点，输出时刻全部来自所选快时钟。该文件的时间主通道显示单位为空，修正前可复现拒绝，合成红测保护此边界。
- [跨时钟 Spec](../specs/2026-12-04-native-cross-clock-derive-spec.md) 记录了采用的 TraceLab 规则和仍待核实的 CANape 行为。

## 历史红测

- 速查文案随 `a997b151` 的状态栏交互改写而被压缩，内存重查的含义仍在。恢复与现行导入 Spec、帮助和用户手册一致的句子「重新检查后仍可能无法导入」。
- `git bisect` 从 `943244d1`（绿）到 `176cd5f3`（红）定位到 `deca6de4`。叠加 View 恢复 Y 后测得宽 1487 px，最后一次左轴宽度实现后变为 1483 px，导致 AA 成本记忆键错位。延迟恢复的 Y 列提早实现，最终质量结算仍在 X/Y 完成后执行一次。原失败断言保留，AA 数值阈值不动。

## 外部设备

Windows 11 VM 注册状态为 `invalid`。尝试启动时 Parallels 报虚拟机配置文件无效。Windows Lite 构建、W04/yaundi 冻结版导入和 Windows 文件锁恢复均为 UNVERIFIED。

## 测试结果

- 汇总聚焦验证为 **524 passed、2 skipped、2 deselected**。其中主动排除了已在基线复现的 UltraView 字段顺序用例。补上空白时间主通道单位及更新跨时钟提示契约后，相关 owner 与边界 **42 passed**。
- 主套件（`--ignore=tests/acquisition_ui`）到 56% 后终止，结果为 **UNVERIFIED**。终止前输出中出现 6 项失败，按相同配置的收集顺序定位后，下面 5 项在 `0324983d` 复现。另一项原生派生的旧提示断言已跟随新文案更新并通过相关 owner。
  - `test_sniff_reads_bounded_bytes_even_for_long_line[_decode_lines-262144]`
  - `test_ultraview_field_is_last_and_positional_construction_unchanged`
  - `test_order_helpers_use_explicit_time_range`
  - `test_fft_time_skip_missing_source_warns_without_short_signal_reason`
  - `test_host_frf_result_while_peer_focused_keeps_host_facts`
- 独立的采集 UI 套件 **372 passed、2 skipped、1 failed**。失败为 `test_analyzer_load_file_delegates_to_load_one`，在 `0324983d` 同样复现 `IndexError`。
