# CAN 日志打开速度 Follow-up Plan

日期：2026-12-10。配套 [Spec](../specs/2026-12-10-can-log-open-speed-spec.md)、
[原 Plan](2026-12-10-can-log-open-speed-plan.md)。状态：Q-A 已定（2026-12-10，选第 3 项）；Q-B 已定（2026-12-10，选 (a)+(b)）。执行中。
评审对象：`c8d2f908..1daa9b61`（含已并入 `main` 的 `e26e0b2a`）。约定同原 Plan §0
（`.venv/Scripts/python.exe`、`QT_QPA_PLATFORM=offscreen PYTHONPATH=.`、必须带 `--basetemp`、
不跑全量、每个 Task 一个提交）。

**正确性复核补充（70461de5）**：下文 F4 / T1 的旧路径对照用于核对提速前后的行为。不同报文同名时，已复现错拼数值和单位；后续验收以独立的原生序列、时间和值为准。参见[复核报告 R3](../reviews/2026-12-10-can-import-correctness-review.md)和[后续优化计划 T4](2026-12-10-can-multi-dbc-compatibility-plan.md)。

## 1. 评审结论

T0a–T5 按计划落地，没有发现对其他格式或其他模块的回归：旧 API（`read_blf_frames` /
`probe_blf_dbc_frames` / `load_blf_frames` / `CanFrameBatch` / `can_frames` 节点）在
`mf4_analyzer tests scripts tools` 下已无引用；聚焦用例 `test_can_columns` /
`test_can_decode` / `test_blf_loader` / `test_asc_can_loader` / `test_import_transport` /
`test_blf_dbc_candidates` / `test_channel_frame` / `test_loader_resource_limits` 共
211 passed、3 failed，3 条失败都是本机既有红（WinError 1314，不能建符号链接）；
`ui/test_blf_open` / `ui/test_asc_can_open` / `ui/test_blf_batch_import` 加
`test_import_process` 中 CAN / 拒绝访问 / 预热相关用例 45 passed、1 skipped。

问题在于**验收没有过线，而且有三处边界会出错**：

| 编号 | 级别 | 问题 | 证据 |
| --- | --- | --- | --- |
| F1 | 阻断 | **A1 在默认预算下结构性不可达**。默认 `max_memory = min(2 GiB, 可用内存/4)`，`max_output = max_memory/2`。L036 解码输出约 734 MiB，需要预算 ≥ 1.47 GiB，即系统空闲内存 ≥ 5.9 GB 才可能打开。Spec D2 只按列数组字节估算，没算解码输出要过传输层。另外列数组被记账两次（各批 `reserve` 一次，`concatenate` 再整份记一次，而预算只增不减），白白多占约 342 MiB | 合并提交说明；`timing.json` 中 L014 `load_can_log` 已占用 429 / 596 MB（72%），本机 `budget_limit` 在 0.60–1.6 GB 之间随空闲内存浮动 |
| F2 | 阻断 | **A2 没过必须线**：L014 冷启动中位数 8.84 s、最慢 8.98 s，必须线是 ≤ 8 s | `timing.json`。一次冷启动拆开：起 3 个子进程约 1.5 s、DBC 解析两次约 1.7 s（探测、解码各一次）、`load_can_log` 写结果加主进程接收约 1.6 s，扫描解析 1.3 s，解码解析 2.2 s |
| F3 | 缺陷 | DBC 报文长度 > `max(64, 最长帧) + 8` 时向量化解码崩溃：帧少时抛 `ValueError: strides is incompatible…`，帧多时抛 `IndexError`（按 internal_error 上报）。旧路径能正常解出 | 实验：`Message(0x100, "M", 128, [8 位信号])` 配 8 字节帧。200 帧时 `IndexError: index 1552 is out of bounds…`，cantools 解出 `{'S': 7}` |
| F4 | 缺陷 | 显示名冲突时回退到 `_decode_blf_with_dbc(list(columns))`：逐帧建元组列表，**不记预算**、**不能取消**，速度约 17 s / 36 MiB。触发条件很常见：多 DBC 打开时两个 DBC 里有同名报文。向量化阶段已经 `reserve` 的字节也不会退回 | 实验：两个 DBC 都定义报文 `M`（ID 不同），走到回退分支，结果正确，但只记了 16000 B 预算；测试里没有覆盖这条分支 |
| F5 | 鲁棒性 | 向量化解码的瞬时内存不在预算内：`_MessageFrames._raw` / `_scaled` 把报文里每个信号的整列数组一直缓存到这个报文解完，`reserve` 只算最终选中的样本。一个 ID 有 200 万帧、60 个信号时，瞬时可达 GB 级 | `can_decode.py:186-258`；L014 解码子进程峰值工作集 616 MB，而预算只记了 429 MB |
| F6 | 鲁棒性 | 取消粒度不够：只在 ID 分组之间检查取消；cantools 逐帧回退（`_decode_message_cantools`）和 F4 的整体回退在循环里都不检查。A9 没有 200 MiB 读数（L014 解码在 6 s 取消点之前就结束了） | `can_decode.py:313-332`；`timing.json` 中 `cancel` 一项 |
| F7 | 鲁棒性 | 对象尺寸字段损坏（极大值）时，读取器把文件余下的全部数据都当尾巴留住、每批重新遍历一次：内存不记预算，耗时 O(n²)。行为和 python-can 一致，但新读取器本可以明确报错 | `can_columns.py` 中 `_walk` 的 `fits`/`stop` 与 `flush` 的 `state["tail"]` |
| F8 | 小 | ① 跨通道重复 ID 每个 ID 一行警告，数量没有上限；② ASC 经 `from_frames` 转列后通道号全为 0，D4 的诊断对 ASC 永远不会触发；③ `_probe_blf_dbc_candidates` / `_validated_blf_dbc_paths` / `_choose_blf_dbc_with_retry` / `_accept_blf_dbc_candidate` / `_resolve_blf_dbc_paths` 的 `summary=` 分支没有调用方（同步版 `resolve_blf_dbc_paths_for_batch` 只剩测试在用，并且在 GUI 进程里整份读文件） | grep |
| F9 | 未完成 | 原 Plan T6 的 2–5 项都还没做：34 个文件 × 3 个 DBC 的 `oracle --compare` 结果（`oracle.json` 只有基线）、Windows 真实窗口走查（A10）、验收记录 `.md`、第二条 lesson、升版本与帮助页。`docs/analyzer/verify/2026-12-10-can-log-open-speed/` 也还没入库 | `git status` |

