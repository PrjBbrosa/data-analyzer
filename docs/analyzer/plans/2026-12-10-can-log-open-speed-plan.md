# CAN 日志（BLF / CANoe ASC）打开速度 Plan

日期：2026-12-10。配套 [Spec](../specs/2026-12-10-can-log-open-speed-spec.md)。状态：**执行中**（Spec §8 已于 2026-12-10 定稿：执行 T0a；T1 不过线时才讨论缓存退路）。基线 `main@72d794b8`，在新分支 `perf/can-log-open-speed` 上做。

## 0. 约定

- 机器：Spec §0 的 Windows 本机。解释器 `PY=.venv/Scripts/python.exe`。所有 pytest 带 `QT_QPA_PLATFORM=offscreen PYTHONPATH=.`，并且**必须**带 `--basetemp=.tmp-pytest/<任务名>`：默认临时目录在本机有 WinError 5 权限问题，会多出十几条假 ERROR。
- 每个 Task 先写红测，再改代码，再跑本 Task 列出的 owner 用例和护栏。不跑全量；合并验收时由用户决定是否跑（CLAUDE.md「测试门禁」）。
- 本机既有红用例（Qt 没有字体等环境原因）见本机记忆里的清单。见红先对照，别算到本 Plan 头上。
- 每个 Task 一个提交，只 stage 本 Task 的文件。工作区里别的会话的改动不吸收、不回退。
- 真实文件：`testdoc/X13/*.blf`（34 个）与 `testdoc/X13 dbc/`。用到真实文件的用例在文件不存在时 `skip`，并在 skip 原因里写明路径。
- 本机做不了视觉验收（offscreen 没有字体）。T6 的 UI 结论必须回真实窗口。

## T0a（Spec §8 Q4 同意后执行）Windows 读冲突前置修复

**原因**：读方 `open()` 撞上正在 `os.replace` 的文件时，Windows 抛 `PermissionError(errno=13, winerror=None)`。`_StatusSnapshotReader` 只认 `winerror` 等于 5、32、33，于是导入随机失败（Spec §7 R4）。不先修，T6 的真机读数会时好时坏。

**改动**（只限 `mf4_analyzer/io/import_process.py`）：

1. `_StatusSnapshotReader.read`：`winerror is None and exc.errno == errno.EACCES` 按「拒绝访问」处理，沿用现有的 2 秒宽限（`_STATUS_DENIED_GRACE_SECONDS`），超时照旧抛出。macOS / Linux 上真正的权限错误也是 `EACCES`，同样只在 2 秒内吸收，行为与 WinError 5 一致。
2. `MdfImportPrewarm._prepare_worker` 读 `ready.json`（`:482`）：改用同一个读取器。超过宽限仍失败的，按现有的「预热失败」处理（记 warning、回退冷启动），不让异常飞出线程。

**红测**（`tests/test_import_process.py`）：用真实子进程，在父进程读 `status.json` / `ready.json` 时注入 `PermissionError(13, …)`（`winerror` 不设），断言导入完成、数值完整、`status_read_conflicts` 计数正确；连续超过 2 秒仍失败的照旧报错。保留已有的 WinError 32/33/5 用例。

**验证**：`tests/test_import_process.py`、`tests/ui/test_import_coordinator.py`。然后连跑 10 次 `tests/test_import_process.py::test_preloaded_worker_accepts_one_mdf_and_leaves_no_task_directory`，再用 `.state/blf-open-speed-20261210/formats.py` 跑一轮，`PermissionError` 失败数必须为 0。

## T0 探针、oracle 与红测

**目的**：固定现行路径的 oracle，并用红测锁定验收项。

