# 小文件秒开 Plan

2026-12-23 · **第 2 版** · 状态：T1–T4 和 T5 的测量包已合入 `main`（用户 2026-12-23 决定在观察期内提前合入）；新版在 Windows 虚拟机达到全部必须线，**实体机新旧对比未做** · [Spec](../specs/2026-12-23-instant-file-open-spec.md) · 基线 `d4fd74cd`（v8.6.8）

**目标**：小文件在实体 Windows 电脑上从松手到通道可选不超过 1 秒，数据结果不变。

## 1. 顺序

| 任务 | 内容 | 主要收益 | 何时 |
|---|---|---|---|
| T0 | 实体机基线 | 确定验收线 | 随时，用户跑一次 |
| **T1** | **候命进程没准备好时等它** | 快速拖入时少等一段；一行改动 | 现在（缺陷修复） |
| **T2** | **一个进程常驻，连续读取** | 所有格式、多文件、CAN、连续打开 | 解冻后 |
| T3 | MF4 两处读取优化 | 通道多的 MF4 | T2 后 |
| T4 | 项目恢复用常驻进程 | 多文件项目 | T2 后 |
| T5 | 实体机验收与收尾 | — | 最后 |

- 每个任务单独提交、单独可回退。T1 和 T2 之后各出一个包给用户试。
- 同一时间只有一个会话修改 `import_process.py`、`import_worker.py` 和 `import_coordinator.py`。

## 2. 通用规则

- 开工前核对 `HEAD`、工作区和正在跑的全量，只提交自己的文件。
- 先写失败用例，再改代码。只跑列出的用例和护栏，**不跑全量**；全量留给发版。
- 数据对照：改前用 `scripts/probe_format_open_speed.py oracle` 记录全部可用样本，改后 `compare` 须 0 项差异。
- Mac 计时只作方向，验收只认实体机。
- 不放宽预算、超时和现有性能上限来换通过。

## 3. 任务

### T0　实体机基线

- [ ] 用户运行已交付的测量包（`dist/TraceLab-Windows-Measure-8.6.8.zip`）一次，发回结果。
- [ ] 按结果修订一次 Spec §2 的验收线，写明改了什么。

**用例**　不改代码，不需要。
**停止**　用户暂时不能跑时，T1 照常进行，但不能宣布达标。

### T1　等候命进程

- [ ] `import_coordinator.py` 的 `_install_idle_readers()`：主窗口候命进程传入等待上限。两处共用的 `CAN_DECODE_CLAIM_WAIT_SECONDS` 改成不带 CAN 的名字。
- [ ] 更新 `MdfImportPrewarm` 说明中“0 (the MF4 slot) drops it at once”一句。
- [ ] 写 lesson“没赶上就丢弃”，在 `INDEX.md` 登记。

**新增用例**
- 主窗口装上的候命进程，在准备途中收到 MF4 和 CSV 请求时，只启动一个进程且结果正确。
- 等待中取消，能及时停止且不留进程；准备失败，立即走冷启动。
- 类的默认值仍为不等待，所以现有 `test_mdf_prewarm_claim_does_not_wait_for_a_preparing_child` 应保持通过。

**用例**　`tests/test_import_process.py`、`tests/ui/test_import_coordinator.py`、`tests/ui/test_mf4_import_flow.py`
**护栏**　`tests/ui/test_import_boundaries.py`、`tests/ui/test_main_window_state_ownership.py`、`tests/test_broad_except_ratchet.py`
**通过**　Mac 上拖入 0.12 秒后松手，10/10 用上候命进程；Windows 打包版闲置 40 秒后快速拖入，5/5 用上。
**停止**　T6 的全量仍在运行时不合入，不改它的候选目录。

### T2　常驻并连续读取

分三个提交。

**T2a　先在 Windows 上验证原型**（放 `.state/`，不进产品代码）
- [x] 混排读取与逐个新进程读取 0 差异。
- [x] 每次读完立即改名、覆盖、删除源文件，全部成功；结果目录能删除。
- [x] 记录常驻工作集和就绪时间。打包版未测，在 T2b 之后补；届时要量真正的读取进程，外层进程只有约 4 MB。

