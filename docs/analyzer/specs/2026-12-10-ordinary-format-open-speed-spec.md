# 常用格式（MF4 / WWT / TDMS / HDF / MAT / ZFD / CSV / ASCII）打开速度 Spec

日期：2026-12-10。状态：**已定稿**（2026-12-10 用户接受 §8 全部建议：Q1 验收线、Q2 按族预载、Q3 transport 层去重、Q4 顺序）。配套 [Plan](../plans/2026-12-10-ordinary-format-open-speed-plan.md)。基线：`b4587775`，加上工作区里 CAN follow-up T7 的在途改动（`import_process.py` / `import_worker.py` / `import_coordinator.py`）。测量环境与 [CAN 打开速度 Spec](2026-12-10-can-log-open-speed-spec.md) §0 相同：Windows 11 本机，12 逻辑核，15.6 GB 内存，Defender 实时防护开启。原始读数和脚本在本地 `.state/other-format-open-speed-20261210/`（不入库）。

用户诉求：除 CAN 日志外，其他常用格式的打开速度再提一档。本文把「慢」拆成可测的环节，给出五项改动（A–E）和验收线。

范围：从「选中文件」到「通道登记进窗口」，经导入 broker（候命或冷启动子进程 → 解析 → 结果交接 → 主进程重建）。不在范围：

- 解析器本身换实现（Excel 换引擎，§7 F）；
- 交接改用共享内存，不再写盘（§7 G，即 CAN Spec §6 Q3 已同意另立的「导入结果传输（Windows）」spec）；
- 首次绘制（offscreen 量不出来；主窗口登记本身只占 0.05–0.16 s，见 §1.1）；
- CAN 日志（另有 Spec）；
- `testdoc/63_BNB_002_Auto_20260715.asc` 打不开的问题（正确性问题，§7 H）。

## 1. 现状与证据

### 1.1 分段计时

所有数字都经真实 broker 测得，取 3–5 次的中位数。「候命」指命中 idle 子进程；括号里注明候命进程是哪一种（见 §1.2）。

| 文件 | 大小 | 进程内解析 | 候命打开（轻量候命） | 子进程解析 | 子进程写结果 | 主进程收结果 | 交接量 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `RWS/Axial_000031.zfd` | 0.1 MiB | 0.00 s | 0.84 s | 0.39 s | 0.02 s | 0.16 s | 0.2 MiB / 7 个文件 |
| `63_BNB…tdms` | 14.7 MiB | 0.16 s | 1.34 s | 0.72 s | 0.16 s | 0.25 s | 31.3 MiB / 17 |
| `1111.wwt`（`load_wwt`） | 7.4 MiB | 0.08 s | 1.52 s | 0.42 s | 0.23 s | 0.44 s | 62.5 MiB / 33 |
| 合成 `eps_1m_x10.mat` | 76.3 MiB | 0.10 s | 1.75 s | 0.77 s | 0.30 s | 0.36 s | 76.3 MiB / 11 |
| `2023-10-31…hdf` | 112 MiB | 0.45 s | 3.47 s | 0.78 s | 1.03 s | 0.92 s | 248.7 MiB / 21 |
| `test1.mf4`（共享轴，MF4 候命） | 5.6 MiB | 0.71 s | 1.07 s | 0.72 s | 0.08 s | 0.09 s | 18.0 MiB / 2 |
| `test1.mf4`（原生，MF4 候命） | 5.6 MiB | 0.64 s | 1.56 s | 0.67 s | 0.05 s | 0.66 s | 11.2 MiB / 2 |
| 合成 `eps_500k_x12.csv` | 51.1 MiB | 4.41 s | 5.96 s | 4.63 s | 0.19 s | 0.25 s | 45.8 MiB / 13 |
| 合成 `eps_60k_x10.xlsx` | 7.2 MiB | 5.25 s | 5.89 s | 5.49 s | 0.03 s | 0.11 s | 4.6 MiB / 11 |

