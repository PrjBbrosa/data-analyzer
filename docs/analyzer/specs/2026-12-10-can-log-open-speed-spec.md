# CAN 日志（BLF / CANoe ASC）打开速度 Spec

日期：2026-12-10。状态：**已定稿**（2026-12-10 用户确认 §8：Q1 另做、Q2 接受、Q3 另立、Q4 作为 T0a 先修、Q5 先做两段式）。基线：`main@72d794b8`（v8.5.0）。测量环境：Windows 11 本机（12 逻辑核，15.6 GB 内存，Defender 实时防护开启）。原型脚本与原始读数在本地 `.state/blf-open-speed-20261210/`（未入库）。

用户诉求：BLF 打开太慢，希望接近 CANoe。本文把「慢」拆成可测的环节，给出改法和验收线。CANoe 是 C++，只在显示信号时才解码，**本文不承诺与 CANoe 等速**，承诺的是 §5 的数字。

范围：BLF 和 CANoe ASC CAN 日志从「选中文件」到「通道出现在文件树里」的全过程：读帧、DBC 匹配探测、解码、跨进程传输，GUI 单文件打开、GUI 多文件共享 DBC 打开、项目恢复、批处理四个入口。不在范围：ASC 文本行解析本身的速度（§3 D6）、按通道绑定 DBC（§8 Q1）、导入结果传输的通用优化（§6）。

## 1. 现状与证据

### 1.1 一次 GUI 打开做了什么

`_project_io_mixin._load_one` 对 CAN 日志的流程（`:1384` 起）：

1. 子进程 `read_blf_frames`：python-can `BLFReader` 逐帧生成 `Message` 对象，转成 `(float, int, bytes)` 元组列表，打包写盘，**整份帧列表传回 GUI 进程**。
2. `_import_dbc_choice_steps`（`:1504`）：对最多 `AUTO_PROBE_LIMIT = 3` 个候选 DBC 各发一次子进程 `probe_blf_dbc_frames`，**每次都把整份帧列表再传进子进程**。用户另选 DBC、不匹配后重选，每次校验再传一次。
3. 子进程 `load_blf_frames`：**整份帧列表再传进去一次**，cantools 对每一帧调用 `msg.decode`，再拼成通道。

帧列表至少跨进程 3 次（读回 1 次 + 探测 ≥1 次 + 解码 1 次）。批处理入口（`source_adapters._probe_blf` → `probe_blf_dbc`，再 `load_blf`）在子进程里各读一次文件，帧不跨进程，没有这个问题。

### 1.2 分段计时

`testdoc/X13/{4x-CAN X13_SRA GW_LoggingBlock}_L014.blf`，36.6 MiB，1,716,820 帧，DBC 为 `SBW_PPV_PCAN1_V5.0_250826.dbc`：

| 环节 | 耗时 | 说明 |
| --- | ---: | --- |
| python-can 读帧 | 9.1～10.7 s | 每帧一个 Python 对象，约 17 万帧/s |
| 帧列表跨进程一次 | 3.6 s | 打包 1.83 s + 解包 1.80 s，逐行 Python 循环 |
| DBC 探测 | 0.83～0.98 s / 个 | 不是瓶颈 |
| cantools 逐帧解码 | 17.6 s | 无 profiler 的读数；profile 中 `cantools.decode_data` 与本仓库的逐信号 `append` 各占一大块 |

合计 40 s 以上（3 次跨进程）。

### 1.3 典型文件根本打不开

`testdoc/X13` 共 34 个 BLF，其中 25 个是 200 MiB。`12-step_LoggingBlock}_L036.blf`（200 MiB，8,743,589 帧）在**读帧阶段**跑了 66.6 s 后报：

> 导入资源超过预算：CAN retained frames，请求 1,465,109,568，上限 1,465,109,504

