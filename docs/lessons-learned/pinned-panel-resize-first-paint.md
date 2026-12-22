---
id: pinned-panel-resize-first-paint
status: active
owners: [codex]
keywords: [pinned, cursor, resize, anchor, first-paint]
paths: [mf4_analyzer/ui/chart_stack/cursor_pill.py, mf4_analyzer/ui/chart_stack/pinning/presentation.py]
checks: [git diff --check]
tests: [tests/ui/test_pinned_cursor_geometry.py, tests/ui/test_cursor_placement_stability.py]
---

# 主窗缩放时检查固定面板的首帧和中途位移

Trigger: 修改固定游标面板定位、可用区域或异步重排，或排查主窗边框拖动时的面板抖动。

Past failure: 高度变化会使自动位置失效并按底部标签重新选位。Win11 虚拟机 200% 下只拖下边框，P1 标题横跳 176 个物理像素。手动面板则先画旧位置，再经过一次偏移才回到保存的锚点。

Rule: 排版不套用实时游标的右上角位置。仍容得下且没有遮挡时沿用窗格内位置，手动锚点在首次绘制前更新。内容重排后再核对大小、边界和连线。

Verification: 运行 test_pinned_cursor_geometry.py 中的 test_border_resize_keeps_fitting_pin_cards_in_place 和 test_manual_pin_uses_new_anchor_on_first_resize_paint。记录连续 Move 与 Paint，实拖时分别核对固定边和移动边的屏幕字形。
