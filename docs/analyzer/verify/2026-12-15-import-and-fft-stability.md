# TraceLab 导入与 FFT vs Time 稳定性验证

2026-12-15 · 实施分支 `work/import-fft-stability` · 版本 8.5.2

[实施计划](../plans/2026-12-15-import-and-fft-stability-plan.md) · [产品规格](../specs/2026-12-15-import-and-fft-stability-spec.md)

起点 `aa5d05ac` 与计划基线 `f6a96fd0` 之间只增加计划和规格。工作区有独立的未跟踪目录 `CSER TTR/`。下述合成日志、进程测量和截图存放在本机 `.state/`，使用独立的项目、QSettings 和 DBC 缓存。macOS 27.3 ARM64，物理内存 24 GiB，Python 3.12.16、NumPy 2.5.5、PyQt 5.15.11、Qt 5.15.14、cantools 45.3.1、python-can 4.6.1。

## S1–S3 · CAN 数据一致性

| 项目 | 基线 | 修复后的证据 |
|---|---|---|
| S1 缺失成员 | 原组 Speed 为 20 km/h。移走原 DBC 后，目录规则在零次选择下发布 40 km/h | 取消保持项目文件字节和原规则。可以跳过单个来源，重新定位原内容得到 20 km/h，明确改选得到 40 km/h |
| S1 内容变化 | 同路径、大小、mtime 替换斜率，缓存仍返回 20 km/h | 新探测读到 40 km/h。BLF 和 CANoe ASC 的独立解码子进程拒绝旧摘要，返回 `dbc_changed`，没有回传信号数组 |
| S1 工程兼容 | 有路径但没有内容证据，按路径复用 | 验证相对和绝对地址撞名、同一路径不同配置分别加载、旧工程主动保存补摘要、保存使用实际解码摘要、明确原始字节模式及保留或清空排除集合 |
| S2 覆盖 4/5 | 卡片显示「完整匹配」并允许目录规则 | 卡片显示「部分覆盖 80%」，规则不启用。高频缺失的测试同时区分 4/5 帧键与 4/14 帧。99.99% 显示精确帧数，抽样失败和截断阻止自动使用 |
| S2 规则变化 | 规则只有路径 | 规则按文件夹核对成员摘要。部分覆盖或内容变化时回到选择器，取消保留规则。已记录且证据一致的部分覆盖工程按保存意图恢复 |
| S3 排除项 | 交互选择跳过 0x123 后，Batch 探测再次报 `dbc_conflict` | BLF 和 CANoe ASC 各使用一次扫描和一次解码。导出保留 Speed 的 20、21、22、23、24 km/h，起点约 0.05 s，间隔 0.1 s。另一来源按自身选择解码 |
| S3 续跑 | 清单缺少 CAN 配置证据 | 同一 Runner 复跑核对 DBC 变化和跨来源 RPM 证据。旧清单中的 CAN 项重算，普通 CSV 按原条件复用。分组重算生成新的 CSV 和 PNG，原文件字节一致 |

验证节点包括 `test_can_binding_is_observed_in_child_and_verified_at_decode`、`test_same_size_and_mtime_dbc_replacement_changes_decoded_values` 和 `test_confirmed_folder_rule_cannot_open_eighty_percent_or_changed_dbc`。T1 的三份 owner 测试 160 项通过，当时排除的窄对话框冲突滚动失败已在 `aa5d05ac` 单独复现。T3 修复布局结算，原断言随完整 owner 检查再次通过。T3 检查 170 项通过。

Cocoa 前台显示实际的 520 × 520 DBC 对话框，无横向滚动。「仍然打开」可用，自动规则禁用。266 px 文件栏内，DBC 按钮宽 151 px 并完整落在可视区。长名称省略，提示可读取完整路径、帧键、帧及抽样计数。图像为本机 `.state/import-fft-stability/cocoa/partial-coverage.png` 和 `file-navigator.png`。

主窗口和 Batch 统一选组都在当前日志部分覆盖时要求确认。主窗口完成「仍然打开」和「跳过」两条真实窗口路径的测试。Cocoa 前台的确认框为 470 × 145，四个动作的按钮宽度各 74 px，文字宽度最高 48 px。激活「跳过」后，已成功打开的第一份日志仍在，部分覆盖的第二份未发布。图像为本机 `cocoa/shared-dbc-confirm.png`。

Batch 的 193 项 owner 与边界测试及 102 项界面测试通过。真实样本、续跑与 UI 选择证据在本机 `.state/import-fft-stability-t4/batch-t4-acceptance.log` 和 `ui-t4-acceptance.log`。

