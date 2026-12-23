---
id: view-deferred-follow-bound-to-origin
status: active
owners: [codex, claude]
keywords: [singleShot, QTimer, 0 ms, follow, View switch, range_filter, 指定范围, xrange_moving]
paths:
  - mf4_analyzer/ui/main_window/time_overview_coordinator.py
  - mf4_analyzer/ui/main_window/_view_mixin.py
checks:
  - grep -n "_follow_for" mf4_analyzer/ui/main_window/time_overview_coordinator.py
tests:
  - tests/ui/test_time_overview_linkage.py
  - tests/ui/test_view_switch_integration.py
---

# 延后执行的“跟随图面”要绑定发起它的 View

Trigger: 用 0 ms 计时器合并图面移动，再把可见范围写进参数栏、View 或缩略条。

Past failure: 2026-12-23，全程缩略条用 0 ms 计时器让“开始/结束”跟随图面。图面刚移动就切换 View 时，
恢复期间的 `_applying_view` 守卫已经放下，计时器才触发，把新 View 保存的指定范围 0.10–0.90
改写成它的可见范围 0.20–0.62。守卫只挡住恢复期间发出的请求，挡不住恢复之前就排队的请求。

Rule: 排队时记下来源（画布 + view_id），执行时核对，对不上就丢弃。不要只在排队时检查
`_applying_view`，也不要在执行时读“当前焦点画布”当作来源。

Verification: `pytest tests/ui/test_time_overview_linkage.py -k pending_follow` 和
`pytest tests/ui/test_view_switch_integration.py -k screen_snapshot_state`。
