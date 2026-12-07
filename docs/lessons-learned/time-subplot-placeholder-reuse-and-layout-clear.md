---
id: time-subplot-placeholder-reuse-and-layout-clear
status: active
owners: [codex, claude]
keywords: [分屏, 占位行, placeholder, selection-delta, 残图, GraphicsLayout, "Cell already taken", KeyError, 关闭项目]
paths: [mf4_analyzer/ui/pg_canvas/canvas.py, mf4_analyzer/ui/pg_canvas/viewbox.py, tests/ui/test_pg_timedomain_canvas.py, tests/ui/test_session_reset_on_last_close.py]
checks: [".venv/bin/python -m pytest tests/ui/test_pg_timedomain_canvas.py -q -k 'TestSubplotPlaceholderReuseGate or TestLayoutClearRecovery'", ".venv/bin/python -m pytest tests/ui/test_session_reset_on_last_close.py -q -k 'stale_rows or repeated_placeholder'"]
tests: [tests/ui/test_pg_timedomain_canvas.py, tests/ui/test_session_reset_on_last_close.py]
---

# 时域分屏：占位行不走增量复用，布局清理失败要恢复而不是吞掉

Trigger: 改时域分屏的增量复用（`try_apply_selection_delta` /
`_try_apply_subplot_selection_delta` / `_record_selection_model`）、占位行
（`placeholder`）、或 `TimeDomainCanvasPG.clear()` 里的布局清理；用户报
「取消勾选 / 切 View / 关文件后还有旧图」。

Past failure: 占位行占了真实的分屏物理行但没有曲线，保留顺序只从已绑定曲线建，
漏掉它。下一次全有效请求按保留列表长度追加，落进占位行的单元格（Qt 报
`Cell (1, 0) already taken`）。pyqtgraph `GraphicsLayout.clear()` 随后在
`del rows[r][c]` 抛 `KeyError(0)`，留下一个已离场的幽灵 item；之后每次 clear
都先在它的 `itemIndex` 抛 `ValueError` 而中断。`clear()` 用
`except Exception: pass` 吞掉，内部索引照清，场景里旧曲线永久残留——关项目、
新建空 View、再导入都清不掉（2026-12-07，v8.4.8 与 v8.5.0 均复现）。
分组（`axis_group`）分屏没有保留顺序，会落到通用 visibility-only 路径：只去掉占位
行时返回 `applied=True`，占位行原样留在屏幕上——没有 Qt 警告，是第二条独立触发路径。
根源：占位行（`fa76c614`）晚于分屏复用（`ba099e33`）加入，只在 MainWindow 检查了
**新**结果是否含占位，画布的复用模型没有同步。

Rule:
- 分屏复用资格在画布内判定，**在任何可见性/绑定/追加修改之前**：现有布局或
  传入行任一含占位就返回 `applied=False`（`subplot-placeholder-layout` /
  `subplot-placeholder-rows`），交给完整重建；空请求仍是
  `subplot-empty-selection-reset`。别只修追加下标。
- 追加前核对布局行与保留句柄一一对应（含隐藏行），目标行必须空；不一致返回
  `subplot-layout-mismatch`。只读 `getItem` / `layout.count()`，别改
  pyqtgraph 的 `rows` / `items` 字典。
- 布局清理只认 `GraphicsLayout.removeItem/itemIndex` 内抛出的 `KeyError` /
  `ValueError` 或「clear 返回后仍有残项」，用
  `_WheelDeltaGraphicsLayoutWidget.replace_central_layout()` 换一个空中央布局
  （同步 `ci` 与全部代理方法、边距、间距），记一次带堆栈的 warning 并计数
  `_layout_recovery_count`。其它异常与恢复失败一律上抛，不许报告「已清空」。
- 记录诊断后要 `traceback.clear_frames`，否则被保留的异常（日志捕获）会经帧局部
  变量把旧布局和它的 PlotItem 一起钉住。

Verification: 上面 `checks` 两条 pytest；故障注入用例（真实重复占格 / 幽灵项 /
清理后残项 / 无关异常 / 恢复失败）在没有占位闸门时也必须单独成立。Cocoa 前台对照证据见
`.state/stale-curves-cocoa/{baseline,fixed}/report.json`（本机证据，不入库）。
