---
id: test-global-sleep-patch-catches-daemon-threads
status: active
owners: [codex, claude]
keywords: [monkeypatch, time.sleep, daemon thread, flake, run_test_gate, full suite, 抖动]
paths: [tests/test_extension_transaction.py, scripts/run_test_gate.py]
checks:
  - "grep -rnE \"setattr\\(time, ['\\\"]sleep\" tests"
tests:
  - ".venv/bin/python -m pytest tests/test_extension_transaction.py tests/test_run_test_gate.py -q -k 'contention or stack_watcher'"
---

# 别全局 patch `time.sleep`：同进程的轮询线程会刷进你的 spy

Trigger: 用例要数「重试之间停了几次」而 monkeypatch `time.sleep`；或某条用例只在
`run_test_gate.py --full-suite` 里偶发红、单跑和裸 pytest 都绿，spy 里出现大量相同的小数值。

Past failure: `test_store_publish_retries_only_bounded_windows_contention` 用
`monkeypatch.setattr(time, 'sleep', pauses.append)` 计数重试停顿。`run_test_gate.py`
注入的 pytest 插件里有个守护线程（栈转储 watcher）每 0.05 s `time.sleep` 轮询一次；
patch 之后它不再睡、原地空转，把 `pauses` 刷到 1895 条（`assert 1895 == 1`）。两次全量命中的
参数不同，裸 pytest 和单跑永远不复现，12-06 分诊时一度被当成「某条用例泄漏的后台线程」去找。

Rule: 只 patch 被测模块自己的 `time` 引用（`monkeypatch.setattr(module, 'time', proxy)`，
proxy 只换 `sleep`，其余转发真 `time`），不 patch 进程全局的 `time.sleep`。
测试基础设施里的常驻轮询线程用 `threading.Event().wait(t)` 代替 `time.sleep(t)`，
不受用例 patch 影响。找「被谁刷了」时，先看 gate/pytest 插件这类**只在门禁下存在**的线程。

Verification: `tests/test_run_test_gate.py::test_injected_stack_watcher_ignores_patched_time_sleep`
钉住 watcher 不调用 `time.sleep(`；加一个 `time.sleep(0.05)` 轮询守护线程插件跑
`-k contention`，旧写法确定性红、新写法绿（12-06 实测）。
`grep -rnE "setattr\(time, ['\"]sleep" tests` 新增命中要逐条确认是否有并发线程。
