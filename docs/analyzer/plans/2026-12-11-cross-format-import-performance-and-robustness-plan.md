# TraceLab 跨格式导入性能与可靠性优化计划

> **状态（2026-12-13 核对）：首批已完成，后续未开始。**
> - T0–T3 已实施并推送，执行记录见第 3 节，提交为 `4c6e5a88`、`b81f5e9b`、`7a2c0c29`、`82e5ded9`。`datalog485.asc` 的扫描和解码各从约 16 s 降到约 7.1 s，内存峰值降约 80%。
> - **余项处理（2026-12-13 评审）：**
>   - **T4 搁置。** 只对大 ASC 有收益（BLF 读帧本身很快）：422 MiB 样本的解码阶段约 7.1 s，可省的上限约 6.6 s。代价是跨进程发布帧列，还要做请求身份绑定、源文件快照校验和临时目录清理，状态面较大。CAN 常规样本的 4 s 目标已达成。**重启条件：** 用户常规打开 ≥ 200 MiB 的 ASC，或反馈打开大 ASC 太慢。
>   - **T5 不做全格式普查。** 12-11 的 Windows 验收里 ZFD、TDMS、WWT、MAT、HDF、MF4、CSV 都已达到目标线，没有待解决的用户问题。只保留两个有实际问题的定向项：Excel 原件（由 [Excel 专项](2026-12-01-excel-open-performance-plan.md) 的用户验证决定），以及表格 ASCII 原件 `63_BNB_002_Auto_20260715.asc` 的列边界复测（`176cd5f3` 已改为保留物理列，待拿到原件确认）。
>   - **T6 由本状态块代替**，不再单独写验收页。
> - **UNVERIFIED：** 图形界面从拖入到出图的计时、Windows 读数，以及表格 ASCII 原件 `63_BNB_002_Auto_20260715.asc`（本机缺失）。

2026-12-11。（以下为原状态）方案与定向取证完成，待实施。取证从 `7df425c8` 及当时的多 DBC 首批修改出发，交付时已在 `352c6dcf` 核对相关热路径和共享预算逻辑。实施前记录实际基线和改动范围，已有 CAN 修复随基线保留。

同日评审修订（基于 `352c6dcf` 源码与本机微基准）：取消开销改在 worker 边界统一节流（T2a），不再按格式调块大小；T1 明确拒绝项在外发明细中的位置；新增 T2c，ASC 直接按列累积，排在跨进程帧列复用（T4）之前；T2b 的批量记账改为 T1 之后按实测决定。修订依据见第 1 节「评审补充」各行。

**目标**是降低打开大文件的等待时间，确保取消、资源拒绝和文件读取失败各自得到准确反馈。共享导入链路统一约束，各格式按实际瓶颈改动。

现有基线参见 [常见格式提速验收](../verify/2026-12-10-ordinary-format-open-speed.md)、[CAN 提速后续](2026-12-10-can-log-open-speed-followup-plan.md) 和 [多 DBC 正确性计划](2026-12-10-can-multi-dbc-compatibility-plan.md)。Windows Excel 原件慢开的现场取证沿用 [Excel 专项](2026-12-01-excel-open-performance-plan.md)。

## 1. 横向核查结果