元组列表按每帧 `192 + len(data)` 字节记账（`blf_format._read_blf_frames`），CAN FD 每帧约 256 B，超过默认 1.47 GB 预算。所以对多数真实文件，现状不是「慢」，是「等一分多钟后失败」。

### 1.4 原型读数

两个原型都只在本机验证过，代码在 `.state/blf-open-speed-20261210/`：

**列式读取**（`fastblf.py`）：自己解析 BLF 容器与对象，numpy 批量取字段，输出列式数组（时间、通道、ID、扩展帧标志、长度、拼接后的数据、偏移）。

| 文件 | python-can | 原型 | 倍数 | 逐位比对 |
| --- | ---: | ---: | ---: | --- |
| GW_L014，36.6 MiB | 9.08 s | 2.08 s | 4.4× | 时间戳、ID、长度、数据全部一致 |
| 12-step_L030，18.2 MiB | 4.46 s | 0.95 s | 4.7× | 全部一致 |
| 12-step_L036，200 MiB | 66.6 s 后失败 | 11.4 s | — | 列数据 342 MiB，在预算内 |

内存约 41 B/帧（原来约 256 B/帧）。200 MiB 文件的 11.4 s 里，zlib 解压只占 2.1 s；字节收集 2.8 s、对象字段 1.8 s、对象链定位 1.75 s 都还有明确的优化手段（§3 D1）。

时间戳逐位一致的原因：python-can 用 `float(Decimal(ts) * Decimal("1e-5")) + start`，原型用 `ts / 1e5 + start`。两者都是对同一个精确有理数做一次正确舍入，结果必然相同。

**向量化解码**（`vec.py`）：按 ID 分组，每个信号整列做位运算、符号扩展、缩放。同一文件同一 DBC：**0.53 s，cantools 是 17.6 s**；42 个信号逐个比对，样本数和数值全部逐位一致。原型另有 1.2 s 用于把元组列表转成列，输入改为列式后这部分不存在。

### 1.5 通道

文件名是 `4x-CAN`，但现在的帧元组丢掉了通道号，所有通道共用一套 DBC。抽查 L014 与 L030 前 40 万帧：通道 2、3（0 起）各 2 个 ID，全部是 CAN FD，**跨通道没有重复 ID**，所以对这批文件现状不会解错。CANoe 是按通道绑定 DBC 的，这是功能差距，不是本文要修的 bug（§8 Q1）。

## 2. 目标

- 典型 200 MiB BLF 在默认预算下能打开。
- 打开耗时由「读一遍文件」决定，不再被跨进程搬运和逐帧 Python 解码拖住。
- 数值结果与现行路径**逐位一致**：同样的帧、同样的通道名、同样的样本、同样的值、同样的时间轴。
- 对话框、候选 DBC 规则、批处理与项目恢复的行为不变。

## 3. 决定

### D1 列式读帧器

新模块 `mf4_analyzer/io/can_columns.py`（只依赖 numpy、zlib、struct 和标准库）：

- `CanFrameColumns`：`times float64`、`channels int16`（0 起，与 python-can 一致）、`ids uint32`、`extended bool`、`lengths uint16`、`payload uint8`（拼接）、`offsets int64`（`len + 1`），外加 `warnings: tuple[str, ...]`。提供 `__len__`、按序号取 `(t, id, bytes)` 的兼容访问，供只要少量帧的调用方使用（探测样本、测试）。
- `read_blf_columns(path, *, progress_callback, cancel_check)`：
  - 支持对象类型 `CAN_MESSAGE(1)`、`CAN_MESSAGE2(86)`、`CAN_FD_MESSAGE(100)`、`CAN_FD_MESSAGE_64(101)`；容器压缩方式 0（无）与 2（zlib）；对象头 v1 / v2；10 µs 与 1 ns 时间戳标志。
  - 远程帧与 `CAN_ERROR_EXT` 丢弃，和现在一样。其他对象类型（LIN、以太网、全局标记等）跳过，按类型计数写进 `warnings`，不静默。
  - `CAN_FD_MESSAGE_64` 的有效长度大于实际数据时按 python-can（issue 1905）补零，并计入 `warnings`。
  - 未知压缩方式、`LOBJ` 签名错位、对象尺寸越界：**明确报错**，不回退、不猜。
  - 对象链按批处理：先用 numpy 找全部 `LOBJ` 候选位置，再校验「下一个对象必须落在上一个对象末尾之后 8 字节内」（与 python-can 的填充搜索相同）。数据里恰好出现 `LOBJ` 字节导致校验不过时，这一批改用逐对象 Python 遍历，结果相同、只是慢。
  - 优化手段（T1 内做，按实测取舍）：一批内对象尺寸相同时，用 reshape 视图直接取字段，不再按位置收集字节；容器 zlib 解压放进线程池（zlib 会释放 GIL）。
  - 进度按已处理的文件字节报；每批检查一次取消。
