# CAN 日志打开速度验收

日期 2026-12-11。对应 [Spec](../specs/2026-12-10-can-log-open-speed-spec.md) §5 的 A1–A10，[Follow-up Plan](../plans/2026-12-10-can-log-open-speed-followup-plan.md) T6。

- 机器：原 Windows 性能机，Windows 11 26300 x64，Intel i7-10810U，16 GB。项目 `.venv`（x64 Python 3.12.10）。
- 代码：`main` @ `03b683d4`，已含 CAN follow-up T1–T5、T7，以及多 DBC 兼容计划的 T1–T3（`352c6dcf` 起）。
- 样本：`testdoc/X13` 的 34 个 BLF（25 个 200 MiB），DBC 为 `testdoc/X13 dbc` 下 3 份；计时只用 `SBW_PPV_PCAN1_V5.0_250826.dbc`。
- 计时都在真实窗口里（`QT_QPA_PLATFORM=windows`），从选中文件到通道登记完成；DBC 确认框和大文件确认框按「用户停留」排除。
- 原始读数：[timing-windows-20261211.json](2026-12-10-can-log-open-speed/timing-windows-20261211.json)、[compare-windows-20261211.json](2026-12-10-can-log-open-speed/compare-windows-20261211.json)。

## 结论

| 项 | 结论 | 读数 |
| --- | --- | --- |
| A1 200 MiB L036 | **PASS**（必须线）；目标线中位数达到，cold 最慢一次未达 | 空闲约 7 GiB，每次单独进程，各 5 次（中位 / 最慢）：cold 13.17 / 18.98 s，early 13.89 / 14.76 s，warm 13.30 / 13.86 s。空闲不足时拒绝，见下 |
| A2 36.6 MiB L014 | **PASS**，达目标线 | cold 3.69 / 3.88 s，early 3.52 / 3.67 s，warm 3.02 / 3.20 s。同机改前基线 `d820eda1` cold 5.16 / 5.27 s |
| A3 帧级 oracle | **PASS** | 34 个文件，列式读帧与 python-can oracle 的时间戳、通道、ID、长度、数据逐位一致 |
| A4 解码 oracle | **PASS** | 34 个文件（含 200 MiB，探针内临时放宽预算）的 `<raw>` 与 SBW 解码结果逐位一致 |
| A5 / A6 合成用例 | **PASS** | owner 用例在本机通过（见「测试」） |
| A7 探测等价 | **PASS** | 34 个文件 × 3 份 DBC，摘要上的探测与帧列表上的逐字段相等 |
| A8 内存 | **PASS** | L036 解码子进程峰值工作集 1,338 MiB、提交 1,679 MiB，预算记账 1,370 MiB（上限 1,829 MiB）；扫描子进程 450 / 793 MiB，记账 345 MiB。L014 解码 300 / 641 MiB，记账 271 MiB |
| A9 取消与进度 | **PASS**（解码阶段修复后，`57961d02`） | 扫描阶段取消到返回 0.031 s，子进程已回收；进度单调，100 % 只发一次。解码阶段改前 2.03 s / 0.95 s，改后 5 次为 0.06–0.31 s，见下 |
| A10 流程不变 | **PASS** | 源码与 Lite 冻结包各在真实窗口走一遍，见下 |

### A1 的内存分档

Spec 修订后的 A1：空闲内存 ≥ 6 GB 时必须成功，不足时必须在解码前拒绝并讲清原因。

- 成功：上表 15 次全部成功，开前空闲 6.92–7.09 GiB，均为 43 个通道。
- 拒绝：同进程连续测量时空闲内存降到 5.3–5.4 GiB，3 次都在扫描后、解码前以 `can_decode_precheck` 拒绝，请求 1,538,873,920 B，上限 1.40–1.43 GB；从选中文件到拒绝 5.3–6.3 s，没有起解码子进程。按产品文案函数，这次拒绝的提示是：「本次未导入此文件。这份 CAN 日志按所选 DBC 解码需要约 1,468 MiB 导入内存，按当前空闲内存，单次导入最多约 1,367 MiB。关闭其他程序、空闲内存达到约 5.8 GB 后再打开即可；也可以换成只含所需报文的 DBC。」实测门槛约 5.73 GiB 空闲，与 Follow-up T5 记录一致。
- UNVERIFIED：低内存时真实窗口里弹出的错误框没有截图（探针禁止模态框，只记录了它出现）。

**测量注意**：`probe_can_log_open.py timing` 在同一进程里每次新建 MainWindow，而 MainWindow 收不进 GC，每次 L036 打开会让该进程多占约 0.65 GiB。同进程连测 L036 时空闲内存会一路降到门槛以下，后几次必然被拒。本记录的 L036 数据改为每次单独起进程测；L014 及更小的文件不受影响。产品里只有一个窗口，没有这个累积。