| 对象 | 已取得的证据 | 处理决定 |
| --- | --- | --- |
| **共享预算与错误回传** | `ImportBudget.reserve()` 每次保留一条明细。25 万次同标签记账，列表和元组本身约 17.2 MiB，尚未计入整数对象。紧接一次预算拒绝产生约 14.75 MB 的资源 JSON，超过默认 `outcome.json` 读取上限 8 MiB。已通过真实子进程加预算注入复现父进程收到 `internal_error / 导入结果描述超过上限`，而后续正常 CSV 仍可导入。ASC 逐帧记账直接命中该机制，其他格式在高频记账时也具备触发条件。 | **T1 优先修复共享预算记录和错误回传。** 预算总额、拒绝阈值和错误分类继续精确。 |
| **CANoe ASC** | `datalog485.asc` 为 422 MiB、279 万行、2,576,029 帧。真实子进程扫描 17.5 s、解码加载 17.2 s，两阶段都读全文件。对照只改取消检查频率，从约 280 万次文件探测减到约 685 次，单次扫描 18.2 → 8.5 s，报文统计和抽样摘要哈希一致。 | **T2a 在 worker 边界节流取消，T2c 改按列累积，T2b 批量记账视 T1 后实测而定，T4 条件式评估只解析一次。** |
| **BLF / 共用 CAN 探测** | 同样先扫后读。BLF 读帧按容器查取消，逐帧解码回退已按 4,096 帧轮询。DBC 抽样循环仍逐样本查取消，样本本身有上限。BLF 在容器解压与拼批之后才为保留的帧列记账，线程在途限制按任务数。尚未测得代表性文件的解压瞬态峰值。 | **保留已测有效的 BLF 快路径。** DBC 抽样的取消成本由 T2a 一并消除，不单改 `blf_format.py`，T3 核对压缩缓冲和实际展开字节的预算。 |
| **CSV / 表格 ASC** | CSV 的 `csv.reader` 和定宽 ASC 预扫负责列结构校验、源文件行号和分块预算，随后由 pandas 正式读取。12 月 10 日已把 50 万行 CSV 的 `reserve` 从 1,500,001 降到 369。WinWert `63_BNB_002_Auto_20260715.asc` 报列边界冲突为历史实样记录，本轮未复测该原件。 | T5 先分段测量预扫与正式解析，保留已实施的批量记账。定宽错误单独用原件定向复现。 |
| **Excel / TDMS / MAT** | Excel 在 pandas 前做 ZIP 展开量或文件大小准入，部分形状、列数和 DataFrame 字节检查在物化之后。TDMS 先 `read_metadata` 再 `read`，MAT v4/v5 先 `whosmat` 再 `loadmat`，预读承担资源准入。Excel Windows 原件慢开的停留阶段尚未定因。 | T5 把元信息、物化、转换各自计时。保留先准入再加载的责任，解析器更换只在数据与打包对照通过后决策。 |
| **MF4 / HEAD HDF / WWT / ZFD / 音视频** | MF4 两种模式存在不同的重建和保真合同，HEAD HDF 已有按布局估算和一次性内存授权。WWT、ZFD 先按文件字节准入再整文件读取，音视频有解码输出和回退边界。当前无证据表明这些格式存在 ASC 那样的逐行查取消放大。 | T0 纳入取证。仅在 WWT/ZFD 的整文件缓冲、MF4/HDF 的对齐或交接、音视频的解码管理被测为瓶颈时，在原模块做定向优化。 |
| **共享取消机制** | `import_worker._dispatch` 只向声明 `cancel_check` 的 reader 注入主动检查。多数普通格式无该参数，现有 broker 仍可发取消并回收子进程。HEAD HDF 有进度回调，和主动取消是两个接口。 | T3 分别量点击到停止登记、子进程回收、下一文件可用。只有实际存在慢取消的 Python 循环才加批边界检查。长时间原生调用沿用进程回收兜底。 |
| **评审补充：取消检查的真实成本在 worker** | `import_worker.main` 注入的 `cancelled()` 与 `progress()` **每次调用都 `stat` 一次 `cancel` 文件**，`progress` 的 0.1 s 节流排在 stat 之后。本机 `/tmp` 微基准每次约 2.9 µs，280 万次约 8.1 s，与 ASC 对照省下的 9.7 s 同量级；改成按单调时钟至多每 20 ms stat 一次后，同样 280 万次调用约 0.15 s。ASC 快速路径、python-can 回退、解码阶段再读 ASC、`can_decode` 按报文检查、BLF DBC 抽样以及任何高频上报进度的 reader 都经过这两个闭包。Batch 经 `import_context` → `run_import` 同样走子进程。 | **T2a 在 worker 边界统一节流**，一处覆盖所有格式，取消延迟上界为节流间隔，远低于现有约 2 s 回收宽限。按格式调 2,048/4,096 块大小降为 T2b 的条件项。 |
| **评审补充：预算明细的另外两个后果** | ① 父进程 `_parsed_components` 只保留**前** 32 项。今天只要拒绝前已有 ≥32 条明细，真正触发拒绝的那一项（追加在最后）就被丢弃，即使终态没有超 8 MiB。② 成功路径同样受害：ASC 每帧一次 `reserve`，2,576,029 帧在子进程里留下同数量的元组，按 T1 取证的单价（25 万条约 17.2 MiB）折算约 177 MiB，不受预算约束，计入工作集峰值。 | T1 把拒绝项放在外发顺序首位并钉测试；成功路径的工作集峰值作为 T1 的验收读数之一。 |
| **评审补充：ASC 的保留表示远大于结果** | ASC 先建 `(timestamp, id, bytes)` 元组列表与 `channels`/`extended` 两个列表，按每帧 `_RETAINED_FRAME_BYTES = 200` 加负载记账，最后 `CanFrameColumns.from_frames` 再整体转列，转换时列表与数组同时存活且 `b"".join` 再复制一次负载。列式结果每帧约 25 B 加负载（`datalog485.asc` 约 104 MiB），按 8 字节负载估记账约 535 MB，实际 Python 对象也在同一量级。`2026-12-10-can-log-open-speed-spec.md` D5 因当时无真实样本把 ASC 解析速度划出范围，现在已有样本。 | **新增 T2c：ASC 直接按列累积**，进程内改动、不触传输协议，同时降低峰值和预算误拒，排在 T4 的跨进程复用之前。 |

## 2. 实施顺序与边界

