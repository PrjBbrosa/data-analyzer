---
id: inspector-spinbox-draft-and-projection
status: active
owners: [codex]
keywords: [Inspector, spinbox, keyboardTracking, 色阶, 回填]
paths: [mf4_analyzer/ui/inspector_sections/_helpers.py, mf4_analyzer/ui/inspector_sections/axis_card.py]
checks: [编辑草稿和画布提交边界]
tests: [tests/ui/test_axis_keyboard_integration.py, tests/ui/test_heatmap_color_projection.py]
---

# 数值编辑要验证主窗口逐键回填

Trigger: 数字控件触发重绘且绘制结果会写回输入框。

Past failure: 手动色阶从 0.12 改到 0.05，首个 0 被拒后旧值回填，最终提交 0.0512。仅测控件或 setValue 会漏掉这条路径。

Rule: 键盘草稿在提交前留在控件里。同一目标重复 setValue 也会清空草稿。切换目标须刷新，短显示不能覆盖精确请求。

Verification: 用真实有结果的 MainWindow 逐键退格、重输、回车和失焦，比较编辑文本、View、色条、切页和重开结果。运行上列测试。
