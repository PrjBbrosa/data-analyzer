---
id: qss-local-overlay-forks-theme-state
status: active
owners: [codex, claude]
keywords: [qss, theme, setStyleSheet, pressed, motion, batch]
paths: [mf4_analyzer/ui/drawers/batch/method_buttons.py, mf4_analyzer/ui_kit/resources/qss/batch/methods.qss, mf4_analyzer/ui_kit/themes/]
checks:
  - "rg -A14 '^_MOTION_PILL_HOST_QSS = ' mf4_analyzer/ui/drawers/batch/method_buttons.py | rg '#[0-9a-fA-F]{6}'  # 期望无输出"
tests: [tests/ui/test_batch_header_render.py]
---

# 局部 QSS 叠层不能重写主题已管的状态

Trigger: 给控件或容器调用 `setStyleSheet` 加局部叠层（动画、手绘、选中板），而同一状态在应用级 QSS 里已经由主题键取色时。

Past failure: Batch 方法栏开启动画时，`MethodButtonGroup` 装一段局部 QSS 隐藏静态选中底色，并顺手写死 `:checked:pressed { background-color: #0f4ea9; }`。主题里早有 `BATCH_METHOD_PRESSED`。把它改成紫色后，未选中按下和关动画路径都变紫，唯独「动画开 + 已选中按下」仍是蓝色。全部样式测试照过，因为默认主题下两边恰好同色。

Rule: 控件自己的样式表**不看特异性**，总是压过应用级样式表。局部叠层只写它真正接管的状态，用 `:!pressed` 之类的否定伪状态把其余状态让回应用级规则；不要在叠层里复制主题色。需要新颜色就加主题键，再由 QSS 占位符或 Python 从同一主题读取。验收时换一组替代色，逐一检查叠层开关 × 选中与否 × 按下与否，不能只看默认主题。

Verification: `TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest tests/ui/test_batch_header_render.py -q`（含替代色四格用例）；上面的 `rg` 在局部叠层常量里不应命中任何六位色值（文件里其余手绘固定色是另一类，已在计划 §6 登记）；视觉改动另在 Cocoa 上用替代色重拍，对比修复前截图，确认默认主题逐字节不变、只有原错格变化。
