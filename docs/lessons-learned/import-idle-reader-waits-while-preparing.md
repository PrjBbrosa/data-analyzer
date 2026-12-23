---
id: import-idle-reader-waits-while-preparing
status: active
owners: [codex, claude]
keywords: [import, prewarm, idle, claim, windows, latency]
paths: [mf4_analyzer/io/import_process.py, mf4_analyzer/ui/main_window/import_coordinator.py]
checks: [rg -n "claim_wait_seconds=IDLE_READER_CLAIM_WAIT_SECONDS" mf4_analyzer/ui/main_window/import_coordinator.py]
tests: [tests/test_import_process.py, tests/ui/test_import_coordinator.py]
---

# 候命资源没赶上就丢弃，慢机器上等于没有候命

Trigger: 新增或修改候命进程、预热线程、预加载缓存这类“提前准备、用时领取”的资源，或收到“Mac 很快、Windows 不快”的打开速度反馈。

Past failure: 主窗口的候命读取进程在松手时若还没准备好，`claim()` 会丢弃它，再从头启动一个。准备在 Mac 上约 0.33 秒，常常赶得上；Windows 上约 0.85 秒，快速拖入时常常赶不上，已经付出的准备时间全部作废。后来加的 CAN 解码候命进程已经会等，主窗口那个却没有同步改，用例把“没准备好就丢弃”当成既定行为，窗口层只测了“已准备好”的情形，所以在开发机上看不出来。

Rule:
- 领取时资源正在准备且能处理该请求，就有上限地等它，不要丢弃后重来。等待只放在工作线程，取消、释放、关窗都要能及时结束等待。
- 只等还可能就绪的资源。准备失败或闲置到期、正在回收的，要在开始回收之前就宣布不再准备，否则等待方会白等整个回收过程。
- 同一种候命资源有多个实例时，一个实例改了领取规则，要核对其他实例。
- 等待不是任何时候都更快：候命进程若在加载本次请求用不到的库，刚开始准备就领取会略慢（Mac 上首次打开 CSV 约慢 0.1 秒）。改准备内容或顺序时要量“刚开始就领取”这一档。
- 用例必须覆盖“准备途中领取”，并用事件固定先后顺序，不靠本机的准备速度。

Verification: 运行 `pytest tests/test_import_process.py tests/ui/test_import_coordinator.py -q -k "during_preparation or ends_at_once or being_reaped"`。实测时在准备开始后约 0.12 秒提交，核对 `TRACELAB_IMPORT_TIMINGS=1` 日志中的 `warm=True`；Windows 打包版要单独测，Mac 读数不能代替。
