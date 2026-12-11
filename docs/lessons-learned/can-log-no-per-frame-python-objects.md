---
id: can-log-no-per-frame-python-objects
status: active
owners: [codex, claude]
keywords: [BLF, CANoe ASC, CAN, python-can, cantools, per-frame, columnar, numpy, import budget, frame list, cross-process]
paths: [mf4_analyzer/io/can_columns.py, mf4_analyzer/io/can_decode.py, mf4_analyzer/io/blf_format.py, mf4_analyzer/io/asc_can_format.py, mf4_analyzer/io/loader.py]
checks:
  - "grep -n 'BLFReader(\\|^import can$\\|^from can ' mf4_analyzer/io/can_columns.py mf4_analyzer/io/can_decode.py  # expect no output"
  - "grep -n 'def read_blf_columns\\|class CanFrameColumns' mf4_analyzer/io/can_columns.py"
tests:
  - "tests/test_can_columns.py"
  - "tests/test_can_decode.py"
  - "tests/test_blf_loader.py"
---

# CAN 日志别用逐帧 Python 对象

Trigger: 改 BLF / CANoe ASC 的读帧、DBC 探测或解码，或者新增一条「把帧交给另一个进程 /
另一个阶段」的路径；评审中看到 `for msg in reader:`、`(t, id, bytes)` 元组列表、
逐帧 `msg.decode` 时加载本条。

Past failure: 2026-12-10 之前，GUI 打开 BLF 是 python-can `BLFReader` 逐帧生成
`Message`，转成元组列表后整份跨进程传 3 次（读回、每个候选 DBC 探测、解码），再由
cantools 逐帧 `decode`。36.6 MiB 的 L014（172 万帧）要 40 s 以上：读帧 9–11 s、
每次跨进程 3.6 s、逐帧解码 17.6 s。元组每帧按 `192 + len(data)` 字节记账，200 MiB 的
L036（874 万帧）在读帧 66.6 s 后被预算拒绝——X13 的 34 个样本里 25 个是这个尺寸，
也就是多数真实文件「等一分多钟后打不开」
（`docs/analyzer/specs/2026-12-10-can-log-open-speed-spec.md` §1）。

Rule:
- 帧一律以列式数组表示（`can_columns.CanFrameColumns`：时间、通道、ID、扩展位、长度、
  拼接数据 + 偏移），按容器批量解析、numpy 取字段；不为每帧建 Python 对象，约 41 B/帧。
- 解码按帧键分组、每个信号整列做位运算 / 符号扩展 / 缩放；cantools 只负责解析 DBC 语法，
  以及向量化覆盖不了的少数报文（如超过 64 位的信号）的回退，回退循环同样要查取消、先记账。
- 整列运算让「一步」变长：200 MiB 日志的一个报文约 200 万帧、解一组约 1 s。取消检查要下沉到
  逐信号（`_decode_message_vectorised`），只在报文之间查会撞上 2 s 取消宽限被强杀
  （2026-12-11 实测 2.03 s，改后 ≤ 0.31 s）。
- 帧不跨进程：扫描子进程只回传摘要（ID 直方图 + 抽样帧）供探测，解码子进程自己重读文件。
- 时间戳用 `ts / 1e5 + start` 这类单次正确舍入，才能与 python-can 的
  `Decimal` 路径逐位一致；改读帧后用 oracle 逐位比对，不要只比条数。

Verification:
- `scripts/probe_can_log_open.py compare` 对 X13 全部 34 个 BLF 比对帧级与解码结果，
  `issues` 必须全部为空。
- `scripts/probe_can_log_open.py timing --only L014`：2026-12-11 Windows 性能机冷启动
  3.69 s（中位）；明显变慢时先查是否有人把逐帧路径接回来。
- 上方 checks 的第一条 grep 应无输出：`can_columns.py` / `can_decode.py` 不实例化
  python-can 的读取器。逐帧 cantools 只允许留在 `_decode_message_cantools` 这条回退里。
