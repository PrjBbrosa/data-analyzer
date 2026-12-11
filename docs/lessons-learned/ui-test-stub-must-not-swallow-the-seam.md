---
id: ui-test-stub-must-not-swallow-the-seam
status: active
owners: [codex, claude]
keywords: [test stub, seam, monkeypatch, dialog, numpy, truth value]
paths: [tests/_helpers/dbc_choice.py, mf4_analyzer/ui/main_window/_project_io_mixin.py]
checks:
  - "grep -n '_dbc_log_facts' tests/_helpers/dbc_choice.py"
tests: [tests/ui/test_dbc_choice_dialog.py]
---

# 测试替身不能吞掉缝里的真实计算

Trigger: 为模态对话框、文件选择器等交互写测试替身（monkeypatch 掉一个 `_choose_*` / `_prompt_*` 方法），
或新增一个「构造对话框 + exec_」的缝方法。

Past failure: 2026-12-12，DBC 选择对话框上线后，所有走到对话框的真实 CAN 日志都弹
「The truth value of an array with more than one element is ambiguous」。缝方法
`_choose_dbc_for_log` 在构造对话框前用 `getattr(summary, "id_values", ()) or ()` 计算头部统计，
而 `CanScanSummary.id_values` 是 numpy 数组。`stub_dbc_dialog` 整个替换了这个方法，
上百条流程测试从没执行过这一行，测试全绿，真实窗口第一次打开就崩。

Rule:
- 缝方法里除了「显示并等待用户」之外的计算（从扫描摘要、探测结果里取数），抽成独立方法；
  替身照常调用这些方法，只替掉 `exec_` 这一步。
- 每个这样的缝至少有一条测试走真实方法：patch 掉对话框的 `exec_`，用真实扫描结果驱动。
- 对可能是 numpy 数组的值不要用 `or` / `if x:` 判空，用 `is None` 和 `len()` / `.size`。

Verification:
- `.venv/bin/python -m pytest tests/ui/test_dbc_choice_dialog.py -q -k real_dialog_seam`
- `grep -n '_dbc_log_facts' tests/_helpers/dbc_choice.py`
