---
id: qt5-checked-font-and-geometry
status: active
owners: [codex]
keywords: [QSS, font-weight, checked, 字重, 选中底板]
paths: [mf4_analyzer/ui/chart_stack/cards.py, mf4_analyzer/ui_kit/resources/qss/charts/toolbar_choices.qss]
checks: ["pytest tests/ui/test_chart_toolbar_groups.py tests/ui/test_chart_stack.py -k 'choice or group'"]
tests: [tests/ui/test_chart_toolbar_groups.py, tests/ui/test_chart_stack.py]
---

# Qt 5 选中态要核对实际字重和相邻按钮位置

Trigger: 分段按钮选中后加粗，或为工具栏添加分组背景。

Past failure: 仅写 :checked 时按钮切换后实际字重仍为 50。独立的分组背景控件还会挡住选中底板。

Rule: 用实际 font().weight() 验证。Qt 5 中 400 和 600 对应 50 和 75。必要时用 checked 属性选择器，在状态提交时刷新新旧按钮的样式，并按粗体预留宽度。分组背景由父控件绘制，避免盖住选中底板。

Verification: 用 test_chart_choices_reserve_bold_width_before_selection 检查逐项切换的字重和几何，用 test_choice_width_is_stable_and_cursor_plate_above_group 核对底板像素。
