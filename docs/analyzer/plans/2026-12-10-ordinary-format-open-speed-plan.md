# 常用格式打开速度 Plan

日期：2026-12-10。配套 [Spec](../specs/2026-12-10-ordinary-format-open-speed-spec.md)（已定稿：§8 Q1–Q4 全部按建议）。状态：**T0–T7 已完成，v8.5.1 验收结果见执行记录**。前置条件：CAN follow-up plan 的 T7（解码子进程预热）先提交，因为本 Plan 的 T1、T2、T4 与它改同一批文件（`import_process.py` / `import_worker.py` / `import_coordinator.py`）。分支：T7 提交后，从当时的 `perf/can-log-open-speed` 拉新分支 `perf/ordinary-format-open-speed`。

本 Plan 的 T 编号自成一套，与 CAN 两份 Plan 的 T 编号无关。

## 0. 约定

- 机器、解释器与 CAN Plan §0 相同：`PY=.venv/Scripts/python.exe`；所有 pytest 带 `QT_QPA_PLATFORM=offscreen PYTHONPATH=.` 和 `--basetemp=.tmp-pytest/<任务名>`（本机默认临时目录有 WinError 5，会多出十几条假 ERROR）。
- 每个 Task：先写红测 → 改代码 → 跑本 Task 列出的 owner 用例和护栏 → 用 T0 的探针重测本 Task 影响的格式，读数写进文末「执行记录」。不跑全量（CLAUDE.md「测试门禁」）。
- 每个 Task 一个提交，只 stage 本 Task 的文件。工作区里别的会话的改动不吸收、不回退。
- 本机既有红用例见本机记忆里的清单，见红先对照。
- 真实样本在 `testdoc/`、`testfile/`（未入库）；合成样本由探针生成到临时目录。用到真实文件的用例，文件不存在时 `skip` 并在原因里写明路径。
- offscreen 量不出绘制，也做不了视觉验收。本 Plan 不动绘制路径；T8 的真实窗口走查只确认流程和数据。
- 每个 Task 后跑一次 `oracle compare`（T0），任何不一致都是阻断项。

## T0 探针、oracle 与改前读数

**目的**：把 `.state/other-format-open-speed-20261210/` 里的一次性脚本收成仓库内的测量脚本，固定改前的数据 oracle 和读数。不改产品代码。

1. 新建 `scripts/probe_format_open_speed.py`（docstring 写明「测量脚本，产品不 import」，格式照 `scripts/probe_can_log_open.py`），子命令：
   - `samples --out DIR`：固定随机种子生成合成 CSV 51 MiB、XLSX 7 MiB、MAT 76 MiB（通道：方向盘扭矩、电机转速、电机扭矩加辅助通道）。
   - `oracle --out FILE`：对样本表中每个文件，经 `run_import` 打开，把返回的对象图规范化成摘要：每个数组的 dtype / 形状 / 可写标志 / SHA-256，DataFrame 的列名、索引和列摘要，WWT 记录与 dataclass 字段，以及「哪些叶子是同一对象」的身份分组。写成 JSON。
   - `compare FILE`：用当前代码重算并逐项比较，有差异就非零退出并列出差异。
   - `timing --reps 5 --idle {light,mdf}`：broker 冷启动、两种候命进程各 5 次，每次记总时长和 `Import timing` 日志里的分段；另记候命进程从启动到 `ready.json` 的时间。
   - `gui --reps 3`：offscreen 窗口里「选中文件 → 登记」的时长（照搬 `guiopen.py`；WWT 的排版确认自动接受）。
   - 输出默认写到会话临时目录，`--out` 才写进 `docs/analyzer/verify/`。
2. 样本表：`testdoc/RWS/Axial_000031.zfd`、`testdoc/63_BNB_002_Auto_20260715.tdms`、`testdoc/1111.wwt`（`load_wwt_document`）、`testdoc/UCAN-b6_DC2E_0002.wwt`（`load_wwt_document`）、`testdoc/2023-10-31_347#_C0203_running_1.hdf`、`testdoc/test1.mf4`（共享轴与原生）、`testfile/resonance_high500degree.mf4`（共享轴与原生），加上三个合成样本。
3. 生成 `docs/analyzer/verify/2026-12-10-ordinary-format-open-speed/oracle.json` 和 `baseline-timing.json`（改前读数）。
4. 顺带测一个 Spec 范围外的场景，只记录不修（见文末「附带发现」）：窗口空闲 40 s 后从「最近打开」打开 `test1.mf4`，命中候命进程还是冷启动。

