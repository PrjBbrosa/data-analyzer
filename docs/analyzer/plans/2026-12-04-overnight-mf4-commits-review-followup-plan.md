# 12-03 夜间提交评审与后续优化 Plan

日期：2026-12-04。评审基线：`main@efac0be7`，工作区只有与本文无关的未跟踪文件（`CSER TTR/`、`2026-12-01-excel-open-performance-plan.md`）。本文只记录评审结论和后续 Task，**不代表已授权修改产品代码**。

评审范围（按时间顺序）：

| 提交 | 内容 | 结论 |
| --- | --- | --- |
| `ab754581` | Windows 文件锁下导入不中断；隐藏主窗口释放空闲 reader；Windows 构建安装新建的 reader wheel | 逻辑未见问题。Windows 构建脚本与真实文件锁本机无法验证，仍为 UNVERIFIED |
| `8bf655d3` | CLAUDE.md / update-hints 跟到 8.4.8 | 纯文档，无问题 |
| `86c38246` | 保值对齐 v2 的 Spec + Plan | 设计层面有两处边界没覆盖，见 F1、F2 |
| `b27e3bd5` | 原生 MF4 放大后画采样点；单游标按记录读数 | 未见逻辑问题。提交自述全量 UNVERIFIED、Windows Lite 未跑，属实 |
| `efac0be7` | 默认 MF4 导入改用保值对齐 v2 + 来源标记 | 两个导入层 bug（F1、F2）+ 一个执行缺口（F3）|

## 1. 本轮证据

全部在工作区态 `efac0be7` 上采集，命令前缀 `TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python`。

- **owner + 护栏**：三个代码提交改动的 18 个测试文件，加上状态所有权棘轮、画布归属、lambda 棘轮、UI 分层、启动 import 边界、原生依赖惰性化、signal 无 GUI：**1423 passed, 1 skipped, 1 failed**。唯一失败是 `TestDiscreteSettle::test_view_restore_with_cheap_memo_lands_aa_on_the_first_frame`。
- **既有红核对**：上面那条在 `176cd5f3`（夜间提交之前）的独立 worktree 上同样失败；`test_help_content.py::test_import_resource_recheck_is_documented_apart_from_timeout` 的短语早在 `a997b151`（2026-11-25）就从 `quickref.py` 移除。两条都不是夜间提交引入的，但至今无人认领（见 T6）。
- **本机 36 个 MF4 用 v2 重新导入**：全部成功。单时钟文件时移为 0；`2.W04` 最大时移 4.28 ms、合并 3688 点；`5.W04` 最大时移 **8.23 ms（参考中位间隔 1.95 ms 的 4.2 倍）**、合并 18416 点；`yaundi` 4.43 ms、合并 1 点。
- **内核随机压测**（4000 组，含 NaN、重复时间戳、5% 范围外样本、重度降采样）：I1 / I3 / I4 零违例；I2（极值保留）有 2 组没保住，内核如实报告 `extremes_kept=False`。
- **多采样率叠加复现**：`2.W04` 用原生路径加载，选 500 Hz / 2 Hz / 10 Hz 三个时钟的通道，走 `MainWindow._build_time_plot_data` → `TimeDomainCanvasPG.plot_channels(mode="overlay")`，三条曲线都各自按自己的时间画在同一 X 轴上，没有报错。所以「叠加显示」本身能用，卡住的是跨时钟**运算**，见 F4。

探针脚本在会话 scratchpad，不入库；需要复现时按 T1/T2 的红测直接构造。

## 2. 发现

### F1（高）参考范围内无样本的通道让整份 MF4 导入失败

`shared_axis_alignment.snap_to_axis` 在通道的所有样本都超出容差时 `raise ValueError("no sample within the reference range")`。`loader._load_mf4_channels` 只用 `_ranges_overlap`（**时间范围**是否重叠）做跳过判断，范围重叠但没有任何样本落在容差内的通道会直接走进内核，异常一路冒出去，整份文件打不开，而且报的是英文原始异常。

最小反例（已在本机复现，真实 `DataLoader.load_mf4` 同样失败）：

```text
fast:   t = 0.2 … 10.0 s，步长 1 ms（覆盖率 97%，当选参考）
marker: t = [0.0, 10.1]，两个点（开始前、结束后各记一次的事件量）
```

`marker` 的范围与参考重叠，但两个点离参考端点分别 200 ms、100 ms，超出端点容差 1 ms。v1 下这份文件能正常打开（`marker` 被插值成一条线并提示端点填充）。CANape 录制里「测量开始/结束各记一次」的参数、标定量正是这种形态。