- 预算按列数组的实际字节记账，不再按元组估算。

python-can 不再用于读 BLF，仍保留为依赖（ASC 以外的其他用途与测试 oracle）。

### D2 两段式打开，帧不跨进程

新增两个 broker 方法，替代 GUI 路径上的 `read_blf_frames` / `probe_blf_dbc_frames` / `load_blf_frames`：

1. `scan_can_log(path)` → `CanLogSummary`：子进程读一遍文件（D1），返回
   - `total_frames`；
   - ID 直方图（`id → 帧数`）；
   - 统计样本（`_statistical_probe_indices` 选中的帧，≤ 8192）与发现样本（`_discovery_probe_indices` 选中的帧，≤ 8192）；
   - `warnings`、文件指纹（大小 + 修改时间）。

   摘要只有几百 KB。`_probe_blf_dbc_frames` 只用到这三样东西（全量 ID 计数、两份样本），所以在摘要上探测，结果与现在**逐项相同**。
2. `probe_can_summary(summary, dbc_paths)` → `BlfDbcProbe`：子进程里加载 DBC、在摘要上探测。自动探测、用户另选后的校验、不匹配后重选，全部走它，**不重读文件**。
3. `load_can_log(path, dbc_paths, fingerprint)` → 通道结果：子进程再读一遍文件（D1）、向量化解码（D3）、拼通道（沿用 `_assemble_blf_channels`）。指纹与扫描时不同就报「文件在打开过程中被修改」，不解码。

代价是读两遍文件。按 §1.4，200 MiB 读一遍是 11.4 s（原型）→ 目标 ≤ 6 s，所以两遍的代价有限；换来的是去掉 3 次以上、每次几百 MB 的跨进程搬运，也不用引入跨调用的帧缓存及其生命周期。T6 实测达不到 §5 的目标时，再评估「扫描时把列数据写成缓存文件、解码时映射读取」（§7 R3）。

GUI 多文件共享 DBC（`:813` 起）、单文件打开（`:1384`）、DBC 选择（`:1504`）、项目恢复（`_restore_load_kwargs`）改接这三个方法。**对话框和候选规则不改**。批处理（`source_adapters`）的 `probe_blf_dbc` / `load_blf` 内部改用 D1 + D3，对外签名不变。

### D3 向量化解码

新模块 `mf4_analyzer/io/can_decode.py`：

- 按 ID 稳定排序分组，每组取出 `(帧数 × 最大长度)` 的字节矩阵。
- 每个信号：Intel / Motorola 取位、无符号 / 有符号（符号扩展）、IEEE float32 / float64、`raw * scale + offset`（与 cantools 相同的 float64 运算顺序），`decode_choices=False` 语义（只出数值）。
- 复用信号（multiplex，含扩展复用）：按复用器的值筛行；**复用器值在 DBC 里没有定义的帧，整帧丢弃**（cantools 此时抛错，现行代码 `continue`）。
- 截断帧（`allow_truncated=True` 语义）：只解出完整落在帧长度内的信号；一个信号都解不出的帧整帧丢弃。
- 超过 64 位的信号、或 T3 枚举出的其他 cantools 特殊情况：**该报文整组回退到 cantools 逐帧解码**，结果仍逐位一致，并在诊断里记一行。不静默降级。
- 输出结构与 `_decode_blf_with_dbc` 相同：信号显示名（同名信号加报文前缀、`Time` 保留名）、单位、共享时间数组的规则都不变，交给现有的 `_assemble_blf_channels`。