GUI 打开 WWT 走 `load_wwt_document`：同一文件轻量候命 1.17 s，交接同样是 62.5 MiB / 32 个数组。

合成样本由 `.state/other-format-open-speed-20261210/make_samples.py` 生成，通道为方向盘扭矩 / 电机转速 / 电机扭矩加辅助通道。本机没有更大的真实 CSV / Excel / MAT。

主窗口侧（offscreen，`guiopen.py`）：从结果返回到文件登记只占 0.05–0.16 s，不是瓶颈。

结论：除 Excel 外，**解析本身都很快**。时间花在下面五处，都是本仓库自己的代码。

### 1.2 候命子进程不再预载 pandas（退化）

`MdfImportPrewarm` 的候命子进程分两种：

- **MF4 候命**（`preload_mdf=True`）：会话里第一次打开，以及上一次打开的是 MF4 时用它。预载 asammdf，asammdf 会顺带载入 pandas。
- **轻量候命**（`preload_mdf=False`）：上一次打开的不是 MF4 时用它（`import_coordinator.py` 里的 `_prewarm_mdf = call.method in MDF_IMPORT_METHODS`）。它只导入 `import_transport` 和 `loader`。

`_warm_once` 的注释写着 `from . import import_transport  # preload pandas/NumPy transport`。但 `b646990f`（2026-12-10，CAN 子进程启动提速）把 `import_transport` 改成了用到 pandas 时才导入。从那以后，轻量候命进程**什么解析依赖都不预载**，每次非 MF4 打开都要在点击之后现导 pandas，再导各格式自己的库。

同一文件分别用两种候命进程打开（`warmab.py`，各 5 次中位数）：

| 文件 | 轻量候命 | 已载 pandas 的候命 | 差 |
| --- | ---: | ---: | ---: |
| ZFD | 0.84 s | 0.38 s | 0.45 s |
| WWT（`load_wwt`） | 1.52 s | 1.20 s | 0.32 s |
| WWT（`load_wwt_document`，GUI 路径） | 1.17 s | 1.00 s | 0.16 s |
| TDMS | 1.34 s | 0.87 s | 0.47 s |
| MAT | 1.75 s | 1.25 s | 0.51 s |
| HDF | 3.47 s | 2.82 s | 0.65 s |
| CSV | 5.96 s | 5.31 s | 0.65 s |
| XLSX | 6.04 s | 5.30 s | 0.73 s |

在已载 pandas 的进程里，各格式库的首次导入差：scipy.io 约 0.19 s（MAT），nptdms 约 0.06 s，h5py 约 0.03 s。

内存（进程内增量，工作集）：轻量候命约 34 MiB；pandas +36 MiB；nptdms + h5py +9 MiB；scipy.io +8 MiB；asammdf +18 MiB。

### 1.3 CSV / ASCII 的逐行预算

`loader._load_csv_with_layout` 先用 `csv.reader` 把整个文件扫一遍，校验列数和多行字段，并记下 `source_rows`；之后才交给 `pandas.read_csv`。这次预扫对**每一行**调用：

- `_budgeted_table_lines`：`budget.reserve(len(line) * 4)`；
- `_reserve_table_row`：一次 `reserve_array` 加一次 `reserve`。

50 万行就是 150 万次 `ImportBudget.reserve`，每次都往 `_components` 列表追加一个元组（按每条约 100 B 估算，50 万行约 150 MB 的 Python 对象，未实测）。cProfile：总 8.1 s（含 profiler 开销）里，`reserve` 系列占约 3.5 s，`pandas.read_csv` 0.86 s。只跑 `csv.reader` 扫一遍、不记账，要 1.09 s。

`load_ascii` 的定宽 / 分隔路径（`loader.py:1641`）用的是同一对函数。

### 1.4 交接层

`import_transport` 的协议：每个数组一个 `.npy` 文件（MF4 方法用打包版本 2，一个 `arrays.bin`），写入时与读取时各算一遍 SHA-256，读端全部校验通过后才返回。

