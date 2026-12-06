---
id: time-cursor-sample-provenance
status: active
owners: [codex, claude]
keywords: [游标, 实测, 保持, 插值, 滤波, 派生, BLF, ASC, TDMS]
paths: [mf4_analyzer/io/sample_origin.py, mf4_analyzer/io/blf_format.py, mf4_analyzer/ui/pg_canvas/cursor_sampling.py, mf4_analyzer/ui/main_window/window.py]
checks: [".venv/bin/python -m pytest tests/ui/test_pg_timedomain_canvas.py -k 'imported_can_holds or computed_curves_keep'"]
tests: [tests/test_blf_loader.py, tests/test_asc_can_loader.py, tests/test_tdms_loader.py, tests/ui/test_pg_timedomain_canvas.py]
---

# 时域曲线声明测量点来源

Trigger: 导入格式把多路数据对齐到共轴，或计算曲线进入时域画布。

Past failure: 公共取点入口把没有来源掩码的有限值视为实测。CAN 首帧回填、TDMS 插值和滤波曲线因此能画出实测圆圈。

Rule: 进入画布前为合成行提供 `SampleOrigin`，为滤波、派生曲线声明 `sample_kind="computed"`。这些曲线的读数保留来源。实测吸附和方向键参考只使用有原始记录的行。

Verification: 从实际导入或主窗口绘图数据构建路径进入画布，核对保持行无圆、计算曲线读数和 Pin 保留计算来源。
