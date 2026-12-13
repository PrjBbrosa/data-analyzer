---
id: qss-tokenized-rule-coverage
status: active
owners: [codex]
keywords: [qss, token, QComboBox, radius]
paths: [tests/ui_kit/_qss_parse.py, tests/ui_kit/test_combo_corner_radius.py]
checks:
  - "rg -n '\\{\\{CONTROL_' mf4_analyzer/ui_kit/resources/qss/controls/inputs.qss"
tests: [tests/ui_kit/test_combo_corner_radius.py]
---

# QSS 检查要覆盖带模板键的基础规则

Trigger: 新增或修改 QSS 规则解析、样式契约测试时。

Past failure: 局部大括号正则遇到 `{{CONTROL_*}}` 会丢掉整条规则。组合框的特例仍能解析，导致基础圆角从 7px 改成 9px、右侧仍为 6px 时测试全部通过。

Rule: 复用 `tests/ui_kit/_qss_parse.py` 的规则迭代器。明确断言基础选择器存在，并保留一个带模板键、仅基础规则违规的反例。

Verification: 运行 `QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q tests/ui_kit/test_combo_corner_radius.py`。确认反例同时被统一半径和右侧补偿检查拒绝。
