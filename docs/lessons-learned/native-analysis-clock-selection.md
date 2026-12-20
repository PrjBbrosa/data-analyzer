---
id: native-analysis-clock-selection
status: active
owners: [codex]
keywords: [MF4, native, 多采样率, 时钟, 时间平移, 采样率, 抖动, FFT, FRF, RPM, 滤波, 批处理]
paths:
  - mf4_analyzer/native_analysis_clock.py
  - mf4_analyzer/analysis_signal_prepare.py
  - mf4_analyzer/ui/main_window/
  - mf4_analyzer/ui/time_plot_data.py
  - mf4_analyzer/batch.py
  - mf4_analyzer/batch_compute.py
checks:
  - "TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q tests/test_native_analysis_clock.py tests/test_native_frf_clock.py tests/ui/test_native_analysis_clock_flow.py tests/ui/test_multirate_inspector.py"
tests:
  - tests/test_native_analysis_clock.py
  - tests/test_native_frf_clock.py
  - tests/ui/test_native_analysis_clock_flow.py
  - tests/ui/test_multirate_inspector.py
  - tests/ui/test_time_filter_overlay.py
  - tests/test_batch_source_integration.py
---

# 独立通道按原始选区确定分析时钟

Trigger: 修改采样率判定、原生 MF4、时间平移、滤波、分析预览或批处理取数。

Past failure: 共轴分析接受记录抖动后，原生路径仍按导入时的严格标记拒绝四种分析和滤波。界面残留的 1000 Hz 还能经预设进入批处理。平移通道有已知整段速率，选区速率却可能不同。

Rule: 导入事实保持原样。独立时钟先在原始时间上选段，再统一判定直通、按记录平均速率建轴或拒绝。预览、缓存、计算和批处理使用相同选区事实。转速在原时刻对齐，频响的抖动输入输出必须有共同轴身份。检查共轴、独立、平移三个入口以及滤波和批处理。

Verification: 用两段不同速率、同均值异轴和斜坡转速做对照。从导入到按钮核对峰位、原值、相位、切换选区和缓存。把单次配置转为批处理，核对有效速率与导出频点。另跑上列滤波和批处理用例。