**验证**：不涉及产品代码，不跑 pytest。`oracle` 连跑两次，两份 JSON 必须完全相同（证明规范化是确定的）；`compare` 对改前代码必须通过。

## T1（Spec A）候命进程预载解析依赖

**改动**

1. `import_worker._warm_once`：`preload_can=False` 时，在 `_initialize_runtime(runtime)` 之后 `import pandas`；失败按现有「预热失败」处理（返回 1，不发 `ready.json`）。改正 `from . import import_transport  # preload pandas/NumPy transport` 那句过时的注释。
2. 族预载：`import_worker` 里加只读白名单 `_PRELOAD_FAMILIES = {"tdms": (...), "hdf": (...), "mat": (...), "wwt": (...), "zfd": (...), "tabular": (...), "excel": (...)}`，内容按 Spec A2 的表。pandas 之后逐个 `importlib.import_module`。`ImportError` / `OSError` 时把 traceback 写进 stderr.log，**照常**发 `ready.json`。`ready.json` 新增 `preload_family`、`family_ms`、`family_error`（字符串或 null）三个字段。
3. `import_worker.main`：`warmup.json` 允许的键集合加上 `preload_family`；它的值必须是 `None` 或白名单里的键，否则返回 2。`preload_can` 与 `preload_family` 同时出现也返回 2。
4. `import_process`：
   - `MdfImportPrewarm.start(*, preload_mdf=True, preload_can=False, preload_family=None)`，`preload_family` 与 `preload_can` 互斥（`ValueError`），写进 `warmup.json`。
   - 方法到族的映射 `PRELOAD_FAMILY_BY_METHOD` 放在 `import_process`（与 `MDF_IMPORT_METHODS` 同处），worker 和协调器都从这里取。
   - 预热计时日志加上 `family_ms` 和 `family_error`。
5. `import_coordinator`：在 `self._prewarm_mdf = …` 旁边加一行 `self._prewarm_family = PRELOAD_FAMILY_BY_METHOD.get(call.method)`（同样只在非项目恢复时记），初值 `None`。`_start_prewarm` 把它传给 `start`。不新增任何在其他文件里写的属性。
6. Lesson：按 `docs/lessons-learned/_template.md` 写 `import-prewarm-lazy-import-silently-unwarms.md`（Trigger：把模块顶层 import 改成惰性导入；Past failure：`b646990f` 让 `import_transport` 不再导入 pandas，轻量候命进程从此什么都不预载，每次非 MF4 打开多 0.3–0.65 s；Rule：候命进程要预载的东西必须在 `_warm_once` 里显式导入；Verification：本 Task 的 pandas 预载用例），在 `INDEX.md` 登记。

**红测**

- `tests/test_import_process.py`（真实子进程）：
  - 轻量候命进程发出的 `ready.json` 里，`preload_family` 为 `None` 时 `family_ms` 为 null，并且接下 `load_csv` 后结果与冷启动逐项相等；
  - `preload_family="tdms"` 的候命进程 `family_error` 为 null，接下 `load_tdms` 正确；
  - 族预载失败时仍发 `ready.json`，`family_error` 非空，请求照常完成。构造方法：在 `tmp_path` 里放一个导入即抛 `ImportError` 的假 `nptdms` 包，经 `PYTHONPATH` 传给子进程（`_launch_worker` 把仓库根放在最前、继承的 `PYTHONPATH` 随后，都在 site-packages 之前），用 `preload_family="tdms"` 预热后接一个 `load_csv` 请求。产品代码里不加任何测试开关；
  - `warmup.json` 的拒绝用例加三条：未知族、`preload_family` 为非字符串、与 `preload_can` 同时出现，`worker.main` 都返回 2（沿用 `:1523` 那组参数化用例的写法）；
  - CAN 候命进程不导入 pandas：`ready.json` 新增的 `pandas_loaded` 布尔字段（只用于诊断）在 `preload_can=True` 时为 false。