**首批**为 T0 → T1 → T2a → T2b（条件）→ T2c。每项独立验证、独立提交，T2a 与 T1 互不依赖，可并行编码但按此顺序合入，便于把 ASC 收益分别归因到取消节流、记账和保留表示。**随后**处理 T3 探针发现的资源或取消问题并按 T4、T5 的门槛决定是否实施格式专项。T4 在 T2c 之后复测再决定是否启动。T6 汇总证据。共用协议的变更由一个执行者在稳定基线上集成，避免与多 DBC T4–T6 同时改变帧身份、摘要或传输结构。

- 保持可处置子进程、源文件前后快照、资源分类、取消回收以及结果原子发布。较低层的进度回调只承担通知，取消由专用检查和监督层负责。
- 性能对照使用相同样本、解析版本、模式和 DBC。CAN 对照检查总线、标准或扩展帧、报文身份和原生信号。旧结果若已确认有错，用独立期望验收该场景。
- 继续使用现有结果打包、校验和重复数据去重。共享层变更须有定向的 owner 和边界验证。

### T0　冻结可比较的样本和阶段读数

- [ ] 记录 HEAD、相关文件指纹、解释器和解码依赖版本、可用内存、磁盘位置和系统缓存条件。复用同快照且口径相同的已有码表。读数放 `.state/cross-format-import/`，样本留在本机。
- [ ] CAN 取 `datalog485.asc`、可用的大小两档 BLF、短 ASC 和合成回退样本。普通格式取 51 MiB 合成 CSV、有源行的定宽或分隔 ASC、原始 Windows Excel 文件（可用时）、MF4 两模式及 TDMS、MAT 两后端、HEAD HDF、WWT、ZFD、WAV/MP4 各一份代表样本。缺件记 `UNVERIFIED` 并单列替代样本。
- [ ] 用 `scripts/probe_format_open_speed.py timing` 和 `gui` 取得普通格式基线，CAN 复用 `scripts/probe_can_log_open.py timing` 现有录入和计时，另让探针可显式传真实 ASC 路径并走 `scan_can_log` → `load_can_log`。每个受改动的场景前后各交错 ≥5 次，记中位数、最慢值和工作集峰值。区分读文件及预扫、解析/对齐、交接、登记、选通道至首图、人工选 DBC 耗时。保留冷启动、候命、空闲后最近打开三个入口的区别。
- [ ] 探针只记统计量与摘要。拿时间、单位、值、小样本的独立预期检验工具；数组形状、dtype、缺口、源行、无效点、数组共享或独立副本按格式保留。基线阶段运行 `tests/test_import_format_roundtrips.py` 和本批涉及的 owner 用例，未改产品行为时按探针及受影响边界检查即可。

### T1　约束共享预算诊断大小，保全失败分类

负责 `mf4_analyzer/io/import_limits.py`。仅当终态字节控制确实需要请求上限时，扩及 `mf4_analyzer/io/import_worker.py` 的错误发布。继续通过 `ImportResourceError` 回传。

- [ ] 在 `tests/test_import_limits.py` 先钉住 250,000 次 `reserve(208, label="CAN retained frames")` 后精确等额放行，下一次请求 4,096 字节拒绝。预期已记 `52_000_000` 字节、请求 `52_004_096`、上限 `52_000_000`。再用 40 种标签和一个拒绝标签验证摘要有界且拒绝标签仍可定位。定位必须经过父进程侧 `parse_resource_envelope` 验证，它只取前 32 项：先钉一条「已有 ≥32 条明细时拒绝项被丢」的现状红用例。
- [ ] 扩展 `tests/test_import_process.py` 里 `test_worker_preserves_import_resource_error_fields` 的真实子进程方式，在 `_dispatch` 注入上述预算操作。测试断言 `resource_limit` 及 `requested`、`limit`、单位、阶段、请求号和拒绝来源，改前应因实际收到 `internal_error` 而失败。覆盖拒绝无结果与下一文件成功；另验证简化终态受请求的 `max_manifest_bytes` 限制。
- [ ] 预算明细按 `(label, unit)` 累加，最多 32 个外发项。外发顺序固定为：拒绝项第一、调用方附加的 `components` 其次、累计明细按首次出现顺序、溢出汇总项最后且占住第 32 位，保证父进程截断后拒绝项与「其余合计」都在。内存中的标签明细也有界，标签过多时按单位汇总其余额。`used_bytes` 继续逐次精确更新，保留原比较条件。终态若超字节上限，先舍弃明细和冗长 traceback，保留顶层资源事实，再原子发布。保持小记录的标签顺序和单位，旧终态仍可解析。
- [ ] 聚焦 `tests/test_import_limits.py`、`tests/test_loader_resource_limits.py`、`tests/test_import_process.py` 资源及终态节点、`tests/test_import_diagnostics.py` 和 `tests/ui/test_import_diagnostics.py`。验证无 Qt 的导入边界仍成立。验收读数加一项：`datalog485.asc` 扫描阶段子进程工作集峰值改前改后对照。

