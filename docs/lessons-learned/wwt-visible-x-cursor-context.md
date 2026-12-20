---
id: wwt-visible-x-cursor-context
status: active
owners: [codex]
keywords: [WWT, Zeit, 游标, Pin, 横轴, subplot]
paths: [mf4_analyzer/ui/time_curve_bindings.py, mf4_analyzer/ui/time_plot_data.py, mf4_analyzer/ui/pg_canvas/cursor.py]
checks: [scripts/probe_time_plot.py]
tests: [tests/ui/test_wwt_initial_view_contract.py, tests/ui/test_time_plot_data.py]
---

# WWT 游标和固定读数按可见曲线的 X 记录取单位

Trigger: 调整 WWT 绑定、曲线显隐、子图行组装或游标取值时。

Past failure: 物理横轴页面也保存为 time，游标把力矩差显示成秒和频率。混合子图按普通通道槽位绘制时还漏掉了记录行。

Rule: 沿用已应用的通道 X。其余页面用成功且可见的记录和普通行共同判断，依据 zeit_record_indices 区分时间。记录单位冲突时保留数值，混合轴逐行采样。Pin 重开须重新取得单位。

Verification: 运行上列测试，核对双游标、固定框和重开页面的数值与单位。分别检查子图、叠加、并排和隐藏后重显。探针的场景差异和轴告警要分开判读。
