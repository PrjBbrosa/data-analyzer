# 200 MiB BLF 全量导入与内存优化 Implementation Plan

> **For agentic workers:** Use superpowers:subagent-driven-development. Steps use checkboxes. 主协调人负责集成与实机验收。

**目标**　在事发时约 5.35 GiB 可用物理内存下，全量导入 L003 与 SBW Filled 的 48 路信号，降低解码峰值和读取后常驻内存，保持操作流程不变。

**技术与依据**　Python、NumPy、PyQt5、现有隔离导入进程。按用户确认的范围执行。现状见 [CAN 打开流程](../specs/2026-12-10-can-log-open-speed-spec.md) 和 [历史基准](../verify/2026-12-10-can-log-open-speed.md)。本次实测 L003 共有 9,223,018 帧，输出 922,300,800 B，旧预算 1,436,029,952 B，拒绝请求 1,844,601,600 B。原解码进程峰值工作集约 1,516 MiB。

## 全局约束 Global Constraints

- 只对 GUI 自动预算下有完整估算的 BLF + DBC 解码按文件调整。保留单次 2 GiB 上限、输出不超过一半、子进程累计记账、取消和文件与 DBC 身份校验。其他格式、原始字节、显式预算保持原规则。
- 保留每个信号、原始时间轴、单位、顺序、float64 位模式、ZOH 与公开读写约定。保持导入交互及工程文件格式。无新增依赖，无版本改动。临时证据放 .state/。
- 测试使用项目 .venv 的 Python 和 PYTHONPATH=.，Qt 测试隔离 QSettings。人员按任务串行交接，各自只提交自有文件。协调人负责跨模块门禁和实机测试。

## 审查重点 Review Focus

1. 同批下一文件、重试、显式小预算不能继承较高额度。
2. 选库等待、读取、接收时系统内存可能下降或无法测量。
3. 低内存提示与放行公式要一致，超过硬上限须明确告知。
4. 末尾才变化、带符号零、NaN 载荷不能被误合并。
5. 惰性列经传输、ZOH、删列和派生列覆盖后仍须保留身份与数据。

### Task 1 — BLF 专用动态准入与低内存保护

**所有权**　mf4_analyzer/io/{import_limits,import_process}.py、mf4_analyzer/ui/main_window/{import_coordinator,_project_io_mixin}.py、tests/{test_import_limits,test_import_process}.py、tests/ui/test_blf_open.py。需要补测试时可在相同测试目录新增专用文件。

