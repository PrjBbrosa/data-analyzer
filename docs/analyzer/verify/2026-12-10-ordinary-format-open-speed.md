# 常用格式打开速度验收

日期 2026-12-10。版本 v8.5.1。分支 perf/ordinary-format-open-speed。改前基线 d820eda1，含 CAN follow-up T7。T7 产品实现提交 954c3b00，最终测试与 Windows 构建使用 Git 树 55212495e8f2bb736792765fe289c8be266b36eb。

- macOS 27.3 ARM64，使用项目 Python 3.12 环境。计时经过真实导入代理。每格 5 次，分别测量冷启动、轻量候命和 MF4 候命。
- Windows 11 26200 ARM64 Parallels 虚拟机，使用 x64 Python 3.12.10，项目及测试样本在 NTFS 本地目录。此环境用于验证源码窗口、冻结包与真实子进程。
- 原 Windows 性能机及原始测量目录不可用。ZFD 是指定原样本。MAT、CSV、XLSX 以固定种子重新生成，另有合成 TDMS。WWT、HDF 和 MF4 用本机其他实样补测。Windows 窗口另用小型 MF4、HDF、MAT 和 CSV，以适配虚拟机默认内存预算。
- 缺少计划中的 TDMS、两份 WWT、HDF、两份 MF4 共六个实际文件。两份 MF4 都要求两种模式，所以 oracle 有 8 个缺项。缺项逐一列在 [oracle](2026-12-10-ordinary-format-open-speed/oracle.json) 中。缺少 test1.mf4，最近打开空闲 40 秒场景为 UNVERIFIED。
- **2026-12-11 补记**：上面的 UNVERIFIED 项已在原 Windows 性能机上用原样本补测，结果见文末「Windows 性能机复测（2026-12-11）」。

## Windows 性能验收与 macOS 参考实测

下表时间均为 macOS 毫秒，中位数 / 最慢值。MF4 列使用 MF4 候命，其余使用轻量候命。Windows 指标需要在计划所用的性能机和样本上复测。各模式五次原始读数见 [改前基线](2026-12-10-ordinary-format-open-speed/baseline-timing.json) 和 [最终计时](2026-12-10-ordinary-format-open-speed/final-timing.json)。

| Spec | 本机测量样本 | 改前 | v8.5.1 | Windows 性能验收 |
| --- | --- | ---: | ---: | --- |
| P1 ZFD | Axial_000031.zfd | 140.1 / 158.0 | 23.5 / 31.5 | PASS（2026-12-11，见文末） |
| P2 TDMS | 合成 15 MiB TDMS | 173.8 / 181.7 | 35.0 / 36.6 | PASS（2026-12-11，见文末） |
| P3 WWT | U-Can_D6 替代实样 | 172.2 / 189.5 | 27.2 / 35.2 | PASS（2026-12-11，见文末） |
| P3 补充 | U-Can_EO3 替代实样 | 174.8 / 181.9 | 36.3 / 40.2 | PASS（2026-12-11，见文末） |
| P4 MAT | 合成 76 MiB MAT | 286.5 / 298.9 | 72.8 / 74.0 | PASS（2026-12-11，见文末） |
| P5 HDF | 20260924 LS6 替代实样，79 MiB | 369.2 / 399.4 | 134.0 / 164.8 | PASS（2026-12-11，见文末） |
| P6 MF4 原生 | W04 替代实样 | 213.8 / 218.9 | 164.6 / 165.5 | PASS（2026-12-11，见文末） |
| P7 CSV | 合成 51 MiB CSV | 1006.0 / 1038.8 | 525.9 / 553.2 | PASS（2026-12-11，见文末） |
| P8 MF4 共轴 | W04 替代实样 | 333.9 / 342.3 | 266.8 / 292.7 | PASS（2026-12-11，见文末） |
| P8 XLSX | 合成 7.2 MiB XLSX | 1901.3 / 1939.3 | 1853.0 / 2010.6 | PASS（2026-12-11，见文末） |
| P8 CAN 冷启动 | 合成 12 万帧 BLF | 392 / 418 | 352 / 357 | PASS（2026-12-11 用 L014 补测，见文末） |

## 分步证据