### T2a　在 worker 边界统一节流取消检查

负责 `mf4_analyzer/io/import_worker.py` 的 `cancelled()` 与 `progress()` 两个闭包，不改任何 reader。

- [ ] 两个闭包共用一个「上次 stat 时刻」，按 `time.monotonic()` 至多每 20 ms stat 一次 `cancel` 文件，命中后照旧抛 `_Cancelled`。`progress()` 先节流取消检查再走原有 0.1 s 状态发布节流。`main` 里各阶段边界的一次性 `(root / "cancel").exists()` 保持不节流，阶段切换处的取消判定不变。20 ms 是起点，T0 读数若显示 stat 仍占可见比例再调，上界不超过 100 ms。
- [ ] 在 `tests/test_import_process.py` 用真实子进程和一个合成 reader（紧循环调用 `cancel_check` 与 `progress` 各 ≥10⁶ 次）钉住：① 不取消时 stat 次数与调用次数解耦（patch `Path.exists` 计数或按耗时上界断言，二选一，以不抖为准）；② 写入取消文件后在「节流间隔 + 一次循环」内终止，终态 `cancelled`，无结果；③ 随后下一请求成功。现有取消、回收、旧回调隔离节点全部保留。
- [ ] 真实 `datalog485.asc` 只量这一项的扫描与解码两段，单独归因，再进 T2b/T2c。T2a 生效后，ASC 两条路径保留逐行调用 `cancel_check`（每次约 0.05 µs），**不再引入 2,048/4,096 块大小**；只有 T0/T2a 后的 profile 仍显示 reader 侧检查占比 >2% 时才按块改，并沿用原计划的块前、块边界、收尾取消用例。BLF DBC 抽样、`can_decode` 同理不动。

### T2b　（条件）CAN 帧记账批量化

T1 把每次 `reserve` 变成定长字典累加之后，先在 `datalog485.asc` 上量 `_CanFrameBudget.admit` 的总耗时。占扫描时间 <3% 就不做，记读数结案；否则按下述实施。若 T2c 落地，ASC 的记账单位随之变成列，本项随 T2c 一起做而不单独做。

- [ ] 负责 `mf4_analyzer/io/can_frames.py`。`_CanFrameBudget` 每批取一次剩余额度 `max_memory_bytes − used_bytes`，本地累计增量；本地累计将越过剩余额度时先冲已有增量，再按原逻辑为下一帧单独 `reserve`，使拒绝发生在与旧路径同一帧、同一标签、同一请求字节数。在批结束、成功、回退出口冲账并对齐峰值。阈值 `−1 / = / +1` 验证拒绝时机、标签和字节数。快速路径丢弃前缀后的峰值继续给回退复用。

### T2c　ASC 直接按列累积帧

负责 `mf4_analyzer/io/asc_can_format.py`，必要时在 `mf4_analyzer/io/can_columns.py` 加一个增量构建器。先改 `docs/analyzer/specs/2026-12-10-can-log-open-speed-spec.md` 的 D5，写明 ASC 解析速度纳入范围及新的保留表示，再改代码。

- [ ] 快速路径与 python-can 回退都直接写入增量列构建器：时间 `array('d')`、ID `array('I')`、通道 `array('h')`、扩展位与长度、负载 `bytearray`，结束时 `np.frombuffer` 零拷贝成 `CanFrameColumns`，不再经过元组列表和 `from_frames`。`read_asc_outcome` / `AscParseOutcome` 对外仍可给出 `frames`（按需从列派生或保留只读视图），现有调用方与 `from_frames` 不删。快速路径失败转回退时丢弃构建器半成品，回退从头重建，峰值继续沿用 `_CanFrameBudget` 的已记峰值复用规则。
- [ ] 记账改为按列的真实字节（每帧固定列字节 + 负载 + 构建器扩容余量的上界），取代每帧 200 字节常量；准入仍在追加前发生，拒绝时机按新口径做 `−1 / = / +1` 用例。
- [ ] 正确性对照：同一 `datalog485.asc`、短 ASC 与合成回退样本，改前 `from_frames` 结果与改后构建器结果的每一列逐字节相等（时间、ID、通道、扩展位、长度、负载、偏移）及 warnings 相同；CAN FD、远程帧/错误帧跳过、十进制基数头、注释与空行均有合成用例。
- [ ] 验收读数：扫描与解码两段后台中位数、子进程工作集峰值、预算记账总额。建议门槛为在 T2a 之上再省 ≥20% 或工作集峰值降 ≥40%，任一成立即放行；两者都不成立则撤回，保留读数。

### T2 门禁（T2a–T2c 共用）

