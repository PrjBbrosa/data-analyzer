# 常用格式「仅本次尝试打开」实施计划

2026-12-16 · macOS ARM64 源码实施通过，跨平台验收 `PARTIAL` · [产品规格](../specs/2026-12-16-import-attempt-once-spec.md) · [验收记录](../verify/2026-12-16-import-attempt-once-validation.md)

实施先按 T0 → T1 → T2/T3 → T4 交付 BLF 和 MF4。第二批在同一计划完成 T5（CANoe ASC）、T6（表格型 ASC、CSV/FDC）与 T7（TDMS）。各任务沿用 T1 的授权与监督接口和 T4 的平台门禁，分别交付内存估算、一次性打开和有实测收益的读取优化。

两批均已实现。macOS ARM64 源码上完成超过默认 2 GiB 的实际导入和 Cocoa 验证，扩额资格按格式开启。Windows 源码定向验证通过，大文件实机与 Full/Lite 新冻结包未达到验收条件。L003 和用户 WinWert ASC 原件未取得。下方任务保留原验收清单，实测完成与待验项以验收记录为准。

以下命令均从仓库根目录执行。Qt 用 `TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest`，纯 IO 用 `TMPDIR=/tmp PYTHONPATH=. .venv/bin/python -m pytest`。以任务列出的文件和相关用例为门禁。大样本、临时日志与采样数据放 `.state/`。本次文档校验只检查路径、互链、术语和改动范围。

## T0 · 冻结现有行为与确定样本

所有权为导入协调器、预算与监督进程的现有合同。记录基线提交、工作区范围、TraceLab 版本、Python、asammdf 实物及启动方式。

- [ ] 固定 HEAD HDF 同一文件一次性成功、低内存停止及后续文件默认额度。固定 BLF 普通扩额的 L003 证据、CAN 解码前拒绝、同批隔离和重查已知下界。固定 MF4 公共轴与多采样率的资源拒绝及原始数据对照。准备会触发默认 2 GiB 封顶的完整样本，覆盖 BLF、MF4 公共轴与 MF4 多采样率，可采用用真实写入格式生成的确定性大样本。样本门禁须记录真实字节、通道、坐标和求值数据。
- [ ] 用现有普通入口和监督进程收集边界。区别 BLF 抛在 GUI CAN 解码预检的资源拒绝与 MF4 在子进程中报出的首笔超额。复核结果接收、`_Supervisor` 的 `FileData` 准备和 GUI 注册三个阶段的进程与所有权。核对 Windows 启动器、候命子进程和冻结包中的实际解析进程。
- [ ] 聚焦基线用 `tests/ui/test_import_coordinator.py -k 'head_hdf_attempt or resource_failure or timeout_extension'`、`tests/ui/test_blf_open.py -k 'budget or over_the_budget'`、`tests/test_import_process.py -k 'head_hdf_attempt or guarded_blf'`、`tests/test_import_resource_preflight.py -k shared_axis` 和 `tests/test_mf4_loader.py`。按受影响路径记录失败。全量测试无需作为基线。

## T1 · 一次性额度与监督链

所有权为 `io/import_limits.py`、`io/import_process.py`、`io/import_transport.py`、`ui/main_window/import_coordinator.py` 和 `ui_kit/message_dialog.py`。保留兼容入口。格式读取器提供经验证的事实，协调器决定是否展示和消费操作，监督进程负责执行额度与压力停止，传输层负责有界接收。