| Task | 检查结果和测量 |
| --- | --- |
| T0 | 两次改前 oracle 逐字节一致，改前 compare 通过。记录 10 个数据结果组合，8 个缺项。 |
| T1 | 改前 6 个预热检查如预期失败。改后 210 passed、1 skipped。轻量候命 TDMS 从 173.8 ms 降到 65.7 ms；ZFD 从 140.1 ms 降到 41.6 ms。按每个样本的首条读数，候命就绪由约 85–94 ms 变为 198–418 ms，就绪工作集约 69–80 MiB。候命启动后立刻递交 ZFD，改前和改后均 0/3 命中，冷路径中位数分别为 249.2 和 217.5 ms。 |
| T2 | 改前 5 项退出检查如预期失败。改后 211 passed、13 skipped。轻量候命 ZFD / TDMS / MF4 共轴分别为 13.7 / 40.2 / 375.0 ms。源码和冻结隐藏入口均使用同一退出路径。 |
| T3 | 86 passed。覆盖 2000 组随机轴和跨块重复、回退及非有限值。改前 20 万点稀疏重复轴耗时约 107 ms，改后通过 50 ms 栅栏。替代原生 MF4 在本阶段为 175.5 ms。 |
| T4 | 159 passed、1 skipped。CSV 的结果文件数从 4 变为 2；WWT 文档、分组 DataFrame、只读数组、F 序、零维和 bytes 同时保真。轻量候命 HDF 为 229.6 ms，TDMS 为 39.3 ms，两份 WWT 为 29.1 / 37.8 ms。 |
| T5 | 旧磁盘注入测试原先挂在 np.save，改挂实际写流后 transport 50 passed，其余 owner 与边界检查均通过。np.save 字节金样、第二段损坏、截断与在途上限通过。轻量候命 HDF / MAT 为 123.0 / 70.9 ms。 |
| T6 | 227 passed、7 skipped，调整字节比较后 transport 59 passed。两份 WWT 交接量为 4,985,112 → 2,529,653 B 和 3,350,605 → 1,740,279 B；中位数分别由 T5 的 35.7 / 37.8 ms 变为 35.0 / 36.7 ms。合成 TDMS 初测差 0.9 ms。随后交错各跑 10 次，T5 与 T6 中位数分别为 36.6 和 35.5 ms，交接段中位数为 11.95 和 9.95 ms。协议仍可读 v1 / v2。 |
| T7 | 167 passed、1 skipped。CSV / ASCII 总记账相等，超长行和最后一批预算拒绝均发生在 pandas 之前。50 万行 CSV 的 reserve 调用从 1,500,001 降到 369，reserve_array 从 500,000 降到 123；本阶段候命中位数 530.5 ms。 |
| v8.5.1 | 帮助、版本、Windows 打包、测试路由与项目兼容检查 214 passed、34 skipped。 |

T1–T7 及最终版本均完成 oracle compare，10 个组合每次均为 0 项差异。macOS offscreen 主窗口另测 9 个可打开的样本，每个 3 次，均完成登记。

## 正确性与平台门禁

| Spec | 状态 | 证据 |
| --- | --- | --- |
| Q1 数据结果 | PASS | 10 个可用组合的 dtype、形状、字节、可写性、对象身份和元数据一致。原 Windows 样本的 8 个组合 2026-12-11 在原性能机补测，13 个组合均为 0 项差异（见文末）。 |
| Q2 字节 | PASS | C、F、非连续、0 维和多种 dtype 的 v1.0 数组块与 np.save 字节一致，摘要与文件一致。 |
| Q3 独立副本 | PASS | 同对象保留共享，不同对象按内容共用磁盘块并独立重建。碰撞、错误引用与逻辑预算检查通过。 |
| Q4 轴分段 | PASS | 随机、块边界和替代 MF4 原生结果通过。2026-12-11 在原性能机补测 `test1.mf4` 与 `resonance_high500degree.mf4` 的 `load_mf4_native`，改前改后对象图（含 store `revision`）0 项差异。 |
| Q5 表格预算 | PASS | CSV 与定宽 ASCII 的累计字节、拒绝点、源行身份通过。 |
| Q6 候命生命周期 | PASS | 源码真实子进程确认按族预载、未知族拒绝、可选族失败留诊断并继续服务、CAN 未加载 pandas。Windows 源码窗口六次依次打开均命中候命，取消后无新增文件，关闭时回收空闲进程。Lite 冻结窗口同一顺序也六次命中。Modular 冻结子进程在 SciPy 缺失时按 MAT 族预热，仍发就绪信号并成功读取 TDMS。 |
| Q7 快速退出 | PASS | 成功、数据错误、预算限制和取消保留返回码与结果状态，缓冲 stderr 数据保留。新 Windows Lite 冻结可执行文件经真实隐藏入口验证 7 个暖启动请求，返回码均为 0。 |
| Q8 护栏 | PASS | 启动导入、原生依赖、UI 导入边界、MainWindow 状态归属、Qt 连接和 Batch renderer 边界通过。 |

Windows Lite v8.5.1 构建 PASS（216.8 MB，测试产物）。构建自带 offscreen、Windows 窗口 render 和 importer 三项检查均 PASS。Windows 源码窗口通过 MF4 → TDMS → HDF → MAT → WWT → CSV、取消及关窗回收。

Lite 冻结前台窗口使用真实文件选择器打开上述六种文件，日志显示每次均命中候命且登记成功。另一次前台探针点击「取消导入」，日志确认取消，随后正常关闭窗口。额外的 Modular 构建已生成 EXE，统一打包脚本在较长的验证目录中拷贝 av.libs DLL 时遇到 WinError 3。直接使用较短的暂存目录重新生成了组件包、标识审计和 Manager 文件。完整 Modular 打包脚本后置测试未执行，已单独验证无 SciPy 时的冻结 TDMS 请求。