HEAD `1daa9b61`（探针子进程输出按 UTF-8 解码，`errors="replace"`）本身没有问题。

## 2. 需要用户决定

- **Q-A（F1）：200 MiB 日志怎么在默认预算内打开。** 光修重复记账只能省出约 342 MiB，解码
  输出（每个样本 8 B 值加共享时间）仍然超过输出上限。可选：
  1. **紧凑输出（建议）**：子进程不把信号展开成 float64，而是按信号传原始整数（选最小
     dtype）加 `scale` / `offset`，到 GUI 侧在 `LazyZohFrame` 里按需展开。公式与 cantools
     相同，结果仍逐位一致。传输量约为现在的 1/4–1/8。要动 `_assemble_blf_channels` 和
     `LazyZohFrame`，需要先补一节 Spec。
  2. 只对 CAN 日志放宽输出上限：做法简单，但空闲内存不足时一样失败，治标不治本。
  3. 接受现状：在 Spec §5 把 A1 改成「空闲内存 ≥ 6 GB 时」，并且打开被拒时由 UI 明确说明原因。

  **决定（2026-12-10）：选 3。** Spec §5 的 A1 已改成按空闲内存分档，文末有修订记录。数据形态
  不变；1、2 两项不做。原 T5「紧凑输出」改为下面的「T5 尽早拒绝并说清原因」。T2 去掉重复记账后，
  打开 200 MiB 文件所需的空闲内存会降一些；T2 做完后在验收记录里写实测门槛，不改 Spec 的 6 GB
  这个数。
- **Q-B（F2）：A2 怎么压到 8 s 以下。** 建议做 T4 的 (a)+(b)，预计省 2.5 s 左右；(c) 归属
  Spec §6 的「导入结果传输（Windows）」，不在本 Plan 里做。

  **决定（2026-12-10）：做 (a)+(b)。** T4 在独立 worktree 里与 T3 并行；合回后 T5 再开始，
  因为 T5 的预检也改 `_import_one_steps` 和探测结果。

## 3. Task

### T1 解码边界缺陷（F3、F4、F6）

