# MF4 共享轴导入优化验收

2026-12-20 · [精简 Plan](../plans/2026-12-20-mf4-io-optimization-plan.md) · [设计 Spec](../specs/2026-12-20-mf4-io-optimization-spec.md)

**结论**　36 个文件的改前、改后摘要完全一致。macOS 上 67 MiB 样本的打开时间下降 63.8%，67 MiB 和 W04 的读取峰值分别下降 41.5% 和 37.9%。四项性能与正确性门槛均达到。Windows Lite 的冻结读取进程在固定测试预算下也达到门槛。**这台 Windows 虚拟机按默认预算只打开了四个样本中的最小文件**，新旧包表现相同。未验证前台拖入、点击取消或首帧耗时。

## 1. 实施范围和防错措施

- 改前快照取自 `9c6d7aee` 加当时工作区。验收期间 HEAD 前进到 `8c141fdb`，复核两者的导入层和加载器测试没有交叉改动。快照与最终工作区的 `mf4_analyzer/io` 源码仅 [loader.py](../../../mf4_analyzer/io/loader.py) 不同，其 Git blob 从 `bffe56cb` 变为 `ea0352f9`。保留 asammdf 8.8.35，未调整原生读取、准入、对齐、传输或界面。未实现提前展示目录及按需加载。
- T1 在 `_load_mf4_channels` 先按物理位置收集索引，首次遇到该组才调用 `MDF.select(copy_master=False, validate=True)`。按原枚举顺序逐项弹出，逐个核对组号和通道号。沿用原通道命名、类型判断、单位、诊断和选轴代码。
- `_can_batch_mdf_group` 只接纳已复核版本的真实 MDF4，至少两条记录和两个待读信号。要求普通时间主轴、已排序、无失效位、无依赖和附加数据、标准字节对齐数值及无换算、恒等或线性换算。遇到单位冲突、压缩、远程主轴、LD、非标准位宽等均逐通道读。排除 asammdf 会绕过分片检查的整块快读和至少 100 个值通道的并行解码路径。
- 设记录宽度为 W，记录数为 N。现有 `_reserve_mdf4_records` 每组累计预留 3NW。共享时钟、线性换算列每点按 8 字节计，其他列按字段宽度计，重叠字段分别计。只有解码宽度不超过 W 才批读，为原始分片、分片解码、整组结果各留一份。共享轴输出沿用另外的预留。窄字段换算后过宽的夹具证实改走逐通道路径。
- T2 在 `_select_mdf_group` 发现一个仅看长度无法发现的风险。8.8.35 的 `blocks/mdf_v4.py:9095` 可把取下一片时的异常当作结束，`mdf.py:4633` 预分配的数组仍为完整长度。仅在本次 select 期间跟踪当前 reader 的 `_load_data`，核对分片偏移、实际字节和整组记录数，退出时恢复 reader，清除临时主时钟、分片计数和失效缓存。仅 OSError 和 MdfException 丢弃整组结果后逐通道重读一次。静默短读、重叠、返回错位或程序错误停止导入。升级 asammdf 时须重新复核这些私有接口。
- T3 时间有限且无需删点时内部可共享组时钟，数值列自有 float64，公共 Time 另行复制。对齐时取走已消费的 prepared，使用 `DataFrame(data, copy=False)`。产品入口 `source_adapters.py` 仍经 `run_import` 和 `import_worker.py`，未发现新增进程内直接调用。修改一列不影响同组其他列、Time 或原始信号。

## 2. 正确性和测试

本机 `testdoc/` 递归收集 36 个 MF4，两版均成功读取 36 个。逐列比较 dtype 和数据字节摘要，另比通道顺序、单位、source_metadata、sample_origin 的 slots 与 offset_s 及整表各列是否均可写。两份 JSON 各 12,782,474 字节，直接比较零差异，SHA-256 均为 `637867fa827277ded8c61245e21135a794b67770ce2e0c3b0d836d6200a5743c`。pandas 3.1.2 的 NumPy 视图并非全部可写，改前改后一致，另用 DataFrame.loc 实际改列验证隔离。

| 验证 | 结果 |
|---|---|
| [加载器测试](../../../tests/test_mf4_loader.py) | 覆盖真实批读次数、跨组交错同名、与逐通道字节对照、数量和位置错误、坏通道隔离、复杂组和替身、预算、所有权、重复及异常时钟 |
| 分片故障注入 | 256 行拆为 8 + 248 行。完整双片逐列正确，第二片从第 7 行开始或静默结束均拒绝，OSError 逐通道恢复，RuntimeError 上抛 |
| macOS，Plan T4 的 15 个文件，追加 -rs | 首轮沙箱禁止 ps，取消回收用例在沙箱外单跑通过。补齐双片与重叠用例后整条定向命令重跑，529 passed, 2 skipped, 1 deselected in 64.40s |
| macOS 单跑被默认排除的 test_worst_case_dense_collisions_stay_fast | 1 passed in 0.16s |
| Windows 源码环境，加载器文件及两项 macOS 跳过的工作集、Job 后代监控测试 | 60 passed, 2 warnings in 31.76s。两条为 openpyxl 的 utcnow 弃用提示，与 macOS 有重合，不累计总数 |
| Windows Lite 构建 | PyInstaller 6.22.3、Python 3.12.10，构建 2 分 55 秒。offscreen、windows、importer 三项自检均 passed，另做下述真实 MF4 验证 |

