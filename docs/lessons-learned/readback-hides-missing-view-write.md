---
id: readback-hides-missing-view-write
status: active
owners: [codex, claude]
keywords: [View, ViewState, params, 回读, 参数栏, 投影, valueChanged, mode_committed, dB 参考, 采样率]
paths:
  - mf4_analyzer/ui/analysis_view_bridge.py
  - mf4_analyzer/ui/main_window/_analysis_mixin.py
  - mf4_analyzer/ui/main_window/window.py
checks:
  - "TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q tests/ui/test_analysis_view_capture_gate.py tests/ui/test_source_rate_lifecycle.py"
tests:
  - tests/ui/test_analysis_view_capture_gate.py
  - tests/ui/test_source_rate_lifecycle.py
  - tests/ui/test_multisource_operations.py
---

# 投影不得写回 View，每个编辑信号都要自己写入

Trigger: 给分析页参数栏加控件、改控件的信号，或在切页、保存、计算前想“顺手再读一遍控件”。

Past failure: 参数存在 View 上，但切页、保存和计算前会从控件读回来覆盖它。两种错误都因此藏了很久：控件显示的是另一个窗格的采样率，回读把它写进 View；有的编辑根本没有写入 View，全靠回读补上。去掉回读后才发现，自动模式下直接改 dB 参考值，控件先发 `valueChanged`，之后才切成手动并发 `mode_committed`。只接第一个信号，View 记下的是“自动”，切页后用户填的值就丢了。

Rule: 控件只负责显示 View。写入只发生在用户编辑时，走 `_sync_active_analysis_params`。一次编辑先后改几个字段的，最后一个信号也要接上。显示、切页、保存、计算一律读 View。测试里直接调用 `ctx.apply_params()` 或替换 `compute_params` 不算编辑，用 `tests/_helpers/analysis_views.py` 的 `edit_params` 或 `set_view_params`。

Verification: 编辑之后立刻断言 `assert_controls_show_view(window, section)`，中间不切页、不保存。新增写入点会被 `test_analysis_view_capture_gate.py` 拦下，先说明它是哪种用户编辑。