1. 红测（`tests/test_can_decode.py`）：
   - DBC 报文长度 128 配 8 字节帧，帧数 1 和 200 两种，结果与 `_decode_blf_with_dbc` 逐位一致；
   - 两个 DBC 有同名报文：结果与旧路径一致，并且回退路径的元组列表**在建之前**就记进预算
     （在 `budget_context` 里设一个很小的上限，断言抛 `ImportResourceError`，不建列表）；
   - 回退路径里 `cancel_check` 在第 N 帧返回 True 时，在下一个检查点前抛出 `CanReadCancelled`。
2. 修：
   - `decode_can_columns` 的补齐长度改为 `max(64, 最长帧, db 中最大的 msg.length) + 8`；
   - 回退前先 `reserve(len(columns) × 每帧估算)`，用常量注明出处；`_decode_blf_with_dbc` 与
     `_decode_message_cantools` 每 4096 帧检查一次 `cancel_check`；
   - 最好不整体回退：把冲突的显示名交给旧路径的合并规则，只对冲突的报文走逐帧解码。做不到
     逐位一致就保留整体回退，并在提交说明里写清楚原因。
3. 验证：`tests/test_can_decode.py`、`tests/test_blf_loader.py`、`tests/test_asc_can_loader.py`。

### T2 预算如实反映峰值（F1 的重复记账部分、F5）

1. 红测：
   - `tests/test_can_columns.py`：多批读取时，记账总数等于 `最终 nbytes + 最大的一批`，而不是
     `2 × nbytes`；
   - `tests/test_can_decode.py`：一个 ID 有很多帧、信号很多时，按信号逐个出结果，瞬时数组不再
     累积。用 `tracemalloc` 的峰值断言量级，不断言精确字节数。
2. 修：
   - `read_blf_columns` 先累计各列的总长，预分配目标数组再逐批拷进去，不再
     `concatenate(parts)`；没法预分配的场景只为合并时多出的那部分记账；
   - `_MessageFrames`：去掉 `_scaled` 缓存；`_raw` 只缓存复用器信号；普通信号算完立即释放。
3. 验证：同 T1，另加探针 `peak`：L014 和 L030 的 `budget_reserved` 与 `peak_working_set`
   写进验收记录，两者之差要比现在小。

### T3 读取器与诊断边界（F7、F8）

1. 红测（`tests/test_can_columns.py` 与 `tests/test_blf_loader.py`）：
   - 对象尺寸字段改成 `0x7FFFFFF0`：读取在有限时间内抛 `BlfFormatError`，不会把余下的整个
     文件都留在内存里；
   - 200 个 ID 都跨通道重复：只出 1 行汇总警告（列出前 N 个 ID 和总数）；
   - ASC：多通道日志的通道号能保留下来，D4 诊断能触发（需要确认 `read_asc_outcome` 的帧
     能带上通道；带不上的话，就在 Spec D5 里写明 ASC 不做通道诊断）。
2. 修：
   - `_walk` 里单个对象超过上限就报错。上限取 `max(16 MiB, 当前容器解压后长度 × 4)`；具体值
     先用 X13 的 34 个文件统计最大对象尺寸，再在 docstring 里写明依据；
   - 汇总警告；
   - 删掉没有调用方的 `summary=` 分支；同步版 `resolve_blf_dbc_paths_for_batch` 要么删掉、对应
     测试改测异步版，要么注明「仅供测试，生产路径是 `_async`」。删之前先 grep 一遍确认。
3. 验证：`tests/test_can_columns.py`、`tests/test_blf_loader.py`、`tests/test_asc_can_loader.py`、
   `tests/ui/test_batch_blf_dbc_context.py`（本机已有 10 条既有红，只对照其余 11 条）、护栏
   `tests/ui/test_main_window_state_ownership.py`、`tests/ui/test_no_lambda_signal_connections.py`。

### T4 A2 提速（F2，Q-B 确认后做）

- (a) **扫描时顺带自动探测**：GUI 在扫描前就能算出候选 DBC（`_candidate_blf_dbc_paths`），把
  前 `AUTO_PROBE_LIMIT` 组候选随 `scan_can_log` 一起发给子进程，扫完直接在本进程里探测，并返回
  `{summary, probes}`。用户另选 DBC、不匹配后重选，仍然走 `probe_can_summary`。对话框和候选规则
  不变。可省一次子进程启动和一次 DBC 解析，预计约 1.7 s。
