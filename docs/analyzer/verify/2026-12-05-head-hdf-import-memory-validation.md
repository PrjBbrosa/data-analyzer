# HEAD HDF 导入内存验证

日期 2026-12-05。源码基线 `29f1d601`，TraceLab `v8.5.0`，在含现有 asammdf 改动的工作树验证。[规格](../specs/2026-12-05-head-hdf-import-memory-spec.md) · [计划](../plans/2026-12-05-head-hdf-import-memory-plan.md)

## 样本与测量

- 样本 51,347,673 bytes，SHA-256 `2b99856e1c8b636e604c70416287c9b7b6ea3fcc03626e8ed8b9dba5b4ea4af6`。真实样本只在本地使用。合成文件含 4x 加速度和 1x 转速，分别生成 100,000 与 400,000 次扫描。
- macOS 27.3 ARM64、Python 3.12.16 与 Windows 11 10.0.26200 ARM64 虚拟机、x64 Python 3.12.10。探针复用 broker、独立子进程、实际传输与父进程 `FileData` 准备。日志按单调时钟记录各阶段的当前驻留量和可用物理内存。Windows 同时记录 OS 报告的进程历史工作集高水位。macOS 只有阶段边界采样，瞬时峰值可能高于读数。
- Windows 使用已拥有的进程句柄查询工作集，按 `SIZE_T` 解读 64 位值。系统可用物理内存读取 `GlobalMemoryStatusEx`。在保护判定前重新查询子进程是否已经正常退出。参考 [GetProcessMemoryInfo](https://learn.microsoft.com/en-us/windows/win32/api/psapi/nf-psapi-getprocessmemoryinfo)、[PROCESS_MEMORY_COUNTERS](https://learn.microsoft.com/en-us/windows/win32/api/psapi/ns-psapi-process_memory_counters) 和 [GlobalMemoryStatusEx](https://learn.microsoft.com/en-us/windows/win32/api/sysinfoapi/nf-sysinfoapi-globalmemorystatusex)。

数值为 MiB。Windows 子进程各阶段记录截至当时的累计高水位，macOS 记录阶段结束时 RSS。父进程增量相对于接收前采样，包含同进程的 `FileData` 准备。

| 平台 | 文件 | 冷读取进程就绪 | 解交织结束 | 建表结束 | 写结果结束 | 父进程接收及准备增量 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| macOS | 10 万扫描 | 70.1 | 76.1 | 92.8 | 92.8 | 7.6 |
| macOS | 40 万扫描 | 70.0 | 94.7 | 162.2 | 162.2 | 24.5 |
| macOS | 真实样本 | 70.1 | 199.9 | 317.7 | 317.8 | 67.1 |
| Windows | 10 万扫描 | 100.1 | 100.1 | 113.8 | 113.8 | 11.9 |
| Windows | 40 万扫描 | 99.9 | 115.6 | 175.6 | 175.6 | 67.2 |
| Windows | 真实样本 | 100.3 | 221.8 | 282.9 | 282.9 | 116.6 |

两边真实样本的传输占磁盘约 98.22 MiB，数值缓冲及 DataFrame 构建记账合计约 196.38 MiB。合成样本的磁盘与数值记账分别约 10.69/21.36 MiB 和 42.73/85.45 MiB。真实样本的阶段估算输出额度 O 为 205,920,000 bytes。

## W、O、P、R 校准

| 平台 | 就绪基线 | 额外裕量 | 系统与前台 R | 真实样本 W | 真实样本 M | 真实样本 P |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| macOS | 96 MiB | 32 MiB | 512 MiB | 332,217,728 B | 411,840,000 B | 497,956,864 B |
| Windows | 128 MiB | 32 MiB | 384 MiB | 365,772,160 B | 411,840,000 B | 497,956,864 B |

基线上取整覆盖两档合成样本和真实样本的冷启动观测。32 MiB 覆盖此组机器上采样未捕捉的分配波动与运行时差异。R 是前台保护策略，Windows 实测真实样本从导入前约 1,025 MiB 一度降到 787 MiB，macOS 对应约 7,469 MiB 降到 7,294 MiB。512/384 MiB 为保守留量，取值范围按此次验证的桌面运行时与系统采样。每次实际准入及接收均使用现场读数。

W 来自布局可见的同时存活峰值、冷基线和裕量。O 分别覆盖磁盘清单与数值记账，交接时取较大项。P 以两倍 O 加上时间差分、元数据与图结构余量。按子进程先退出、父进程后接收的次序判断。Windows 用真实样本时，若系统恰有 900,610,048 bytes 可用，通过该内存边界。可用量少 1 byte 时拒绝。解析布局时使用全 NaN 通道及转速保留的上界，实际运行继续保留清单、通道数、工作集与低内存检查。

## 源码与前台验收

- HEAD 解析、时间轴、分组、传输和真实样本 oracle 已核对。真实文件 manifest 覆盖 24x 组 1,188,000 行、1x 组 49,500 行，以及采样轴、通道、幅值和单位。通过实际 broker 重跑同一 oracle，补核 RPM 派生列与 1x 的 SP 按时间轴逐点线性插值相同，单位为 deg/s。
- macOS Cocoa 实际窗口以 2× 缩放验证。注入 220 MiB 默认预算，走正常拖放入口与真实 broker。在实际可用内存约 7 GiB 时，两组注册成功，后续 CSV 使用普通预算。弹窗按钮均可达、详情可折叠，默认键为关闭。一次性尝试期间采用系统真实读数。
- Windows 源码的 8 项聚焦测试通过，包括真实子进程的工作集读取、监测失效、保护性停止、接收前余量复核、正常退出竞争和回收后导入下一文件。
- 两项现有测试在隔离的基线 `29f1d601` 同样失败。ASCII 嗅探的测试期望至多读取 262,144 字节，现有实现读取 262,145 字节。Cocoa MF4 重试测试期望只观察到两个 PID，实际观察到三个。

## Windows 冻结包验收

使用同一源码快照和仓库 Full/Lite 构建器生成 x64 EXE，在 Windows 11 ARM64 虚拟机用 x64 仿真运行。独立验证包中加入本地脚本以驱动正常打开、拖放、弹窗及取消流程，并记录子进程工作集与结果。验证包的导入实现与当前工作树一致，源码指纹见本地证据。

| 场景 | Full | Lite |
| --- | --- | --- |
| 默认额度充分，直接打开并导入下一个 CSV | 通过 | 通过 |
| 默认额度注入为 220 MiB，真实可用量与工作集监测，选择「仅本次尝试打开」 | 通过 | 通过 |
| 暂时注入 64 MiB 可用量，仍在运行的子进程回收，CSV 随后可打开 | 通过 | 通过 |
| 取消后一份新 CSV 可打开，取消文件没有注册 | 通过 | 通过 |
| 2.5× 有效缩放，全部按钮可达，详情可折叠，回车和 Esc 关闭 | 通过 | 通过 |

成功的一次性尝试中，Full 弹窗实际可用量约 1,169 MiB，子进程采样峰值约 242 MiB。Lite 对应约 991 MiB、223 MiB。两者使用 411,840,000 bytes 的读取内存上限和 205,920,000 bytes 的输出上限，两组数据、RPM 单位及值与源码 broker 对照一致。Full 的 offscreen 和 Windows 渲染、Acquisition 打包运行检查均报告 `ok=true`。Lite 构建器报告 offscreen、Windows 和 importer 检查通过。

Lite 第一次一次性尝试已完整注册 HDF 的两个组，随后队列中的 CSV 遇到现有 Windows 进度文件 `status.json` 的 `PermissionError [Errno 13]`，日志未携带 WinError。相同 EXE 重跑该场景通过，CSV 按默认预算注册。读侧无 WinError 的进度争用仍需独立处理，证据在 `lite-runtime.log` 及 `lite-success-first.jsonl`。[普通文件打开审查计划](../plans/2026-12-04-ordinary-file-open-review-followup-plan.md)

- Full 验证 EXE SHA-256 `2c00967532d8e02141f00ccef91ea8f251297e3d4e25b1d539af292c1afbd41b`。
- Lite 验证 EXE SHA-256 `1b0c1f7f874d03bc0d18e7f632781ca573a2b14c713a2d223b7f1bee9842660c`。

本地采样、验证脚本、截图、构建日志及注入记录位于 `.state/head-hdf-import-memory/`。
