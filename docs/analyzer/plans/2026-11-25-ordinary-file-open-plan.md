# 普通文件打开体验与速度恢复实施 Plan

2026-11-25 · 待实施 · 基线 `d7636287` · [产品合同、可行性与数值门槛](../specs/2026-11-25-ordinary-file-open-spec.md)

先交付可独立验收的普通导入无弹窗体验，再根据真实主窗口及 Windows EXE 数据选择性能改动。实施结果分为“交互通过”“正确性通过”和“速度通过”；发布说明只采用已取得的结果。

| 顺序 | 交付 | 进入下一步的条件 |
| --- | --- | --- |
| T0 固定对照 | 复用已有 Cocoa 基线，补实际 Windows 包与样本信息 | 入口、计时终点、比较版本、样本和缺项明确 |
| T1 去掉普通进度窗 | 状态栏显示进度、提供取消；决策窗口正常 | 真实前台零进度窗，慢任务可取消，故障后可继续导入 |
| T2 小文件与进程启动原型 | WWT / MF4 的预热、领取、退出等待分段 A/B | 数据和生命周期门禁通过，用户操作后的实测等待降低 |
| T3 MF4 交接原型 | 同一大表只改变传输方式，独立测算净收益 | 端到端速度、数值一致、Windows 资源回收均有证据 |
| T4 集成与判定 | 目标 Windows 包、Cocoa 同口径结果及未达项 | 逐项按 Spec §5 判定；未通过的性能原型不进入默认路径 |

## T0　固定同机对照和故障样本

- 记录 HEAD、脏文件范围、包型及构建标识。复用本地 `.state/open-versions-tLGxCD/comparison.txt`、同目录探针与首次/连续场景日志。已有数据覆盖真实主窗口普通打开入口；验收再从实际拖放事件和文件选择入口各走通一次。打开到可用与画布首次自然绘制分别计时。Windows 若缺同版本 EXE，先完成其他工作，保留该平台未验收状态。
- 固定样本为 `testdoc/wwt/YP_SS_000089.wwt`（SHA-256 前缀 `059bdb78`）、`testdoc/mf4/5.W04_180_10s_rt_11210854.mf4`（`72d81a08`）和较小的 `testdoc/mf4/2.W04_360_1s_rt_11201724.mf4`（`f713446c`）。优先加入反馈所用 Windows 包及慢文件。12 MiB 文件的旧源码时延来自修复后的依赖环境；勿把原始故障包在此文件上当作正常旧包成绩。另取旧包可正确读取的代表文件。CI 使用合成样本，真实文件用于本机对照。
- 打开 `TRACELAB_IMPORT_TIMINGS=1` 关联请求、启动、读取、交接、登记和首图；记录操作起止、队列空闲、就绪及进程退出。监督层和子进程的嵌套耗时分别报告。基线复用当前通过的定向数据；对缺口仅跑对应场景。此阶段不需整库测试。[诊断开关](../diagnostics.md)

## T1　普通导入使用状态栏