**修复方向**：内核不再对这种情况抛异常，返回「无落点」结果；loader 把它归为跳过原因 `no-sample-in-reference`（或并入现有 `no-time-overlap`，文案「与公共轴没有可对齐的样本而未导入」），计入 `skipped_channels` 和提示。所有通道都被跳过时仍走 `_raise_unusable_mf4`。

### F2（高）参考时钟有断档时，慢通道的值被挤到断档后，时移可达秒级

`snap_to_axis` 的局部容差 `g_i` 取「最近参考点两侧相邻间隔中较大的那个」。参考时钟中间有断档（DAQ 过载丢帧、录制暂停）时，断档边缘点的容差就等于整个断档长度。断档里的慢通道样本全部「合法」，保序推移把它们一个接一个排到断档后面的参考点上。

反例（合成，已复现）：参考 1 kHz，在 4–6 s 断档 2 s；慢通道 100 Hz 连续、值等于自身时间（斜坡）。

```text
断档内 199 个样本全部「保住」，但：
  raw t=4.010 → axis t=6.000  时移 +1.990 s
  raw t=5.990 → axis t=6.198  时移 +0.208 s
断档后另有 19 个真实样本因冲突被丢弃
max_shift_s = 1.99 s
```

2 s 的斜坡被压进 0.2 s 显示，游标和统计还把这些点当成「测量点」。v1 在这种情况下只会在断档两端之间画一条插值直线，值没有被搬家。本机 36 个文件里参考轴最大间隔是中位间隔的 5 倍（W04），还没出现真断档，所以这是潜伏问题，但一旦遇到就是错数据，不只是不好看。

同一机制在没有断档时也会放大时移：`5.W04` 的 510 Hz 交错时钟推移链累计到 8.23 ms，是中位间隔的 4.2 倍。Spec §2「时间可能偏移，最多一个局部参考间隔」的说法只有在参考轴均匀时才成立。

**修复方向**（T2 选一，推荐 a+c）：

- a. **容差封顶**：`g_i ≤ K × 参考轴中位间隔`（K 标定，建议从 2 起测）；超出的样本不再挤进去。
- b. 超出封顶的样本按「范围外」丢弃并提示。简单，但断档里的真实数据会消失。
- c. **断档内补真实时间戳**：参考轴上间隔 > K × 中位间隔的断档，用其他通道落在断档里的真实时间戳填进公共轴（I5「每个时间都是某个通道的真实时间戳」仍成立），断档内的样本在这些点上零时移落点。轴在断档处本来就不等距，分析层看到的仍是一个断档。
- 另外，参考选择的覆盖率改为「扣除大断档后的有效覆盖率」，避免挑一个有大洞的时钟当参考。

### F3（中）v2 Plan T5（共轴单游标「≈」）没有补做，Spec 状态过期

v2 Plan 写明：T5 依赖原生采样点 Plan 的 T5，未合入就先跳过、合入后再补。原生采样点在 `b27e3bd5` 已合入（`CursorDisplayChannel.sample_delta_s` 与「≈」投影已可用），两分钟后提交的 `efac0be7` 没有补 T5：`cursor.py` 的共轴单游标分支仍只按 `searchsorted` 读值，插值点和端点保持点照样显示成普通读数。

后果是同一条曲线上**统计面板与双游标只用测量点，单游标却把插值点当测量值显示**，验收条件 A5 只完成了一半。另外 Spec 头部仍写「已实施（工作区，未提交）」，与提交状态不符；`efac0be7` 提交说明也没提 T5 未做。

### F4（中）原生多采样率下跨时钟运算是死路，这是「多采样率没法叠加」的主要原因

原生路径下通道编辑器做 A+B 这类运算时，两个输入不在同一时钟就报：

> 跨时钟：请指定目标轴、对齐方法和段。当前未应用

（`ui/dialogs/channel_editor.py:1031`、`io/channel_edit_log.py:41/319/324`）。但界面上**没有任何地方可以指定目标轴、对齐方法和段**，提示是一个用户走不下去的死胡同。FRF 的非整数倍率对齐同样被拒（「采样率比率不是大于 1 的整数」），W04 这种 510 Hz 抖动时钟 + 100/10/2 Hz 的组合基本都会命中。

叠加**显示**在原生路径下本身是正常的（§1 已复现）；默认共轴路径也能叠加，但时间被落点改过（F2）。

### F5（低）文档与实测不符

- Spec §4.5 写「本机样本与 3000 组随机输入均未出现」极值丢失，本轮 4000 组重度降采样输入出现 2 次。内核有如实上报，产品行为没问题，只是说法偏乐观。
- Spec §2 的「最多一个局部参考间隔」见 F2。