- [ ] 先加失败用例。覆盖超默认封顶、充足和不足的 `A`、边界相等、超已验证范围、阶段缺项、数据单位与整数溢出、旧诊断、显式预算、早期拒绝、过期快照、取消和不支持的运行时。只复用 HEAD HDF 已验证的通用能力，回归原有资格、监控、文案和失败行为。
- [ ] 扩展可版本化的结构化预检事实，校验文件/模式身份、完整性和尺寸。用规格公式分别承载累计账本、工作集、输出、父进程准备和保留量。适配既有 `ImportResourceFacts` 与 `ImportLimits`，默认配置保持原样。一次性授权留在父进程并只送子进程现有格式的最终额度。关闭、重查、过期或者启动失败都没有跨文件授权。后续若共用 HEAD HDF 的管线，保留 HEAD HDF 既有资格与标定。
- [ ] 将资源弹窗与执行尝试收口到协调器。`ImportCall` 的计划信息必须能覆盖解码前拒绝，让 CAN 通用 workflow 保住最终选中的 DBC 与待启动调用。不启动一个明知会被拦的解码子进程，也不复跑选库。MF4 的受限估算子调用在原子进程回收后才运行，普通成功不增加预检调用。弹窗点击重新采样，校验原请求、文件、模式和目标。失败走单一错误报告，成功沿正常导入路径发布。一次性尝试发生超时时结束本次授权，普通超时「延长并重试」保持独立。
- [ ] 复用 `_SLOT`、取消与子进程清理机制。启动前检查预算和系统余量，监控实际解析的工作集和系统可用量，回收后再做接收检查。低内存、超额、活跃进程监测丢失、子进程退出查询竞争均走确定性测试。传输解码和 `_Supervisor` 构造阶段设置分配前闸门和取消复查。预算检查覆盖父进程尚未计入的新增量，并考虑 `_SLOT` 释放后其他导入可能开始。现有流程能证明准备阶段没有危险的大块分配时，沿用阶段复查。否则用现有串行资源边界覆盖接收和准备，或为剩余分配逐步设限，两者都以并发压力探针证明。
- [ ] 注入低内存到启动前、读取时、写出时、接收前和接收/准备途中。核对终态、临时目录、普通文件可紧接着打开、最近文件和 DBC 状态无失败项。对照同一输入的普通路径，验证默认成功没有额外的探测、模态等待或周期采样。
- [ ] 门禁对应 A2、A3、A4。运行相关项 `tests/test_import_limits.py`、`tests/test_import_process.py`、`tests/test_import_transport.py`、`tests/ui/test_import_coordinator.py`、`tests/ui/test_import_coordinator_local.py`、`tests/ui_kit/test_message_dialog.py`、`tests/ui/test_import_boundaries.py` 和 `tests/ui/test_main_window_state_ownership.py`。仅修改对话框样式时加 `tests/ui_kit/test_qss_border_shorthand.py`，有新增信号连接时加 `tests/ui/test_no_lambda_signal_connections.py`。

## T2 · BLF + DBC

所有权为 `io/blf_format.py`、`io/can_decode.py`、`io/can_columns.py` 的完整估算，以及 `ui/main_window/_project_io_mixin.py` 的 CAN 预检上下文。复用选库、DBC `CanDecodeBinding`、摘要和子进程正常解码路径。

- [ ] 先冻结 L003 + SBW Filled 的现有自动准入与数据结果。用较大样本重现原自动预算的 2 GiB 封顶拒绝。取同一 DBC、排除项、完整扫描与源指纹构造本次事实。审查重名合并、复用、获选信号明细、乱序和非恒定输出。对风险未建模的分支先返回缺少完整估算，覆盖确认后 DBC 替换和报文排除变更。
- [ ] 正常路径保留 BLF 现有的按可用内存自动扩额。超出普通自动额度时，使用完整 `L/W/O/P` 和 T1 授权。保持容器大小、在途解压、帧数及传输边界。重查和队列准入遵守 `max(完整估算额度, 同口径的已知下界)`。现有解码器运行中报告的下界可用于支持更保守的拒绝提示，单独的越线值不能生成一次性授权。
- [ ] 比较相同输入在明确足够的测试额度与一次性路径中的通道、单位、时间、值、常量列与延迟对齐。提供默认可打开的 L003 回归、实际所需额度超过 2 GiB 的成功样本及低内存停止证据。不同 DBC、多个 BLF 共用 DBC、两个日志连续打开各走独立额度。
- [ ] 门禁对应 A1–A5 中的 BLF。跑 `tests/ui/test_blf_open.py`、`tests/ui/test_blf_batch_import.py` 中的预算/多选用例、`tests/test_blf_loader.py`、`tests/test_can_decode.py`、`tests/test_can_columns.py` 的估算与解压边界、`tests/test_can_constant_values.py` 和 `tests/test_import_process.py -k 'guarded_blf or attempt'`。参考 [重查下界经验](../../lessons-learned/blf-recheck-memory-floor.md) 和 [解压与预读经验](../../lessons-learned/import-inflate-capped-by-declared-size.md)。

## T3 · MF4 两种读取模式

所有权为 `io/mdf_reader.py`、`io/loader.py` 中的布局、分配预检与已有 MF4 数据合同，复用 `io/shared_axis_alignment.py` 的实际断档规则及源适配识别。估算接口随同一 MF4 读取器演进，父进程不解析文件。

