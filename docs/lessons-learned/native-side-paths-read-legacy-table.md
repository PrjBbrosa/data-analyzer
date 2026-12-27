---
id: native-side-paths-read-legacy-table
status: active
owners: [codex, claude]
keywords: [MF4, native, 多采样率, 叠加, LegacyAxisUnavailable, plot_risk, 横坐标标签]
paths:
  - mf4_analyzer/ui/plot_risk.py
  - mf4_analyzer/ui/main_window/
  - mf4_analyzer/io/signal_access.py
checks:
  - "TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q tests/ui/test_plot_risk.py tests/ui/test_native_overlay_switch.py"
  - "grep -rnE 'fd[.]data[.]columns|\"time_array\"' mf4_analyzer/ui"
tests:
  - tests/ui/test_plot_risk.py
  - tests/ui/test_native_overlay_switch.py
---

# 绘图前后的辅助步骤也要支持多采样率来源

Trigger: 新增或修改绘图前的估算、确认、标签、统计等辅助步骤，或其中读取 `fd.data` / `fd.time_array`。

Past failure: 取数和绘制已支持多采样率 MF4，叠加前的开销估算仍读共轴表格。`getattr(fd, "data", None)` 的默认值只对 `AttributeError` 生效，挡不住 `LegacyAxisUnavailable`。两个多采样率文件点“叠加”时直接抛异常，按钮已切换，图仍是分屏。估算用例只有共轴假文件，分屏又提前返回，所以没有发现。

Rule: 判断通道是否存在用 `channel_in_source`；`has_independent_time` 为真时用 `read_signal` 取该通道自己的时间轴，不读公共表格。每个辅助步骤都要有一条多采样率用例，并实际点一次触发它的按钮。

Verification: 运行上列用例。对 grep 命中的每一处，确认前面有独立时间判断。