`_decode_blf_with_dbc` 保留为 oracle（测试与回退用），不再是默认路径。

### D4 通道列保留，语义不变

`CanFrameColumns` 带通道号。本文**不改**「一套 DBC 解所有通道」的语义。扫描时如果发现同一个 ID 出现在多个通道上，写一条诊断，提示「同一 ID 出现在通道 x、y，当前按同一 DBC 合并解码」。按通道绑定 DBC 见 §8 Q1。

### D5 ASC CAN 共用解码

`asc_can_format.read_asc_outcome` 的帧列表在末尾转成 `CanFrameColumns`，然后走 D2、D3。ASC 文本逐行解析的速度不在本文范围：本机没有真实 ASC CAN 样本（`testdoc/63_BNB_002_Auto_20260715.asc` 是表格 ASCII），T0 记录「无样本」。

**2026-12-11 修订（跨格式导入计划 T2c）。** 已有真实样本 `testdoc/ASC/datalog485.asc`（422 MiB，2,576,029 帧），ASC 的保留表示纳入范围。快速路径与 python-can 回退都直接写入增量列构建器（时间 `array('d')`、ID `array('I')`、通道 `array('h')`、扩展位与长度、负载 `bytearray`），结束时零拷贝成 `CanFrameColumns`，不再经过 `(timestamp, id, bytes)` 元组列表与 `from_frames`。`AscParseOutcome` 以 `columns` 为主体，`frames` / `channels` / `extended` 改为从列派生的属性，留给测试与少量调用方。帧记账从「每帧 200 B + 负载」改为列的真实字节：17 B 定长列 + 负载，加 1/8 扩容余量，再加 8 B 偏移；8 字节负载每帧 37 B。准入仍在追加前，快速路径转回退时丢弃构建器半成品，回退从头重建，峰值沿用 `_CanFrameBudget` 的已记峰值。列结果必须与旧路径逐列逐字节相等。

### D6 删除的东西

迁移完成后（T5）：`read_blf_frames` / `probe_blf_dbc_frames` / `load_blf_frames` 三个 broker 方法、传输层 `can_frames` / `can_batch` 节点、`_CanFrameBudget` 的元组记账。删除前 `grep` 确认没有调用方；测试里引用它们的用例改写或删除，在 Plan 里逐条列出。

## 4. 不做

- 按需解码（只在用户勾选信号时才解码）。D1–D3 之后解码约占总时间的两成，暂不值得改 `FileData` / 文件树的数据模型。
- numba、Cython 或任何新的编译依赖。
- 导入结果跨进程传输的通用优化：它影响所有格式，单独立 spec（§6）。
- 按通道绑定 DBC（§8 Q1）。

## 5. 验收

数字在本机（§0 的 Windows 机器）上测，冷启动和候命命中各至少 5 次，取中位数和最慢值。