- [x] 先写红测。重放可用内存 5,744,119,808 B、输出 922,300,800 B、估算约 1548 MiB 的拒绝，确认应放行。覆盖 4 GiB 拒绝、上限、监测缺失、显式限制、同批两次的不同可用量、非 BLF 和无估算不放宽、接收前和运行时压力。
- [x] 在 import_limits.py 集中实现自动预算。A 为最新可用物理字节，B = min(2 GiB, max(A // 4, min(3*A // 8, A - 2 GiB)))，输出限 B // 2。扩大量最多为旧比例的 1.5 倍，至少留 2 GiB，低内存仍保持原比例。A 缺失时不扩额。保留其他限制字段。提示以同一规则反推，使用 GiB，超过硬上限、未知、主动停止分别说明，不承诺必然成功。
- [x] 用 submit 时是否指定 limits 识别自动预算。经 _refuse_can_decode_over_budget 和 ImportCall 把本次实际额度传入 _Supervisor，不能写回请求的基础额度。显式调用方和无估算沿用现状。保持原有小额度测试的拒绝能力，测试中按需明确模拟低可用内存。
- [x] 对使用扩展额度的这一次 load_can_log，在排队后启动前检查预算加 2 GiB、解码期间按现有监控周期检查保留量 2 GiB、接收前检查输出额度加 2 GiB。监测失败或内存压力按 resource_limit 中止并回收，保持现有 broker 的调用兼容。禁止从单纯扩展名推断显式限额可放宽。
- [x] 运行 pytest tests/test_import_limits.py tests/test_import_process.py -k "can or blf or budget or pressure" 与 pytest tests/ui/test_blf_open.py，补跑新增聚焦测试。交付门禁和变更说明。

小文件已经能在普通额度内完成时仍用普通额度。只有需要额外空间的文件才启用扩额监测。预检拒绝按动态公式提示，解码中超额按普通额度给出保守建议。重新检查需同时满足原估算和实际已知下限，排队后仍保留较高值。

### Task 2 — 恒定信号无损紧凑存储

**所有权**　mf4_analyzer/io/{can_decode,blf_format,import_transport}.py，可新增中性私有帮助模块。测试 tests/{test_can_decode,test_blf_loader,test_import_transport}.py 或新增专用测试。

- [x] 先写红测。验证大型常量信号底层只保留一个 float64，非恒定、末尾突变、正负零混合、不同 NaN 位模式不变，覆盖短、空、形状、顺序、相同 NaN/Inf、ZOH 和传输后结果。验证原始时间、派生列替换、只读、样本来源及输出额度。
- [x] 在 DBC 向量化解码中每路完成筛选后立即紧凑存放长常量值。使用独立复制的单元素和 numpy.broadcast_to，按 uint64 位模式判定，避免保留完整底层数组。仅处理 1D float64 大数组（至少 4096 点）。保持时间轴、非恒定值、总逻辑字节记账、取消语义。处理乱序排序和跨时间轴零阶保持的等价常量情况。
- [x] 在接收后的惰性 CAN 数据中恢复紧凑表示，限定到受支持的只读事件值，不改变其他数组可写性及共享语义。优先保持既有传输格式和完整逻辑大小校验，保留篡改拒绝、去重与缓存身份。确认本例 38 路常量在接收后仍紧凑。无需引入通道选择或磁盘映射。
- [x] 运行 pytest tests/test_can_decode.py tests/test_blf_loader.py tests/test_import_transport.py 及新增测试，记录红绿及结果并提交。

### Task 3 — 主协调人集成和实机验收

- [x] 修正两项既有测试与当前导入约定的偏差。tests/ui/test_blf_batch_import.py 采用真实小型 BLF 和 DBC，tests/ui/test_import_coordinator.py 核对无可用来源时路径列表回调收到 None。覆盖低估后的二次准入，包括排队时可用额度变化。

- [x] 原版和修改版读取同一 L003 + SBW Filled。比较全部信号的名称、单位、时间和值的 SHA-256，检查 48 路、两条共享轴，记录进程工作集峰值及实际保留数组字节。原版探针可临时指定 1792 MiB，修改版走新策略。
- [x] 在 Windows 真实 MainWindow 走选择 DBC、监督进程、注册路径，核对通道和读取状态。分别记录模拟预算与实时可用内存证据。无法运行时明确标注。
- [x] 运行相关边界 tests/ui/test_import_boundaries.py、tests/ui/test_main_window_state_ownership.py、tests/test_signal_no_gui_import.py、tests/test_native_import_boundaries.py、tests/test_packaging_imports.py 及 git diff --check。独立审查本次差异，保持原有工作区改动不动。

## 验收记录

2026-12-16，Windows 源码版，X13 GW L003 与 SBW_PPV_PCAN1_V5.0_250826_Filled.dbc。原始预检重放可用 5.35 GiB 时拒绝。调整后同条件通过，模拟可用 4 GiB 仍在解码前停止，提示约 4.6 GiB 后重试。该提示针对本样本，取决于帧数、信号定义和实时可用量。

| 同文件对比 | 原版 | 优化后 |
|---|---:|---:|
| 独立解码进程峰值工作集 | 1,565 MiB | 914 MiB |
| 初次载入的信号与时间数组 | 879.6 MiB | 211.1 MiB |
| 所有显示列读过后的数组 | 1,301.8 MiB | 334.2 MiB |

独立进程以相同 1,792 MiB 额度测量解码和写出峰值。数组统计按底层存储去重，不包括窗口和其他进程。旧版的全列读取使用已通过新准入、尚未压缩的版本。38 路常量保持只读，各自持有一个样本。48 路信号的名称、顺序、单位、时间、数值和显示列与原始结果的 SHA-256 校验一致。完整逻辑字节仍计入保护额度。

Windows 前台实测解码时可用约 5.36 GiB，自动响应选库和大文件确认，从打开到登记约 22 秒。绘制恒定和变化通道均正常。测试机缺少创建符号链接的权限，两项传输拒绝测试在创建夹具时遇到 WinError 1314，未验证对应断言。未做冻结版发布验收。
