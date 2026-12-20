---
id: cursor-record-identity
status: active
owners: [codex]
keywords: [computed, native_query, cursor, time_shift, custom_x, measured_rows]
paths: [mf4_analyzer/ui/pg_canvas/cursor.py, mf4_analyzer/ui/time_curve_bindings.py]
checks: []
tests: [tests/ui/test_time_plot_sample_truth.py, tests/ui/test_custom_x_cursor_contract.py]
---

# 计算曲线读数与折返统计保留采集记录身份

Trigger: 改动计算曲线、时间平移、原生游标或自定义 X 分支统计。

Past failure: 计算后平移保留了 computed 标记，却跳过记录有效性查询，在缺口显示了邻点值。按实测掩码统计时，两段轨迹又把同一折返点算了两次。

Rule: 对带原生查询的计算曲线，先按选区、采集分段和有效性取值，再决定计算标记与圆环。短路径合并统计按原始行号排除共享端点，独立升降分支保留各自端点。

Verification: 用上述两组离屏测试核对缺口、选区边缘、重复时间、折返点和等值异行。同步检查单游标、双游标和 Pin。