**T2b　连续读取协议**
- [ ] `import_process.py`、`import_worker.py`：每请求一个私有目录，按 `outcome.json` 判断完成，更换规则和资源超限重读按 Spec S2 第 1–4 条。
- [ ] `import_coordinator.py`：删除 `_prewarm_mdf` 和 `_prewarm_family` 的切换；取消 30 秒退出；一次性受限尝试前释放常驻进程。
- [ ] 防残留、防循环启动、低内存退回按 Spec S2 第 7、8 条。
- [ ] 握手文件重试、换进程顺序、临时目录清理按 Spec S2 第 9–11 条。
- [ ] 核对 BLF 等按基线校准的内存预算，常驻后不能误拒。

**T2c　各格式库补齐，CAN 并入**
- [ ] 就绪后逐个加载其余的库，包括音视频和 CAN。
- [ ] 删除 `_can_decode_prewarm`、`_arm_can_decode_reader()` 和 `preload_can` 路径，以及只为它们存在的用例。冷启动的 CAN 进程仍跳过 asammdf。
- [ ] 更新 2026-11-19 Spec I2，注明由本 Spec 替换；更新 lesson `import-prewarm-lazy-import-silently-unwarms.md` 的预载清单。

**新增用例**
- 好、坏、好三个文件：坏文件给出原来的错误，下一个文件用新进程且结果正确。
- 读取中崩溃、超时、取消、资源超限，各自只影响自己。迟到的结果不会被下一个请求采用。
- 常驻进程里资源超限后，按 Spec S2 第 4 条决定是否重读；重读成功则正常打开，仍超限才提示，且只重读一次。
- 内存增长、请求次数、扩展组件变化、私有目录被删，都会更换进程，文件照常打开。
- 打开 `outcome.json` 或 `request.json` 被短暂拒绝时，重试后成功；一直被拒绝时有上限地报错，不会等到超时。
- 用事件固定时序：坏文件刚失败、旧进程还没退出时打开好文件，由新进程读取并成功。
- 上一个文件的诊断日志不出现在下一个文件的错误里。
- MF4 → BLF → MF4 → CSV 混排，与逐个新进程读取一致。
- 隐藏、关闭窗口、切换项目后，没有残留进程和目录。杀掉父进程，读取进程自行退出（macOS、Windows 各一）。
- 准备途中来请求立即处理；`av`、scipy 缺失仍能就绪。
- 低内存时读完即退。

**用例**　T1 全部用例，加 `tests/test_import_transport.py`、`tests/test_import_limits.py`、`tests/ui/test_import_coordinator_local.py`、`tests/ui/test_project_replacement_contract.py`、`tests/test_can_columns.py`、`tests/test_can_decode.py`、`tests/test_can_multi_dbc.py`、`tests/ui/test_dbc_choice_dialog.py`、`tests/ui/test_pending_open_paths.py`、`tests/ui/test_load_progress_and_heavy_confirm.py`
**护栏**　T1 的护栏，加 `tests/test_native_import_boundaries.py`、`tests/test_startup_import_boundary.py`、`tests/test_extension_import_boundary.py`、`tests/ui/test_no_lambda_signal_connections.py`
**通过**　混排对照 0 差异；Mac 上 5 个小 MF4 ≤ 250 ms、小 BLF ≤ 250 ms；窗口首帧不变差；Windows 打包版 A1–A5 达标，关窗后无残留。
**停止**
- T2a 出现数据差异或占住源文件且无法解决：放弃连续读取，只做“常驻、用一次就退”，多文件和 CAN 不承诺达标。
- Windows 常驻工作集超过 250 MB，或启动后 3 秒内的操作明显变慢：先减少补齐的库，再请用户决定。

### T3　MF4 读取优化

- [ ] `asammdf_compat.py`：先列出 `Channel` 的全部可变成员，确认两处调用后没有原地修改，再按审核版本启用浅复制。
- [ ] `import_transport.py`：清单分批编码。
- [ ] 两项分别提交，分别记录收益。

**新增用例**
- 浅复制的字节偏移、无效位、名称、换算结果与原函数一致；修改一个通道不影响另一个；未审核版本用原函数。
- 分批编码与原编码逐字节一致，节点数取 0、1、511、512、513；超上限时拒绝且不留半成品。

**用例**　`tests/test_mdf_native_reader.py`、`tests/test_mf4_loader.py`、`tests/test_import_transport.py`、`tests/test_loader_resource_limits.py`、`tests/ui/test_mf4_import_flow.py`，以及 asammdf 步长修正的现有用例
**护栏**　`tests/test_native_import_boundaries.py`、`tests/test_broad_except_ratchet.py`
**通过**　`testdoc/` 全部 MF4、两种读法 0 差异；`yaundi` 在 Mac 上普通读法 ≤ 320 ms（只计读取和接收）；峰值内存不增加超过 5%。
**停止**　任何样本有差异，撤回对应的那一项。

