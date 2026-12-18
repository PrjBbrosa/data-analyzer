# FFT-OVL-01　线性平均重叠率输入 1% 实际按 95% 计算

2026-12-17 · 高优先级 · **OPEN，已复现，未修复** · 基线 `865b10f4`

[交互规格 IX-03](../specs/2026-12-16-desktop-interaction-refinement-spec.md) · [实施计划 P3a / P5](../plans/2026-12-16-desktop-interaction-refinement-plan.md)

## 影响与复现

输入本身合法，计算使用的分段数和幅值却会变化。仅验收默认 50% 或只看输入框会漏掉该缺陷。此项独立于输入 99 被截成 9、回车重复发布等编辑问题。

1. 使用 1 kHz、1,024 点信号，样本序号 256 至 1279（含两端）。用 125 Hz 正弦乘以从 0 到 2 的等距线性幅值包络。
2. 展开 FFT 参数，选择 hanning、线性平均、固定 NFFT 512、无加权。编辑「重叠率」并回车，读取 `FFTContextual.compute_params()` 中的 `avg_overlap`。
3. 将参数交给 `FFTMixin._fft_compute_arrays`，记录 `effective.overlap`、`effective.frames` 和幅值最大值。对照同一信号直接调用 `FFTAnalyzer.compute_averaged_fft` 并显式传入百分数除以 100 的结果。

| 输入 | 计算实参 | 实际段数 | 预期段数 | 峰值幅值（实际 / 对照） |
| --- | ---: | ---: | ---: | ---: |
| 0% | 0.00 | 2 | 2 | 0.79072 / 0.79072 |
| **1%** | **0.95** | **21** | **2** | **0.72948 / 0.78516** |
| 2% | 0.02 | 2 | 2 | 0.78053 / 0.78053 |
| 50% | 0.50 | 3 | 3 | 0.76387 / 0.76387 |
| 75% | 0.75 | 5 | 5 | 0.75008 / 0.75008 |
| 95% | 0.95 | 21 | 21 | 0.72948 / 0.72948 |

证据来自 macOS Qt offscreen 的实际字段与普通 FFT 计算入口。未跑完整文件导入、Cocoa 前台或 Windows 冻结包。自动 NFFT、峰值保持及其他调用方的影响范围待核实。

## 原因与独立修复验收

[字段](../../../mf4_analyzer/ui/inspector_sections/contextual_fft.py#L878)传整数百分数 1。[计算入口](../../../mf4_analyzer/ui/main_window/_fft_mixin.py#L291)使用[兼容百分数和比例的转换函数](../../../mf4_analyzer/signal/analysis_defaults.py#L62)，仅大于 1 才除以 100，随后将 1 限制到 0.95。历史 `overlap` 是另一个展示参数，不能替代 `avg_overlap`。

- 单独立项，先在 `tests/ui/test_fft_short_signal_feedback.py` 附近增加从真实控件到计算事实的失败用例，配合 `tests/signal/test_fft_effective_facts.py`。明确整数百分数与比例的接口边界，核对预览、自动选段、固定计算、预设／工程回读及缓存身份。禁止未经调用方核对就全局改变共享转换规则。
- 用上表六组值验证，1% 必须得到 0.01、2 段及与对照一致的频谱。增加峰值保持、自动 NFFT 针对性验证，展示参数改变不得触发数值计算。涉及信号模块时运行 `tests/test_signal_no_gui_import.py`。
- 关闭时在此补修复提交、回归节点和实测值，并同步 P3a、P5 的结论。在此之前，重叠率全范围验收保持 partial。