## 3. CANape 怎么统一时间轴（供 T4 设计参考）

**显示**：MDF4 本身就没有「文件级公共时间轴」。每个通道组有自己的主通道（时间），所有组的时间都相对同一个测量开始时刻。CANape 的 Graphic 窗口按每个信号自己的时间戳画在同一条绝对时间 X 轴上，所谓「统一」只是共用时间坐标，不重采样。这和我们的「多采样率（仅 MF4）」原生路径是同一种做法。

**运算**：只有在算虚拟信号/公式时才需要一个公共栅格。Vector 的 CANape 版本历史里有两条相关记录：

- 「When calculating virtual measurement file signals from several input signals with different time rasters, the best possible calculation raster is determined.」
- 「Automatic burst detection when calculating signals with different time rasters must now be activated explicitly using calculation raster "on input".」

也就是说，CANape 让用户选**计算栅格**：自动选最合适的、按某个输入的到达时刻（"on input"），或者固定栅格。

**导出**：导出 ASCII/Excel/MATLAB 时可以指定固定时间栅格，并带插值（版本历史：「The export to ASCII or Excel works correctly for very small time grids with interpolation」、「…save signals … into the fixed time raster」）。

**没有查证的部分**：其他输入在栅格点上怎么取值（保持上一个值还是线性插值），以及游标在两个样本之间读哪个值。Vector 的 KB 文章需要登录，公开 PDF 里没有写，这两点 T4 设计时要实测 CANape 或查用户手册，不要凭印象定。