### T4　项目恢复用常驻进程

- [ ] 从提交记录和文档查明恢复时逐个冷启动的原因，写进本文。
- [ ] 没有冲突，就让恢复使用常驻进程，保留现有的失败提示和身份匹配。
- [ ] 同步修改钉住“恢复时丢弃候命进程”的用例，提交说明写清是有意改约定。

**用例**　`tests/ui/test_project_replacement_contract.py`、`tests/ui/test_project_session.py`、`tests/ui/test_import_coordinator.py`
**护栏**　同 T1
**通过**　含 5 个以上文件的项目，恢复内容与改前一致，读取时间下降。
**停止**　原因是数据或身份安全，关闭本任务并记录。

### T5　实体机验收与收尾

- [ ] 扩展测量包：各格式小文件、连续打开、5 个小 MF4、小 BLF、5 万格 Excel。
- [ ] 同一台实体机跑新旧两版，按 Spec §2 的 A1–A8 给出对照表，写入 `docs/analyzer/verify/`。没测到的写“未验证”。
- [ ] 核对关窗后无残留进程和临时目录、常驻内存、启动首帧。
- [ ] 更新 Spec、本文状态和发版时的更新说明。
- [ ] 仍不达标的场景，列出剩余时间花在哪里，再决定是否做“拖进窗口就开始读”。

**用例**　`tests/test_windows_measure_kit.py`、`tests/test_fluency_results.py`、`tests/test_startup_timing.py`
**通过**　A1–A8 的必须线全部满足。目标线未达到的写明差距。

## 4. 回退

| 任务 | 回退方式 |
|---|---|
| T1 | 去掉等待参数 |
| T2 | 撤回 T2c 恢复 CAN 专用进程；再撤回 T2b 恢复一个文件一个进程。T1 仍有效 |
| T3 | 两项各自独立撤回 |
| T4 | 恢复项目时重新逐个冷启动 |

## 5. 完成记录

实施时逐项填写：提交号、用例结果、Mac 与实体机读数、未验证项。

### T1（2026-12-23，`c0e82c89`，分支 `fix/import-reader-wait`，基点 `8312b1c7`，已合入 `main`）

- 主窗口候命进程使用 5 秒等待上限。顺带修正：闲置到期或准备失败的进程，回收前就宣布不再准备，否则等待方会白等回收。
- 新增 8 条用例，改前失败。用例和护栏 265 通过、2 跳过，另有相关文件合跑 294 通过、3 跳过。没有跑全量。
- Mac，准备开始 0.12 秒后松手：用上候命进程由 0/10 变为 10/10，小 MF4 414 → 329 ms，`yaundi` 893 → 817 ms。
- Windows 虚拟机（源码，读取级别，40 次）：全部用上候命进程。安静的 4 轮中位数，MF4 在准备开始 0.2 / 0.4 / 0.8 秒后松手，943 → 736、972 → 514、927 → 104 ms。
- 代价：会话首次打开的是 CSV，且松手极快。0 秒松手 Mac 约慢 0.1 秒，Windows 虚拟机约慢 0.3 秒；0.2 秒松手约慢 0.1 秒；0.4 秒起更快。
- 未验证：Windows 打包版和实体机。

### T2a（2026-12-23，Windows 虚拟机，只跑原型，未改产品代码）

- 数字见 Spec §1.4。结果 0 差异，不占用源文件，没有触发停止条件。
- 原型需要两处修正才稳定：握手文件短暂拒绝时重试；换进程时先清可用状态。修正后连续 4000 次成功。
- 未验证：冻结打包版、实体机、大于 51 MB 的文件、低内存、取消和崩溃后的复用、启动后 3 秒内的操作。
- 原始数据在本机 `.state/open-speed-20261223/windows/`（不入库）。

### T0（2026-12-23，用户实体机，8.6.8 测量包，不含 T1）

- 小 MF4 松手到登记，EXE / 源码：闲置后快速拖入 2.0 / 2.8 秒，慢慢拖入 0.33 / 0.32 秒，刚启动 0.85 / 1.17 秒。读取进程准备 1.7 / 2.5 秒。
- 平时可用内存约 1.7–2.1 GiB，低内存线因此由 2 GB 改为 1 GiB。
- 用户自己的 12 MB MF4，默认读法被内存预算拒绝。用户决定先不处理。
- 操作和拖动窗口没有测到，测量包已在 T5 修复。