- (b) **DBC 解析缓存**：以「路径 + 大小 + `mtime_ns` + cantools 版本」为键，把 pickle 存到用户
  缓存目录，探测和解码两个子进程共用。缓存损坏或版本不符时重新解析，并记一条 debug 日志。预计
  省约 0.8 s。
- (c) 结果传输：不在本 Plan 里做（Spec §6）。
- 红测：`tests/test_import_process.py` 里，带候选的 `scan_can_log` 往返得到的 probe 与单独调用
  `probe_can_summary` 的结果逐字段相等；`tests/ui/test_blf_open.py` 断言一次自动匹配的打开只发
  2 个 `ImportCall`。
- 验证：`tests/test_import_process.py`（CAN 相关）、`tests/test_import_transport.py`、
  `tests/ui/test_blf_open.py`、`tests/ui/test_asc_can_open.py`、`tests/ui/test_import_coordinator.py`、
  `tests/test_startup_import_boundary.py`（本机既有 segfault，单独对照）。

### T5 尽早拒绝并说清原因（F1，Q-A 已选 3）

现状：L036 要等扫描、探测、读第二遍都跑完，才在解码阶段被拒。提示是通用的
`导入资源超过预算：CAN decoded signals，请求 …，上限 …`（`import_limits.py:228`），用户看不出
这是空闲内存不够，也不知道要怎么做。

1. **预估**：`probe_can_summary` 的子进程里已经有 DBC 和摘要里的全量 ID 直方图，新增一个字段
   `estimated_decoded_bytes`，计算方式是 `Σ 命中 ID 的帧数 × 该报文的信号数 × 16 B`，再加上列数组
   字节（`column_bytes`）。复用报文的信号数取上界，会多估一些。这个值只作预检用，不参与
   `is_match` / `strength` 的判定，所以 A7「探测等价」仍然只比原有字段。
2. **预检**：GUI 在 DBC 选定之后、发 `load_can_log` 之前，拿这个预估值和当前的
   `default_import_limits()` 比较，检查内存预算和输出上限两项。超出时**不发解码请求**，弹出明确
   提示：
   「这份 CAN 日志按所选 DBC 解码后约 X MiB，按当前空闲内存，单次导入最多 Y MiB。关闭其他程序、
   空闲内存达到约 Z GB 后再打开即可。也可以换成只含所需报文的 DBC。」
   Z 按 `预估值 × 2 × 4` 反推（输出上限是预算的一半，预算是空闲内存的 1/4）。预检只是提示，
   **不替代**子进程里的真实记账：预检放行但实际超预算的，照旧由 `ImportResourceError` 拒绝。
3. **兜底提示**：解码阶段如果仍然被 `CAN decoded signals` / `CAN retained frames` /
   `output_transfer` 拒绝，CAN 日志的错误对话框沿用第 2 项的说法，并在详情里保留原始的
   requested / limit。只改 CAN 这几个标签的展示，不动其他格式的文案。
4. 红测：
   - `tests/test_blf_loader.py`：合成摘要加 DBC，预估值等于手算值；预估值不改变 `BlfDbcProbe`
     原有的各字段；
   - `tests/ui/test_blf_open.py`：把 `default_import_limits` monkeypatch 成很小的上限后打开一个合成
     BLF，断言不发 `load_can_log`，提示里有「约 … MiB」「空闲内存」，没有英文标签；
   - `tests/ui/test_import_diagnostics.py`（或 CAN 错误展示的 owner 用例）：解码阶段的
     `ImportResourceError(label="CAN decoded signals")` 显示成第 3 项的说法，详情里有原始数字。
5. 验证：上面三个文件，再加 `tests/test_import_process.py`（CAN 相关）、
   `tests/ui/test_asc_can_open.py`、护栏 `tests/ui/test_main_window_state_ownership.py`、
   `tests/ui/test_no_lambda_signal_connections.py`。T6 真实窗口走查时，在空闲内存不足的状态下打开
   L036 一次，记录提示文字和从选中文件到弹出提示用了多少秒。

### T6 补完原 Plan 的 T6（F9）

按原 Plan T6 第 1–5 项执行：