- [ ] 以普通 `load_mf4`/`load_mf4_native` 的受限预检为入口。先写共享轴首笔记账未覆盖断档补行、原生首笔未覆盖后续传输、非法尺寸、未知转换、数组扩展和格式版本的失败或拒绝用例。扩额资格仅用于实际为 MDF4 的 `.mf4` 文件。元数据探测经过现有结构和布局安全检查，限制自身的时间、内存和输出。复用同一套尺寸计算生成累计、阶段和传输上界，避免估算与真正的分配点各自维护公式。
- [ ] 公共轴从验证过的记录数与数值通道结构求最大行数，计入参考轴、断档可补入的真实时间戳上界、列构造及采样来源。只在可证是共享时钟时去重。若宽松上界挡住常见且实际可读的样本，用受预算约束的时间轴验证收紧，读取失败或无法收紧时沿用保守边界。原生模式从验证过的记录和通道类型求时钟、raw、physical、validity 与写出上界，用真实的共享与转换模式减少重复估算。两者均经过 T1 的启动、接收和停止流程。
- [ ] 分别验证真实 >2 GiB 默认总预算的完整读取，单时钟、混合时钟、断档、重复时间和受支持的数组通道。使用独立原始测量或合成 oracle 校验样本位置、值、单位、有限/无效样本和转换，比较普通够额度与一次性读取结果。相同 MF4 以两种模式打开时保持各自语义。当前多采样率建议、显式 native 调用、`.mdf` 和项目恢复按原合同运行。
- [ ] 门禁对应 A1–A5 中的 MF4。跑 `tests/test_mdf_reader_safety.py`、`tests/test_import_resource_preflight.py` 的 MDF 和边界用例、`tests/test_mf4_loader.py`、`tests/test_shared_axis_alignment.py`、`tests/test_native_import_boundaries.py`、`tests/test_import_transport.py` 的 MDF/原生用例和 `tests/ui/test_import_coordinator.py` 的一次性相关用例。参考 [原生读取经验](../../lessons-learned/import-native-safety-needs-numeric-oracles-and-admission.md) 和 [MF4 公共轴经验](../../lessons-learned/import-mf4-shared-axis-keeps-raw-values.md)。

## T4 · 首期交付核验

所有权为集成验证与拟改的帮助入口。按规格 A1–A6 签收 BLF、MF4 公共轴和 MF4 多采样率，各分开记录。

- [ ] 在真实 macOS 和 Windows 校准冷、热启动实际解析进程的峰值，覆盖按默认直接打开、中等文件软拒绝、原 2 GiB 封顶拒绝仍可成功，以及内存充足但无法可靠监测的运行时。记录实际采样间隔、工作集或 RSS、各阶段可用内存低水位、接收准备增量、临时磁盘、运行时版本、样本身份和校验摘要。确定每条路径的 `R`、基线、估算裕量和已验证最高额度，验证上界覆盖观测值和预设瞬态成本。无法证明覆盖的运行时保留默认行为并标记 `PARTIAL`。
- [ ] 分别跑源码定向验收、macOS Cocoa 前台、Windows Full 和 Lite 新冻结包。用真实窗口走打开和拖放、多选、取消、失败后的继续打开和超时。冻结包核对解析进程覆盖、共享 DBC、依赖及弹窗。压力停止优先用确定性注入，记录哪些步骤使用注入，另在健康内存下实测真实大文件成功。后台项目恢复、HEAD HDF 与 Batch 有回归证据。
- [ ] 更新 `mf4_analyzer/ui/hints.py`、`mf4_analyzer/ui/quickref.py` 和主帮助页的支持范围与操作说明。用 `tests/ui/test_hints.py`、`tests/ui/test_quickref.py`、`tests/test_packaging_imports.py`、T1–T3 涉及到的边界集与 `git diff --check` 验证。把汇总和样本/运行时资格写入 `docs/analyzer/verify/`。只在必要时因新改动、异常或明确发布门禁扩大测试。

## T5 · CANoe ASC + DBC 的扫描与解码

所有权为 `io/asc_can_format.py` 的文本与帧列、`io/loader.py` 的 CAN 扫描及现有 DBC 解码入口。用内容识别和实际打开链验证 `.asc` 分流。表格型 ASC 的内存优化由 T6 负责。

- [ ] 用已有可用的真实大 ASC 或等价样本冻结基线，分别测完整扫描、选库探测、解码重读、写出与接收。保留列式解析及快路径/回退对照。先重现扫描阶段因保留帧列拒绝和 DBC 解码阶段超默认额度两种情形。现有性能记录用于选择对照点，新基线取当前版本的实测。 [既有 CAN 性能记录](../verify/2026-12-10-can-log-open-speed.md)
- [ ] 普通扫描超预算且原因是帧列保留时，补一条受限的统计扫描，逐块累计完整 ID/通道计数、负载字节、覆盖及必要抽样，避免将完整帧列留在探测进程。统计完整才进入原选库步骤。以最终 DBC 绑定、排除项和统计生成 `L/W/O/P` 后走 T1。验证快路径与回退的时间、帧、信号、CAN FD、坏行诊断和源快照一致性。截断、计数越界及无法可靠解析的输入保持现有拒绝。
- [ ] 以阶段剖析选择低峰值或提速措施，优先减少重复构建的列与重读时的中间缓冲。测试仍用两次读文件作为对照；跨进程复用完整帧列须另由重复读取收益、落盘开销和作用域实测支持。复查 [既有跨格式计划](2026-12-11-cross-format-import-performance-and-robustness-plan.md) 中的 ASC 记录与 [列式读取约束](../../lessons-learned/can-log-no-per-frame-python-objects.md)。
- [ ] 门禁为 `tests/ui/test_asc_can_open.py`、`tests/test_asc_can_loader.py`、`tests/test_can_columns.py`、`tests/test_can_decode.py`、`tests/test_loader_resource_limits.py` 的 CAN 用例和 T1/T2 的资源、传输及回收边界。完成 A1–A7，按 T4 单独记录 macOS 与 Windows 运行时资格。缺完整估算或实机证据时按实际结果标记 `PARTIAL`。