- `tests/ui/test_import_coordinator.py`：
  - 一次 `load_tdms` 请求之后，下一次 `start` 收到 `preload_family="tdms"`；`load_mf4` 之后是 `None`、`preload_mdf=True`；
  - 项目恢复中的请求不改 `_prewarm_family`；
  - CAN 解码槽的 `start` 参数不变（沿用 `:1997` 的断言）。

**验证**：`tests/test_import_process.py`、`tests/ui/test_import_coordinator.py`、`tests/ui/test_load_progress_and_heavy_confirm.py`、`tests/ui/test_mf4_import_flow.py`，护栏 `tests/test_startup_import_boundary.py`、`tests/test_native_import_boundaries.py`、`tests/ui/test_import_boundaries.py`、`tests/ui/test_main_window_state_ownership.py`、`tests/ui/test_no_lambda_signal_connections.py`。

**测量**：`timing --idle light` 重测全部样本；另记候命进程从启动到就绪的时间（改前约 0.5 s，预计加 0.4–0.9 s）和常驻工作集。就绪变慢会让「打开对话框后立刻选中文件」更容易错过候命进程，读数一并写进执行记录。

## T2（Spec E）子进程发布结果后立即退出

**改动**

1. `import_worker` 新增 `exit_after_publish(code) -> NoReturn`：flush `sys.stdout` / `sys.stderr`（为 `None` 时跳过）→ `logging.shutdown()` → `faulthandler.disable()` → `os._exit(int(code))`。docstring 写明为什么安全（OS 回收 `LockFileEx` 租约；子进程不配置诊断日志），以及**只能**在入口调用，不能在 `main()` 里调用（测试会在进程内调用 `main()`）。
2. 入口：`import_worker.py` 的 `__main__` 改成 `exit_after_publish(main(sys.argv[1]))`（参数个数不对仍 `SystemExit(2)`）；`MF4 Data Analyzer V1.py` 的 `--import-worker-request` 分支同样改。`main()` 抛出未预期异常时不走 `os._exit`，保持现在的 traceback 进 stderr 和非零退出码。
3. diagnostics 文件句柄：`_parse_request` 里打开的 `diagnostics` 在返回前已经关闭的，确认一遍；没关的在 `finally` 里关。

**红测**

- `tests/test_import_process.py`：
  - 真实子进程的四种结局（成功、数据错误、预算拒绝、取消）返回码与 `outcome.json` 的 `state` / `code` 与现在一致（现有用例大多已覆盖，缺的补上）；
  - 在子进程里往 stderr 写一行再返回的情形，父进程读到的 stderr.log 里有这行（证明 flush 生效）；
  - atexit 守卫（Spec R6）：新子进程先包住 `atexit.register` 记录调用者模块，再导入 `import_worker`、`loader`、`import_transport` 和 pandas；断言没有任何 `mf4_analyzer.*` 模块注册 atexit 回调。
- 进程内单测（同样放在 `tests/test_import_process.py`）：monkeypatch 把 `os._exit` 换成记录函数，直接调 `exit_after_publish(3)`，断言收到 3 且 `logging.shutdown` 被调用。

**验证**：`tests/test_import_process.py`、`tests/ui/test_import_coordinator.py`，护栏 `tests/test_startup_import_boundary.py`、`tests/test_windows_build_script.py`（冻结入口文件被改，确认打包契约不受影响）。冻结包入口在 T8 用 Lite 包实测。

**测量**：`timing` 重测 ZFD、TDMS、MF4 共享轴，预计每次少约 0.1 s。

## T3（Spec D）`build_segments` 通用路径向量化

**改动**

1. 先把现在的 `build_segments` 原样复制进 `tests/test_native_signal_store.py`，命名 `_reference_build_segments`，作为 oracle。
2. `native_signal_store.build_segments`：保留现有的严格递增快速路径；其后的逐点循环换成分块 numpy 实现（Spec D 的断点 / 重复 / 非有限规则），块大小沿用 65536，跨块首尾单独比较，按原 dtype 比较，不做差分、不转 float64，临时掩码大小有上限。输出照旧是 `SegmentFact` 元组。

