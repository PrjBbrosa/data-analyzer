---
id: analysis-cancel-follows-displayed-run
status: active
owners: [codex]
keywords: [frf, progress, cancellation, queue, pane]
paths: [mf4_analyzer/ui/main_window/_frf_mixin.py, mf4_analyzer/ui/main_window/frf_coordinator.py]
checks: []
tests: [tests/ui/test_frf_multichannel.py, tests/ui/test_frf_coordinator.py, tests/ui/test_heatmap_run_lifecycle.py]
---

# 共享取消按钮只作用于按下时显示的任务

Trigger: 多窗格共用进度条、切换取消目标或作废一组排队任务。

Past failure: 只测协调器漏掉了频响按钮没有接线。接线后，按住取消时第一组失效，松手会把下一窗格整组撤掉。

Rule: 以显示中的运行身份绑定进度和取消。更换运行时解除旧按压。作废先撤销上下文，再按批次取消，以免同步结算发出用户取消反馈。

Verification: 真实按钮按下和松开之间使第一组失效，验证第二组完整运行。另测首项完成后取消、重试、导入抢占、关闭工程后进度和迟到结果。