来源：[CANape Version History（Vector）](https://cdn.vector.com/cms/content/products/canape/Docs/CANape_VersionHistory_EN.pdf)、[AN-IMC-1-037 CANape Advanced Demo Project](https://cdn.vector.com/cms/content/know-how/_application-notes/AN-IMC-1-037_Working_with_the_CANape_Advanced_Demo_Project.pdf)。

对本产品的含义：叠加显示应该走原生路径，不需要公共轴；需要公共栅格的只有运算和导出，那里该像 CANape 一样把「计算栅格 + 对齐方法」做成用户可见的显式选择，而不是报错。

## 4. Task

执行顺序：T1 → T2 → T3 → T4 → T5 → T6。T1–T3 改同一套 loader / 内核 / 游标，串行，一个执行者完成；T4 是独立的新功能，需要先写 Spec。

验证约定沿用 [v2 Plan](2026-12-04-mf4-shared-axis-value-preserving-alignment-plan.md) 的「验证约定」一节：默认只跑 owner + 护栏；每个反例先在未修复代码上红一次；全量只在 T5 合并验收跑一次，两段串行。

### T1 · F1：无可对齐样本的通道改为跳过（高）

1. 红测：`tests/test_shared_axis_alignment.py` 加内核反例（参考 0.2–10 s @1 ms，通道 `[0.0, 10.1]`），断言不抛异常、返回「无落点」；`tests/test_mf4_loader.py` 加真实 MF4 反例（asammdf 写 `fast` + `marker`），断言 `load_mf4` 成功、`marker` 进 `skipped_channels`、提示里有跳过原因。
2. 修内核与 loader：内核返回无落点结果或抛专用异常，由 loader 归入跳过；文案进 `_mf4_alignment_warnings_v2` 的「无法对齐」那一句。
3. 补一条：所有非参考通道都无可对齐样本时，参考通道单独成表，不报错。

Owner：`tests/test_shared_axis_alignment.py` `tests/test_mf4_loader.py`。护栏：`tests/test_startup_import_boundary.py` `tests/test_native_import_boundaries.py` `tests/test_import_transport.py`。

### T2 · F2：容差封顶 + 断档处理（高）

1. 红测（内核）：§2 F2 的 2 s 断档反例，断言 `max_shift_s ≤ K × 中位间隔`，断档内样本的值不出现在断档外的时间点上；斜坡通道在公共轴上的测量点满足 `|value − axis_time| ≤ 容差`（值等于时间，直接断言时移）。
2. 红测（参考选择）：带大断档的快时钟 vs 连续的次快时钟，断言有效覆盖率不足的那个不当选。
3. 实现推荐方案 a + c（§2 F2）。K 是**标定值**：先用 `scripts/probe_mf4_shared_axis_alignment.py` 在本机 36 个 MF4 上测，确认单时钟文件、yaundi、2.W04 的保留率和时移不变差，`5.W04` 的推移链时移下降；结果写进 `docs/analyzer/verify/` 并回写 v2 Spec §4.3 / §4.5 / §2。
4. 回归：原有性质测试（I1–I7、朴素 oracle 逐槽一致）全绿；§9 性能门禁（`2.W04` 增量 ≤ 10%，任一样本 ≤ 200 ms）复测。

Owner：同 T1，另加 `tests/ui/test_measured_point_statistics.py`。

### T3 · F3：补 v2 T5 单游标读数（中）

按 v2 Plan T5 原文执行，不另起一套：共轴单游标读到插值点或端点保持点时，值前加灰色「≈」，tooltip「插值点，非测量值」；读到测量点且 `offset_s ≠ 0` 时 tooltip 带「原始时间 t + Δ」。复用 `CursorDisplayChannel.sample_delta_s` 与原生采样点的「≈」投影。

1. 红测：v2 共轴曲线上，游标落在插值行显示「≈」，落在测量行显示偏移；无来源标记的其他格式读数逐字不变。
2. 回写 v2 Spec 头部状态（已提交 + T5 完成）与 A5 证据。
3. Cocoa 真机截图一张（插值点「≈」+ tooltip），放进 `docs/analyzer/verify/2026-12-04-mf4-shared-axis-v2/`。

Owner：`tests/ui/test_pg_timedomain_canvas.py` 里的游标用例、`tests/ui/test_native_signal_consumers.py`。护栏：`tests/ui/test_pg_canvas_backref_invariants.py` `tests/ui/test_no_lambda_signal_connections.py` `tests/ui/test_import_boundaries.py`。

### T4 · F4：跨时钟运算给出显式的计算栅格（中，先写 Spec）

先写 `docs/analyzer/specs/2026-12-xx-native-cross-clock-derive-spec.md`，再实施。Spec 至少决定：

1. **计算栅格**（对齐 CANape §3）：A 的时钟 / B 的时钟 / 最快输入的时钟（默认）/ 用户填固定步长。不做「并集轴」默认（v2 Spec §2 已否决，理由仍成立）。
2. **对齐方法**：连续量线性插值、状态量/整数保持上一个值；按通道类型给默认值，用户可改。v2 Spec 已有 `显式均匀化必须选择连续量或状态量，不能从整数推断` 的规则，沿用。
3. **段**：已知缺口与时间回退不跨接，结果在缺口处断开。
4. **来源**：派生通道带对齐元数据（栅格、方法、输入时钟），持久化进 `channel_edit_log`；项目 schema 是否需要升级按 CLAUDE.md「按内容升级」规则判断。
5. **UI**：报「跨时钟」时直接在表达式区给出栅格 + 方法两个下拉，而不是只报错。提示文案改成能操作的话。
6. **CANape 未查证的两点**（§3 末尾）实施前在真机 CANape 上实测或查手册，结果写进 Spec。

FRF 非整数倍率的拒绝是否也开放同一套显式对齐，Spec 单列一节决定；本 Task 不默认带上。

### T5 · 合并验收

1. 全量一次，两段串行（先 `--ignore=tests/acquisition_ui`，再单独跑该目录），跑前 `pgrep -fl pytest`，跑前跑后记 `HEAD` 与脏文件范围。夜间三个代码提交至今没有一次权威全量（`b27e3bd5` 自述超时 UNVERIFIED，`efac0be7` 只跑了 focused），这次一并补上。
2. Windows：Lite 构建 + 打开 W04 / yaundi 各一次，确认 `ab754581` 的 reader wheel 安装路径与文件锁恢复。
3. 用 `/update-hints` 同步 T3 / T4 的交互变化。

### T6 · 两条无人认领的既有红（低，可并行）

- `test_import_resource_recheck_is_documented_apart_from_timeout`：`a997b151` 移除了 quickref 的「重新检查后仍可能无法导入」。先确认是有意改文案还是误删：有意就按 spec 改测试，误删就恢复文案。
- `TestDiscreteSettle::test_view_restore_with_cheap_memo_lands_aa_on_the_first_frame`：`176cd5f3` 已红。这是 CLAUDE.md 机械护栏「View 恢复是一个事务」名下的用例，**红了要修代码，不能放宽**。先 `git bisect` 找引入提交，再按 view-switch settlement spec §5 处理。

## 5. 不做

- 不回退 v2：F1、F2 都是边界缺陷，修内核即可；v1 仍可通过 `loader.MF4_SHARED_ALIGNMENT_POLICY` 一行回退，供 A/B 对比。
- 不把原生路径切成默认：仍按原生收尾 Spec 的门禁走。
- 不动 BLF 的同类问题（v2 Spec §11 第 3 条）。