1. 在 `tests/ui/test_import_coordinator.py` 先用可控慢请求和快请求检查普通打开期间没有构造或显示 `ImportProgressDialog`。覆盖跨过旧 250 ms 阈值、等待用户选择和终态后的迟到回调。已有测试中依赖普通窗口和窗口内取消按钮的用例迁移到状态栏和请求终态；保留项目恢复、Batch 和回放的独立窗口断言。
2. 在 `mf4_analyzer/ui/main_window/_project_io_mixin.py` 的 `_start_import_paths` 选择状态栏呈现，沿用 `_bind_import_progress`、`open_progress` 的快照及收尾。只在需要独立进度窗的宿主创建窗口和启动显示计时器。普通导入的 `note_user_wait`、超时、资源错误均能在没有进度窗时显示真正的决策对话框。保留原有 `ImportProgressDialog` 供其他入口使用。
3. 在 `mf4_analyzer/ui/compute_progress.py` 及已有状态栏绑定处补“取消导入”按钮、可访问名称和键盘操作；按实际按钮宽度更新布局。控件发动作，`ImportCoordinator` 校验请求身份后复用 `on_progress_cancel`。区分取消当前已有队列与随后新提交的请求。单一连接按请求绑定和解绑，开始、等待决定、取消中、终态、宿主销毁都有对称处理。核查 `window.py` 的 compute token 与嵌套绘图；记录活动导入时只由该请求控制取消，结束后其槽位可供普通计算使用。同步 `mf4_analyzer/ui/hints.py` 和 `mf4_analyzer/ui/quickref.py`。
4. 定向门禁：`tests/ui/test_import_coordinator.py`、`tests/ui/test_compute_progress.py`、`tests/ui/test_compute_progress_integration.py`、`tests/ui/test_import_recovery_followup.py`。按受影响入口选取 `tests/ui/test_mf4_import_flow.py`、`tests/ui/test_wwt_import_flow.py`、`tests/ui/test_batch_blf_dbc_context.py`、`tests/acquisition_ui/test_replay_tab.py` 中对应场景。窗口状态归属与信号接线检查使用 `tests/ui/test_main_window_state_ownership.py`、`tests/ui/test_no_lambda_signal_connections.py`。前台观察正常与窄窗口下状态栏、键盘焦点、取消、超时重试和 WWT 排版时的首帧。独立窗口的几何测试只在其组件受改动时再跑。
5. 退出条件：普通快开/慢开全程没有进度窗，取消目标和时机正确，已有文件仍可用，下一请求可成功。T1 可独立交付，即使后续性能原型未过线。

## T2　把小文件与连续打开的固定等待移出关键路径

1. 使用 `mf4_analyzer/io/import_process.py` 中的 `MdfImportPrewarm`、`run_import`，以及 `mf4_analyzer/io/import_worker.py` 既有隐藏入口；先在本地可丢弃的原型上分三组测：现版、通用候命、通用候命加完成通知优化。保持同一宿主、相同登记及交接方式。只在分段显示退出通知有实际代价时做第三组。单独测新进程第一次接收时父端加载 transport 的成本，避免把热进程成绩当首次体验。
2. 由主窗口协调器触发候命与补位，监督层原子决定领取或按需读取。候命进程一次只处理一个文件操作，初始无源路径；区分通用依赖和可选 MF4 解码器就绪状态。先验证 WWT / MF4 共用名额与两模式，随后用 CSV 检查普通格式兼容，再按已证明兼容的方法启用。保持 BLF 分阶段调用的每个请求身份和顺序。Batch、项目恢复、回放保留原入口。没有候命或预热失败时按需打开并记录原因；真实文件已经交给解析器后，禁止静默重跑。
3. 对比首窗可交互之后、文件选择/拖入准备时、队列清空后的调度；关注首次、80 ms 连开和超过 30 秒空闲。快连开若来不及补位，实际走冷开的成绩必须计入；额外保留多个进程或让同一解码器跨文件常驻会增加峰值内存、扩展租约和故障状态泄漏，本轮不把它们作为默认方案。记录空闲 CPU、父子总 RSS、启动耗时、正常关闭与异常清理；内存受限、运行时变更、窗口关闭可撤销预热。
4. 门禁：`tests/test_import_process.py`（就绪/未就绪竞争、领取后取消、异常退出、下次成功、回收、Windows Job），`tests/ui/test_import_coordinator.py`（快速连续请求/销毁），`tests/test_import_packaging.py`、`tests/test_native_import_boundaries.py`；若改共享监督，补 `tests/test_batch_import_cancellation.py`。目标 Windows 冻结包实际验证隐藏进程无额外可见窗口，Lite Modular 验证组件缺失、代次变化、租约释放。对实际包测首窗/首开，不能靠推迟显示主窗口制造预热命中。
5. 决策：WWT 仍超标时报告启动、通知、登记各剩多少毫秒，把最大项带入下一次小原型。不能以退回主进程解析补差。有效改善可单列为阶段收益；速度完成条件仍为 Spec §5。