**红测**（`tests/test_native_signal_store.py`）

- 性质测试：固定种子生成 2000 组数组，覆盖 NaN、±inf、重复、回退、连续非有限、首尾非有限、单点、空、跨 65536 块边界的回退和重复，dtype 覆盖 float64 / float32 / int64 / uint64（含 `iinfo` 极值）；新旧结果逐项相等。
- 时间上限：一条 20 万点、只有 2 个重复戳的 float64 轴，`build_segments` 小于 50 ms（只栅栏量级，不当性能门禁）。
- 现有的 `test_reset_and_duplicate_segments_keep_record_order`、`test_build_segments_preserves_order_across_fast_path_blocks` 照过。

**验证**：`tests/test_native_signal_store.py`、`tests/test_mdf_native_reader.py`、`tests/test_mf4_native_fidelity.py`、`tests/test_native_precision_routes.py`、`tests/ui/test_mf4_native_product_path.py`，护栏 `tests/test_native_import_boundaries.py`。`oracle compare` 覆盖两个 MF4 的原生模式。

**测量**：`timing` 重测两个 MF4 的原生模式，看 `receive_ms`。

## T4（Spec C2）所有方法都用打包交接

**改动**：`import_worker._parse_request` 里 `packed_arrays=request["method"] in MDF_IMPORT_METHODS` 改成 `packed_arrays=True`。只改这一行和旁边的注释。

**红测**（`tests/test_import_transport.py`）：用 Spec §1.4 涉及的结果形态（多 DataFrame 分组、WWT 文档与 record store、`bytes` 节点、0 维标量、F 序数组、只读数组）各写一次打包结果再读回，逐项相等；结果目录只有 `manifest.json`、一个 `arrays.bin`，有 `bytes` 节点时再加一个 `bytes.bin`。`test_packed_arrays_share_one_file_and_validate_array_boundaries` 的损坏用例照过。

**验证**：`tests/test_import_transport.py`、`tests/test_import_process.py`、`tests/test_import_format_roundtrips.py`。`oracle compare` 全部样本。

**测量**：`timing` 重测 WWT、TDMS、HDF。

## T5（Spec C1）SHA-256 并行计算

**改动**（只限 `mf4_analyzer/io/import_transport.py`）

1. 写端：不再经 `_HashingStream` 包 `np.save`。自己写 `.npy` v1.0 头（现有代码已经先算好头），再写数组数据：C 连续或 F 连续时直接写缓冲区，都不是时按 C 序分块 `tobytes` 写（与 `np.save` 相同）。每个数组的 `sha256(头 + 数据)` 提交给模块级的有界线程池（`min(8, os.cpu_count() or 1)` 个线程），在途待哈希字节超过 256 MiB 时，写端先等最早的任务完成。`publish` 写 manifest 前等全部摘要完成；任何一个任务抛错，整个写入按现有失败路径清理。
2. 读端：`_Reader.__init__` 先按现有顺序和预算把全部数组读进缓冲区（不在读的同时算摘要），再把「头字节 + 数据缓冲区」交给线程池校验；全部通过才进入 `decode`。`bytes.bin` 的摘要照旧。
3. 线程池在子进程和主进程里都是惰性创建的。主进程侧它跑在导入协调器的工作线程里，不碰 GUI 线程。

**红测**（`tests/test_import_transport.py`）

- 字节一致：对 C 序、F 序、非连续视图、0 维、`bool` / `uint8` / `<f4` / `>f8` 等 dtype，写出的数组字节等于 `np.save(io.BytesIO(), a, allow_pickle=False)` 的输出；manifest 里的摘要等于对磁盘字节重新计算的 SHA-256。
- 损坏检测不变：数据被改 1 字节、头被改、文件被截断，读端全部拒绝（复用现有损坏用例）。
- 多数组时，校验失败的不是第一个数组，读端也整体拒绝，且不返回部分对象。
- 预算：在途字节上限生效（用小上限构造，断言写端阻塞等待而不是继续堆积）。

**验证**：`tests/test_import_transport.py`、`tests/test_import_process.py`、`tests/test_import_format_roundtrips.py`、`tests/test_batch_render_import_boundary.py`（transport 被批处理间接使用时不能拉进 UI）。`oracle compare` 全部样本。

