# ASC 混合总线日志与 CAN FD 格式兼容 Plan

2026-12-30 · P0、P1 已执行，macOS 源码版验证，Windows 未验证 · [验收记录](../verify/2026-12-30-asc-can-fd-compatibility.md) · 基线 `62dc48b6`（v8.7.3） · [配套 Spec](../specs/2026-12-30-asc-can-fd-compatibility-spec.md)

**执行结果**　P0 后已完成[总线绑定独立设计](../specs/2026-12-30-can-bus-dbc-binding-spec.md)，随后实施 T5。下列勾选指本机范围，缺失的旧实物日志、实车信号和 Windows 验收见记录。

**完成条件**　P0 按 T0 → T1 → T2 → T3 → T4 执行，原件全量读帧、反例拒绝、各入口及旧布局回归均有证据。P0 之后先为“按总线选择 DBC”另写 Spec（理由见 Spec D5），再做 P1 的 T5 导入质量报告。单独记录每阶段结果。只有代码通过测试、原件通过核对，才能标记相应项目完成。

## 1. 执行边界

- 实施前重新看分支、差异和相关经验。路径中的 `io/`、`ui/` 均相对 `mf4_analyzer/`。只改对应责任模块和测试，保留已有工作区改动。
- 产品改动以 `io/asc_can_format.py` 为主。ASC 生产路径只保留一个自有解析器，python-can 仅用于测试对照。复用现有列、统计构建器、缓存、DBC 与错误传输合同。禁止在 GUI、Batch、导入子进程各复制一个解析器。
- 新建测试只用人工构造或脱敏数据，放在 `tests/test_asc_can_loader.py` 或相邻专用测试文件。大型原件、车辆标识、实车 DBC、用户路径不进仓库，临时探针放在 `.state/`。不改原文件。
- 不同时实施按总线绑定 DBC、LIN 解码、表格自动识别增强或版本升级。跨总线同键仍按既有规则合并解码并提示。相关需求单独设计。
- 每一步先跑对应失败用例，再完成最小修改。以下命令按仓库根目录运行。测试按目录分组，不做例行全量基线。

## 2. P0　正确读帧

### T0　固定复现与独立参照 · D1～D3 / A1～A3