## 3. macOS 对照

arm64 源码环境。A 是改前快照，B 只含 T1 和 T2，C 加上 T3。真实导入子进程预热 MDF 依赖，每次先用小样本预热一次，再按表中顺序逐个发请求。五轮顺序 ABC、BCA、CAB、ACB、BAC。60 次正式请求均命中预热。打开时间从调用 run_import 到主进程收到数据，取中位数，不含预热、窗口登记和首帧。峰值另起独立进程直调 loader，按 ABCCBA 顺序，各两次取中位数。计时期间未并行安排测试或构建。

| 样本 | 打开 A / B / C，ms | 解析与对齐 A / C，ms | 读取峰值 A / B / C，MiB |
|---|---:|---:|---:|
| 67 MiB，1.locktolock_450 | 617.4 / 267.2 / 223.4 | 551.6 / 155.8 | 771 / 753 / 451 |
| 28 MiB，3.low speed | 236.3 / 116.3 / 89.9 | 194.3 / 46.7 | 360 / 354 / 227 |
| 12 MiB，5.W04，84 组 | 416.3 / 405.3 / 390.9 | 263.6 / 250.6 | 543 / 543 / 337 |
| 0.4 MiB，whole ±5deg_LowFri | 26.2 / 30.0 / 26.4 | 9.3 / 9.9 | 93 / 93 / 92.5 |

67 MiB 的批读阶段节省约 350 ms，减少副本再省约 44 ms 和 302 MiB。W04 打开快 25.4 ms，主要收益是节省 206 MiB。最小文件增加 0.2 ms，低于 20 ms 容许值。各阶段分别取中位数，不要求相加等于总时间。

## 4. Windows 11 Lite 对照和限制

Parallels Windows 11，系统 build 26200，样本和程序位于 Mac 共享目录。旧包 `dist/TraceLabAnalyzer8.6.5` 保留，新包用 `tools/build_windows_folder_lite.ps1 -AppName TraceLabMF4IO865 -KeepPrevious -SkipInstall` 单独生成。Windows Git 对共享目录报所有权提示，未修改信任配置。另核对两个 EXE 均包含对应 PYZ，逐级对比 loader、import_process、import_worker、mdf_reader、shared_axis_alignment、import_transport 的代码对象指令、名称和常量，与各自源码一致。旧包无批读函数，新包有。未对无关 UI 模块作同版保证。

| EXE | SHA-256 |
|---|---|
| TraceLabAnalyzer8.6.5.exe | `bb39090e6a19ba5a4ca1fcaccad04374fd5eec5a4ee206c740926ea8277c44ed` |
| TraceLabMF4IO865.exe | `ac2e5bb2aa4159bd12133c6d0874b30ad5ea39542efd6d25453ab1ed56555682` |

**默认设置**　构建结束后逐个重试。前三个文件请求时，旧包预算约 218–234 MiB，新包约 254–256 MiB，双方均在共享轴预留阶段返回 resource_limit。0.4 MiB 文件均正常。降低实际峰值没有改变导入准入判定。

**固定条件对照**　仅测量脚本通过公开 limits 参数给每个请求相同的 1 GiB 内存、512 MiB 输出额度。源码父进程运行原有 broker，启动目标 EXE 的 `--import-worker-request`，实际解码和传输均在冻结包内完成。每包先预热一例，按 AC、CA、AC、CA、AC 交错，每格 5 次，全部命中预热。工作集取 Windows K32GetProcessMemoryInfo 的 PeakWorkingSetSize，包含预热与写出，和 macOS 直调峰值分开比较。

| 样本 | 旧 → 新中位时间，ms | 解析与对齐，ms | 旧 → 新峰值工作集，MiB |
|---|---:|---:|---:|
| 67 MiB | 4666.2 → 877.7 | 4312 → 547 | 642.73 → 344.34 |
| 28 MiB | 1990.8 → 374.9 | 1812 → 188 | 339.36 → 213.71 |
| W04 | 1469.6 → 1383.3 | 875 → 782 | 555.96 → 349.26 |
| 0.4 MiB | 76.3 → 80.6 | 16 → 16 | 123.08 → 123.33 |

四个文件各自的新旧结果摘要完全一致。67 MiB 时间下降 81.2%、峰值下降 46.4%，W04 峰值下降 37.2%，小文件增加 4.3 ms。新包另连续执行 67 MiB 打开、收到进度后取消、再次打开。中间请求返回 cancelled，读取子进程已退出，两次成功结果均为 336,615 行、59 列，摘要相同。此项覆盖 broker 和冻结读取进程，未操作前台控件。未测 Windows Full、实体机本地盘或大于 67 MiB 的 MF4。

## 5. 复核与回退

本地证据保留在 `.state/mf4-io/run-current/`。before.json、after.json 对应 36 个样本，e2e.jsonl 和 rss.txt 对应 macOS 对照，default.jsonl、bench.jsonl、cancel.jsonl 对应 Windows 三组验证，gate-final.log、win-gate.log、winbuild.log 对应测试与构建。原型测量未覆盖。临时脚本、样本、构建包和测量产物不入库。

如出现物理位置、时间或数值差异，停止放行并一起撤回 T1 和 T2。副本所有权出现问题则恢复原构表及时间复制路径。默认预算拒绝需要另立任务校准，禁止依据本次峰值直接放宽。只有在默认预算内能正常打开且仍明显慢的真实文件上，才重新评估按需加载。