### T2b、T2c（2026-12-23，分支 `perf/resident-import-reader`，基点 `c0e82c89`，已合入 `main`）

- `1a52d02e` 主体，`e1e03376`、`a3a25d30`、`79569d7a` 复核后的修正，`60bffea6` 和其后一个提交为 Windows 验证后的修正。
- 复核发现并修好三处：常驻进程自身占用内存造成误拒；Windows 上临时目录暂时删不掉会让常驻停用；可用内存低于 1 GiB 时，连续拖入的文件逐个冷启动。
- Mac：5 个小 MF4 1539 → 240 ms；BLF + DBC 416 → 202 ms；五种格式各一个 1792 → 590 ms；大文件没有变慢。
- 混排对照（好文件、坏文件交替，常驻与全新进程比较）154 次，0 差异。
- 用例：Mac 相关文件 1648 通过、40 跳过；Windows 源码的读取进程用例 180 通过、5 跳过（内存那处修正之前）。没有跑全量。

### T3（2026-12-23，分支 `perf/mf4-read-optimizations`，`34f5beb2`、`d02f0b8d`、`630afb86`，已合入 `main`）

- `yaundi` 普通读法 392 → 252 ms，多采样率 450 → 308 ms，峰值内存最多增加 3.1%。
- 36 个 MF4、两种读法，72 项 0 差异。
- 与 T2 合并后混排对照 154 次 0 差异，相关文件 1672 通过、40 跳过。

### T4（2026-12-23，分支 `perf/project-restore-resident-reader`，`10b0af98`，已合入 `main`）

- 原因：`deca6de4`、`a997b151` 和对应文档只写了“可继续使用原入口”，没有数据或身份方面的理由，是首期范围的取舍。
- 打开项目时保留空闲进程，只取消旧请求。这一处不在原计划内，不做的话第一个文件仍要冷启动。
- 9 个 MF4 的项目 3618 → 507 ms；18 个文件的混合项目 8465 → 3504 ms（Mac offscreen）。
- 恢复内容对照 0 差异，随机生成的 View ID 除外。坏文件的内部日志“阶段”文字有变化，用户看到的提示不变。
- 用例 457 通过、15 跳过。Windows 和前台窗口未验证。

### T5（2026-12-23，Windows 虚拟机部分）

- 临时测试分支 `test/instant-open-integration`（`a086ee12`，T2 + T3 + T4）打 Lite 包，构建自带的三项检查通过。对照是 T1 之前的 8.6.8 包。
- 用例：Windows 源码 314 通过、5 跳过；Mac 合并后 515 通过、2 跳过。另有 2 条依赖符号链接权限的旧用例在这台虚拟机上失败，与改动无关。没有跑全量。
- 完整测量一轮（虚拟机，200% 缩放，可用内存约 1.4–1.5 GiB），中位数 / 最慢，ms：

| 场景 | 旧版 | 新版 |
|---|---:|---:|
| A1 普通小文件，闲置后快速拖入（7 种格式） | 726 / 1625 | 168 / 458 |
| A2 窗口刚出现就拖入 | 811 / 917 | 432 / 495 |
| A3 连续打开第二个 | 688 / 863 | 203 / 332 |
| A4 一次拖入 5 个小 MF4 | 2921 / 2966 | 656 / 775 |
| A5 BLF + DBC | 689 / 850 | 580 / 649 |
| A6 约 3400 通道的合成 MF4 | 1857 / 1877 | 1383 / 1500 |
| A7 5 万格 Excel | 678 / 724 | 490 / 493 |
| A8 40 MB MF4 | 1192 / 1193 | 554 / 569 |

- 新版达到全部必须线；A6 没有达到 1200 ms 的目标线。启动、23 步操作、拖动窗口没有变慢（各 3–4 轮）。
- 读取进程打开文件后占用中位数 170 MiB，最大 188 MiB，高于原估计的 140–175 MB。关窗后没有残留进程和临时目录。
- A2–A8 各 3 次，少于 Spec 要求的 5 次。WWT、ZFD、HDF 没有样本。恢复项目的耗时没有在 Windows 上测，只跑了用例。
- 未验证：实体机、Full 包、100% 缩放、闲置 10 分钟以上。
