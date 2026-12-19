---
id: frf-overlay-physical-cursor-anchors
status: active
owners: [codex]
keywords: [FRF, cursor, overlay, focus, 频响, 频点]
paths: [mf4_analyzer/ui/pg_canvas/frf_canvas.py, mf4_analyzer/ui/frf_overlay_model.py]
checks: [git diff --check]
tests: [tests/ui/test_frf_overlay.py, tests/ui/test_frf_cursor_layout.py]
---

# 频响切换输出保留原始频率落点

Trigger: 修改多输出频响游标、显隐、焦点、读数及固定取值。

Past failure: 29 Hz 切到粗网格后显示 27.75 Hz，切回却变成 28 Hz。幅值缺测还会让有效的相干性 0.7 消失。

Rule: 每一侧只在用户放置时写入原始 Hz。切换输出从原始 Hz 重新吸附，其他对从该次参考频率查各自网格。逐项处理缺测，越界时不固定到端点。圆圈和读数共享同一次取值。

Verification: 在 tests/ui/test_frf_overlay.py 验证往返切换、仅 A 时换输出、部分缺测、越界固定与逐对差值。