## T6 · 表格型 ASC、CSV 与 FDC 的预检和数值表

所有权为 `io/loader.py` 的 `DataLoader.load_ascii`、`_load_csv_with_layout` 及现有批量记账，布局和数值语义沿用 `io/ascii_format.py`、`io/csv_format.py` 和 `io/tabular_data.py`。三个扩展名按实际入口验收，定宽和分隔表格分别核算。

- [ ] 对定宽 WinWert ASC 和分隔型 ASC、CSV/FDC 各冻结默认流程，分别测布局识别、有界预扫、pandas 分配、数值转换、时间处理与接收峰值。构造长行、宽表、很多行与高对象开销样本。原件可用时复测 `63_BNB_002_Auto_20260715.asc` 的物理列；合成对照注明列宽差异、缺列和样本分布。 [ASC 列保真规格](../specs/2026-12-02-tabular-asc-column-fidelity-spec.md)
- [ ] 普通预扫因默认内存预算拒绝时，运行按物理行和逻辑记录有界的统计。继续用正式解析规则验证完整列和记录，累计行列、文本字节、对象与数值空间、来源行映射、时间和表格副本。无需创建完整 `source_rows` 或 DataFrame 来确定额度。按当前文件、已验证布局、编码和显式采样配置建立 T1 事实。超长单条记录、CSV 引号错误及定宽列冲突仍有独立的数据/尺寸边界。
- [ ] 优先测并减少预扫来源行映射的对象开销，以及 pandas 原始表、数值表、时间列与传输缓冲的重叠。现有 pandas 整表方案为对照。若以有界分块转换降低实测峰值，使用独立 oracle 验证跨块引号、多行记录、编码、分隔与小数逗号、单位行、空行/缺列、重复列名和同名异单位、源行号、NaN 及时间连续性。所有有效样本保留；跨块预检完成前工作区无部分数据。
- [ ] 门禁为 `tests/test_ascii_loader.py`、`tests/test_tabular_asc_integration.py`、`tests/ui/test_tabular_asc_project.py`、`tests/test_csv_header_loading.py`、`tests/test_csv_format_sniff.py`、`tests/test_tabular_recovery.py`、`tests/test_loader_resource_limits.py` 的表格用例、`tests/test_source_adapters.py` 的 CSV/FDC 路由用例及 T1 接收和取消边界。缺少 FDC 实际打开覆盖时补有区别的 fixture；验证 A1–A7。 [物理列经验](../../lessons-learned/tabular-import-validates-physical-column-boundaries.md)

## T7 · TDMS 的元数据估算与样本读取

所有权为 `io/loader.py` 的 `DataLoader.load_tdms` 和现有传输/文件准备路径。保持已发布的共享时基与通道诊断合同。

- [ ] 按元数据读取、样本读取/缩放、选择参考轴、共享轴插值、构建表和接收准备分段测量。覆盖高膨胀比的多组短通道加长参考通道、变长字符串、缩放、缺少或无效波形时序等样本。使用同一文件验证现有 TDMS 元数据记账能否覆盖专用读取器的临时内存和共享轴输出。
- [ ] 从已验证的 group/channel 样本数、类型、缩放与波形声明生成一次完整估算。区分输入缓冲、字符串/原始值、float64 转换、时间/插值、最终共享表和接收，仅为这个文件交给 T1。元数据超限、样本数不一致和不可证明的分配保持原校验。读样本前先检查分配，读出后复核实际长度、类型和时间属性。
- [ ] 用现有 `TdmsFile.read` 路径作对照。只有实测显示读入不用的通道或过早保留全部 raw 数组是高峰来源，才比较按需访问、分段读取或提前释放已对齐样本。通过表格行列、时间、通道顺序和单位、缩放与缺时序诊断验证等价。运行中监测和回收须覆盖读取器的长调用，普通小文件保留现有候命收益。
- [ ] 门禁为 `tests/test_tdms_loader.py`、`tests/test_import_diagnostics.py`、`tests/ui/test_import_diagnostics.py` 中适用的 TDMS 用例、`tests/test_source_adapters.py`、`tests/test_import_process.py`、`tests/test_import_transport.py` 的改动边界和 `tests/test_packaging_imports.py`。执行 A1–A7，按 T4 分开记录实机和冻结包资格。
