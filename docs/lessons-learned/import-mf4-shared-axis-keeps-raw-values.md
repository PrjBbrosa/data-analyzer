---
id: import-mf4-shared-axis-keeps-raw-values
status: active
owners: [codex, claude]
keywords: [mf4, shared axis, alignment, interpolation, reference axis, sample origin]
paths: [mf4_analyzer/io/shared_axis_alignment.py, mf4_analyzer/io/loader.py, mf4_analyzer/io/sample_origin.py]
checks: ["TMPDIR=/tmp PYTHONPATH=. .venv/bin/python -m pytest tests/test_shared_axis_alignment.py tests/test_mf4_loader.py -q"]
tests: [tests/test_shared_axis_alignment.py, tests/test_mf4_loader.py, tests/ui/test_measured_point_statistics.py]
---

# 共轴导入不得用线性插值替换原始值；参考轴按采样率 + 覆盖率选

Trigger: 修改 MF4（或任何多时钟来源）合成公共时间轴的逻辑、参考轴选择、重复时间戳处理，或在公共轴曲线上计算统计。

Past failure: v1（`shared-longest-axis-v1`）按点数选参考轴并对其余通道线性插值。2.W04 只有 25% 原始值留在轴上，所有多时钟样本的通道极值都被插值削掉；重复时间戳只留最后值，丢掉了峰值。

Rule: 原始值按序吸附到最近的轴槽（容差内顺延，冲突按偏离度取舍，极值保护保证每通道 max/min 作为测量点保留），槽间才插值；参考轴取覆盖率 ≥0.95 的通道中去重后中位步长最小者。哪些行是测量点由 `SampleOrigin` 携带，统计和双游标区间只用测量点。中位步长必须在去重后的时间戳上算（重复会让中位数为 0）；去重用 O(n) 相邻比较、每个时钟只算一次（`np.unique` 每通道调用让单时钟大文件慢 80–95%）。`SampleOrigin` 要不可变且 deepcopy 返回自身，pandas 每次读列都会 deepcopy `attrs`。

Verification: 运行 checks；I1–I7 性质测试与 oracle 等价测试必须全绿；`scripts/probe_mf4_shared_axis_alignment.py` 对比 v1/v2 的原值保留率与极值。
