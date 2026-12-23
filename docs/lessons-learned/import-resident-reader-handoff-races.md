---
id: import-resident-reader-handoff-races
status: active
owners: [codex, claude]
keywords: [import, resident, reader, race, windows, os.replace, claim]
paths: [mf4_analyzer/io/resident_reader.py, mf4_analyzer/io/import_process.py, mf4_analyzer/io/import_worker.py]
checks: [rg -n "read_published" mf4_analyzer/io/import_process.py mf4_analyzer/io/import_worker.py]
tests: [tests/test_resident_reader.py]
---

# 进程连续服务多个请求时，交接处有两处一次性进程没有的竞争

Trigger: 让工作进程连续处理多个请求（不再一次一个进程），或修改常驻读取进程的领取、完成判据、更换顺序。

Past failure: 2026-12-23 的连续读取原型在 Mac 上全部通过，到 Windows 上出现两类失败。一是读刚发布的文件被拒：以前父进程等子进程退出后才读 `outcome.json`，现在 `os.replace` 之后几毫秒内就读，子进程读 `request.json` 也一样；Windows 会短暂拒绝访问，而且 `open()` 抛出的错误没有 winerror。子进程若把它当成“还没有请求”跳过，父进程会一直等到超时。二是坏文件之后紧跟好文件：旧进程已经决定退出但还没退出，仍被当成可用而领走，好文件随之失败。

Rule:
- 对端刚用 `os.replace` 发布的文件，两边都用 `read_published` 读：短暂拒绝时重试，有上限，超过就报错。不要为它放宽一次性进程的读取。
- 收到请求却读不出有效内容，必须有明确结局：子进程退出，由父进程看到退出码。不能默默等下一个请求。
- 完成判据是“结果已发布且请求号一致”，进程存活与否不算；没有结果就退出仍是崩溃。
- 更换时先在锁内清掉可用状态，再通知旧进程退出，最后回收。领取和清除用同一把锁。任何没有成功完成的请求都更换进程，不判断“这次失败是否无害”。
- 诊断按请求切分：进程的日志从领取时的位置开始算，崩溃报告写进请求自己的目录，否则会把上一个文件的错误报给下一个。

Verification: 运行 `pytest tests/test_resident_reader.py -q -k "refus or unavailable_before or still_leaving or another_request or diagnostics_of_one"`。这些用例用事件固定先后顺序；Windows 打包版仍要用“坏文件后立即打开好文件”和连续打开多个小文件各测一遍，Mac 上通过不能代替。