## T3　减少共享轴 MF4 的大结果搬运

1. T0 后即可单独原型，合并前和 T2 在同一稳定快照上联合验收。固定共享时间轴、相同通道与相同 GUI 入口，对照 `mf4_analyzer/io/import_transport.py` 的现有连续数据块。先测受监督子进程解析、构建输出、摘要、写入、接收、主端构造及登记的耗时和字节。当前已为两个文件，继续减少文件数的价值有限。
2. 从一种连续数值数组开始，原型比较直接写入有界映射或共享缓冲与现版的收益。先证明子进程退出后父端取得稳定、完整、经过身份和摘要校验的数据。计入摘要及必要复制，不延迟到首次绘图掩盖耗时。若采用长寿命映射，单独定义资源所有者，写清 `FileData.close_source()`、`JobSourceHold`、源关闭后运行中的分析、最后一个读者退出及临时目录清理顺序。直接 broker 调用方同样享有完整生命周期；若只能保证主窗口场景，则在该边界显式选择，其他调用沿用现版。验收前保留原传输作为可单独回退的路径。
3. 数据 oracle 先行：共享轴逐列检查时间、值、dtype、形状和缺失位置；原生按复合身份比较通道、时钟、单位、段、raw/physical/validity 与 revision。原事故样本额外校验独立原始字节。覆盖空/非连续/只读及可写数组、共享引用、不支持类型的既有往返、损坏与超预算、磁盘空间不足、源文件中途变化、关窗、取消和重试。资源或数据错误沿用原分类；不得用放宽预算或跳过摘要换速度。
4. 门禁：`tests/test_import_transport.py`、`tests/test_import_format_roundtrips.py`、`tests/test_mdf_reader_safety.py`、`tests/test_import_resource_preflight.py`、`tests/test_mf4_native_fidelity.py`；生命周期有变动时补 `tests/ui/test_mf4_native_product_path.py`、`tests/ui/test_mf4_native_project_migration.py` 及实际持有数据的绘图/分析场景。Cocoa 与 Windows 分别实测释放最后读者后句柄、临时文件和进程能回收。若净收益不足或所有权无法证明，淘汰候选，保留当前传输，记录距目标的毫秒数。

## T4　集成、交付与回退

| 门禁 | 必留证据与失败处理 |
| --- | --- |
| 交互 | 从拖入、打开按钮、最近文件进入；一次混合多文件、用户取消、资源限制/重试、WWT 自动排版、活动 View 删除。记录所有可见顶层窗口和状态栏行为，断言终态一次、既有文件保留、下一文件可打开。 |
| 真实速度 | 遵循 Spec §5 的场景、样本、次数与公式。附原始数据、首图和长尾，注明文件缓存与预热命中。性能目标按实际使用的 Windows 包判定，Cocoa 另表。其他受改动的 Full/Lite/Modular 验证冻结入口和回收；缺平台则写 UNKNOWN。 |
| 稳定性 | 同一候选上验证旧版故障样本、数值指纹、数据错误、资源错误、崩溃后再打开、取消途中关窗、多文件部分成功。源文件与目标 View 对应正确，工作进程和映射可回收。 |
| 回退 | T2 与 T3 按各自边界回退到按需监督读取或现行传输，可分别定位影响。普通打开继续用 T1 的状态栏。失败的数据或随机进程崩溃不会自动触发另一条解析路径。 |

定向门禁通过后，只在稳定集成或发布节点按仓库规则安排所需全套，记录源码快照。**本次交付为设计文档**，检查两份文档的相互引用、现有路径/标识、数字与范围及差异空白字符；文档本身不改变运行行为，无需执行产品测试套件。