| 测量（`xfer.py`，241 MiB float64，HDF 结果的规模） | 耗时 |
| --- | ---: |
| SHA-256 单线程 | 652 ms |
| SHA-256 按数组分 8 线程（摘要不变） | 165 ms |
| 裸写入临时目录 | 590 ms |
| 裸 `readinto` | 118 ms |
| 内存复制 | 69 ms |

HDF 的「写 1.03 s + 收 0.92 s」里，两端 SHA-256 合计约 1.3 s。`hashlib` 处理大于 2 KiB 的缓冲区时会释放 GIL，所以按数组并行计算能真正用上多核，算出来的摘要与现在逐字节相同。

**打包与否**（`write_import_result` + `read_import_result`，进程内，3 次中位数）：

| 方法 | 每数组一个文件 | 打包 | 文件数 |
| --- | ---: | ---: | ---: |
| WWT | 写 328 / 收 519 ms | 写 262 / 收 242 ms | 33 → 2 |
| TDMS | 写 170 / 收 271 ms | 写 138 / 收 133 ms | 17 → 2 |
| HDF | 写 1.1–2.4 s / 收 1.30 s | 写 1.10 s / 收 1.07 s | 21 → 2 |

每多一个新文件，就多一份固定开销（估计是 Defender 在新文件首次打开时扫描，约 15 ms/个）。

**重复数据**（`manifest.py`）：GUI 用的 `load_wwt_document` 交接 1111.wwt 时有 32 个数组、62.5 MiB，**每一份都与另一份逐字节相同**：每个通道在 DataFrame 列和 `wwt_record_store` 里各存了一份（前者可写，后者 `_freeze_array` 冻结只读）。`UCAN-b6_DC2E_0002.wwt` 同样 100% 重复。TDMS 有 11.7 MiB 重复。现有协议只按对象身份去重，内容相同的不同对象会写两遍、算两遍 SHA-256、读两遍。

### 1.5 原生 MF4 的 `build_segments`

`native_signal_store.build_segments` 对一维、全有限、严格递增的轴有分块 numpy 快速路径（[2026-11-19 Spec](2026-11-19-file-open-latency-and-wwt-canvas-spec.md) I3）。**只要有一个重复时间戳或一次回退**，就会整条轴走逐点 Python 循环。`test1.mf4` 有一条 181,299 点的轴，只有 2 个重复戳，主进程接收时这一条就用了约 0.8 s（cProfile：`build_segments` 4 次共 0.80 s，其余 3 次是空轴或严格递增）。真实 MF4 的时间轴里有重复戳很常见。

### 1.6 子进程退出

子进程写完 `outcome.json` 后正常返回，Python 解释器要清理已经载入的模块。载了 asammdf + pandas 的进程，从最后一行代码执行完到父进程看到退出约 127 ms；改用 `os._exit` 是 18 ms（`exit.py`，5 次中位数）。父进程要等子进程退出后才读 `outcome.json`，所以这一百多毫秒每次打开都要付，CAN 和 MF4 也一样。

## 2. 目标

- 非 MF4 格式的候命打开，不再在点击之后导入 pandas。
- CSV / ASCII 的打开时间由 `csv.reader` 预扫和 pandas 解析决定，不再被逐行记账拖住。
- 交接开销按「唯一数据量」付，不按「数组个数」和「重复份数」付；完整性校验保持 SHA-256，不改语义。
- 原生 MF4 的轴分段不论有无重复戳，都是向量化的。
- 每次打开省掉子进程退出时的解释器清理。
- **数值、通道身份、数组可写性、预算拒绝、取消、超时、崩溃隔离的行为全部不变。**

## 3. 决定

### A 候命子进程预载解析依赖