- [ ] 运行 `tests/test_asc_can_loader.py`、`tests/test_can_columns.py`、`tests/test_can_decode.py`、`tests/test_loader_resource_limits.py`、`tests/test_import_process.py` CAN 节点、`tests/ui/test_asc_can_open.py` 和 `tests/test_native_import_boundaries.py`。真实原文件对比数据身份和原生时序。该样本建议验收目标为 T2a 单项使两段后台中位数相对改前降低 ≥35%（T2c 另按其门槛），扫描和解码分别点击取消，并在同一窗口继续打开下一份文件。采用同一 DBC，缺少实用 DBC 时将信号级验收标为未验证。

### T3　测量其他格式的取消和分配前峰值

- [ ] 分别在预检、纯 Python 解析、阻塞原生解析、结果交接发起取消，采集从点击到不再登记、回收工作进程和下一文件可用的读数。先复用现有约 2 s 的强制回收宽限，记录是否走兜底。若某个长 Python 循环持续出现慢取消，将 `cancel_check` 放到现有分块、通道或记录边界；无稳定检查点的原生库仍由监督层回收。
- [ ] 用已有 BLF 容器测试样本测压缩输入、在途展开块、拼批缓冲和帧列同时存活量，核对 `can_columns._containers`、`_inflate`、`read_blf_columns`。若存在可重复的分配前覆盖缺口，才按可验证的容器大小与实际展开字节限制在途总字节，做临界值准入测试。既有合法容器、损坏容器的错误类型和顺序均要覆盖。项目中此前的子对象大小限制与容器瞬态预算分别核对。
- [ ] 普通格式仅在能定位问题阶段时下手。涉及 CSV/定宽 ASC 跑 `tests/test_csv_format_sniff.py`、`tests/test_ascii_loader.py`；涉及 BLF 跑 `tests/test_can_columns.py`、`tests/test_blf_loader.py`；涉及其他 reader 跑 T5 对应 owner。公共取消/回收补 `tests/test_import_process.py`、`tests/test_import_transport.py`、`tests/ui/test_import_coordinator.py`、`tests/ui/test_import_boundaries.py`。错误分类、无残留子进程、新请求不被旧回调影响是验收项。

### T4　条件式评估 CAN 帧列只解析一次

- [ ] T2c 后复测。若大 ASC 第二次读帧仍超过打开后台时间的三分之一，做可撤回原型。优先试扫描进程在本请求专属目录发布已准入的帧列，解码进程接收句柄标识与原有摘要。由现有 broker 的请求所有者持有生命周期，GUI 只消费摘要和选择 DBC。帧列约 104 MiB 是 `datalog485.asc` 的有效数组体积，另计序列化、接收和解码瞬时峰值。
- [ ] 使用现有类型化数组、校验和原子发布约束，绑定请求身份与 `import_process.source_snapshot` 的设备、文件身份、大小及纳秒时间。验证源发生变化、重选 DBC、复用失败、磁盘额度不足、取消、关窗、解码异常和并发请求。仅在源快照仍一致、预算允许且用户未取消时，缓存产物不可用才走原来的二次读取；保留可定位诊断。每条退出路径收回本次专属产物。
- [ ] 与二次解析在同机使用同一 DBC 交错各 5 次。进入产品的建议门槛为大 ASC 再省 ≥3 s 且中位改善 ≥20%，峰值、临时磁盘和取消都符合预算。先验 ASC，BLF 单独测有重复解压的代表样本后决定是否启用。当前项目恢复、Batch 和单文件入口保持既有行为，进入复用的入口逐个验证。
- [ ] 门禁包括 `tests/test_can_columns.py`、`tests/test_import_transport.py`、`tests/test_import_process.py` 的源变化与结果绑定节点、`tests/ui/test_asc_can_open.py`、`tests/ui/test_blf_open.py`、`tests/ui/test_project_session.py`、`tests/test_batch_source_integration.py` 和 `tests/test_packaging_imports.py`。新增交互时同步 hints 和 quickref，再走真实窗口。多 DBC 后续若更改帧列结构，按最终结构建立对照。

### T5　按格式验证重复读取有无净优化空间

对每个候选先选一个正常样本和一个边界样本，证明当前开销归因，冻结语义。元信息校验和分配前准入由同一模块继续负责。建议原型取舍门槛为受影响大样本改善 ≥20% 且绝对节省 ≥0.3 s，或解决已复现的错误、明确降低峰值。小文件或未变格式的中位回退不超过 `max(10%, 100 ms)`。未达门槛保留证据及现状。