| 编号 | 项目 | 要求 |
| --- | --- | --- |
| A1 | 200 MiB X13 BLF + SBW DBC，选中文件到通道出现（不含用户在对话框里停留的时间） | **系统空闲内存 ≥ 6 GB 时**：**必须** ≤ 30 s 且在默认预算内成功；**目标** ≤ 15 s。空闲内存不足时：**必须**在开始解码前拒绝，提示里写明预计需要多少、当前上限多少、怎样才能打开（2026-12-10 修订，见文末） |
| A2 | 36.6 MiB GW_L014，同上 | **必须** ≤ 8 s；**目标** ≤ 4 s（现状 40 s 以上） |
| A3 | 帧级 oracle：X13 全部 34 个文件 | 列式读取与 python-can 的时间戳、通道、ID、长度、数据逐位一致 |
| A4 | 解码 oracle：X13 中现行路径能打开的文件全部比对；200 MiB 文件在探针里临时放宽预算后比对 | 通道名集合、单位、每个信号的时间与数值逐位一致 |
| A5 | 合成 BLF | 覆盖 D1 列出的每种对象类型、两种头版本、两种时间戳精度、无压缩容器、跨容器的对象、数据里含 `LOBJ`、FD64 补零、远程帧与错误帧丢弃、文件尾截断 |
| A6 | 合成 DBC | 覆盖 D3 列出的每一项，以及超过 64 位信号的 cantools 回退 |
| A7 | 探测等价 | 摘要上的 `BlfDbcProbe` 与现行帧列表上的逐字段相等（X13 样本 × 3 个 DBC，加现有合成用例） |
| A8 | 内存 | 200 MiB 文件子进程峰值写进验收记录；预算记账与实际列字节一致 |
| A9 | 取消与进度 | 200 MiB 扫描与解码阶段点取消，0.5 s 内结束且回收子进程；进度单调，100% 只发一次 |
| A10 | 流程不变 | 现有 BLF / ASC CAN 的 UI、批处理、项目恢复用例全部通过；Windows 真实窗口走一遍：单文件、多文件共享 DBC、另选 DBC、不匹配重选、项目重开 |

A3–A4 的 oracle 读数与新路径读数写进 `docs/analyzer/verify/2026-12-10-can-log-open-speed/`。

## 6. 其他格式：不需要做 BLF 这样的改造

同一台机器，经 broker 打开（`warm` = 命中候命读取进程，3 次取中位数）：

| 文件 | 大小 | 进程内解析 | 冷启动 | 候命命中 |
| --- | ---: | ---: | ---: | ---: |
| `test1.mf4`（共享轴） | 5.6 MiB | 4.04 s* | 5.67 s | 2.40 s |
| `test1.mf4`（原生） | 5.6 MiB | 1.46 s | 6.27 s | 3.11 s |
| `1111.wwt` | 7.4 MiB | 0.19 s | 4.25 s | 2.02 s |
| `63_BNB…tdms` | 14.7 MiB | 0.43 s | 3.79 s | 1.54 s |
| `2023-10-31…hdf` | 112 MiB | 0.98 s | 7.36 s | 4.76 s |
| `RWS/Axial_000031.zfd` | 0.1 MiB | 0.01 s | 2.78 s | 0.52 s |

\* 第一次含 asammdf 首次 import。

结论：这些格式的**解析本身已经够快**（0.01～1 s），没有 BLF 那种「逐条 Python 对象 + 逐条解码」的结构性问题。慢在别处，而且是所有格式共有的：

- **结果传输**：timing 日志拆分，WWT 解析 203 ms，子进程写结果 516 ms，主进程收结果 969 ms（结果 65.6 MB）；HDF 解析 812 ms，写 2281 ms，收 1953 ms（261 MB）。其中 **SHA-256 校验两端各 1.35 s / 261 MB**，np.save 1.45 s，np.load 0.22 s；写到 `%TEMP%` 和写到 D 盘一样慢。11-26 在 macOS 上做过文件映射 / 共享缓冲的 A/B，当时没有净收益，但 macOS 上这部分只有约 100 ms，Windows 上是它的十倍以上，值得在 Windows 上重新评估。
- **冷启动子进程**：没有命中候命进程时，每次多 2～3 s。

建议另立「导入结果传输（Windows）」spec：先拆清 SHA-256、写盘、Defender 各占多少，再决定是换成更便宜的完整性校验、改共享内存，还是两者都做。读 `2026-11-17-import-budget-and-dialog-recovery-spec.md` 里选 SHA-256 的理由之后再定，**不在本文顺手改**。