1. `import_worker._warm_once`：`preload_can=False` 时，在 `_initialize_runtime(runtime)` 之后**无条件** `import pandas`，并改正那句过时的注释。CAN 候命进程（`preload_can=True`）不动，保持现在的轻量。
2. 按格式族预载。`warmup.json` 新增可选字段 `preload_family`，取值只能来自一张固定白名单，不接受任意模块名：

   | 族 | 预载 | 触发方法 |
   | --- | --- | --- |
   | `tdms` | `nptdms` | `load_tdms` |
   | `hdf` | `h5py`、`mf4_analyzer.io.head_hdf` | `load_hdf` |
   | `mat` | `scipy.io`、`mf4_analyzer.io.mat_format` | `load_mat` |
   | `wwt` | `mf4_analyzer.io.wwt_document` | `load_wwt`、`load_wwt_document` |
   | `zfd` | `mf4_analyzer.io.zfd_format` | `load_zfd` |
   | `tabular` | `mf4_analyzer.io.tabular_data` | `load_csv`、`load_ascii` |
   | `excel` | `openpyxl`、`mf4_analyzer.io.tabular_data` | `load_excel` |

   协调器在 `_prewarm_mdf` 旁边记下一次请求的族（与 `_prewarm_mdf` 同在 `import_coordinator`，不新增跨 mixin 状态），下一次 `_start_prewarm` 时传进去。白名单之外的方法不传。
3. 族预载失败（例如 Lite Modular 没装 scipy 组件）**不是**预热失败：写一行 stderr 诊断，照常发 `ready.json`，方法表不变。请求到来时再按原路径导入，真实错误照原语义报出。pandas 预载失败按现有「预热失败」处理。
4. `main()` 对 `warmup.json` 的键集合校验同步放宽，只多接受 `preload_family`；值不在白名单里时返回 2，与现在对未知键的处理一致。
5. 不改「一个候命进程只接一个请求」「用完即退」「Windows 先入 Job 再初始化」的合同（11-19 Spec I2）。

代价：轻量候命进程常驻内存从约 34 MiB 增加到约 70–80 MiB（含一个族）。同一时刻最多一个这样的进程（CAN 解码候命另计，不变）。

### B CSV / ASCII 预算分块记账

1. 新增一个只在 `loader` 内部使用的小累加器：预扫时把每行的文本字节和行记账先累加在本地；凑满 4096 行或待记字节达到 1 MiB 时，合并成一次 `reserve`（文本一条、行一条，标签不变：`CSV text` / `CSV table` / `… objects and row identity`）。预扫结束时，以及**调用 pandas 之前**，必须冲掉剩余部分。
2. 记的总字节数与现在逐行记账**完全相等**，只是调用次数从每行 3 次变成每块 2–3 次。超出预算时的拒绝点最多推迟一块（≤ 4096 行 / 1 MiB 文本），仍然在 pandas 分配之前。
3. `_budgeted_table_lines` 里 `readline` 的长度上限现在用 `max_memory_bytes - used_bytes` 计算，改成同时减去尚未冲账的待记字节，所以单行长度的约束不会放松。
4. `ImportResourceError.components` 里的明细从逐行条目变成逐块条目。拒绝提示只显示汇总，不受影响。
5. 不在本文去掉预扫本身：它承担列数校验、多行字段和 `source_rows` 原始行号映射（`test_csv_multiline_units_and_gap_rows_keep_source_identity`）。改成 C 层实现需要另立设计。

### C 交接层：保持 SHA-256，减少遍数、文件数和重复

**C1 SHA-256 并行计算，摘要不变。**

- 写端：数组字节照现在的顺序和格式写盘（`.npy` v1.0 头 + C/F 序数据，与 `np.save` 的输出逐字节相同）。每个数组的摘要 = `sha256(头 + 数据)`，交给一个有界线程池（`min(8, os.cpu_count())`，任务按字节数排队、在途字节有上限），与写盘并行。`publish` 在写 manifest 之前等全部摘要完成。
- 读端：先按 manifest 顺序把全部数组读进准入过的缓冲区（与现在相同的预算检查），再在线程池里并行校验摘要；**全部通过后**才开始重建对象图。有一个不匹配就整体失败，与现在相同。
- 约束：同一输入写出的结果目录，除文件名里的随机前缀外，所有文件**逐字节相同**、manifest 里的摘要相同。这条用金样测试钉住。

