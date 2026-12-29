# 大 BLF 打开：省内存与提速 Plan

2026-12-29 · 状态：T1～T4 完成，Windows 未验证 · 配套 [Spec](../specs/2026-12-29-blf-open-memory-and-speed-spec.md) · 基线 `fdc29a2d`（v8.7.3）

**目标**：162 MB 的 BLF 打开时间减半，预检要求的内存从约 910 MiB 明显降低，数据逐位不变。

## 1. 分工

| 任务 | 对应 | 独占的产品文件 | 执行 |
|---|---|---|---|
| T1 紧凑存储与记账 | D1、D2 | `io/_can_values.py`、`io/can_decode.py`、`io/blf_format.py`、`io/import_transport.py` | agent A |
| T2 读帧多线程 | D4 | `io/can_columns.py` | agent B |
| T3 复用扫描的帧 | D3 | `io/can_scan_cache.py`（新）、`io/loader.py`、`io/import_worker.py`、`io/import_process.py`、`io/resident_reader.py` | agent C |
| T4 合并与验收 | A1～A7 | 冲突处理、文档、lesson | 协调者 |

三个任务的产品文件互不重叠，各用一个从基线建出的工作树，并行做。T4 在三者都交付后做。

## 2. 通用规则

- 只改自己任务列出的文件和对应测试。发现必须改别人的文件时停下来报告。
- 先写会失败的用例，再改代码。测试只用小的合成 BLF 和 DBC，不依赖 `testdoc/`。
- **不提交、不推送、不切分支。** 改动留在各自工作树，由协调者收集。是否提交、合并由用户决定。
- 主工作区有别的会话在改 `ui/` 文件，任何人都不碰主工作区。
- 不放宽预算、超时、棘轮和已有断言来换通过。必须改的旧断言要写明原因。
- 不跑全量，只跑列出的用例。跑测试用主仓库虚拟环境的绝对路径。
- 性能数字由协调者在合并后统一量，执行者不必做基准。

## 3. 任务

### T1 紧凑存储与记账

- [x] 用例先行：`ScaledEventValues` 与原 float64 逐位一致，覆盖有无符号、8/16/32 位边界、负偏移、`linear_int`、`linear`、复用报文筛行、截断帧、乱序时间、恒定值优先、4095/4096 分界、33 位和浮点仍为 ndarray。
- [x] 实现类型和唯一一份换算函数，解码、排序、ZOH 接入。
- [x] 传输节点及接收端校验；篡改原始类型、长度、`kind`、`scale` 都被拒绝。
- [x] 三处记账共用每样本字节数规则；预估 ≥ 实际记账，覆盖短报文、复用报文和恒定值。
- [x] 检索 `_series`、`is_compact_event_values` 的全部使用处并核对。

**用例**　`tests/test_can_decode.py`、`tests/test_can_constant_values.py`、`tests/test_blf_loader.py`、`tests/test_import_transport.py`、`tests/test_channel_frame.py`、`tests/test_can_multi_dbc.py`、`tests/test_channel_edit_log.py`、`tests/test_asc_can_loader.py`、`tests/test_import_limits.py`、`tests/test_import_resource_preflight.py`、`tests/ui/test_blf_open.py`
**护栏**　`tests/test_broad_except_ratchet.py`、`tests/test_startup_import_boundary.py`

### T2 读帧多线程

- [x] 用例先行：批大小取 1 字节级、4 MiB、16 MiB 时各列与提示逐字节一致；对象跨批、固定结构被截断、未知头版本、FD64 补零、非 CAN 对象计数。
- [x] 用例：取消和中途损坏时线程全部退出，报的是文件顺序靠前的错误；在途批数不超过上界。
- [x] 拆出截断判断，取字段进线程池，按序收集，改批大小。

**用例**　`tests/test_can_columns.py`、`tests/test_blf_loader.py`、`tests/test_loader_resource_limits.py`
**护栏**　`tests/test_native_import_boundaries.py`、`tests/test_broad_except_ratchet.py`

### T3 复用扫描的帧

- [x] 用例先行：同一常驻进程里扫描后解码只读一次文件，结果与重读一致，预算记账一致。
- [x] 用例：文件变化、换文件、别的格式请求、超过期限、超过大小、可用内存不足、取消、失败，各自丢弃并正确退回；核对 DBC 的请求不丢弃。
- [x] 用例：保留帧时父进程不因内存增长淘汰进程，解码请求不等待、不冷启动；取走后恢复检查；低内存照旧淘汰。
- [x] 实现缓存模块、worker 接入、`reader_held_bytes`、父进程判断。冷进程不启用缓存。