1. 四档文件的数字，包括 200 MiB 的取消读数；
2. 34 个文件 × 3 个 DBC 的 `oracle --compare`；
3. 源码运行和 Lite 冻结包各在真实窗口里走一遍；
4. 写 `docs/analyzer/verify/2026-12-10-can-log-open-speed.md`，每项标 PASS / FAIL / UNVERIFIED；
5. 写 lesson「CAN 日志别用逐帧 Python 对象」；升版本（版本号由用户定）、更新帮助页。

把 `docs/analyzer/verify/2026-12-10-can-log-open-speed/` 与验收记录一起提交。**A1、A2 过线之前
不升版本、不发版**。

### T7 解码子进程预热（A2 剩余差距，2026-12-10 用户已同意）

**为什么**：T4 之后 L014 冷启动最慢一次仍有 8.18–8.38 s。现在的候命子进程只有一个
（`MdfImportPrewarm`）：窗口空闲时它预载 asammdf，接受全部方法，所以 CAN 打开时由
`scan_can_log` 认领。认领之后，协调器在**整个请求结束前**都不会再预热（`_start_prewarm`
要求 `not busy`），于是 `load_can_log` 总是冷启动：起进程、`import cantools`（0.42 s，其中经
`cantools.tester` 带进 python-can 0.23 s）、numpy / pandas 传输层导入、运行时初始化，比候命
子进程慢约 0.8 s。

**设计**：

1. `MdfImportPrewarm.start(preload_can=True)`：子进程先 `_skip_python_can_mf4_writer()`，再预载
   `loader` / `blf_format` / `can_columns` / `can_decode` / `cantools`，不碰 asammdf。`ready.json`
   的方法表只含 CAN 日志方法，MDF 等请求不会被它接下。预载失败（例如没装 cantools）时子进程
   不发 `ready.json`，按现有的「预热失败」记 warning，请求回退冷启动。
2. 协调器另持一个 CAN 解码候命槽（`_can_decode_prewarm`，与 `_prewarm` 同由
   `enable_prewarm` 创建，同样跳过 offscreen 与非默认 broker）。`scan_can_log` /
   `probe_can_summary` 开始时武装它（窗口可见、未关闭、不在项目恢复中；已在跑就不重复起），
   让它在扫描、自动探测和用户选 DBC 的同时完成预热；只有 `load_can_log` 拿它。最多比现在多一个
   候命子进程。
3. 解码槽认领时可以**等一个正在预热的子进程就绪**（上限见代码常量，期间每 25 ms 查一次取消）：
   它预载的都是解码子进程本来就要导入的东西，等它不会比另起一个冷进程慢。超过上限、子进程
   死掉、被丢弃或取消时，返回 None，照旧冷启动。MDF 候命槽不等待，行为不变。
4. 回收：请求结束（成功、失败、取消、用户取消 DBC 对话框）时丢弃；`cancel` /
   `invalidate_session`、窗口隐藏（`release_idle_reader`）丢弃；关窗 `shutdown` 关闭，协调器在
   预热线程退出前保持 `busy`，与现有槽一样不留孤儿进程。

**红测**：

- `tests/test_import_process.py`：CAN 预载的候命子进程接下 `scan_can_log` 与 `load_can_log`，
  结果与冷子进程逐位一致，不接 MDF / CSV 方法，用完不留任务目录；认领时等正在预热的子进程；
  候命子进程死掉或预热失败时回退冷启动；等待期间取消能及时返回；`warmup.json` 两个预载同时为
  真时拒绝。
- `tests/ui/test_import_coordinator.py`：CAN 打开时扫描开始即武装解码槽，`load_can_log` 拿到的是
  解码槽、扫描拿到的是原槽；非 CAN 请求不武装；取消 DBC 对话框、取消、隐藏、关窗都丢弃或关闭；
  项目恢复不用它。另有一条真实子进程用例：扫描冷启动，解码由 `warmup.json` 子进程完成，全部回收。

**验证**：上面两个文件，加 `tests/ui/test_blf_open.py`、`tests/ui/test_asc_can_open.py`、
`tests/ui/test_mf4_import_flow.py`、`tests/ui/test_load_progress_and_heavy_confirm.py`、护栏
`tests/ui/test_main_window_state_ownership.py`、`tests/ui/test_no_lambda_signal_connections.py`、
`tests/ui/test_import_boundaries.py`、`tests/test_startup_import_boundary.py`、
`tests/test_native_import_boundaries.py`。

