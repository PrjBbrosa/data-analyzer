# 第三波验证 · 并排恢复与 FFT 副本缓存

2026-12-20 · [实施计划](../plans/2026-12-20-architecture-wave-3-analysis-batch-plan.md) · [前两波收尾](2026-12-20-architecture-waves-1-2-followup.md)

**定向通过，平台观察部分完成。** 产品代码仅调整分析页返回时对已挂载比较的判断。E2 只增加测试。E3 未移交任务职责。F0 已复评，F1 暂缓，未改批处理。

## 恢复判断和可验证收益

- **E0**　[双来源测试](../../../tests/ui/test_analysis_view_comparison.py#L886)在两个 CSV 中选择同名 speed，给两个 FFT View 写入不同曲线。右侧参考值从 2 输入为 4.5，不回车，切至时域后返回。原版和候选在绑定完整时只将右侧参数和来源同步到控件。人为移除右画布绑定后，先同步主侧，再同步右侧。两条路径的活动标签均为主侧，编辑焦点、来源和 4.5 都在右侧，左侧保持 1，两侧曲线标记分别为 1 和 2，计算提交均为 0。
- **E1**　原先 [_apply_active_analysis_context](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py#L2326) 直接查页面私有卡片、比较关系和逐窗格映射。现在通过公开的 peek_cards、peer_cards 取得现有卡片，由 [AnalysisComparisonDisplay.matches_mounted](../../../mf4_analyzer/ui/main_window/analysis_comparison.py#L65) 核对有序关系、数量和画布身份。窗口入口从 30 行变为 27 行，直接访问的 self 成员仍为 8 个，page 和 comp 成员合计由 7 个降至 5 个。编辑、联动、完整恢复与 FFT 延迟呈现仍由原入口负责。
- [独立测试](../../../tests/ui/test_analysis_comparison_display.py#L12)用一个主窗格和两个对方窗格，在不创建主窗口的情况下区分主从反转、两侧数量不符、错序、同槽替换及 Qt 对象销毁。新增方法只读现有映射，沿用 canvas_for 的失效清理。没有额外持久引用、信号、定时器或样本数组复制。未测内存趋势或性能增益。
- **E2**　[真实 FFT 复制流程](../../../tests/ui/test_analysis_view_cache_residency.py#L277)先计算原 View。复制后仅继承来源等可保存信息，副本无图且没有缓存固定项。显式计算命中同一结果，无需再次执行 FFT。删除原件后仍有图，删除最后一个持有者后可以清理。基线注入“复制时借用原绑定”和“最后一项未释放”分别触发断言，退出码均为 1。两例是人为负例，未发现对应产品故障。
- **F0**　[维护导航](../maintenance.md)补入批处理频响路径。代表图和正式运行分别在 [batch.py 的预览](../../../mf4_analyzer/batch.py#L1479)及[正式预检](../../../mf4_analyzer/batch.py#L2959)调用同一 prepare_frf_task。[时间轴反例](../../../tests/test_batch_frf_export.py#L82)可以独立验证，[顺序测试](../../../tests/test_batch_runner.py#L7307)约束全量预检先于预留。未发现需要额外拆分的规则。仅做源码与引用核对，未开展批处理运行验收。

## 实测范围

macOS arm64，项目 Python 3.12.16。基线为 `a5ffd7ec`。按 Git 文件顺序对 mf4_analyzer 下 670 个文件生成 SHA-256、两个空格、相对路径和换行的清单，清单摘要从 `b2cbd0147065d5d09ad9dc97cd640ad81c5e76b3df7b9d4ccca88bb9ee578e3b` 变为 `ab12ba01f016858f1b1652c31254b5005263c9809b5514440389904bb1f5c327`。集成前后候选产品、测试及路由指纹一致。表内通过组均退出 0。

| 核查 | 结果 | 证据 |
|---|---|---|
| 基线离屏 | E0 两项通过，2.20 s。E2 所在文件 16 项通过，3.17 s | E1 独立测试在方法加入前因 AttributeError 失败，随后通过 |
| 候选离屏 E0、E1 | 12 passed，9.44 s | 独立判断、两条 FFT 返回路径、FFT 双侧返回、时频和阶次及频响每侧各恢复一次、双侧单窗格和内部分屏的复用 |
| 候选离屏边界 | 111 passed，57.04 s | S1–S5 选测覆盖比较编辑保存重开、删除聚焦窗格、比较直达、延迟激活、UltraView 跳转打断、直接激活和 FFT 驻留。S8 核对重复点击、队列归属、过期重试和换焦点取消。含状态、信号、导入、捕获和选测路由检查 |
| 候选默认随机与往返 | 20 passed，183 deselected，52.24 s | 四个分析区各跑种子 0–3，工程往返种子 0，另有三种非活动频域覆盖物保存场景。未运行 slow 参数 |
| Cocoa 前台 | 原版和候选分别 2 passed，3.36 s、3.35 s | 同一 E0 用例。两个进程中主窗口均激活，左、右画布分别为 415 × 842 和 414 × 842 逻辑像素。对照两条路径下的四张稳定画布，RGBA 逐像素差异均为 0。左右画布公共区域相差 73,648 像素，排除相同空图 |

离屏命令前缀为 `TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q --disable-warnings --tb=short`。E0、E1 选取独立测试文件及 `test_fft_return_restores_focused_peer_with_or_without_full_projection`、`test_return_to_section_renders_each_comparison_side_once`、`test_unchanged_split_and_unrelated_result_keep_each_picture`。随机组合为 `tests/ui/test_analysis_random_operations.py tests/ui/test_view_interaction_roundtrip.py`。为现有比较模块补充路由和相应测试映射，六个代码、测试及路由路径均有映射。

本地证据位于 `.state/architecture/w3/`，包括 boundary.cmd、random.cmd、各组日志、e2 负例、capture_w3.py 和前后画布。e0、e1、e2、f0 独立差异已做反向应用预检。若恢复判断回归，先撤回 e1 的入口及比较方法，同步撤回对应独立测试和路由差异，保留其余有效行为测试。未实际回退。

Cocoa 采样为主窗口稳定时的控件取图，未测显示器逐帧呈现。没有运行全量、Windows 当前源码或新 Full/Lite、用户真实工程和多日观察。前两波观察及历史 Windows 退出异常仍开放。无新证据支持扩大调度重构。

**评审后补充，2026-12-20** 独立复核未发现新回归。`analysis_views` 选测路由另加 `test_analysis_view_comparison_regressions.py` 和 `test_analysis_comparison_state_contract.py`，上文的路由指纹对应补充前的版本。补充后选测守护用例与这两个文件合计 124 passed。开工条件的满足情况见[实施计划](../plans/2026-12-20-architecture-wave-3-analysis-batch-plan.md#开工条件说明)。产品代码未改。