**用例**　`tests/test_resident_reader.py`、`tests/test_import_process.py`、`tests/test_blf_loader.py`、`tests/test_asc_can_loader.py`、`tests/ui/test_blf_open.py`、`tests/ui/test_asc_can_open.py`、`tests/ui/test_import_coordinator.py`
**护栏**　`tests/test_broad_except_ratchet.py`、`tests/test_startup_import_boundary.py`、`tests/test_native_import_boundaries.py`

### T4 合并与验收

- [x] 逐个审查三份差异，合到一个集成工作树，重跑三个任务的全部用例，另加 `tests/ui/test_import_boundaries.py`、`tests/ui/test_main_window_state_ownership.py`、`tests/ui/test_blf_batch_import.py`、`tests/ui/test_batch_blf_dbc_context.py`、`tests/test_packaging_imports.py`。
- [x] A6：`testdoc/blf` 全部真实 BLF，改前改后逐列比 SHA-256。
- [x] A1～A5：改前改后交错测量，各 ≥ 3 次。
- [x] 真实窗口流程各走一次：单文件、打开后再开另一个、取消选 DBC 后重开。
- [x] 写 lesson 并登记；更新 Spec、Plan 状态和执行记录。
- [ ] Windows：**未验证**，测量命令见执行记录。

**停止条件**　A6 有任何差异，或 A5 峰值升高，不交付，先查原因。

## 4. 执行记录

2026-12-29，三份改动合到 `.claude/worktrees/blf-integration`（基线 `fdc29a2d`）。

### 验收（Mac，10 核，offscreen 真实 `MainWindow`，改前改后交错，各 3 轮 × 2 次）

| 编号 | 改前 | 改后 | 结果 |
|---|---:|---:|---|
| A1 162 MB 打开 | 3736～3849 ms | 1352～1382 ms | 通过，约 36% |
| A2 27 MB 打开 | 961～991 ms | 292～307 ms | 通过 |
| A3 4 MB 打开，读取进程空闲 | 约 217 ms | 约 177 ms | 通过 |
| A3 4 MB 打开，进程刚就绪 | 约 246 ms | 约 248 ms | 持平 |
| A4 162 MB 账本预估 / 预检要求 | 779 / 910 MiB | 421 / 645 MiB | 按修订后的 A4 通过 |
| A5 162 MB 进程峰值（扫描加解码） | 约 1000 MiB | 约 665 MiB | 通过 |
| 主进程峰值（只收结果，不含界面） | 262 MiB | 104 MiB | — |

- **A6**：`testdoc/blf` 全部 50 个真实 BLF，经同一常驻进程扫描再解码，带 DBC 和不带 DBC 各一遍，列名、顺序、单位、时间、事件值、取列结果、来源映射 0 差异。162 MB 合成样本也一致。
- **A7**：文件变化、取消、超期、超大小、低内存、换文件由 `tests/test_can_scan_cache.py` 覆盖。真实窗口走过：连开两个文件、取消选 DBC 后开别的文件、取消后重开同一文件。

### 与原计划的差别

- 合并后发现预检放行与进程占用脱节，追加 spec D5，改动涉及 `io/import_limits.py` 和 `ui/main_window/_project_io_mixin.py`。
- `scripts/probe_can_log_open.py timing` 原来会停在新的 DBC 选择对话框上，已修好。
- 常量列的传输只写一个样本，新增 `can_constant` 节点。否则传输量会超过按原始宽度算的预估。
- T1、T3 是实现后补的用例，用旧代码或关掉实现的方式反向验证会变红，不是严格的先红后绿。

### 已知限制

- 普通报文出现截断帧时，普通预估不计多出来的时间数组，改前就有。子进程的账本仍会挡住。
- 刚取消或刚打开大文件后，读取进程会因内存增长换新，这与改前一致。

### Windows 测量（未验证）

```bash
python scripts/probe_can_log_open.py timing --blf-dir <日志目录> --dbc <DBC 文件> --only <日志文件名> --reps 3 --modes warm --memory
```

用同一个 100～200 MB 日志在改前、改后各跑 3 次，比较总耗时。另看任务管理器里读取进程的峰值工作集，核对 D5 的 128 MiB 和 96 MiB，以及 2 个线程是否仍最快。
