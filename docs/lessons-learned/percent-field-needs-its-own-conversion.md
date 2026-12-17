---
id: percent-field-needs-its-own-conversion
status: active
owners: [codex, claude]
keywords: [overlap, avg_overlap, percent, fraction, normalize]
paths:
  - mf4_analyzer/signal/analysis_defaults.py
  - mf4_analyzer/batch_compute.py
  - mf4_analyzer/ui/main_window/_fft_mixin.py
  - mf4_analyzer/ui/drawers/batch/method_buttons.py
checks:
  - grep -rn "normalize_overlap_fraction" mf4_analyzer --include=*.py
tests:
  - tests/ui/test_fft_short_signal_feedback.py
  - tests/test_guideline_hardening_task9_defaults.py
---

# 整数百分数字段不能靠「大于 1」猜单位

Trigger: 新增或修改百分数输入框，或让百分数和比例共用一个换算函数。

Past failure: FFT 平均重叠率保存整数百分数，换算函数把大于 1 的值才当百分数。输入 1% 被当成 100%，再限制到 95%，段数和幅值都变了。只测默认值 50 和 75 发现不了。

Rule: `avg_overlap` 一律用 `average_overlap_fraction()`，1 表示 1%，小于 1 才是旧配方的比例。`overlap` 存的是比例，继续用 `normalize_overlap_fraction()`。输入框、计算、预览和批处理表单读回要用同一个函数。

Verification: 从真实控件出发，至少测 0、1、2 和上限。`pytest tests/ui/test_fft_short_signal_feedback.py tests/test_guideline_hardening_task9_defaults.py`。