## S4 · FFT vs Time 计算和预算

模拟可用 128 MiB。可追踪分配由独立进程记录，8 MiB NumPy 正对照可见。GUI 和 Batch 各自运行完整提交或计算链路。

| 路径与指标 | 2,000,000 点 | 6,915,638 点 |
|---|---:|---:|
| 修改前拒绝校验新增峰值 | 45.78 MiB | 158.29 MiB |
| GUI 修改后拒绝新增总峰值 | 1.14 MiB | 1.14 MiB |
| Batch 修改后拒绝新增总峰值 | 1.01 MiB | 1.01 MiB |
| 原生 int16 来源 GUI 拒绝新增总峰值 | 1.03 MiB | 1.03 MiB |
| GUI 修改后全段进程 RSS 高水位增量 | 3.17 MiB | 2.78 MiB |
| Batch 修改后全段进程 RSS 高水位增量 | 0.63 MiB | 0.66 MiB |

普通 GUI 无选区的前置峰值约 0.024 MiB，有选区约 1.085 MiB。Batch 前置约 1.002 MiB，原生 GUI 提交约 0.032 MiB。拒绝校验切到后台线程，GUI 保留旧图，拒绝及取消后预留额度为 0。边界构造覆盖跨块的 NaN、Inf、重复时间、回退及抖动容差。

模拟可用 8 GiB 时，6,915,638 点以 16 kHz、NFFT 8192 和 80% 重叠计算。hop 1638，形状 4097 × 4218，float32 幅值 69,124,584 B。最后两帧中心 431.86896875 s 和 431.97134375 s，末帧起点 431.715375 s。GUI 计算内核的坐标轴和矩阵与基线逐元素相等，Batch 与该结果逐元素相等。64 MiB 的直接调用在 80% 拒绝、79% 成功，额度与幅值字节数相等时成功，少 1 B 拒绝。

聚焦结果为数值 104 项、GUI 70 项、Batch 13 项通过。边界 33 项通过、1 项跳过。逐段原始记录为本机 `.state/import-fft-stability-t5/` 下的 `*-before.json`、`*-after.json` 和 `accepted-6915638.json`。

Cocoa 前台用 2,000,000 点走窗口的时频提交和反馈流程。旧谱图对象保留，Inspector 显示预计 19.02 MiB 和当前幅值额度 0.00 MiB，预留归零。本机原始记录为 `.state/import-fft-stability/t8-cocoa-fft.json`，界面截图为 `cocoa/fft-budget.png`。

Windows 上的 Batch 两种规模从准入到拒绝反馈都新增 1,070,975 B（1.02 MiB），工作集净增约 1.03 MiB，准备输入时的追踪峰值分别为 32,000,296 B 和 110,650,504 B。拒绝后预留归零。模拟可用 8 GiB 时，实际输出同为 4097 × 4218、69,124,584 B，hop 1638，末帧中心 431.97134375 s。目标单频幅值为 1.0。Windows 原始记录为本机 `.state/import-fft-stability-win/final-fft-measure.log`。

## S5 · DBC 候选查询

用独立目录存放 20 组各 6 个 DBC 成员，无额外近邻组合。测量自动探测准备、扫描后候选构造和卡片生成的完整候选路径。新旧结果都是自动探测 3 组、候选 20 组、卡片 20 张。

| 项目 | 基线 | 使用请求快照 |
|---|---:|---:|
| 120 个成员的真实路径解析次数 | 6,960 | 120 |
| 卡片阶段的真实路径解析次数 | 2,760 | 0 |
| 冷运行 | 87.11 ms | 2.54 ms |
| 预热后 10 次中位数 | 72.30 ms | 2.06 ms |
| 预热后 P95 | 90.95 ms | 2.20 ms |

新路径按成员执行 120 次存在性检查，四层目录各枚举一次。卡片构造和管理页往返不访问磁盘。路径快照只在本次请求使用，别名和共享成员合并，仍显示已记住与同文件夹两个来源。记录位于本机 `.state/import-fft-stability/can_before.json` 和 `t6-path-after.json`。这些时间衡量候选准备与展示模型，完整日志打开时间另行记录。

聚焦验证 125 项通过，包括慢路径取消后重开。批处理统一选组时遇部分覆盖重新询问，确认或取消与逐来源入口合计 5 项通过。