| 格式 | 定向验证与可选原型 | owner 门禁 |
| --- | --- | --- |
| CSV / 表格 ASC | 将预扫与 pandas 分开计时。只有预扫占比明显时试分块一次完成校验与转换。使用引号换行、分号和小数逗号、缺列、空行、非数值单元格、超长行、源行映射和多编码对照。定宽原件若仍报错，从真实列边界重现。 | `tests/test_csv_format_sniff.py`、`tests/test_ascii_loader.py`、`tests/test_loader_resource_limits.py` |
| Excel | 在受影响 Windows 环境用真实原件核对 ZIP 展开、工作表解析、DataFrame 转换和 UI 登记。只有已定位解析器时才对照候选后端。覆盖首表、日期、公式缓存、空行列、错误格、单位与 `.xls` 独立路径。新增依赖另验 Full、Lite 和 Modular。 | `tests/test_excel_loader.py`、`tests/test_loader_resource_limits.py`、`tests/test_import_packaging.py` |
| TDMS / MAT | TDMS 分开测元信息、数据加载和共享时基，必要时试复用同一文件句柄的按需读取。MAT v4/v5 分开测 `whosmat` 与选择变量的加载，v7.3 单测 h5py 路径。逐项核对通道时钟、顺序、dtype、字符串、跳过项与放大量预算。 | `tests/test_tdms_loader.py`、`tests/test_mat_format.py`、`tests/test_loader_resource_limits.py` |
| MF4 / HEAD HDF | 分离元信息、采样/对齐、交接和主端构造。必要时只减去同一语义下的重复构造，验证 MF4 的共享轴和原生模式各自的时钟、形状、有效性、原始值及 HEAD HDF 的一次性授权与临界预算。 | `tests/test_mf4_loader.py`、`tests/test_mdf_reader_safety.py`、`tests/test_head_hdf_loader.py`、`tests/test_import_resource_preflight.py` |
| WWT / ZFD / 音视频 | 先确认 WWT/ZFD 的整文件读取或投影副本是否主导峰值，再试有界读取。音视频分开测容器探测、实际解码和兜底重试，守住 PTS、声道和单位。 | `tests/test_wwt_format.py`、`tests/test_zfd_format.py`、`tests/test_audio_loader.py` |

### T6　集中验收与交接

- [ ] 汇总每批是否放行、前后阶段分布、数字正确性、故障分类、取消和资源回收。用新的验收页记录 PASS、FAIL 或 UNVERIFIED。证据分列 macOS Cocoa、Windows 源码、新构建 Full/Lite frozen，变更外置依赖时另记 Modular。发布候选的原始 Windows Excel 性能或目标样本缺失时单独列缺项。
- [ ] 先跑实际受改动的 owner 组，再按触达边界运行 `tests/test_import_transport.py`、`tests/test_import_format_roundtrips.py`、`tests/test_source_adapters.py`、`tests/test_native_import_boundaries.py`、`tests/test_packaging_imports.py` 及 `tests/ui/test_import_boundaries.py`。涉及窗口状态再跑 `tests/ui/test_main_window_state_ownership.py`。只有新共享协议或跨入口集成形成稳定里程碑时才考虑全量，按仓库要求先主体后独立采集 UI。
- [ ] 下列命令为首批 owner 的执行示例。此次只写计划，已做原件及合成定向探针、链接和路径核验，不触发运行时套件。

```bash
TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. \
  .venv/bin/python -m pytest -q tests/test_import_limits.py \
  tests/test_loader_resource_limits.py tests/test_import_process.py \
  tests/test_asc_can_loader.py tests/test_can_columns.py tests/test_can_decode.py

git diff --check
```

## 3. 首批执行记录（2026-12-11，基于 `352c6dcf` 工作区）

环境：macOS 27.3 arm64，24 GiB，Python 3.12.16，numpy 2.5.5，python-can 4.6.1，cantools 45.3.1。样本 `testdoc/ASC/datalog485.asc`（442,409,076 字节，SHA-256 前缀 `771adc16c5647856`），DBC `HWA1_CCAN_E4P91_20260529_Release.dbc`。读数与脚本在 `.state/cross-format-import/`（`asc_bench.py`，未入库；没有改动已入库的 `probe_can_log_open.py`）。改前、改后各 3 轮真实 broker 串行，单轮离散 <1%（少于 T0 写的 ≥5 轮，因离散极小）。

| 读数 | 改前 | T1 + T2a 后 |
| --- | ---: | ---: |
| 扫描 `scan_can_log` 中位墙钟（含 DBC 探测） | 16.02 s | 7.95 s（−50%） |
| 解码 `load_can_log` 中位墙钟 | 16.08 s | 7.96 s（−50%） |
| 结果摘要（扫描 / 解码） | `a061f2b3…` / `2109d809…` | 相同 |
| 进程内峰值 RSS（扫描 / 解码） | 1,140 / 1,213 MB | 954 / 954 MB |
| 预算记账总额（扫描 / 解码） | 559,630,423 / 622,440,519 | 相同 |
| 预算明细条数（扫描） | 2,576,029 | 1 |
| 3 s 处取消到返回（扫描 / 解码） | 未测 | 0.039 / 0.076 s，均为 `cancelled`，随后扫描正常 7.81 s |