## Windows 性能机复测（2026-12-11）

- 机器：原 Windows 性能机（Windows 11 26300 x64，Intel i7-10810U，16 GB），x64 Python 3.12.10，样本为计划所列原文件。代码为 `main` @ `03b683d4`（v8.5.1 之后又合入了 CAN 多 DBC 兼容的 T1–T3，不涉及本 Spec 的路径）。改前基线 `d820eda1` 在本机解出独立副本后跑 oracle。
- 原始读数：[timing-windows-light](2026-12-10-ordinary-format-open-speed/timing-windows-light.json)、[timing-windows-mdf](2026-12-10-ordinary-format-open-speed/timing-windows-mdf.json)、[timing-windows-cold](2026-12-10-ordinary-format-open-speed/timing-windows-cold.json)、[oracle-windows-base](2026-12-10-ordinary-format-open-speed/oracle-windows-base.json)、[recent-windows](2026-12-10-ordinary-format-open-speed/recent-windows.json)。每格 5 次，全部命中预期的候命状态（候命 5/5，冷启动 0/5）。

**Q1 / Q4**：13 个组合（含此前缺的 8 个与两份 MF4 的 `load_mf4_native`）改前改后 0 项差异。

下表单位为秒，中位数 / 最慢值。MF4 用 MF4 候命，其余用轻量候命；括号内是 Spec 记录的改前读数。

| Spec | 样本 | 必须线 / 目标线 | 复测 | 结论 |
| --- | --- | --- | ---: | --- |
| P1 ZFD | Axial_000031.zfd（0.84） | ≤ 0.50 / ≤ 0.35 | 0.097 / 0.326 | PASS，达目标 |
| P2 TDMS | 63_BNB_002_Auto_20260715.tdms，14.7 MiB（1.34） | ≤ 0.90 / ≤ 0.65 | 0.245 / 0.261 | PASS，达目标 |
| P3 WWT | 1111.wwt，`load_wwt_document`（1.17） | ≤ 0.80 / ≤ 0.60 | 0.205 / 0.222 | PASS，达目标 |
| P3 补充 | UCAN-b6_DC2E_0002.wwt | — | 0.154 / 0.159 | 记录 |
| P4 MAT | eps_1m_x10.mat，76 MiB（1.75） | ≤ 1.20 / ≤ 0.95 | 0.289 / 0.372 | PASS，达目标 |
| P5 HDF | 2023-10-31_347#_C0203_running_1.hdf，112 MiB（3.47） | ≤ 2.40 / ≤ 1.80 | 1.096 / 1.233 | PASS，达目标 |
| P6 MF4 原生 | test1.mf4，MF4 候命（1.56） | ≤ 1.20 / ≤ 1.00 | 0.221 / 0.243 | PASS，达目标 |
| P7 CSV | eps_500k_x12.csv，51 MiB（5.96） | ≤ 3.50 / ≤ 3.00 | 2.025 / 2.052 | PASS，达目标 |
| P8 MF4 共轴 | test1.mf4，MF4 候命（1.07） | 恶化 ≤ max(10 %, 0.1 s) | 0.624 / 0.632 | PASS |
| P8 XLSX | eps_60k_x10.xlsx（5.89） | 同上 | 5.176 / 5.221 | PASS |
| P8 CAN 冷启动 | GW_L014，36.6 MiB，真实窗口 cold | 同上，对 `d820eda1` | 5.155 / 5.269 → 3.688 / 3.883 | PASS |

冷启动（无候命）读数一并记录：ZFD 0.61、TDMS 0.80、WWT 0.74、MAT 0.96、HDF 1.77、test1 原生 1.01、CSV 2.69、XLSX 6.06 s（中位数）。

**最近打开空闲 40 秒（计划「附带发现」）**：属实。窗口空闲 40 s 后从「最近打开」打开 `test1.mf4`，日志 `warm: false`，走冷启动，1.63 s；同文件 MF4 候命约 0.62 s。按计划只记录不修；修法（最近列表弹出时调 `prepare_open()`）需用户另行同意。

**冻结包**：`03b683d4` 上的 Lite 构建 PASS（218.3 MB；offscreen、Windows render、importer 三项后置检查 PASS）。Modular 构建的 `extension-combinations` 后置检查首轮因一个探针子进程超过 30 s 被回收而失败（当时同机在跑其他重负载任务）；负载结束后用同一构建单独复测，5 个组件组合（无组件、media、matlab、两者、卸载 matlab 后）全部 PASS。冻结 Lite 子进程读 L031 BLF 与源码结果一致；Modular 冻结子进程在缺 SciPy 时按 MAT 族预热失败留诊断，仍成功读 TDMS 且结果一致。