**测量**：`timing` 重测 HDF、MAT、WWT。

## T6（Spec C3）按内容去重，读端仍给独立数组

**改动**（只限 `import_transport.py`）

1. 写端维护 `(dtype.str, shape, 存储序, sha256) → 首份文件序号` 的表。命中且两份数据缓冲区逐字节相等（`memoryview` 比较）时，输出 `{"kind": "array_copy", "file": n, "writeable": …}`，不写盘；数值预算照常计这份，磁盘预算不计。摘要相同但字节不同（理论上的碰撞）时按普通数组写。
   - 这一步需要「写之前先有摘要」：对每个数组先在线程池里算摘要再决定写不写，T5 的写与哈希并行因此改成「哈希先行、写盘紧跟」。T5 的读数作为对照，T6 必须不比 T5 慢。
2. 协议版本 3：写端只写 3。读端接受 1、2、3；版本 3 里两个 `array` 节点指向同一文件序号时拒绝；`array_copy` 指向的文件必须已被某个 `array` 节点引用过（不允许只被 `array_copy` 引用）。
3. 读端：`array_copy` 返回 `np.array(首份, copy=True)`，按节点设置可写标志，计入数值预算。

**红测**（`tests/test_import_transport.py`）

- 两个内容相同的不同数组：结果目录里只有一份数据；读回后是两个不同对象，改其中一个不影响另一个；可写标志各自正确（一个可写一个只读）。
- 同一对象出现两次仍返回同一对象（身份去重不变）。
- 版本 3 的 manifest 里两个 `array` 节点指向同一文件：拒绝。`array_copy` 指向未被 `array` 引用的文件：拒绝。
- 摘要相同但字节不同：构造方法是 monkeypatch 写端的摘要函数让两份不同数据返回同一摘要，断言写出两份。
- 版本 1、2 的旧 manifest 照常可读（固定一份小样本写进测试）。
- `load_wwt_document` 真实样本（存在时）：交接字节数比 T5 少一半左右，`oracle compare` 通过。

**验证**：`tests/test_import_transport.py`、`tests/test_import_process.py`、`tests/test_import_format_roundtrips.py`、`tests/ui/test_wwt_import_flow.py`、`tests/ui/test_wwt_view_import.py`。`oracle compare` 全部样本。

**测量**：`timing` 重测 WWT 两个样本和 TDMS。

## T7（Spec B）CSV / ASCII 预算分块记账

**改动**（只限 `mf4_analyzer/io/loader.py`）

1. 新增私有类 `_TableBudgetBatch(budget, *, text_label, row_label, width)`：`add_line(nbytes)`、`add_row()`、`flush()`；凑满 4096 行或待记文本达到 1 MiB 时自动 `flush`。`flush` 用与现在**相同的标签**各记一次：文本 `reserve(累计字节 × 4)`、行 `reserve_array((width + 1,), float64, copies=4)` 乘行数、对象 `reserve((width * 64 + 64) × 行数)`。
2. `_budgeted_table_lines` 接受这个批对象，`readline` 的上限改成 `max_memory_bytes - used_bytes - 待记字节`。
3. `_load_csv_with_layout` 与 `load_ascii`（`loader.py:1641` 起）改用批对象；在交给 pandas（`read_csv` / `read_fwf`）之前显式 `flush()`。
4. 不改 `source_rows`、列数校验、多行字段和单位行的处理。

**红测**（`tests/test_loader_resource_limits.py`）

- 记账总量：同一份 CSV，批量记账后的 `budget.used_bytes` 与逐行记账（测试里保留一份逐行实现作对照）完全相等；ASCII 同。
- 拒绝时机：`test_table_budget_rejects_before_pandas` 照过；再加一条上限恰好落在两块之间的用例，断言 pandas 没被调用。
- 单行上限：一行超过剩余预算 1/4 的文本，仍被 `readline` 上限挡住并抛 `ImportResourceError`。
- `test_csv_multiline_units_and_gap_rows_keep_source_identity` 照过。