1. 新建 `scripts/probe_can_log_open.py`（由 `.state/blf-open-speed-20261210/` 的 `prof.py`、`cmp.py`、`vec.py`、`chan.py` 合并而来）：
   - `oracle` 子命令：对每个样本记录帧数、时间戳 / 通道 / ID / 长度 / 数据各自的 SHA-256；对每个「样本 × DBC」记录 `BlfDbcProbe` 全部字段，以及每个通道的名字、单位、样本数、时间与数值的 SHA-256。200 MiB 文件在探针进程里**临时放宽预算**生成（只在探针里放宽，不改产品默认值）。
   - `timing` 子命令：分段计时（读、探测、解码、broker 全程，冷 / 热），供 T6 复用。
   - `channels` 子命令：通道 × ID 统计、跨通道重复 ID。
   - 输出写到 `docs/analyzer/verify/2026-12-10-can-log-open-speed/oracle.json` 与 `baseline-timing.json`。oracle 必须在 T1 之前、用现行函数生成，之后不再重算。
2. 合成样本助手 `tests/_helpers/blf_factory.py`：用 python-can 的 `BLFWriter` 写 `CAN_MESSAGE2` / `CAN_FD_MESSAGE`；`CAN_MESSAGE`、`CAN_FD_MESSAGE_64`、v1 对象头、无压缩容器、数据里含 `LOBJ`、跨容器对象、FD64 有效长度大于实际数据、文件尾截断这些情况，用 `struct` 直接拼字节（助手里注明字段布局出处：python-can `can/io/blf.py` 的 `*_STRUCT`）。
3. 红测（此时应失败，T1–T5 依次变绿）：
   - `tests/test_can_columns.py`（新）：Spec A5 每一项一条，以 python-can 读同一文件为 oracle 逐位比对；另加 X13 真实文件抽 3 个（0.3 / 18.2 / 36.6 MiB）的逐位比对。
   - `tests/test_can_decode.py`（新）：Spec A6 每一项一条，以 `_decode_blf_with_dbc` 为 oracle；DBC 用临时文件现写（复用 `tests/test_blf_loader.py` 里已有的 DBC 写法）。
   - `tests/test_blf_loader.py`：加「200 MiB 级帧数在默认预算下准入」的合成用例（用 `CanFrameColumns` 的字节记账，不真的造 200 MiB）。

**验证**：只跑上面三个文件与 `tests/test_asc_can_loader.py`，确认新用例按预期红、旧用例不受影响。探针是脚本，不进测试。

## T1 列式读帧器

**改动**

1. 新建 `mf4_analyzer/io/can_columns.py`，按 Spec D1：`CanFrameColumns`（frozen dataclass，数组只读视图）、`read_blf_columns(path, *, progress_callback=None, cancel_check=None)`。
   - 以原型 `.state/blf-open-speed-20261210/fastblf.py` 为起点，去掉原型里的 `NotImplementedError`，补齐 FD64 补零、跳过类型计数、明确报错三类分支。
   - 优化两项，各自留 A/B 读数（写进 T6 记录）：(a) 一批内对象尺寸与头版本都相同时，用 reshape 视图取字段；(b) 容器解压进线程池，线程数 `min(4, os.cpu_count())`，顺序按容器序号拼回。没有净收益的那项不保留。
   - 预算：读完每批后按实际数组字节 `reserve`，标签沿用 `"CAN retained frames"`。
2. `blf_format._read_blf_frames` 暂不删（T5 删），但新增 `read_blf_columns` 的导出，`DataLoader` 加 `read_can_log_columns(fp, …)`：BLF 走 D1；ASC 走 `read_asc_outcome` 再转列（Spec D5）。
3. 惰性导入：`can_columns` 只能在函数体里 import，不能出现在 `loader.py` 顶层（启动首帧边界）。

**验证**：`tests/test_can_columns.py`、`tests/test_blf_loader.py`、`tests/test_asc_can_loader.py`、`tests/test_startup_import_boundary.py`、`tests/test_native_import_boundaries.py`。另跑 `scripts/probe_can_log_open.py timing --stage read` 记录 200 MiB 读取时间：**≤ 6 s 继续；超过 9 s 停下来**，回到 Spec §8 Q5 讨论帧缓存，不往下做。

## T2 向量化解码

**改动**