- [x] 记录实施时 HEAD、工作区范围、python-can 版本、样本字节数。确认 `testdoc/ASC/` 下目标文件与 Spec §1、A1/A2 相符。若原件缺失或已变化，保留合成测试，原件验收标为未验证。
- [x] 先运行现有 `tests/test_asc_can_loader.py` 作为局部基线（评审时 37 条通过）。另测相同机器下固定大小、生成方式可复现的方向前置 FD 和普通 CAN 样本，记录耗时、峰值 RSS、帧数和数据摘要，供 T4 对比。
- [x] 旧布局的真实 Vector 日志 `datalog485.asc` 已不在 `testdoc/ASC/`。能找回就用它做旧布局回归，找不到则在验收记录写明“旧布局未经真实大文件验证”。
- [x] 按 [python-can 公开样本](https://github.com/hardbyte/python-can/tree/v4.6.1/test/data) 的语法手写最小用例，不复制原文件。至少覆盖：7 个和 8 个尾字段的方向前置 FD、带符号名、FD 远程帧、`CANFD 5 Tx ErrorFrame …`、`Tx r` 无后续字段、`J1939TP … Rx d 23 …`、`Statistic:`、`CAN 1 Status:…`。先记录现有结果，改后不得变差。
- [x] 使用下列三个独立文件，各带相同的 `base hex timestamps absolute` 等标准头部。正例逐列对照手写预期，反例断言行号和错误类别。记录旧版第二行布局失败、第三行布局误读的证据。后两条断言须先失败。

```text
0.000400 CANFD 1 Rx 121 1 0 a 16 00 01 02 03 04 05 06 07 08 09 0a 0b 0c 0d 0e 0f
0.000400 CANFD 1 121 Rx 1 0 d 10 16 00 01 02 03 04 05 06 07 08 09 0a 0b 0c 0d 0e 0f
0.000400 CANFD 1 Rx 121 1 0 d 10 16 00 01 02 03 04 05 06 07 08 09 0a 0b 0c 0d 0e 0f
```

前两条各自期望 `times=[0.0004]`、`channels=[0]`、`ids=[0x121]`、`extended=[False]`、`lengths=[16]`、`payload=bytes(range(16))`（按字节比较）、`offsets=[0,16]`。第三条不得得到长度 10、首字节 0x16 的伪成功。另加合法的方向前置 `1 0 d 32` 加 32 字节数据，防止把十六进制 DLC 当分隔符。再用 ASCWriter 写一行 16 字节 FD 并删去一个数据字节，现有代码返回末字节为 0 的 16 字节，改后须报错。

### T1　实现逐行分类与校验 · D1～D3 / A3

- [x] 在 [ASC 读取器](../../../mf4_analyzer/io/asc_can_format.py) 和[记录解析模块](../../../mf4_analyzer/io/_asc_records.py)中，按 Spec D1 的分类表区分数据、非数据事件、候选坏行和未知记录。判断只看固定位置。让头部处理同时保留基数和时间模式，并以原文件物理行计数。
- [x] 按 Spec D2 用方向所在位置选布局，再按完整字段定义验证。先确认 DLC 与 N，再检查数据。尾字段不计数。直接支持普通 CAN 的 `TxRq`、`x` 类型和 FD 的 `TxRq`。移除将普通 CAN 截断行当成短帧的做法。保持七列 dtype、排列、空数据及协议事件行为。
- [x] 十六进制数据用 `bytes.fromhex` 整段转换并核对长度，十进制文件保留逐字段转换。普通 CAN 的一位写法走逐字段转换。布局选择保持常数级。
- [x] 新增明确的 ASC 格式错误类型，使用 ValueError 子类以沿用子进程的 `data_error` 分类。`_read_asc_frames_fast` 现有的 `except (OSError, TypeError, ValueError)` 会吞掉它，T1 先让格式错误原样穿过，T2 去掉回退时再移除这处捕获，让读文件错误和程序错误按原类型抛出。
- [x] `timestamps relative` 在原有布局下给出 Spec D2 的可见提示，数值不变，新布局直接拒绝。
- [x] 使用下表补齐参数化测试。预期值来自独立常量或手写字节，不能调用待测函数生成答案。

| 分组 | 必测输入与断言 |
|---|---|
| FD 长度 | DLC 0～15 分别覆盖两种表示，重点是 10、13、15。零长按各布局合同独立断言。BRS/ESI 的 0、1 和 Tx/Rx 交叉覆盖 |
| 身份 | 通道 1、3、46，0 与超范围通道，0x7FF、0x800、0x1FFFFFFF、超界、低值扩展 ID、同 ID 不同扩展位 |
| 已有数据 | 普通 CAN 空载及 8 字节上限，方向前置含符号名、7 和 8 个尾字段、hex/dec 及现有时间模式。用 ASCWriter 输出并以 python-can 逐列对照 |
| 不得误报 | Spec D1 表中每一类非数据事件，普通 CAN 与 FD 的 Rx、Tx、TxRq，`x` 类型 |
| 结构变化 | 行首空白、制表符、混合换行、末行无换行、同时间多帧、LIN 与事件穿插、超过 8 KiB 后首次出现新布局 |
| 不能接受 | 非有限时间、坏方向、非法标志、缺 d、DLC 越界、N 冲突、少或多一个字节、非法字节、单字符尾字段冒充数据、歧义布局、未知类型、`1 123 Zz d 8 …`、未支持的新布局时间模式或基数 |
| 诊断 | 头部和注释占行、首个坏行在文件尾、仅事件无数据。错误准确定位，不显示底层 int 转换文本，不返回部分结果 |

### T2　去掉回退，打通尾部截断、统计与缓存 · D4、D6 / A4

- [x] 从生产路径移除 `_preflight_asc_format`、`_read_asc_frames_python_can`、`AscFallbackReason`、`ASC_BACKEND_*`、兼容解析的进度阶段和回退提示。`AscParseOutcome` 只留仍有用的字段。普通解析只读一遍，进度单调，交付结果后才到 100%。
- [x] 改写依赖回退的测试，逐条说明去向：触发回退的 `x`、`TxRq` 用例改为断言直接读出且结果与 python-can 一致；预检、回退原因、回退进度和节流日志的用例随功能删除；预算、取消、有界统计和跨通道用例保留断言，只去掉回退参数。涉及 `tests/test_asc_can_loader.py`、`tests/test_loader_resource_limits.py`、`tests/ui/test_asc_can_open.py`（回退提示用例可改测尾部截断提示），并检查 `tests/test_can_multi_dbc.py` 对 `_read_asc_frames_fast` 的替换点。python-can 对照函数放进测试辅助模块。
- [x] 去掉回退会减少宽泛异常捕获，同步下调 `tests/test_broad_except_ratchet.py` 中 `io/asc_can_format.py` 的基线。
- [x] 实现 Spec D4 的文件尾截断：最后一行无行结束符、失败位置在行尾、之前已有有效帧，三者同时满足才丢弃。`scan_complete=False` 和提示须经普通扫描与有界统计两条路径到达 `CanLogSummary`。
- [x] 尾部截断的反例：同一残缺行带行结束符、残缺行在文件中间、无结束符的半转换行、整份文件只有一条残缺行，四种都失败。正例分别在数据中间、字节中间（只剩一位字符）、N 字段处切断。
- [x] 分别断言取消、资源拒绝、读文件错误、代码异常保持原类型，不套用格式错误，也不发布部分列。
- [x] [有界统计](../../../mf4_analyzer/io/asc_can_format.py#L187) 两遍与普通扫描对照。比较总量、帧键直方图、通道重叠、payload 字节数、最小长度统计、抽样及发现样本的七列、`scan_complete` 和提示。保留超长单行拒绝、取消检查、文件指纹复核和进度单调。两遍统计不缓存整表。
- [x] 在 `tests/test_can_scan_cache.py` 验证可复用的小文件只读一次、缓存未命中结果相同、修改文件后拒绝复用、失败或取消不留缓存。大原件不可强制命中缓存。沿用 `_CanFrameBudget` 和现有拒绝边界。

### T3　验证 DBC 和实际入口 · D5、D6 / A3～A5

- [x] 以合成 16 字节 FD 数据和手写测试 DBC，分别解码首字节、中间跨字节、末字节信号。至少一个信号在第 10 字节之后。用独立预期核对时间、信号值、单位和有效样本。再比较方向前置 ASC、ID 前置 ASC 与等价 BLF，按现有容器时间原点差异对齐。
- [x] 同一标准 ID 在 1、3、46 三总线产生不同数据，加同数值扩展 ID。验证 `channel_id_overlap` 的内部通道为 0、2、45，外部提示为 1、3、46，扩展位未合并。用只有一个重叠键的小样本测文案，真实文件只校验完整重叠集合及提示总数，避免依赖截断列表顺序。同一 ID 在不同总线内容不同的用例要断言提示仍然可见，并在验收记录写明该信号曲线不作正确性承诺。
- [x] 覆盖 `DataLoader.scan_can_log`、`probe_can_summary`、`load_can_log`，包括扫描预算不足后的 `stats_only=True`、选择 DBC 后解码、手动取消。保持精确读帧数与抽样解码计数分开。
- [x] [GUI 打开链路](../../../mf4_analyzer/ui/main_window/_project_io_mixin.py#L1625) 测单开、多开、项目恢复和 DBC 取消。确认 `source_kind=canoe_asc`、跨通道提示和尾部截断提示可见、错误时不注册坏文件。表格 ASC 不弹 DBC 对话框。
- [x] [Batch 适配](../../../mf4_analyzer/io/source_adapters.py#L642) 测已确认 DBC、缺少 DBC、文件变化、混合好坏文件与单项失败。沿用既有结果记录路径，其他文件不受影响。真实读写进程验证格式错误原文能送达 GUI 和 Batch，不能仅靠 mock。
- [x] 若发现入口丢失提示，只在实际丢失的边界修复并补相应测试。涉及用户可见交互时同步 hints、quickref 和用户指南，按 §4 执行对应检查。

### T4　原件与回归验收 · A1～A6

- [x] 只读打开原件，调用 `read_asc_outcome`，核对 Spec A1、A2 全部值。使用 `hashlib.sha256(memoryview(columns.payload)).hexdigest()` 比较摘要。按列或分块统计标准 0x121 和通道，检查偏移及头中尾代表帧，禁止展开 `outcome.frames`。原件只有 Rx、BRS=1、ESI=0 的 ID 前置 FD，不能据此替代其余组合测试。
- [x] 核对普通扫描与有界统计输出。复用普通读出的列调用 `summarize_columns`，再释放大列后跑有界统计。对照独立基准和 T2 各字段。采用同机同样本对比 T0 的旧布局耗时和峰值 RSS，记录新样本耗时、吞吐、进度及峰值。评审原型用 `bytes.fromhex` 读完原件为 7.3 秒、峰值 RSS 约 213 MB，仅作参考，不作门限。异常退化先定位，禁止放宽预算或靠增加全文件扫描解决。
- [x] 用合成 DBC 完成端到端验证。原件的实车信号只在有明确匹配的 DBC 及独立参照时验收。同目录的 CCAN DBC 只命中 9 个 ID，其中 8 个报文长度不符，不能用于验收信号值。分开写明读帧、信号解码与前台操作的证据。
- [x] 将 Spec D4“比现在更严的地方”写入更新说明。涉及的用户指南条目随 P0 更新，不等 T5。
- [x] P0 退出时逐项记录 A1～A6，A6 中的报告留给 T5。阻塞或未运行项写明原因，不能把单行试验或结构扫描标作全量产品验证。

## 3. P1　导入质量报告

### T5　可靠计数与用户可见性 · D5、D6 / A5、A6

- [x] 从最终有效读取聚合固定数量的分类计数。有界统计第二遍、缓存重用和解码重读均不得重复累计。跨总线数复用现有摘要。计数守恒，明确区分数据、跳过的事件和未知记录。
- [x] 追踪 `AscParseOutcome` 经 `read_can_log_columns` 只剩列的边界。普通路径和有界路径均将小型可选摘要传到 `CanLogSummary`，覆盖 `to_transport`、`from_transport`、旧字段缺省、非法负数和不一致总数。BLF 与旧结果无此字段时不伪造零值。不向 GUI 传全帧。
- [x] 复用 [导入诊断](../../../mf4_analyzer/io/import_diagnostics.py)、[导入详情](../../../mf4_analyzer/ui/widgets/import_diagnostics.py) 及文件卡片入口。正常摘要可查且不制造告警，未支持事件与跨总线合并提示不被覆盖。失败仅显示已知范围。验证复制详情、多个文件分组、项目保存不持久化计数。
- [x] 更新 `ui/hints.py`、`ui/quickref.py` 和 `docs/analyzer/user-guide/` 相应说明。在真实 Cocoa 窗口验证中文提示、长列表、缩放及复制结果。Windows 前台及冻结包分别记录，未验证的环境明确标注。
- [x] 将 T0～T2 的最小脱敏用例作为后续格式回归集。每新增一种布局，按 Spec §5 提供独立参照、易混负例、混排和性能证据。无需为每种新布局增加 UI 开关。

## 4. 集中检查与交付

下列为实施时的命令。各任务先用节点或 `-k` 跑新用例，稳定后按受影响范围跑一次对应组，结果见验收记录。

```bash
export TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=.

# T0～T2，新增独立测试文件时一起列入
.venv/bin/python -m pytest -q tests/test_asc_can_loader.py tests/test_asc_records.py tests/test_asc_fd_decode.py tests/test_can_scan_cache.py tests/test_loader_resource_limits.py tests/test_can_multi_dbc.py tests/test_broad_except_ratchet.py
.venv/bin/python -m pytest -q tests/ui/test_asc_can_open.py tests/ui/test_load_progress_and_heavy_confirm.py

# T3，列、解码和导入边界
.venv/bin/python -m pytest -q tests/test_can_columns.py tests/test_can_decode.py tests/test_blf_loader.py tests/test_source_adapters.py tests/test_batch_loader_dispatch.py
.venv/bin/python -m pytest -q tests/test_batch_source_integration.py -k can
.venv/bin/python -m pytest -q tests/ui/test_dbc_selection.py tests/ui/test_blf_batch_import.py

# T5，摘要传输、诊断和展示
.venv/bin/python -m pytest -q tests/test_import_transport.py -k can_log_summary
.venv/bin/python -m pytest -q tests/test_import_diagnostics.py tests/ui/test_import_diagnostics.py tests/ui/test_import_notice.py

git diff --check
```

按实际改动追加边界检查。改文件打开、保存或恢复时跑 `tests/ui/test_multisource_operations.py`。触及 Batch 编排跑 `tests/test_batch_run_reporter.py`。调整依赖时查 `tests/ui/test_import_boundaries.py`。改控件样式或信号时查 `tests/ui_kit/test_qss_border_shorthand.py`、`tests/ui/test_no_lambda_signal_connections.py`。不为通过测试放宽现有约束。

实施后将结果写入 `docs/analyzer/verify/2026-12-30-asc-can-fd-compatibility.md`。列出执行基线、实际变更、A1～A6 预期与实测、失败样例、性能对照、平台及未验证项。若数据不一致，优先停用有问题的新布局并保留可定位错误，不回到字段猜测或宽松截断。