**测量**：`scripts/probe_can_log_open.py timing` 对 L014 与 L031 各模式 5 次，改前改后各一轮，输出
写到会话临时目录，不覆盖 `docs/analyzer/verify/`。探针原来的 `cold` 模式把预热整个关掉，T7 对它
没有作用；新增 `early` 模式（预热开着，但窗口一显示就打开、候命子进程还没就绪，扫描冷启动），
`warm` 模式即「窗口空闲后第一次打开」。

## 执行顺序

T1 → T2 已完成（`46c84af9`、`f0293fd0`）。T3 与 T4 并行（T4 在独立 worktree），两者合回后做 T5，
T6 最后做。

## 执行记录（2026-12-10）

| Task | 提交 | 结果 |
| --- | --- | --- |
| T1 | `46c84af9` | F3 修复；同名冲突只让冲突报文走逐帧合并，先记预算，可取消；整体回退已删 |
| T2 | `f0293fd0` | 列数组只记一次账；按信号逐个解码。L036 扫描记账 717 → 361 MB；L014 解码峰值 617 → 317 MB |
| T3 | `efe2768c`、`46a85331` | 对象尺寸上限 `max(16 MiB, 4 × 最大容器)`（34 个样本最大对象 2,048 B）；跨通道警告一行；扫描分块统计，L036 扫描峰值 609 → 474 MB；ASC 保留通道号；删除同步链的 `summary=` 分支 |
| T4 | `5daebb39`、`5aaa15b2` | 扫描子进程内自动探测；DBC 解析缓存。L014 冷启动 9.23 / 9.61 → 7.92 / 8.18 s（中位 / 最慢），预热 7.42 / 7.59 s。缓存几乎没有收益：SBW 解析只要 11 ms，原先算作解析的 0.85 s 实际是 `import cantools` 加子进程启动 |
| T5 | `02d6af54`、`bffc2b76`、`ec593121` | 解码按不同时间数组记账；探测结果带解码大小预估；放不下时扫描后即拒绝，并给出中文原因；测试不再写本机真实 DBC 缓存。L036 实测需要预算 1,468 MiB，约等于空闲内存 5.73 GiB，在 2 GiB 上限内 |

| T7 | 见下方 T7 提交 | 解码子进程预热。在本机交替跑改前（`b4587775`）与改后，每种模式 5 次，单位为秒，记作中位 / 最慢：<br>· L014 `early`：7.97 / 8.36 → 6.63 / 7.78<br>· L014 `warm`：7.18 / 7.66 → 6.15 / 6.43<br>· L031 `early`：3.36 / 4.12 → 2.42 / 2.71<br>· L031 `warm`：3.21 / 3.70 → 1.84 / 1.93<br>`cold` 模式两边都没有候命子进程，T7 对它不起作用，所以那一组的差别是波动，不算 T7 的收益。原始读数在会话临时目录 `t7-measure/ab-summary.json`，未入库 |

| T6 | `57961d02` 及验收记录提交 | 2026-12-11 在原 Windows 性能机、`main` @ `03b683d4` 上补完第 1–4 项，见[验收记录](../verify/2026-12-10-can-log-open-speed.md)。A1、A2 过线（L014 cold 3.69 / 3.88 s，达目标线；L036 三种模式中位 13.2–13.9 s），A3、A4、A7 34 个文件全部一致，A10 源码与 Lite 冻结包走查通过。A9 解码阶段取消原为 0.95–2.03 s（只在报文之间查取消），改为逐信号查取消后 0.06–0.31 s（`57961d02`）。第 5 项写了 lesson `can-log-no-per-frame-python-objects`；用户决定不升版本，改动写进 v8.5.1 帮助页 |

**A2 现状**：真实窗口里预热是开着的，所以第一次打开文件对应 `early` 或 `warm`。T7 之后这两种模式最慢一次分别是 7.78 s 和 6.43 s，都在必须线（≤ 8 s）以内，但离目标线（≤ 4 s）还远。同一份代码在不同时段测，差别可以到 1–2 s（T4 测得 8.18 s 时，同机还有 T3 在跑测试），最终读数要在 T6 里、机器空闲时用真实窗口再测一次。（2026-12-11 补记：T6 已完成，读数见上表 T6 行与验收记录，L014 冷启动 3.69 / 3.88 s 达目标线。）