1. 新建 `mf4_analyzer/io/can_decode.py`，按 Spec D3：`decode_can_columns(columns, db, *, progress_callback=None, cancel_check=None) -> (series, units)`，输出结构与 `_decode_blf_with_dbc` 拼通道前的 `series` / `units` 相同。
   - 先在 T0 的 `tests/test_can_decode.py` 里把 cantools 的边角行为逐条钉住（复用器值未定义、截断帧、float 信号、超过 64 位、大小端混合、有符号最高位），再写实现。
   - 回退：遇到无法复刻的报文，整组交给 `_decode_can_payload` 逐帧解码，诊断里记报文名与原因。
2. `blf_format.py`：新增 `_decode_blf_columns(columns, dbc_paths, t0, progress_callback)`，内部调 `decode_can_columns` 再调 `_assemble_blf_channels`。`_decode_blf_with_dbc` 保留为 oracle。
3. 无 DBC 的原始字节模式（`_raw_blf_channels`）一并改成按 ID 分组的列运算，输出不变。

**验证**：`tests/test_can_decode.py`、`tests/test_blf_loader.py`、`tests/test_asc_can_loader.py`。探针 `oracle --compare` 对 X13 抽样文件逐信号比对，必须全部一致。

## T3 扫描摘要与摘要上的探测

**改动**

1. `can_columns.py` 加 `CanLogSummary`（frozen）：`total_frames`、`id_counts`（两个数组：ID、帧数）、`statistical`、`discovery`（两份 `CanFrameColumns` 样本）、`channel_id_overlap`（Spec D4 的诊断）、`warnings`、`fingerprint`（大小 + `st_mtime_ns`）。`summarize_columns(columns, path)` 生成它，样本序号直接调用 `blf_format._statistical_probe_indices` / `_discovery_probe_indices`（让它们同时接受 `CanFrameColumns`），保证与现行完全相同。
2. `blf_format._probe_blf_dbc_frames` 拆成两半：「ID 计数 + 两份样本」的输入层，与其后的判定层。新增 `_probe_blf_dbc_summary(summary, dbc_paths, …)` 复用判定层。旧入口在 T5 前继续可用。
3. 传输：`CanLogSummary` 以「dict + ndarray」形式过 broker（沿用现有 ndarray 节点，不新增节点类型），父进程侧重建 dataclass 并校验字段类型与长度。

**验证**：Spec A7。新增 `tests/test_blf_loader.py::test_summary_probe_equals_frame_probe_*`：合成用例与 X13 三个样本 × 三个 DBC，逐字段相等。加 `tests/test_import_transport.py` 的摘要往返用例。

## T4 broker 方法

**改动**

1. `import_process.IMPORT_METHODS` 加 `scan_can_log`、`probe_can_summary`、`load_can_log`；`import_worker._dispatch` 接线。`import_worker.py:43` 与 `:95` 那两处按方法名做的特殊处理，对新方法逐条确认是否需要。
2. `DataLoader`：
   - `scan_can_log(fp, progress_callback, cancel_check)` → `CanLogSummary`；
   - `probe_can_summary(summary, dbc_paths, …)` → `BlfDbcProbe`；
   - `load_can_log(fp, dbc_paths, fingerprint, progress_callback)` → 与 `load_blf` 相同的返回结构。指纹不符时抛 `ValueError("文件在打开过程中被修改，请重新打开")`。
3. `load_blf` / `probe_blf_dbc`（批处理用，签名不变）内部改走 D1 + D3 + 摘要探测。

**验证**：`tests/test_import_process.py`（新方法的真实子进程往返、取消、超预算）、`tests/test_import_transport.py`、`tests/test_blf_loader.py`、`tests/test_source_adapters.py`、`tests/ui/test_blf_batch_import.py`、`tests/ui/test_batch_blf_dbc_context.py`、`tests/ui/test_batch_dbc_parent_close_subprocess.py`。

## T5 GUI 接线与删除旧路径

**改动**