**C2 所有方法都用打包格式（版本 2）。** `import_worker` 里的 `packed_arrays=request["method"] in MDF_IMPORT_METHODS` 改成恒为 `True`。读端已同时支持版本 1 和 2，版本 1 的读取路径和测试保留。`bytes` 节点仍用单独的 `bytes.bin`，不变。

**C3 按内容去重，读端仍给独立数组。**

- 写端：一个数组的 dtype、形状、存储序与之前某个已写数组相同，且摘要相同、**字节逐个相等**（`memoryview` 比较，不只信摘要）时，不再写盘，而是输出新节点 `{"kind": "array_copy", "file": <首份的文件序号>, "writeable": …}`。数值预算照常按份计（读端会真的复制一份），磁盘预算只计首份。
- 读端：`array_copy` 节点得到首份数组的**独立副本**（`np.array(..., copy=True)`），有自己的可写标志。对象身份去重（同一对象出现两次 → `ref`）语义不变，继续返回同一对象。
- 协议版本升为 3，写端只写 3，读端接受 1–3。现有的「两个数组节点指向同一文件 → 返回同一对象」是未定义行为：版本 3 起读端**拒绝**这种 manifest，只认 `array_copy`。
- 只在 transport 层做，不改 WWT 加载层「DataFrame 列 + 冻结 record store」的数据形态（那属于内存优化，另议）。

### D `build_segments` 通用路径向量化

- 保留现有的严格递增快速路径。通用路径改为分块 numpy（块大小与现有快速路径相同，跨块首尾单独处理），按**原 dtype** 比较，不做差分，不转 float64：
  - 断点：`i ∈ [1, n)` 满足 `!isfinite(a[i-1]) | !isfinite(a[i]) | a[i] < a[i-1]`；
  - 重复：段内存在 `a[i] == a[i-1]`（两端都有限），用断点之间的累积计数判定；
  - 非有限值单独成段，`monotonic=False`、`has_nonfinite_time=True`，与现在的 `close()` 逻辑一致。
- 输出的 `SegmentFact` 元组（下标、起止、三个标志）与旧实现**逐项相同**。旧实现原样搬进测试，作为 oracle。

### E 子进程发布结果后立即退出

- `import_worker` 新增 `exit_after_publish(code)`：依次 `sys.stdout` / `sys.stderr` flush、`logging.shutdown()`、`faulthandler.disable()`、关闭 diagnostics 文件句柄，然后 `os._exit(code)`。
- 两个入口都改用它：`python -m mf4_analyzer.io.import_worker` 的 `__main__`，以及冻结包入口 `MF4 Data Analyzer V1.py` 的 `--import-worker-request` 分支。只在 `main()` 已经返回（`outcome.json` 已发布或已确定失败）之后调用。
- 跳过的只有解释器清理。扩展运行时的共享租约是 `LockFileEx` 句柄，任何进程退出 OS 都会释放；`diagnostics.py` 唯一的 atexit 钩子只冲日志节流汇总，子进程不配置该日志，由上面的显式 flush 覆盖。实施时再 `grep atexit` 确认没有新增钩子。
- 父进程逻辑不变：仍等进程退出、查返回码、读 `outcome.json`、由 Job 回收。

## 4. 不做

- 不换 SHA-256，不去掉任何一端的校验（11-17 鲁棒性合同的「结果完整性」）。
- 不改用共享内存或文件映射交接（§7 G）。
- 不加新依赖，不换 Excel 引擎（§7 F）。
- 不改 `FileData`、WWT record store、`LoadedSource` 等数据形态。
- 不在点击之前读取或解析任何用户文件。候命进程只导入代码。

## 5. 验收

数字在本机测：每格 5 次，报中位数和最慢值。「候命」用轻量候命进程（上一次打开的是非 MF4 文件），这是用户连续打开文件时的常态。改前读数以 §1.1、§1.2 为准，改后用同一批脚本（`.state/other-format-open-speed-20261210/measure.py`、`warmab.py`、`guiopen.py`）重测。