**验证**：`tests/test_loader_resource_limits.py`、`tests/test_csv_header_loading.py`、`tests/test_ascii_loader.py`、`tests/test_tabular_recovery.py`、`tests/test_tabular_asc_integration.py`、`tests/test_import_limits.py`、`tests/test_batch_loader_dispatch.py`。`oracle compare` 覆盖合成 CSV。

**测量**：`timing` 重测合成 CSV；另用进程内 cProfile 确认 `reserve` 调用次数从约 150 万降到几百。

## T8 验收

1. **数字**（Spec P1–P8）：`timing --reps 5` 对全部样本跑轻量候命、MF4 候命、冷启动三种，记中位数与最慢值；与 `baseline-timing.json` 并列。CAN L014 用 `scripts/probe_can_log_open.py timing` 跑冷启动一轮，确认不退化。
2. **正确性**（Q1–Q5）：`oracle compare` 全部样本通过；T3、T5、T6、T7 的性质测试与金样测试全绿。
3. **Windows 真实窗口**：源码运行一遍，Lite 冻结包一遍（T1 动了 Lite Modular 下的组件导入，T2 动了冻结入口）。逐项：依次打开 MF4 → TDMS → HDF → MAT → WWT → CSV（看每次是否命中候命进程，用 `TRACELAB_IMPORT_TIMINGS=1` 的日志）；打开过程中取消；关窗时有候命进程在；Lite Modular 缺 scipy 组件时打开 TDMS（族预载失败不影响）。
4. 记录写到 `docs/analyzer/verify/2026-12-10-ordinary-format-open-speed.md`：环境、`HEAD`、样本、每项读数、PASS / FAIL / UNVERIFIED。过了必须线没到目标线的，写明差距，不能写成达标。
5. 版本与文档：与 CAN 打开速度合并为同一次升版，版本号由用户定，按 CLAUDE.md 的扇出面同步；使用说明 changelog 记一条「常用格式打开更快」。本 Plan 不改用户可见的流程，指南正文不用改。
6. 选测路由：`scripts/select_test_gate.py --from-diff` 的建议与各 Task 的验证清单对照，缺的补进 `scripts/test_gate_routes.json` 的 `io` owner。

## 执行顺序

CAN follow-up T7 提交 → T0 → T1 → T2 → T3 → T4 → T5 → T6 → T7 → T8。全部在 T0 的 oracle 之后。T1、T2、T4 都改 `import_worker.py`，按顺序做；T3 与 T7 各自独立，可以与其他 Task 并行；T6 依赖 T5。

## 附带发现（不在本 Plan 范围）

- **从「最近打开」打开可能总是冷启动**：一个就绪的候命进程 30 s 没人领就退出（`MdfImportPrewarm._prepare_worker` 的 `self._wake.wait(30)`）。之后只有打开对话框（`load_files` / `open_files_or_project`）、拖入（`dragEnterEvent`）、窗口显示和请求结束会重新预热；`window._open_recent_path` 不会。所以窗口空闲 30 s 以上后从最近列表打开文件，大概率冷启动：`test1.mf4` 冷启动 2.59 s，候命 1.07 s。T0 第 4 项实测确认；属实的话，另做一个小改动（最近列表弹出时调用 `prepare_open()`），需用户另行同意。
- **`63_BNB_002_Auto_20260715.asc` 打不开**：Spec §7 H。

## 执行记录

| Task | 提交 | 结果 |
| --- | --- | --- |
| T0 | 1ff0bb55 | 数据 oracle、10 组可用样本和 macOS 改前计时 |
| T1 | 7ebd8ef5 | 按族预载；210 passed |
| T2 | e4539b56 | 结果发布后显式冲刷并退出；211 passed |
| T3 | 33ddb9f6 | 时间轴分段向量化；86 passed |
| T4 | 006b2b97 | 统一打包；159 passed |
| T5 | b9258a51 | 有界并行 SHA-256；字节金样和 transport 验证通过 |
| T6 | 9d139209 | 相同内容共用数据块，读回为独立数组；227 passed，后续 transport 59 passed |
| T7 | 954c3b00 | CSV / ASCII 分块记账；167 passed |
| T8 | 本次验收提交 | [v8.5.1 验收记录](../verify/2026-12-10-ordinary-format-open-speed.md) |