1. `_project_io_mixin.py`：
   - 单文件打开（`:1384` 起）：`read_blf_frames` → `scan_can_log`；`_import_dbc_choice_steps` 的入参从 `frames` 改为 `summary`，其中两处 `probe_blf_dbc_frames` 改为 `probe_can_summary`；最后的 `load_blf_frames` → `load_can_log`（带指纹）。`can_metadata["warnings"]` 取摘要的 `warnings`。
   - 多文件共享 DBC（`:813`–`:856`）：同样替换；`options` 里的 `blf_frames` 改名 `can_summary`。
   - 项目恢复走 `load_blf` 的路径不变（T4 已改内部）。
   - 对话框、候选排序、`AUTO_PROBE_LIMIT`、最近 DBC 记录都不动。
2. 删除（Spec D6）：`read_blf_frames` / `probe_blf_dbc_frames` / `load_blf_frames` 三个方法及其在 `IMPORT_METHODS`、worker、loader 里的接线；`import_transport` 的 `can_frames` / `can_batch` 节点与 `_raw_can_frames`；`blf_format._read_blf_frames` 与 `_CanFrameBudget` 中只服务于元组的部分。删除前 `grep -rn "read_blf_frames\|probe_blf_dbc_frames\|load_blf_frames\|can_frames\|CanFrameBatch" mf4_analyzer tests scripts tools`，每个命中逐条处理，结果写进提交说明。
3. 状态归属：`_project_io_mixin` 新增的任何 `self.X = ` 都不能让 `tests/ui/test_main_window_state_ownership.py` 的白名单变大。

**验证**：`tests/ui/test_blf_open.py`、`tests/ui/test_asc_can_open.py`、`tests/ui/test_batch_blf_dbc_context.py`、`tests/ui/test_blf_batch_import.py`、`tests/ui/test_import_coordinator.py`、`tests/ui/test_project_session.py`（BLF 相关用例）、`tests/test_blf_dbc_candidates.py`，加护栏 `tests/ui/test_main_window_state_ownership.py`、`tests/ui/test_no_lambda_signal_connections.py`、`tests/ui/test_import_boundaries.py`、`tests/test_startup_import_boundary.py`、`tests/test_native_import_boundaries.py`、`tests/test_import_transport.py`。选测器 `scripts/select_test_gate.py --from-diff` 的建议与上面对照，缺的补进 `scripts/test_gate_routes.json` 的 `io` owner（新文件 `test_can_columns.py`、`test_can_decode.py`）。

## T6 验收

1. **数字**（Spec A1、A2、A8、A9）：`scripts/probe_can_log_open.py timing`，0.3 / 18.2 / 36.6 / 200 MiB 四档，冷启动与候命命中各 5 次，记中位数、最慢值、子进程峰值内存；200 MiB 扫描与解码阶段各点一次取消，记结束时间与子进程回收。
2. **正确性**（A3、A4、A7）：`oracle --compare` 跑 X13 全部 34 个文件 × 3 个 DBC。任何不一致都是阻断项。
3. **Windows 真实窗口**（A10）：源码运行一遍，再用 Lite 冻结包一遍（先确认冻结包的 importer 冒烟覆盖 BLF，没有就补一条）。逐项走：单文件打开、多文件共享 DBC、另选 DBC、不匹配后重选、取消、项目保存后重开。
4. 记录写到 `docs/analyzer/verify/2026-12-10-can-log-open-speed.md`：环境、`HEAD`、样本、每项读数、各项 PASS / FAIL / UNVERIFIED。没达到「目标」线但过了「必须」线的，写明差距和下一步，不能写成达标。
5. 版本与文档：按 CLAUDE.md 的扇出面升版（版本号由用户定）；更新使用说明 changelog；`grep -rn "BLF" mf4_analyzer/help docs/analyzer/user-guide` 找出描述 BLF 打开流程的段落，按新行为改；按 `docs/lessons-learned/_template.md` 写两条 lesson：「CAN 日志别用逐帧 Python 对象」「Windows 上 open() 的拒绝访问没有 winerror」（后者在 T0a 提交时写）。

## 执行顺序

T0a →（与 T0 可并行）T0 → T1 →（T1 读数过线后）T2 → T3 → T4 → T5 → T6。T1 读数不过线时停在 T1，回到 Spec §8 Q5。