| 编号 | 项目 | 必须 | 目标 |
| --- | --- | ---: | ---: |
| P1 | ZFD 候命打开（0.84 s） | ≤ 0.50 s | ≤ 0.35 s |
| P2 | TDMS 14.7 MiB 候命打开（1.34 s） | ≤ 0.90 s | ≤ 0.65 s |
| P3 | WWT 1111 候命打开，`load_wwt_document`（1.17 s） | ≤ 0.80 s | ≤ 0.60 s |
| P4 | MAT 76 MiB 候命打开（1.75 s） | ≤ 1.20 s | ≤ 0.95 s |
| P5 | HDF 112 MiB 候命打开（3.47 s） | ≤ 2.40 s | ≤ 1.80 s |
| P6 | MF4 原生 test1，MF4 候命（1.56 s） | ≤ 1.20 s | ≤ 1.00 s |
| P7 | CSV 51 MiB 候命打开（5.96 s） | ≤ 3.50 s | ≤ 3.00 s |
| P8 | 不退化：MF4 共享轴 test1（1.07 s）、XLSX（5.89 s）、CAN L014 冷启动（follow-up plan 记录值） | 中位数恶化 ≤ max(10 %, 100 ms) | — |

| 编号 | 正确性与生命周期 | 要求 |
| --- | --- | --- |
| Q1 | 交接金样 | 本表所有样本，改前改后 `read_import_result` 得到的对象图逐项相等：数组 dtype / 形状 / 字节 / 可写标志、对象身份共享关系、DataFrame 列与索引、WWT 记录 |
| Q2 | C1 字节一致 | 同一输入改前改后的结果目录，除随机前缀外文件逐字节相同；版本 3 只多出 `array_copy` 节点 |
| Q3 | C3 安全 | `array_copy` 得到的是独立副本（改一份不影响另一份）；指向同一文件的两个 `array` 节点被拒；摘要相同但字节不同的构造输入不会被去重 |
| Q4 | D 等价 | 随机性质测试（含 NaN、±inf、重复、回退、连续非有限、首尾非有限、单点、空轴，int64 / uint64 极值、float32），新旧 `SegmentFact` 逐项相同；`test1.mf4` 与 `testfile/resonance_high500degree.mf4` 的原生 store revision 不变 |
| Q5 | B 预算 | `test_table_budget_rejects_before_pandas` 等现有用例照过；新增：拒绝发生在 pandas 之前、总记账字节与逐行记账相等、超长单行仍被 `readline` 上限挡住 |
| Q6 | A 生命周期 | 族预载失败不影响 `ready.json`；未知族被拒；CAN 候命进程不载 pandas；关窗、隐藏、取消时候命进程照旧回收，不留任务目录 |
| Q7 | E 退出 | 成功、数据错误、预算拒绝、取消四种结局，父进程拿到的返回码和 `outcome.json` 与改前相同；子进程 stderr 诊断不丢；冻结包入口同样生效 |
| Q8 | 护栏 | `tests/test_startup_import_boundary.py`、`tests/test_native_import_boundaries.py`、`tests/ui/test_import_boundaries.py`、`tests/ui/test_main_window_state_ownership.py`、`tests/ui/test_no_lambda_signal_connections.py` 照过 |

owner 用例：`tests/test_import_transport.py`、`tests/test_import_process.py`、`tests/ui/test_import_coordinator.py`、`tests/test_loader_resource_limits.py`、`tests/test_csv_header_loading.py`、`tests/test_ascii_loader.py`、`tests/test_tabular_recovery.py`、`tests/test_import_format_roundtrips.py`、`tests/test_native_signal_store.py`、`tests/test_mdf_native_reader.py`。不跑全量（CLAUDE.md「测试门禁」）；所有 pytest 带 `--basetemp=.tmp-pytest/<任务名>`。