50 万帧、6,708,672 B 的合成 BLF 用同一台机器和真实子进程对照。实际扫描组顺序、20 张卡片的顺序、单位、25 万个 Speed 采样值及其摘要一致。三个成功场景各两个子进程。取消阶段一个子进程，未发布来源。对话框滚动条能在 0 与 1192 之间移动。

| 场景 | 基线耗时 | 修改后耗时 | 基线最长 GUI 事件间隔 | 修改后最长 GUI 事件间隔 |
|---|---:|---:|---:|---:|
| 首次冷缓存 | 707.9 ms | 611.7 ms | 83.7 ms | 44.8 ms |
| 重复打开热缓存 | 605.8 ms | 627.1 ms | 88.4 ms | 76.0 ms |
| 热缓存下取消 | 425.1 ms | 347.0 ms | 84.4 ms | 39.0 ms |
| 取消后重新打开 | 608.3 ms | 544.9 ms | 80.6 ms | 40.2 ms |

大日志为单次离屏窗口对照，热缓存重复打开的总耗时增加 21.3 ms。首次 DBC 缓存从 0 增至 18 条，其他场景开始时为 18 条。原始记录为本机 `.state/import-fft-stability/t6-large-baseline-isolated.json` 与 `t6-large-after.json`。

## S6 · 平台测试

macOS 离屏复核最初 46 通过、3 失败。两项旧摘要差异可由消息框透明背景规则单独解释，另有一项测试用 `runpy` 直接执行包内模块时缺少相对导入上下文。明确检查当前图像后更新基线和探针。修复后相关主题、路径及字体节点 49 项通过。链接相关 7 项通过，包含两个 Batch 清单硬链接及四个符号链接案例。

Cocoa 100% 和 150% 两档的实际设备像素比为 2 和 3。检查了窗口、滚动区和窄速查卡片。Graphite 移除透明规则时滚动区显露 `#2d2e31` 矩形，保留规则时与对话框 `#36373b` 一致。原生窗口检测到 Light 为 Aqua、Graphite 为 DarkAqua。记录在本机 `.state/import-fft-stability-t7/`。

Windows 11 10.0.26200 ARM64 虚拟机使用 x64 Python 3.12.10、NumPy 2.5.2、Qt 5.15.2、PyQt 5.15.11、cantools 42.0.3。普通用户缺少符号链接权限。以该机现有 SYSTEM 令牌在 NTFS 临时目录验证，11 个硬链接、符号链接和关联续跑节点通过。原始记录为本机 `.state/import-fft-stability-win/final-links.log`。

Windows 最终源码在桌面前台通过有效 Qt DPR 1.0 和 1.5 两档。520 × 520 的 DBC 选择器、消息框、速查面板和 208 px 文件卡均显示正常。浅色与 Graphite 的 DBC 原生标题区亮度分别为 0.939/0.156 和 0.930/0.156。统一选组的部分覆盖确认框为 500 × 174，四个按钮可读。项目保存时 Speed 首值为 20 km/h，移走 DBC 后打开并取消，只出现一个 DBC 选择框，未发布替代来源，项目原字节和目录规则保留。两档均正常关窗，虚拟机恢复暂停。证据为本机 `.state/import-fft-stability-win/final-native-retry.log` 及 `native-final-100/`、`native-final-150/`。

## 集成检查

主验收快照 `2d4fa01c`，收尾增量 `6f7b0969` 涉及主窗口部分覆盖的确认与 QSS 测试路径。macOS 离屏的无 GUI 依赖、渲染、原生、打包和 Batch reporter 边界检查 42 项通过，缺少构建生成的 PyInstaller spec 跳过 1 项。UI 导入、状态所有权、信号连接、QSettings 隔离及 QSS 边界 32 项通过。帮助、速查、提示及测试路由相关组合检查 172 项通过，新增路由后单独复核 27 项通过。收尾增量的 BLF、CANoe ASC 与 QSS 检查 34 项通过。

Windows 主快照的 CAN 58 项及 FFT 35 项通过，边界 74 项通过、1 项跳过。主题组合先通过 11 项，剩余 1 项暴露 QSS 源码路径分隔符断言。收尾增量校验实际覆盖的三个文件后，复跑 QSS 暴露节点、主窗口部分覆盖两分支和统一组选组探测，共 4 项通过。包含链接节点的最终去重结果为 193 项通过、1 项跳过（未生成的 PyInstaller spec）。本机日志为 `.state/import-fft-stability-win/final-tests.log` 和 `final-delta.log`。

本轮按受影响的入口和边界执行聚焦验收。全量套件和 Windows Full/Lite 冻结包未执行。发布版本、构建和发布验收另立任务。