本机样本有限：MF4 最大只有 9.6 MiB（`testfile/resonance_high500degree.mf4`），没有大 CSV / Excel / MAT。大 MF4 的结论以 11-26 Cocoa 记录为准（12 MiB 共享轴 586 ms，目标 295 ms）。

## 7. 风险

- **R1 格式覆盖**：自写解析器只认 D1 列出的对象类型。CANoe 新版本若写入新的 CAN 对象类型，会被当作「其他类型」跳过并计数，表现为帧数比 python-can 少。缓解：A3 对全部 34 个样本逐帧比对；`warnings` 里列出跳过的类型与数量，用户可见。
- **R2 解码语义**：cantools 的边角行为（复用、截断、浮点、超长信号）必须逐项复刻。缓解：A6 每项一条对照测试；无法复刻的整报文回退 cantools。
- **R3 读两遍**：若 T1 的读取优化没把 200 MiB 压到 6 s 左右，两遍读取会吃掉 A1 的余量。退路是 D2 末尾所说的列缓存，届时补一节再实施。
- **R4 Windows 读冲突**：本次测量中发现，`_StatusSnapshotReader` 在 Windows 上**不生效**。读方 `open()` 撞上正在 `os.replace` 的文件时，抛的是 `PermissionError(errno=13, winerror=None)`（经 C 运行库，没有 `winerror`），而它只认 `winerror` 等于 5、32、33，于是照旧抛出，导入被判失败。基准测试中多次复现；`ready.json` 的读取同理（之前那条不稳定的 `test_preloaded_worker_accepts_one_mdf…` 就是它）。它会让 T6 的真机读数时好时坏，Plan 把它列为前置修复（§8 Q4）。

## 8. 待用户决定

- **Q1 按通道绑定 DBC**（CANoe 的做法）：本文只保留通道列并对跨通道重复 ID 给诊断。真正按通道绑定需要「通道 → DBC」的界面和项目字段。建议另做。
- **Q2 验收线**：A1 必须 ≤ 30 s / 目标 ≤ 15 s，A2 必须 ≤ 8 s / 目标 ≤ 4 s。是否接受？
- **Q3 其他格式**：是否另立 §6 的「导入结果传输（Windows）」spec？
- **Q4 前置修复**：§7 R4 的 Windows 读冲突，是否作为本 Plan 的 T0a 先修（独立提交，范围只限 `status.json` / `ready.json` 的读取与对应测试）？
- **Q5 两段式还是帧缓存**：建议按 D2 先做两段式，帧缓存只作退路。

**定稿记录（2026-12-10）**：用户回复「按你的建议，验收线可以」。即 Q1 按通道绑定 DBC 另做；Q2 接受 A1 / A2 的必须线与目标线；Q3 另立「导入结果传输（Windows）」spec，不在本 Plan 内；Q4 R4 作为 T0a 独立提交先修；Q5 按 D2 两段式，帧缓存只作退路。

**A1 修订（2026-12-10，用户选择 follow-up plan Q-A 的第 3 项）**：实施后发现 A1 原文「在默认预算内成功」做不到，原因不在读帧。默认内存预算是 `min(2 GiB, 空闲内存 / 4)`，输出上限是内存预算的一半；L036 解码后的输出约 734 MiB，需要预算 ≥ 1.47 GiB，也就是系统空闲内存约 6 GB 以上。本文 D2 只估算了列数组，没有把解码输出算进去。用户决定**不改数据形态**（不做紧凑输出，也不放宽 CAN 的输出上限），把 A1 改成按空闲内存分档（见 §5 表），并要求空闲内存不够时尽早拒绝、讲清原因。实施见 [follow-up plan](../plans/2026-12-10-can-log-open-speed-followup-plan.md) 的 T5。