进程内不经 worker 直接跑扫描在改前就是 7.4 s，broker 改后 7.95 s，剩余差距是子进程启动与交接。T2a 已拿到原计划给 ASC 取消改动定的 ≥35% 目标，T2b 的前提（批量记账的 `admit` 开销）要在 T2c 设计时一并量。

- [x] T0：ASC 改前基线与 owner 基线（`test_import_limits` / `test_loader_resource_limits` / `test_import_process` / `test_asc_can_loader` / `test_import_diagnostics`，212 passed 1 skipped）。其他格式的性能基线本批不需要：T1 只改记账的存储形状，用 owner 用例看正确性。GUI 端到端计时与 Windows 读数 `UNVERIFIED`。
- [x] T1：`ImportBudget` 按标签累加（内存上限 64 个标签，其余折成「其余分项合计」），拒绝时外发 ≤ 32 项且拒绝项始终在内；新增 `reserve_calls`。小记录保持原顺序（累计明细 → 拒绝项 → 调用方分项），原有 MF4 共轴三项断言不变。终态大小天然有界，`import_worker` 的错误发布无需改。两处用例原本按明细条数数批次，改成数 `reserve` 调用次数（`test_loader_resource_limits` 改用 `reserve_calls`，`test_can_columns` 包一层 `reserve`），断言意图不变。
- [x] T2a：`import_worker.CANCEL_POLL_SECONDS = 0.02`，`cancel_check` 与 `progress` 共用节流；阶段边界检查不变。新增真实子进程用例：30 万次热循环 stat 次数受限、两种回调热循环取消在 3 s 内由子进程自行结束（宽限 20 s）、取消后下一请求成功。
- 门禁：T1/T2 owner 与边界 21 个文件 626 passed，另一条（`test_can_columns` 按明细数批次）已按上条修正后通过；补跑 CSV/ASCII/TDMS/WWT/ZFD/Excel/MF4 原生/音频/source adapters/packaging/batch source/import boundary 共 419 passed。未跑全量（不属于四种情况）。`scripts/run_test_gate.py` 把执行它的 shell 命令行当成同 checkout 的 pytest 而拒跑，本批直接用 pytest 跑同一组用例。
- lessons：`docs/lessons-learned/import-worker-hot-callbacks-and-bounded-ledger.md`。

### 3.1 T2c 与 T2b（同日，基于 `b81f5e9b`）

T2c 先改了 `2026-12-10-can-log-open-speed-spec.md` 的 D5。ASC 两条解析路径直接写入 `asc_can_format._AscColumnBuilder`，`AscParseOutcome` 以 `columns` 为主体，`frames` / `channels` / `extended` 改为派生属性，loader 直接用 `outcome.columns`。每帧记账改为 `_retained_frame_bytes`，8 字节负载每帧 37 B。T2c 落地后实测 `_CanFrameBudget.admit` 2,576,029 次共 0.85 s，约占扫描的 11%，超过 T2b 定的 3% 门槛，所以 T2b 随之实施：只要累计量还在上次记账后的剩余额度内，就只记最大值而不调 `reserve`；某一帧会越过额度时，先冲已记部分，再单独为这一帧 `reserve`。拒绝发生在同一帧，标签和请求字节也与逐帧记账一致；所有正常返回（包括转回退）前都冲账。

| 读数（`datalog485.asc`，3 轮 broker 中位） | T2a 后 | T2c 后 | T2b + T2c 后 |
| --- | ---: | ---: | ---: |
| 扫描墙钟 | 7.95 s | 7.83 s | 7.14 s |
| 解码墙钟 | 7.96 s | 7.91 s | 7.13 s |
| 进程内峰值 RSS（扫描 / 解码） | 954 / 954 MB | 184 / 270 MB | 182 / 269 MB |
| 预算记账总额（扫描） | 559.6 MB | 122.0 MB | 122.0 MB |
| 结果摘要（扫描 / 解码） | `a061f2b3…` / `2109d809…` | 相同 | 相同 |
| 3 s 处取消到返回（扫描 / 解码） | 0.039 / 0.076 s | — | 0.035 / 0.018 s |