### A9 解码取消：发现与修复

**发现**：`decode_can_columns` 原先只在报文之间查取消（`for aid, start, end in …` 循环开头）。L036 每个报文组约 200 万帧，向量化解一组约 0.9–1.0 s，中间不查取消。第一次取消落在解码刚开始，2.0 s 的取消宽限到期后父进程强制回收子进程（2.03 s）；第二次 0.95 s 时恰好碰到下一个检查点。扫描阶段和 cantools 逐帧回退的取消粒度没有问题。

**修复**（`57961d02`，`can_decode.py`）：`_decode_message_vectorised` 在每个信号缩放前查取消，`decode_can_columns` 在分组排序后再查一次。L036 解码内两个检查点之间最长 0.34 s（开头那次 870 万帧的稳定排序，numpy 无法中途打断），其余 0.03–0.10 s。新增用例 `test_vectorised_decode_polls_cancel_between_the_signals_of_one_message`、`test_cancel_inside_one_message_stops_before_its_next_signal`，改前红、改后绿。

**改后实测**（真实子进程，L036 + SBW DBC，[原始读数](2026-12-10-can-log-open-speed/timing-windows-20261211.json) 的 `a9_decode_cancel_after_fix`）：

| 取消时刻 | 改前 | 改后 |
| --- | ---: | ---: |
| 解码刚开始（排序阶段） | 2.03 s，宽限到期强制回收 | 0.28 s |
| 解码开始后 0.3 s | — | 0.31 s |
| 第一个报文中途（+0.7 s / +1.2 s） | — | 0.06 / 0.06 s |
| 第二个报文中途 | 0.95 s | 0.08 s |

子进程全部以退出码 1 回收。另有一次（阈值 0.5、不延迟）父进程在子进程完成前没有看到 0.4 之后的进度事件（进度快照只留最新一条），脚本没发出取消，导入正常完成，不计入。

Codex 早先的 A9 脚本要等进度超过 0.7 才取消，但 `load_can_log` 的进度到 0.655 就直接跳到 1.0，那次实际没有取消，所以这里另写了 `.state/win-accept-20261211/a9b.py`。

### A10 真实窗口走查

源码运行与 Lite 冻结包（`dist/TraceLabAnalyzer8.5.1`，218.3 MB）各走一遍，窗口标题 TraceLab v8.5.1：

1. 单文件打开：附近 DBC 确认框 → 登记成功；
2. 选错 DBC：提示「选择的 wrong.dbc 无法解码 …_L031.blf。请重新选择 DBC。」→ 重新选择 → 登记成功；
3. 多文件共用 DBC：两个文件都登记；
4. 保存项目后重开：3 个来源全部恢复；
5. 打开过程中取消：没有登记新文件。

冻结 Lite 导入子进程读 L031 的结果与源码一致。

## 测试与构建

- 聚焦用例（io owner、CAN UI、`ui/test_project_session.py`）：首轮 308 passed、13 failed，与 Modular 构建同时跑。其中 10 条 `tests/ui/test_batch_blf_dbc_context.py` 是本机既有红（`waitUntil` 等 registry 探测超时，以及一条 Windows 路径分隔符断言），重跑仍红。另 3 条重跑转绿：两条 `test_blf_open.py` 是因为 `--basetemp` 放在了 `.state/win-accept-20261211/pytest` 下，产品向上 4 层找附近 DBC 时扫到走查用的 `wrong.dbc`，属于测试环境污染；`test_malformed_remove_is_reported_without_aborting_project_restore` 是本机 cp1252 解码问题。
- Lite 构建 PASS，offscreen、Windows render、importer 三项后置检查 PASS。
- Lite-modular 构建首轮在 `extension-combinations` 后置检查失败：一个探针子进程超过 30 s 被回收，当时同机在跑重负载任务。负载结束后用同一构建单独复测，5 个组件组合全部 PASS。
- 未跑全量。
- A9 修复后（`57961d02` 的工作区，提交前）：`tests/test_can_decode.py` `test_can_columns.py` `test_blf_loader.py` `test_can_multi_dbc.py` `test_dbc_cache.py` 155 passed、1 skipped、1 failed；`tests/test_import_process.py -k "can or blf or cancel"` 28 passed、1 skipped。失败的 `test_can_multi_dbc.py::test_cantools_alone_refuses_these_files_together` 断言的是 cantools ≥ 45.2 自身的行为，本机 `.venv` 是 cantools 42.0.3，用例不经过产品代码，与本次改动无关。

## 未完成

- 低内存拒绝框的真实窗口截图。

版本：用户决定不升版本（2026-12-11），这批 CAN 改动写进 v8.5.1 使用说明的 changelog 与「音视频与总线录制」卡片。
