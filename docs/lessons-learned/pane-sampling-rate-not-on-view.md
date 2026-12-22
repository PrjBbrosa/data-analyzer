---
id: pane-sampling-rate-not-on-view
status: active
owners: [codex, claude]
keywords: [Fs, 采样率, 分屏, 阶次, 时频, 多采样率, 批处理, pane, View params]
paths:
  - mf4_analyzer/ui/main_window/pane_sampling.py
  - mf4_analyzer/ui/main_window/_order_mixin.py
  - mf4_analyzer/ui/main_window/window.py
  - mf4_analyzer/ui/drawers/batch/sheet.py
checks:
  - "TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q tests/ui/test_order_pane_sampling_rate.py tests/ui/test_source_rate_lifecycle.py tests/ui/test_batch_captured_fs.py"
tests:
  - tests/ui/test_order_pane_sampling_rate.py
  - tests/ui/test_source_rate_lifecycle.py
  - tests/ui/test_batch_captured_fs.py
---

# 采样率属于窗格来源，不属于 View

Trigger: 修改分屏分析的参数、Fs 栏显示、缓存键，或把当前分析带入批处理。

Past failure: View 只存一个 Fs，切焦点时 Fs 栏显示新窗格的采样率，下一次回读又写进 View。阶次分屏两侧采样率不同时，两边都按焦点窗格计算，阶次偏成 2 倍或一半，界面没有提示。批处理带入当前信号的 Fs 后再加其他文件，频谱和阶次也会算错。

Rule: 任务、缓存键和预览都经 `effective_pane_fs` 取 Fs。窗格采样率不同时 View 不保存 Fs，Fs 栏只读显示“多采样率”。从当前信号带入批处理的 Fs 只对该文件有效。能由来源得出的值，不要存到更大的范围里。

Verification: 用两个采样率不同的文件分屏，焦点分别放在两侧，计算、保存、重开后再算，两侧主峰都与单窗格 View 一致。关闭其中一侧后，Fs 恢复为剩余来源的值。