- 列级对照：改前用 `352c6dcf`+T1/T2a 代码冻结 `datalog485.asc` 与 4 个合成样本（混合十六进制含扩展帧/远程帧/错误帧/零长帧/注释、十进制基数、CAN FD + 扩展、后段转回退）的 7 列 SHA-256，改后全部逐字节相同（`.state/cross-format-import/columns_{before,after}.json`）。
- 结论：T2c 的时间收益只有约 1%（逐行文本解析才是 ASC 剩下的大头，进程内直接读帧约 6.6 s），内存峰值降约 80%，满足「峰值降 ≥40%」放行条件；T2b 再省约 10%。相对改前，两段从约 16 s 降到约 7.1 s（−55%）。
- 新增用例：快速/回退两路与 python-can 逐列逐字节相等、`frames` 派生视图、37 B/帧临界值（`=` 放行、`−1` 拒绝）、批量记账调用次数 ≤3 且中途拒绝的已记与请求字节精确。三处既有用例按新口径调整：`test_can_frame_budget_stops_accumulation` 的 ASC 上限改为 2×37−1；`test_can_fallback_reuses_discarded_fast_frame_budget` 改为 821×37；`test_asc_columns_retain_the_reader_warning` 改走真实 `_outcome`。另外给回退桩的 `can.Message` 补了 `channel=0`：真实 `ASCReader` 总带通道，旧桩只因第一帧就被拒才没走到 `int(None)`。
- 门禁：T2 owner、边界与 CAN/导入相关 20 个文件 652 passed 8 skipped；`tests/test_help_content.py` 47 passed。`late_fallback.asc` 一次冷读 0.21→0.36 s 是首次导入 python-can 的噪声，热读两边都是 6 ms。
- T4 前提复测：解码阶段第二次读帧（约 6.6 s）仍超过后台时间的三分之一，按计划可进入 T4 原型评估；但 T2c 已把帧列的内存与预算压到 1/5，T4 的跨进程复用要再省 ≥3 s 才放行，需在原型里实测。

### 3.2 T3（同日，基于 `7a2c0c29`）

**T3a 取消。** 经真实 broker 对 13 个样本（51 MiB 合成 CSV、合成与真实 XLSX、合成 76 MiB 与真实 13 MiB MAT、合成 TDMS、79 MiB HEAD HDF、67 MiB MF4 两模式、13 MiB WWT、MP4、27 MiB BLF 扫描）先完整计时，再在 25%/50%/75% 处取消（`.state/cross-format-import/t3_cancel.json`）。完整打开 ≥0.6 s 的 CSV、XLSX、MF4 两模式共 15 次取消全部返回 `cancelled`，之后下一份文件 0.20–0.22 s 内可打开，跑完无 worker 残留。其余样本整份打开 0.24–0.45 s，来不及取消。非 CAN 格式的 reader 不主动查取消，延迟等于剩余解析时间与约 2 s 回收宽限中的较小者：XLSX 最长 1.4 s，真实 XLSX 在 25% 处取消时走到了强制回收兜底，耗时 2.007 s；CSV ≤0.45 s，MF4 ≤0.62 s。这些读者的长耗时都在 pandas/openpyxl/asammdf 的原生调用里，没有稳定检查点，按计划沿用进程回收兜底，**不改**。缺 `63_BNB_002_Auto_20260715.asc` 表格 ASCII 原件（本机不在），记 `UNVERIFIED`。

**T3b BLF 解压与预读。** 改前读帧峰值约 218 MB，记账只有 17 / 28 MB（两个文件分别为 16 / 27 MiB）；tracemalloc 显示约 70 MiB 不进账的固定瞬态：单批 flush 是待拼 16 MiB + 拼接副本 16 MiB + 解析临时量 1.17–1.37×，再加在途容器。另有两处分配前缺口：`zlib` 解压没有输出上限，容器头的声明大小没被使用；预读按个数而不是字节限窗（最多 256 个）。核对 testdoc 下 50 个 BLF 的 10,411 个容器，解压大小与声明大小全部相等，最大 128 KiB，python-can 写端也按此封装。修复：
- 解压上限取声明大小 + 1，超出即 `BlfFormatError`。声明值超过 `_MAX_CONTAINER_BYTES`（16 MiB）时在解压前拒绝。短于声明照 python-can 接受。
- 预读改按「压缩体 + 声明解压字节」限窗（`_INFLIGHT_BYTES` = 32 MiB，至少放行一个），保留个数上限。
- 固定瞬态按 `_SCAN_CHUNK_ROWS` 的先例压到常数上界（约 `_INFLIGHT_BYTES + 4 × _BATCH_BYTES`），写明但不逐项记账，因此解码预算估算 `_decode_cost_estimate` 不用改。
- 50 个 BLF、5,399,447 帧逐列摘要改前改后全部相同，总读时 1.88 → 1.84 s，27 MiB 样本峰值 219 → 201 MB（`.state/cross-format-import/blf_{before,after}.json`）。
- 新增用例：解压超出声明、声明超上限（在解压前拒绝）、短于声明仍与 python-can 一致、预读按字节限窗（3 个容器的声明字节时最多在途 3 个；窗口 1 字节时逐个读取）。门禁 17 个文件 584 passed 8 skipped。lessons：`import-inflate-capped-by-declared-size.md`。

**T4 / T5 状态。** T4 的前提仍成立（解码阶段第二次读帧约 6.6 s，超过后台时间的三分之一），但 T2c 已把帧列内存降到 1/5，T4 原型要实测能再省 ≥3 s 才可放行，留给下一批。T5 各格式的重复读取还没开始。