读数与比对结果写进 `docs/analyzer/verify/2026-12-10-ordinary-format-open-speed.md`，每项标 PASS / FAIL / UNVERIFIED。Lite 冻结包与真实窗口走查各一次（E 动了冻结入口，A 动了 Lite Modular 的组件导入）。

## 6. 风险

- **R1 族预载与 Lite Modular**：scipy、h5py、av 在 Modular 包里是扩展组件，必须在 `_initialize_runtime` 建好 DLL 搜索路径和租约之后再导入。A3 的「失败不致命」保证缺组件的机器照样能预热。
- **R2 候命内存**：轻量候命进程从约 34 MiB 涨到约 70–80 MiB。11-19 Spec I2 要求补位避开活动导入的内存峰值，这一点不变；如果用户觉得这笔常驻内存不值，§8 Q2 可以只预载 pandas。
- **R3 B 的拒绝点推迟**：最多推迟一块（4096 行 / 1 MiB 文本）。按默认预算（≥ 数百 MiB）计，这个超出在已有的估算余量之内。
- **R4 C1 线程池**：子进程的 RSS 监控按工作集计。并行哈希不分配新的大缓冲（直接哈希已在内存里的数组），但写端在途字节必须有上限，否则会把待写数组都留在内存里。
- **R5 C3 版本升级**：父子进程总是同一份代码（`_runtime_identity` 校验），不存在新旧混跑；协议只在单次请求内存在，与项目文件无关。
- **R6 E 跳过清理**：将来要是有人在子进程里加了 atexit 钩子，会被静默跳过。缓解：Q7 加一条用例，断言子进程里 `atexit._ncallbacks()` 等于已知值，有新增就红。
- **R7 本工作区**：T7 未提交，改动集中在 `import_worker.py` / `import_process.py` / `import_coordinator.py`，与 A、C2、E 重叠。**T7 提交之前不开工**。

## 7. 不在本文、但记录在案

- **F Excel 解析**：60k×10 的 XLSX 要 5.2 s，几乎全是 openpyxl 逐格解析 XML（`parse_cell` 等）。pandas 原生支持 `engine="calamine"`（Rust 实现），通常快一个数量级，但这是新增的二进制依赖，Full / Lite / Lite-modular 三份打包脚本都要改，日期格、公式缓存值、空单元格这些情况也要先逐项比对。需要用户单独决定。
- **G 共享内存交接**：本机写 241 MiB 到临时目录要 0.59 s，用 `multiprocessing.shared_memory` 写入再复制出来只要 0.28 s。A–E 做完后交接还剩多少再评估，归入「导入结果传输（Windows）」spec。
- **H `63_BNB_002_Auto_20260715.asc`**：`load_ascii` 报「字段跨越列边界」（WinWert ASCII 定宽表）。这是正确性问题，单独排查。

## 8. 待用户决定

- **Q1 验收线**：§5 P1–P7 的必须线和目标线是否接受？
- **Q2 A 的范围**：按族预载（常驻约 +45 MiB），还是只预载 pandas（约 +36 MiB；MAT 每次仍多付约 0.2 s，Excel 仍要现导 openpyxl）？建议按族。
- **Q3 C3 的去重层次**：在 transport 层按内容去重（本文方案，数据形态不变，主进程内存不变），还是改 WWT 加载层，让 DataFrame 列和 record store 共享同一份（交接和主进程内存都减半，但要改只读 / 可写的所有权约定）？建议先做 transport 层。
- **Q4 顺序**：建议 T7 提交后按 A → E → D → C2 → C1 → C3 → B 逐项提交、逐项重测。A、E、D、C2 改动小、收益确定；C1、C3 动协议，放在后面。

**定稿记录（2026-12-10）**：用户回复「Accept, write plan」，即接受上面四条建议：Q1 接受 §5 P1–P7 的必须线与目标线；Q2 按族预载；Q3 先在 transport 层按内容去重，不改 WWT 加载层；Q4 按 A → E → D → C2 → C1 → C3 → B 的顺序，等 CAN follow-up T7 提交后开工。
